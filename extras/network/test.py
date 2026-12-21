#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Пассивные проверки генератора и комплекта. Изменения сети не выполняются."""
import base64, os, re, runpy, subprocess, sys, tempfile, tomllib
from pathlib import Path
from types import SimpleNamespace
HERE=Path(__file__).resolve().parent
env=os.environ.copy()
x=runpy.run_path(str(HERE/'spacewar-network'))
os.environ.clear()
os.environ.update(env)
render=x['nft_policy']
cid='6a39ef60-6b81-4452-b393-65bc2b3153ca'

def case(**kw):
    d=dict(tunnel='wg0',endpoint=[('udp','192.0.2.7','51820')],lan=[],share=[],esp=[])
    d.update(kw)
    return SimpleNamespace(**d)

def rejects(fn,*args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError('Не отклонено: '+str(args))

plain=render(case())
assert plain.count('policy drop;')==2 and plain.startswith('destroy table inet spacewar_vpn\n')
assert 'flush ruleset' not in plain and 'established' not in plain
assert 'ip daddr 192.0.2.7 udp dport 51820 counter accept' in plain
assert 'icmpv6 type' in plain and plain.count('53, 853, 5353, 5355')==2
s=render(case(tunnel='tun0',endpoint=[('tcp','2001:db8::2','443')],lan=['10.2.0.0/16','fd92::/64'],share=['ap0']))
assert 'ip6 daddr 2001:db8::2 tcp dport 443' in s
assert 'iifname "ap0" oifname "tun0"' in s
assert 'iifname "tun0" oifname "ap0" ct state established,related' in s
assert 'ip daddr 10.2.0.0/16' in s and 'ip6 daddr fd92::/64' in s
assert s.index('tcp dport { 53')<s.index('ip daddr 10.2.')
assert 'l4proto esp' in render(case(tunnel='xfrm0',endpoint=[('udp','2001:db8::1','500')],esp=['2001:db8::1']))
bad=[case(esp=['192.0.2.3']),case(endpoint=[])]
for t in ('wlan0','eth0','lo','wg0*','tun0";','wg12345678901234'):
    bad.append(case(tunnel=t))
for proto,server,port in [('tcp','localhost','53'),('tcp','192.0.2.2','853'),('udp','192.0.2.2','0'),
                          ('udp','::','443'),('udp','fe80::a%lo','53'),('udp','::1','1'),
                          ('udp','127.0.0.1','443'),('udp','224.0.0.1','443'),('admin','192.0.2.1','44'),
                          ('udp','2001:db8::1','65536'),('udp','192.0.2.1','123;')]:
    bad.append(case(endpoint=[(proto,server,port)]))
for net in ('0.0.0.0/0','::/0','192.0.2.0/24','127.0.0.0/8','10.2.0.1/16','fc00::%zone/64','fd00::%x\n/64'):
    bad.append(case(lan=[net]))
for iface in ('wg0','lo','foo"','wwan+'):
    bad.append(case(share=[iface]))
for a in bad: rejects(render,a)
doh=x['doh_config']
for ip,cell in [('192.0.2.1','192.0.2.1'),('2001:db8::1','[2001:db8::1]')]:
    obj=tomllib.loads(doh(ip,'dns.example.com','/dns-query'))
    raw=base64.urlsafe_b64decode(obj['static']['spacewar']['stamp'][7:]+'===')
    assert raw[:9]==b'\x02'+bytes(8)
    pos=9
    for value in (cell,'','dns.example.com','/dns-query'):
        length=raw[pos]
        assert raw[pos+1:pos+length+1].decode()==value
        pos+=length+1
    assert len(raw)==pos
    assert obj['ignore_system_dns'] and obj['listen_addresses']==['127.0.0.2:53']
for args in (('invalid','dns.example.com','/'),('192.0.2.1','bad\nname','/'),('192.0.2.1','example.org','/\n')):
    rejects(doh,*args)
for server,name in [('2001:db8::1','dns.example.org'),('192.0.2.1','dns.example.org'),('loopback',None)]:
    args=x['dns_args'](SimpleNamespace(uuid=cid,server=server,name=name))
    assert args.count('~.')==1 and args.count('-1000')==2
    assert ('127.0.0.2' if name is None else server+'#'+name) in args
rejects(x['connection'],'--help')
mobile=x['mobile']
mobile.__globals__['target']=lambda: None
for profile in ('gsm:other','802-11-wireless:mobile-data','802-11-wireless:home'):
    calls=[]
    mobile.__globals__['nm']=lambda *args: calls.append(args) or profile
    if profile.endswith(':home'):
        mobile()
        assert calls[1][:2]==('connection','add')
        opts=dict(zip(calls[1][2::2],calls[1][3::2]))
        assert opts['gsm.home-only']==opts['gsm.auto-config']=='yes'
        assert opts['connection.autoconnect']=='no' and 'gsm.apn' not in opts
    else:
        rejects(mobile)
        assert len(calls)==1
# Проверяем решение о повторной активации, не вызывая nmcli.
choose=x['retry_plan']
for active,devices,expected in [(cid,'wifi:connected',False),('','wifi:disconnected',False),
                                  ('','gsm:connected',True),('','tun:connected',False),('','wifi:connected',True),
                                  ('','bluetooth:connected',True),('','ethernet:connected',True)]:
    choose.__globals__['nm']=lambda *args: active if 'UUID' in args else devices
    assert choose(cid)==expected
for f in HERE.glob('*.sh'):
    subprocess.run(['bash','-n',str(f)],check=True)
with tempfile.TemporaryDirectory() as d:
    subprocess.run(['bash',str(HERE/'install.sh'),'--stage',d],check=True)
    root=Path(d)/'usr'
    assert (root/'bin/spacewar-network').read_bytes()==(HERE/'spacewar-network').read_bytes()
    assert len(list((root/'lib/systemd/system').glob('*.service')))==2
    assert not (Path(d)/'etc').exists()
    assert not list(Path(d).rglob('*.nmconnection'))
print(f'Сеть: IPv4/IPv6, ESP и раздача; отклонены {len(bad)} неверных политик; DNS, переподключение, упаковка: OK')
if len(sys.argv)>1:
    p=Path(sys.argv[1])
    cfg=(p/'kernel.config').read_text()
    required=set(q for q in runpy.run_path(str(HERE.parent/'ci/public.py'))['network_config']().splitlines() if q.startswith('CONFIG_'))
    assert required<=set(cfg.splitlines())
    v=(p/'kernel.release').read_text().strip()
    suffix,=[q.split('"')[1] for q in required if q.startswith('CONFIG_LOCALVERSION=')]
    assert v.endswith(suffix)
    features={'WIREGUARD','TUN','TAP','BT_BNEP','NF_TABLES','NF_TABLES_INET','NFT_CT','NFT_MASQ','NFT_NAT',
              'IPV6','IP_MULTIPLE_TABLES','IPV6_MULTIPLE_TABLES','XFRM','XFRM_USER','XFRM_INTERFACE','INET_ESP',
              'INET6_ESP','USB_RTL8152','USB_NET_AX88179_178A','USB_NET_CDCETHER','USB_NET_RNDIS_HOST','USB_NET_CDC_NCM'}
    enabled=set(re.findall(r'^CONFIG_(\w+)=[ym]$',cfg,re.M))
    assert features<=enabled,features-enabled
    mods={q.stem.replace('-','_') for q in (p/'modules/lib/modules'/v).rglob('*.ko')}
    drivers={'wireguard','tun','bnep','esp4','esp6','xfrm_interface','xfrm_user','nf_tables',
             'cdc_ncm','cdc_mbim','qmi_wwan','rndis_host','r8152','ax88179_178a'}
    assert drivers<=mods,drivers-mods
    print(v, ': проверены параметры и файлы',len(drivers),'сетевых драйверов')
