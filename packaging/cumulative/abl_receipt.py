"""Authenticated local continuity and reusable validation for an ABL-assisted commit.

Release OpenPGP, exact boot/data identity and an exclusive physical USB link
are independent prerequisites. This ephemeral Ed25519 key is not a hardware
identity, firmware attestation, or a release signing credential.
"""
import ctypes as C
import dataclasses,fcntl,hashlib,os,re,stat
import baseline,carrier,generation as g

FORMAT='spacewar-abl-ready-v1'
OUTCOME='ready-for-abl-b'
FRESH=re.compile(r'[a-f0-9]{32}\Z')
SERIAL=re.compile(r'[A-Za-z0-9._-]{4,80}\Z')
FIELDS={'format','stage','nonce','epoch','session_key','authority','abi','bootloader_serial_sha256',
        'old_boot_sha256','old_boot_bytes','old_medium_sha256','source_number','source_authority',
        'descriptor_sha256','disk_receipt_sha256','normal_sha256','normal_bytes','normal_medium_sha256',
        'boot_b_partuuid','userdata_partuuid','ext4_uuid','candidate','fallback'}
LIMIT=2048
TAG=b'Debian-Spacewar ABL local transaction ready v1\n'

def need(ok,msg):
    if not ok:raise ValueError(msg)

def _nettle():
    lib=C.CDLL('libhogweed.so.6')
    pub,sig,verify=(getattr(lib,'nettle_ed25519_sha512_'+x) for x in ('public_key','sign','verify'))
    pub.argtypes=(C.c_void_p,C.c_char_p);pub.restype=None
    sig.argtypes=(C.c_char_p,C.c_char_p,C.c_size_t,C.c_char_p,C.c_void_p);sig.restype=None
    verify.argtypes=(C.c_char_p,C.c_size_t,C.c_char_p,C.c_char_p);verify.restype=C.c_int
    return pub,sig,verify

@dataclasses.dataclass(frozen=True)
class Session:
    public:str
    epoch:str
    _seed:bytes=dataclasses.field(repr=False)
    def sign(self,message):
        _,f,_=_nettle()
        dest=C.create_string_buffer(64)
        f(bytes.fromhex(self.public),self._seed,len(message),message,dest)
        return dest.raw.hex()

def fresh_session():
    k=os.urandom(32)
    pub,_,_=_nettle()
    out=C.create_string_buffer(32)
    pub(out,k)
    return Session(out.raw.hex(),os.urandom(16).hex(),k)

def verify_ed25519(pub,message,sig):
    _,_,auth=_nettle()
    return auth(pub,len(message),message,sig)==1

def loader_digest(cmdline):
    vals=[t.split('=',1)[1] for t in cmdline.split() if t.startswith('androidboot.serialno=')]
    need(len(vals)==1 and SERIAL.fullmatch(vals[0]),'No unambiguous original ABL serial supplied by bootloader')
    return g.digest(vals[0].encode('ascii'))

def medium_digest(prefix):
    need(type(prefix) is bytes and 0<len(prefix)<=baseline.B_SIZE,'Invalid complete B carrier')
    h=hashlib.sha256(prefix)
    zero=bytes(1<<20)
    remaining=baseline.B_SIZE-len(prefix)
    while remaining:
        n=min(remaining,len(zero));h.update(zero[:n]);remaining-=n
    return h.hexdigest()

def validate(p):
    need(type(p) is dict and p.keys()==FIELDS and
         (p['format'],p['stage'],p['authority'],p['abi'])==(FORMAT,OUTCOME,carrier.TARGET_AUTHORITY,carrier.TARGET_ABI),
         'Wrong transaction edition or exact signed upstream authority')
    for n in ('nonce','epoch'):g.key(p[n],FRESH)
    for n in ('boot_b_partuuid','userdata_partuuid','ext4_uuid'):
        g.key(p[n],g.UUID)
        need(p[n]!='00000000-0000-0000-0000-000000000000','Unassigned on-media identity')
    for n in FIELDS-{'format','stage','nonce','epoch','abi','boot_b_partuuid','userdata_partuuid','ext4_uuid',
                      'old_boot_bytes','normal_bytes','source_number'}:g.key(p[n],g.HASH)
    need(p['boot_b_partuuid']!=p['userdata_partuuid'] and p['candidate']!=p['fallback'],'Duplicate storage or generations')
    need(type(p['source_number']) is int and p['source_number'] in {9,10,11} and
         type(p['old_boot_bytes']) is int and type(p['normal_bytes']) is int and
         4*carrier.PAGE<=p['normal_bytes']<=20<<20 and p['normal_bytes']%carrier.PAGE==0 and
         p['old_boot_sha256']!=p['normal_sha256'] and p['old_medium_sha256']!=p['normal_medium_sha256'],
         'Unsupported historical source or unsafe B extent')
    rows=[r for r in baseline.catalog() if (r['number'],r['bytes'],r['boot_sha256'],r['signed_manifest_sha256'])==
          (p['source_number'],p['old_boot_bytes'],p['old_boot_sha256'],p['source_authority'])]
    need(len(rows)==1,'Old B does not match the independently frozen release lineage')
    return p

def sign(session,fields):
    need(type(session) is Session,'Caller has no valid boot epoch')
    row=validate(dict(fields,format=FORMAT,stage=OUTCOME,epoch=session.epoch,session_key=session.public))
    return g.canonical({'payload':row,'signature':session.sign(TAG+g.canonical(row))})

def check(raw,*,nonce=None,epoch=None,key=None):
    need(type(raw) is bytes and 0<len(raw)<=LIMIT,'Bounded local transaction receipt required')
    env=g.decode(raw)
    need(env.keys()=={'payload','signature'} and type(env['signature']) is str and
         re.fullmatch(r'[a-f0-9]{128}',env['signature']),'Malformed Ed25519 receipt envelope')
    row=validate(env['payload'])
    need(all(want is None or row[k]==want for k,want in (('nonce',nonce),('epoch',epoch),('session_key',key))),
         'Nonce/reboot epoch/physical transport key input changed')
    need(verify_ed25519(bytes.fromhex(row['session_key']),TAG+g.canonical(row),bytes.fromhex(env['signature'])),
         'Local continuity signature did not verify')
    return row

def write_last(d,receipt):
    """Held private descriptor; only persist intent, never touch block devices."""
    check(receipt)
    s=os.fstat(d)
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o700,
         'Required private transaction directory')
    fcntl.flock(d,fcntl.LOCK_EX|fcntl.LOCK_NB)
    name,temp='abl-receipt.json','.pending-abl-receipt.json'
    for n in (name,temp):
        try:a=os.stat(n,dir_fd=d,follow_symlinks=False)
        except FileNotFoundError:continue
        need(stat.S_ISREG(a.st_mode) and a.st_dev==s.st_dev and a.st_uid==s.st_uid and
             a.st_nlink==1 and stat.S_IMODE(a.st_mode)==0o600 and a.st_size<=LIMIT,'Unsafe interrupted ABL evidence')
        if n==temp:os.unlink(n,dir_fd=d)
    flags=os.O_CREAT|os.O_WRONLY|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC
    f=os.open(temp,flags,0o600,dir_fd=d)
    with os.fdopen(f,'wb') as out:
        os.fchmod(out.fileno(),0o600)
        out.write(receipt);out.flush();os.fsync(out.fileno())
    os.replace(temp,name,src_dir_fd=d,dst_dir_fd=d)
    os.fsync(d)
    need(g.read(d,name,s.st_dev,s.st_uid,LIMIT,0o600)==receipt,'Persistent ABL readiness not reproduced')
