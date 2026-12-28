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

USB_DWC3 = '/soc@0/usb@a600000'
USB2_PHY = '/soc@0/phy@88e3000'
USB_PMIC = '/pmic-glink'
USB_C = USB_PMIC + '/connector@0'
USB_MUX = '/soc@0/geniqup@9c0000/i2c@984000/typec-mux@42'
USB_EDGES = (
    (USB_DWC3 + '/ports/port@0/endpoint', USB_C + '/ports/port@0/endpoint'),
    (USB_MUX + '/port/endpoint', USB_C + '/ports/port@1/endpoint'),
)
USB_REQUIRED_Y = frozenset(('USB_DWC3_DUAL_ROLE', 'USB_ROLE_SWITCH', 'TYPEC',
                            'TYPEC_UCSI', 'UCSI_PMIC_GLINK'))
FSA_MODULE = 'kernel/drivers/usb/typec/mux/fsa4480.ko'
FSA_ALIASES = frozenset(('i2c:fsa4480', 'of:N*T*Cfcs,fsa4480', 'of:N*T*Cfcs,fsa4480C*'))


def verify_usb_device(tree):
    """Сверить обе пары USB-C и USB2 PHY, не фиксируя номера phandle."""
    def node(path, compatible=None):
        need(path in tree and K['enabled'](tree,path),'USB-C: выключен или отсутствует '+path)
        props=tree[path]
        if compatible is not None:
            need(compatible in props.get('compatible',b'').split(b'\0'),'USB-C: compatible '+path)
        return props

    def ref(src, field, dst):
        ph=node(dst).get('phandle',b'')
        need(len(ph)==4 and int.from_bytes(ph,'big') not in (0,0xffffffff) and
             sum(p.get('phandle')==ph for p in tree.values())==1 and
             node(src).get(field)==ph, f'USB-C: неверная связь {src} {field} → {dst}')

    usb=node(USB_DWC3,b'qcom,sc7280-dwc3')
    need(usb.get('dr_mode')==b'otg\0' and usb.get('maximum-speed')==b'high-speed\0' and
         usb.get('usb-role-switch')==b'' and usb.get('phy-names')==b'usb2-phy\0',
         'USB-C: ожидается только USB 2.0 OTG с переключением роли')
    phy=node(USB2_PHY,b'qcom,sc7280-usb-hs-phy')
    need(phy.get('#phy-cells')==bytes(4),'USB-C: неверный USB2 PHY')
    ref(USB_DWC3,'phys',USB2_PHY)

    node(USB_PMIC,b'qcom,sm7325-pmic-glink')
    connector=node(USB_C,b'usb-c-connector')
    need(connector.get('reg')==bytes(4) and connector.get('power-role')==b'dual\0' and
         connector.get('data-role')==b'dual\0','USB-C: ожидается двусторонний порт данных и питания')
    mux=node(USB_MUX,b'fcs,fsa4480')
    need(mux.get('reg')==struct.pack('>I',0x42) and mux.get('mode-switch')==b'' and
         mux.get('orientation-switch')==b'','USB-C: неверный мультиплексор FSA4480')
    for a,b in USB_EDGES:
        ref(a,'remote-endpoint',b)
        ref(b,'remote-endpoint',a)


def verify_usb_config(config):
    values=dict(re.findall(r'^CONFIG_(\w+)=([ym])$',config,re.M))
    missing={name for name in USB_REQUIRED_Y if values.get(name)!='y'}
    need(not missing,'USB-C: нужны встроенные CONFIG_: '+str(sorted(missing)))
    mux=values.get('TYPEC_MUX_FSA4480')
    need(mux in ('m','y'),'USB-C: отключён CONFIG_TYPEC_MUX_FSA4480')
    return mux


def verify_usb_module(mux,mods,depfiles):
    if mux=='y':
        return
    path=mods/FSA_MODULE
    need(FSA_MODULE in depfiles and path.is_file() and not path.is_symlink(),
         'USB-C: fsa4480.ko отсутствует в сборке или modules.dep')
    aliases={parts[1] for line in (mods/'modules.alias').read_text().splitlines()
             if len(parts:=line.split())==3 and parts[0]=='alias' and parts[2]=='fsa4480'}
    need(FSA_ALIASES <= aliases,'USB-C: нет OF/I²C автозагрузки fsa4480')


def verify_voice(devs):
    apr = '/soc@0/remoteproc@3700000/glink-edge/apr'
    for service, number in [('q6mvm', 9), ('q6cvs', 10), ('q6cvp', 11)]:
        node = devs.get(f'{apr}/apr-service@{number:x}', {})
        need(node.get('compatible') == f'qcom,{service}\0'.encode() and
             node.get('reg') == struct.pack('>I', number) and
             node.get('qcom,protection-domain') == b'avs/audio\0msm/adsp/audio_pd\0',
             'CS-Voice: недоступна служба ADSP ' + service)
    dais = devs.get(apr + '/apr-service@9/dais', {})
    handle = dais.get('phandle', b'')
    link = '/sound/cs-voice-dai-link'
    need(dais.get('compatible') == b'qcom,q6voice-dais\0' and
         dais.get('#sound-dai-cells') == struct.pack('>I', 1) and
         len(handle) == 4 and int.from_bytes(handle, 'big') not in (0, 0xffffffff) and
         sum(node.get('phandle') == handle for node in devs.values()) == 1 and
         devs.get(link, {}).get('link-name') == b'CS-Voice\0' and
         devs.get(link + '/cpu', {}).get('sound-dai') == handle + bytes(4),
         'CS-Voice: ожидается связь NP1 с портом CS_VOICE на Q6MVM')


def verify_device(tree):
    devs={name:v for name,v in tree.items() if K['enabled'](tree,name)}
    need(devs['']['compatible'].split(b'\x00')[:2]==[b'nothing,spacewar',b'qcom,sm7325'],'Модель')
    def typed(name):
        return [v for v in devs.values() if name.encode() in v.get('compatible',b'').split(b'\0')]
    need([v.get('model') for v in typed('qcom,sm7325-sndcard')]==[b'NP1\0'],'Несовпадение имени ALSA NP1')
    verify_voice(devs)
    amps=[(v['sound-name-prefix'].rstrip(b'\0'),struct.unpack('>I',v['sound-channel'])[0]) for v in typed('nxp,tfa9873')]
    need(sorted(amps)==[(b'Earpiece',0),(b'Speaker',1)],'Два различных канала TFA9873')
    def single(name):
        matches=typed(name)
        need(len(matches)==1,'Ожидается одно включённое устройство: '+name)
        return matches[0]
    def reference(src,field,dst):
        ph=dst.get('phandle',b'')
        need(len(ph)==4 and src.get(field)==ph,'Неверная связь '+field)
    gpu = single('qcom,adreno-635.0')
    gmu = single('qcom,adreno-gmu-635.0')
    gpucc = single('qcom,sc7280-gpucc')['phandle']
    reference(gpu, 'qcom,gmu', gmu)
    need(devs.get('/soc@0/gpu@3d00000') is gpu and
         gpu.get('reg', b'')[:16] == struct.pack('>QQ', 0x3d00000, 0x40000) and
         gpu.get('interrupts') == struct.pack('>III', 0, 300, 4),
         'Adreno 635: регистры или IRQ не соответствуют Yupik')
    need(devs.get('/soc@0/gmu@3d6a000') is gmu and
         gmu.get('reg', b'')[:16] == struct.pack('>QQ', 0x3d6a000, 0x34000) and
         gmu.get('interrupt-names') == b'hfi\0gmu\0' and
         gmu.get('interrupts') == struct.pack('>6I', 0, 304, 4, 0, 305, 4) and
         gmu.get('power-domain-names') == b'cx\0gx\0' and
         gmu.get('power-domains') == gpucc + bytes(4) + gpucc + struct.pack('>I', 1),
         'GMU: регистры, IRQ HFI/GMU или домены CX/GX не соответствуют Yupik')
    names = gmu.get('clock-names', b'').rstrip(b'\0').split(b'\0')
    clocks = gmu.get('clocks', b'')
    need(len(clocks) == len(names) * 8, 'GMU: число тактовых сигналов')
    for name, number in [(b'gmu', 5), (b'hub', 15)]:
        need(names.count(name) == 1, 'GMU: отсутствует или повторяется ' + name.decode())
        offset = names.index(name) * 8
        need(clocks[offset:offset+8] == gpucc + struct.pack('>I', number),
             'GMU: неверный источник ' + name.decode())
    wifi=single('qcom,wcn6750-wifi')
    need(wifi.get('reg')==struct.pack('>QQ',0x17a10040,0) and
         wifi.get('interrupts')==b''.join(struct.pack('>III',0,n,1) for n in range(768,800)),
         'WCN6750: адрес MSI или векторы SPI не соответствуют Yupik')
    need(wifi.get('qcom,calibration-variant')==b'Nothing_Spacewar\0',
         'WCN6750 должен запрашивать штатную калибровку Nothing_Spacewar')
    reference(wifi,'qcom,rproc',single('qcom,sc7280-wpss-pas'))
    bt=single('qcom,wcn6750-bt')
    need('qcom,local-bd-address-broken' in bt,'Изменилось условие локального адреса WCN6750')
    need(devs.get('/soc@0/geniqup@9c0000/serial@99c000/bluetooth') is bt,'WCN6750: нужен UART SE7')
    tlmm=single('qcom,sc7280-pinctrl')['phandle']
    panel = single('visionox,rm692e5')
    need(panel.get('reset-gpios') == tlmm + struct.pack('>II', 44, 1),
         'RM692E5: ожидается активный низкий уровень reset на GPIO44')
    touch = single('focaltech,fts_ts')
    need(touch.get('reset-gpios') == tlmm + struct.pack('>II', 105, 0) and
         touch.get('interrupt-parent') == tlmm and
         touch.get('interrupts') == struct.pack('>II', 81, 0x2008) and
         touch.get('focaltech,irq-gpio') == tlmm + touch['interrupts'],
         'FTS: неверные линии reset/IRQ')
    nfc = single('nxp,nxp-nci-i2c')
    i2c = '/soc@0/geniqup@ac0000/i2c@a84000'
    need(devs.get(i2c + '/nfc@28') is nfc and nfc.get('reg') == struct.pack('>I', 0x28) and
         devs[i2c].get('clock-frequency') == struct.pack('>I', 1000000) and
         nfc.get('interrupt-parent') == tlmm and nfc.get('interrupts') == struct.pack('>II', 41, 1),
         'NFC: ожидается SE9, адрес 0x28, IRQ на GPIO41')
    for field, pin in [('enable-gpios', 38), ('firmware-gpios', 40)]:
        need(nfc.get(field) == tlmm + struct.pack('>II', pin, 0), 'NFC: неверный ' + field)
    pins = nfc.get('pinctrl-0', b'')
    need(nfc.get('pinctrl-names') == b'default\0' and len(pins) == 16,
         'NFC: нет четырёх состояний GPIO')
    handles = {pins[i:i+4] for i in range(0, len(pins), 4)}
    need({node.get('pins') for node in devs.values()
          if node.get('phandle') in handles and node.get('function') == b'gpio\0'} ==
         {b'gpio38\0', b'gpio39\0', b'gpio40\0', b'gpio41\0'},
         'NFC: ожидаются GPIO38–41 (VEN, CLKREQ, FIRM, IRQ)')
    for field,pin in [('enable-gpios',85),('swctrl-gpios',86)]:
        need(bt.get(field)==tlmm+struct.pack('>II',pin,0),'WCN6750: неверный '+field)
    single('qcom,sc7280-mpss-pas')
    ipa=single('qcom,sc7280-ipa')
    need(ipa.get('reg-names')==b'ipa-reg\0ipa-shared\0gsi\0' and
         ipa.get('reg')==struct.pack('>6Q',0x1e40000,0x8000,0x1e50000,0x4ad0,0x1e04000,0x23000),
         'IPA: регистры, разделяемая память или GSI не соответствуют SM7325')
    need(ipa.get('qcom,gsi-loader')==b'self\0' and
         ipa.get('firmware-name')==b'qcom/sm7325/nothing/spacewar/ipa_fws.mbn\0',
         'IPA: неверный загрузчик GSI или firmware')
    va=single('qcom,sc7280-lpass-va-macro')
    need(devs.get('/soc@0/codec@3370000') is va,'Несовпадение адреса va_macro')
    codec=single('qcom,wcd9385-codec')
    for index, mv in enumerate((2750, 2700, 2750, 2750), 1):
        field = f'qcom,micbias{index}-microvolt'
        need(codec.get(field) == struct.pack('>I', mv * 1000), 'WCD9385: ' + field)
    for direction,n in (('tx',4),('rx',5)):
        field='qcom,'+direction+'-port-mapping'
        link=[v for v in typed('sdw20217010d00') if field in v]
        need(len(link)==1 and link[0][field]==struct.pack('>'+str(n)+'I',*range(1,n+1)),field)
        reference(codec,'qcom,'+direction+'-device',link[0])
    verify_usb_device(tree)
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
        QCOM_APR QCOM_PDR_HELPERS SND_SOC_QDSP6_Q6VOICE SND_SOC_QDSP6_Q6VOICE_DAI
        SND_SOC_WCD938X SND_SOC_WCN_BT_SLIM SND_SOC_LPASS_TX_MACRO SND_SOC_LPASS_VA_MACRO
        SND_SOC_LPASS_RX_MACRO SOUNDWIRE_QCOM SND_USB_AUDIO USB_DWC3_DUAL_ROLE USB_CONFIGFS_NCM
        USB_CONFIGFS_RNDIS USB_NET_CDCETHER USB_NET_RNDIS_HOST USB_RTL8152
        USB_DWC3_QCOM PHY_QCOM_USB_SNPS_FEMTO_V2 USB_XHCI_PLATFORM USB_HID I2C_QCOM_GENI
        SERIAL_QCOM_GENI RPMSG_QCOM_GLINK_SMEM'''.split())
    enabled=set(re.findall(r'^CONFIG_(\w+)=[ym]$', config,re.M))
    need(symbols<=enabled, 'Отключены CONFIG_: '+str(sorted(symbols-enabled)))
    return len(symbols)

def check(p):
    fw=verify_device(K['parse_fdt']((p/'spacewar.dtb').read_bytes()))
    config=(p/'kernel.config').read_text()
    symbols=verify_config(config)
    mux=verify_usb_config(config)
    kver=(p/'kernel.release').read_text().strip()
    mods=p/'modules/lib/modules'/kver
    scripts={q.strip() for q in (HERE/'files/etc/modules-load.d/spacewar.conf').read_text().splitlines() if q.strip() and not q.startswith('#')}
    depfiles={s.split(':',1)[0] for s in (mods/'modules.dep').read_text().splitlines()}
    verify_usb_module(mux,mods,depfiles)
    deps={Path(s).stem.replace('-','_') for s in depfiles}
    need(scripts and scripts <= deps, 'Нет модулей: '+str(sorted(scripts-deps)))
    print(f'{kver}: Adreno/GMU, RM692E5, FTS, NFC, 2 усилителя, NP1 CS-Voice, SoundWire, WCN6750, OTG, RMTFS id=1, UFS и IPA, {fw} firmware-name, {len(scripts)} модуля, {symbols} параметров CONFIG согласованы.')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out',type=Path)
    check(ap.parse_args().out)
