#!/usr/bin/env python3
"""Сверка DTB/звуковой карты, служб и манифеста firmware. Без устройства."""
import argparse
from pathlib import Path
import runpy
import struct
import re

HERE=Path(__file__).resolve().parent
K=runpy.run_path(HERE.parent/'kernel/verify.py')
need=K['require']

def check(p):
    tree=K['parse_fdt']((p/'spacewar.dtb').read_bytes())
    devs={name:v for name,v in tree.items() if K['enabled'](tree,name)}
    need(devs['']['compatible'].split(b'\x00')[:2]==[b'nothing,spacewar',b'qcom,sm7325'],'Модель')
    def typed(name):
        return [v for v in devs.values() if name.encode() in v.get('compatible',b'').split(b'\0')]
    need([v.get('model') for v in typed('qcom,sm7325-sndcard')]==[b'NP1\0'],'Несовпадение имени ALSA NP1')
    amps=[(v['sound-name-prefix'].rstrip(b'\0'),struct.unpack('>I',v['sound-channel'])[0]) for v in typed('nxp,tfa9873')]
    need(sorted(amps)==[(b'Earpiece',0),(b'Speaker',1)],'Два различных канала TFA9873')
    mem=[int.from_bytes(v['qcom,client-id'],'big') for v in typed('qcom,rmtfs-mem')]
    need(mem==[1],'Зарезервированный регион RMTFS /dev/qcom_rmtfs_mem1')
    rules=(HERE/'files/usr/lib/udev/rules.d/89-spacewar.rules').read_text()
    for node in ('ufshc@1d84000','ipa@1e40000'):
        driver,address=node.split('@')
        need(any(n.endswith('/'+node) for n in devs) and f'KERNEL=="{address}.{driver}"' in rules,node)
    vendor={l.split(' ',2)[2] for l in (HERE/'firmware-tree.lock').read_text().splitlines()}
    deb={l.split(' ',2)[2] for l in (HERE/'firmware-debian.lock').read_text().splitlines()}
    fw={item.decode() for v in devs.values() for item in v.get('firmware-name',b'').split(b'\x00') if item}
    need(len(fw)>=7,'Не все firmware-name определены')
    for f in fw | {'qcom/sm7325/nothing/spacewar/focaltech_ts_novatek.bin','postmarketos/ath11k/WCN6750/hw1.0/board-2.bin'}:
        need('lib/firmware/'+f in vendor, 'Нет firmware в дереве производителя: '+f)
    for f in ['qcom/a660_gmu.bin','qcom/a660_sqe.fw','qca/msbtfw11.mbn','qca/msnv11.bin']:
        need('usr/lib/firmware/'+f in deb,'Нет firmware в Debian: '+f)
    kver=(p/'kernel.release').read_text().strip()
    mods=p/'modules/lib/modules'/kver
    scripts={q.strip() for q in (HERE/'files/etc/modules-load.d/spacewar.conf').read_text().splitlines() if q.strip() and not q.startswith('#')}
    deps={Path(s.split(':')[0]).stem.replace('-','_') for s in (mods/'modules.dep').read_text().splitlines()}
    need(scripts and scripts <= deps, 'Нет модулей: '+str(sorted(scripts-deps)))
    symbols={'BT_HCIUART_QCA','UHID','BT_HIDP','ATH11K_AHB','SND_SOC_WCD938X_SDW','SND_SOC_TFA9872',
        'QCOM_FASTRPC','QCOM_RMTFS_MEM','QCOM_PMIC_GLINK','UCSI_PMIC_GLINK','BATTERY_QCOM_BATTMGR',
        'QCOM_IPA','QRTR_SMD','QCOM_QMI_HELPERS','THERMAL_OF','QCOM_TSENS','QCOM_Q6V5_PAS'}
    enabled=set(re.findall(r'^CONFIG_(\w+)=[ym]$', (p/'kernel.config').read_text(),re.M))
    need(symbols<=enabled, 'Отключены CONFIG_: '+str(sorted(symbols-enabled)))
    print(f'{kver}: 2 усилителя, NP1, RMTFS id=1, UFS и IPA, {len(fw)} firmware-name, {len(scripts)} модуля, {len(symbols)} параметров CONFIG согласованы.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out',type=Path)
    check(ap.parse_args().out)
