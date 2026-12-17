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

def verify_device(tree):
    devs={name:v for name,v in tree.items() if K['enabled'](tree,name)}
    need(devs['']['compatible'].split(b'\x00')[:2]==[b'nothing,spacewar',b'qcom,sm7325'],'Модель')
    def typed(name):
        return [v for v in devs.values() if name.encode() in v.get('compatible',b'').split(b'\0')]
    need([v.get('model') for v in typed('qcom,sm7325-sndcard')]==[b'NP1\0'],'Несовпадение имени ALSA NP1')
    amps=[(v['sound-name-prefix'].rstrip(b'\0'),struct.unpack('>I',v['sound-channel'])[0]) for v in typed('nxp,tfa9873')]
    need(sorted(amps)==[(b'Earpiece',0),(b'Speaker',1)],'Два различных канала TFA9873')
    def single(name):
        matches=typed(name)
        need(len(matches)==1,'Ожидается одно включённое устройство: '+name)
        return matches[0]
    def reference(src,field,dst):
        ph=dst.get('phandle',b'')
        need(len(ph)==4 and src.get(field)==ph,'Неверная связь '+field)
    wifi=single('qcom,wcn6750-wifi')
    need(wifi.get('qcom,calibration-variant')==b'Nothing_Spacewar\0',
         'WCN6750 должен запрашивать штатную калибровку Nothing_Spacewar')
    reference(wifi,'qcom,rproc',single('qcom,sc7280-wpss-pas'))
    need('qcom,local-bd-address-broken' in single('qcom,wcn6750-bt'),'Изменилось условие локального адреса WCN6750')
    single('qcom,sc7280-mpss-pas')
    single('qcom,sc7280-ipa')
    va=single('qcom,sc7280-lpass-va-macro')
    need(devs.get('/soc@0/codec@3370000') is va,'Несовпадение адреса va_macro')
    codec=single('qcom,wcd9385-codec')
    for direction,n in (('tx',4),('rx',5)):
        field='qcom,'+direction+'-port-mapping'
        link=[v for v in typed('sdw20217010d00') if field in v]
        need(len(link)==1 and link[0][field]==struct.pack('>'+str(n)+'I',*range(1,n+1)),field)
        reference(codec,'qcom,'+direction+'-device',link[0])
    usb=single('qcom,sc7280-dwc3')
    need(usb.get('dr_mode')==b'otg\0' and usb.get('maximum-speed')==b'high-speed\0' and
         'usb-role-switch' in usb,'Несовпадение USB 2.0 OTG')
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
    return len(fw)

def verify_config(config):
    symbols={'BT_HCIUART_QCA','UHID','BT_HIDP','ATH11K_AHB','SND_SOC_WCD938X_SDW','SND_SOC_TFA9872',
        'QCOM_FASTRPC','QCOM_RMTFS_MEM','QCOM_PMIC_GLINK','UCSI_PMIC_GLINK','BATTERY_QCOM_BATTMGR',
        'QCOM_IPA','QRTR_SMD','QCOM_QMI_HELPERS','THERMAL_OF','QCOM_TSENS','QCOM_Q6V5_PAS'}
    symbols.update('''CFG80211_REQUIRE_SIGNED_REGDB CFG80211_USE_KERNEL_REGDB_KEYS ATH11K MAC80211
        QRTR QCOM_PD_MAPPER RMNET BT_BNEP BT_HCIUART_SERDEV HID_GENERIC SND_SOC_SM8250
        SND_SOC_WCD938X SND_SOC_WCN_BT_SLIM SND_SOC_LPASS_TX_MACRO SND_SOC_LPASS_VA_MACRO
        SND_SOC_LPASS_RX_MACRO SOUNDWIRE_QCOM SND_USB_AUDIO USB_DWC3_DUAL_ROLE USB_CONFIGFS_NCM
        USB_CONFIGFS_RNDIS USB_NET_CDCETHER USB_NET_RNDIS_HOST USB_RTL8152'''.split())
    enabled=set(re.findall(r'^CONFIG_(\w+)=[ym]$', config,re.M))
    need(symbols<=enabled, 'Отключены CONFIG_: '+str(sorted(symbols-enabled)))
    return len(symbols)

def check(p):
    fw=verify_device(K['parse_fdt']((p/'spacewar.dtb').read_bytes()))
    symbols=verify_config((p/'kernel.config').read_text())
    kver=(p/'kernel.release').read_text().strip()
    mods=p/'modules/lib/modules'/kver
    scripts={q.strip() for q in (HERE/'files/etc/modules-load.d/spacewar.conf').read_text().splitlines() if q.strip() and not q.startswith('#')}
    deps={Path(s.split(':')[0]).stem.replace('-','_') for s in (mods/'modules.dep').read_text().splitlines()}
    need(scripts and scripts <= deps, 'Нет модулей: '+str(sorted(scripts-deps)))
    print(f'{kver}: 2 усилителя, NP1, SoundWire, WCN6750, OTG, RMTFS id=1, UFS и IPA, {fw} firmware-name, {len(scripts)} модуля, {symbols} параметров CONFIG согласованы.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out',type=Path)
    check(ap.parse_args().out)
