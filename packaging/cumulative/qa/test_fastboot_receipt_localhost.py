#!/usr/bin/python3
"""Exercise the actual SDK Fastboot parser with the receipt receiver on localhost.

No raw/real USB, hardware, writer, or non-loopback network exists in this proof.
"""
import base64,contextlib,hashlib,os,socket,struct,subprocess,sys,tempfile,threading
from pathlib import Path
C=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(C))
import abl_receipt as ar,baseline,carrier,ffs_stage as wire,generation as g,install_status
N=bytes.fromhex('a5'*16).hex()
COUNT=wire.CHUNK*20+17
def nth(sock,n):
    out=bytearray()
    while len(out)<n:
        p=sock.recv(n-len(out))
        if not p:
            if not out:return None
            raise ValueError('fragmented TCP EOF')
        out.extend(p)
    return bytes(out)
def send(sock,payload):
    sock.sendall(struct.pack('>Q',len(payload))+payload)
def relay(enc,dev):
    enc.settimeout(8)
    hello=nth(enc,4)
    if hello is None:return
    assert hello==b'FB01'
    enc.sendall(b'FB01')
    data=0
    while n:=nth(enc,8):
        k,=struct.unpack('>Q',n)
        assert 0<k<=wire.HARD_CAP
        packet=nth(enc,k);assert packet is not None
        downloading=data>0
        if downloading:
            assert len(packet)<=data
            for i in range(0,len(packet),wire.CHUNK):dev.sendall(packet[i:i+wire.CHUNK])
            data-=len(packet)
            if data:continue
        else:
            assert len(packet)<=wire.COMMAND_CAP
            dev.sendall(packet)
        response=dev.recv(64);assert response
        if response.startswith(b'DATA'):data=int(response[4:],16)
        send(enc,response)
def broker(underlying,dev,alive,errors):
    try:
        underlying.settimeout(0.25)
        while not alive.is_set():
            try:conn,addr=underlying.accept()
            except TimeoutError:continue
            if addr[0]!='127.0.0.1':raise ValueError('This test is loopback only')
            with conn:relay(conn,dev)
    except BaseException as e:errors.append(e)
def main(fastboot):
    version=subprocess.check_output([fastboot,'--version'],text=True,timeout=10)
    assert 'fastboot version 37.0.' in version
    with contextlib.ExitStack() as es:
        lo=es.enter_context(socket.socket(socket.AF_INET,socket.SOCK_STREAM))
        lo.bind(('127.0.0.1',0));lo.listen(1);lo.set_inheritable(False)
        sa,sb=[es.enter_context(s) for s in socket.socketpair(type=socket.SOCK_SEQPACKET)]
        sa.settimeout(8)
        d=Path(es.enter_context(tempfile.TemporaryDirectory(prefix='sw-fb-offdevice-')))
        stage=d/'stage';stage.write_bytes(b'0'*COUNT)
        expect=hashlib.sha256(stage.read_bytes()).digest()
        sess=ar.fresh_session();errors=[];stop=threading.Event()
        end=threading.Thread(target=broker,args=(lo,sa,stop,errors),daemon=True);end.start()
        report=g.canonical({'source':'local-test-only'})
        def call(*args,ok=True):
            r=subprocess.run([fastboot,'-s',f'tcp:127.0.0.1:{lo.getsockname()[1]}',*args],text=True,timeout=10,
                             capture_output=True,env={'PATH':'/usr/bin:/bin','LC_ALL':'C','HOME':str(d)},
                             stdin=subprocess.DEVNULL)
            answer=r.stdout+r.stderr
            accepted=r.returncode==0 and 'FAILED' not in answer and 'fastboot: error' not in answer
            assert accepted==ok,(r.args,r.returncode,r.stdout,r.stderr)
            return answer
        def var(q,ok=True):
            response=call('getvar',q,ok=ok)
            if ok:
                ans=[l.split(q+':',1)[1].strip() for l in response.splitlines() if l.startswith(q+':')]
                assert len(ans)==1,(q,response)
                return ans[0]
        def host():
            try:
                assert var('product')=='spacewar-cumulative-receiver'
                var('spacewar-challenge:'+N.upper(),ok=False)
                assert var('spacewar-session-key-1')+var('spacewar-session-key-2')==sess.public
                assert var('spacewar-epoch')==sess.epoch
                assert var('spacewar-challenge:'+N)==N
                var('spacewar-challenge:'+'dd'*16,ok=False)
                call('stage',str(stage))
                assert var('spacewar-state')=='ready-for-abl-b'
                size=int(var('spacewar-receipt-count'))
                assert 1<size<64
                var('spacewar-receipt-ack:'+N,ok=False)
                chunks=''.join(var(f'spacewar-receipt-{i:02d}') for i in range(1,size+1))
                gotten=base64.urlsafe_b64decode(chunks+'='*(-len(chunks)%4))
                assert gotten==expected_receipt
                assert ar.check(gotten,nonce=N,epoch=sess.epoch,key=sess.public)['candidate']=='c'*64
                assert var('spacewar-receipt-ack:'+N)=='received'
            except BaseException as e:errors.append(e)
        p=baseline.catalog()[2]
        expected_receipt=ar.sign(sess,dict(nonce=N,authority=carrier.TARGET_AUTHORITY,abi=carrier.TARGET_ABI,
          old_boot_sha256=p['boot_sha256'],old_boot_bytes=p['bytes'],old_medium_sha256='1'*64,source_number=p['number'],
          source_authority=p['signed_manifest_sha256'],descriptor_sha256='2'*64,disk_receipt_sha256=g.digest(report),
          normal_sha256='3'*64,normal_bytes=16384,normal_medium_sha256='4'*64,
          boot_b_partuuid='a0000000-0000-0000-0000-000000000001',userdata_partuuid='a0000000-0000-0000-0000-000000000002',
          ext4_uuid='a0000000-0000-0000-0000-000000000003',candidate='c'*64,fallback='b'*64,
          bootloader_serial_sha256=ar.loader_digest('androidboot.serialno=fixture-abl')))
        # Supervision must fork from a single-threaded main process. Move the
        # socket endpoints into a dedicated local device process first.
        stop.set();end.join(timeout=1);assert not end.is_alive()
        pid=os.fork()
        if pid==0:
            try:
                lo.close();sa.close()
                fd,nonce=wire.supervised_receive(sb.fileno(),sb.fileno(),length=COUNT,expected_sha256=expect,
                                                 session=(sess.public,sess.epoch),timeout_s=40)
                try:assert nonce==N and os.fstat(fd).st_size==COUNT
                finally:os.close(fd)
                with install_status.emit(sb.fileno(),sb.fileno(),normal_sha='3'*64,nonce=nonce) as st:
                    st.publish(expected_receipt)
                os._exit(0)
            except BaseException:
                import traceback
                traceback.print_exc()
                os._exit(2)
        sb.close();stop.clear()
        end=threading.Thread(target=broker,args=(lo,sa,stop,errors),daemon=True);end.start()
        try:
            host()
            assert not errors,errors
            assert os.waitpid(pid,0)==(pid,0)
        finally:
            stop.set();end.join(timeout=1)
            try:os.kill(pid,9);os.waitpid(pid,0)
            except ProcessLookupError:pass
    print('SPACEWAR_OFFICIAL_FASTBOOT_LOCALHOST_CHALLENGE_STAGE_RECEIPT_ACK_OK')
if __name__=='__main__':main(str(Path(sys.argv[1]).resolve(strict=True)))
