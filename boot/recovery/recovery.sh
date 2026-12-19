# SPDX-License-Identifier: MIT
# Only Continue may resume /init. Manual Check/Repair always stop.
# Run before udev: avoid clock scaling during the first journal replay too.
/bin/menu
choice=$?
run_recovery() {
action=$1
[ "$action" != 10 ] || [ "${auto_fsck:-0}" != 1 ] || action=auto
case "$action" in
    10) echo 'Continuing to Debian' ;;
    12) poweroff -f; stop poweroff ;;
    13) /bin/busybox reboot -f; stop reboot ;;
    11|14|auto)
        export LC_ALL=C
        b=/bin/busybox
        n=/dev/sda10
        s=/sys/class/block/sda10
        for i in 1 2 3 4 5 6 7 8 9 10; do [ -b "$n" ] && break; sleep 1; done
        [ -b "$n" ] && grep -Fxq PARTNAME=userdata "$s/uevent" || stop wrong-partition
        case "$(readlink -f "$s")" in */1d84000.ufshc/*/sda/sda10|*/1d84000.ufs/*/sda/sda10) ;; *) stop wrong-ufs;; esac
        [ "$(cat "$s/dev")" = 8:10 ] && [ "$(readlink -f /sys/dev/block/8:10)" = "$(readlink -f "$s")" ] || stop wrong-device
        [ ! -L "$n" ] && [ "$($b stat -c '%t:%T' "$n")" = 8:a ] || stop wrong-node
        scale=/sys/bus/platform/devices/1d84000.ufshc/clkscale_enable
        guard_clock() {
            # UFS enumeration may finish before the clock-control attribute appears.
            for t in 1 2 3 4 5 6 7 8 9 10; do [ -r "$scale" ] && break; sleep 1; done
            case "$(cat "$scale")" in
                0) ;;
                1) echo 0 >"$scale" || stop ufs-clock ;;
                *) stop ufs-clock ;;
            esac
            [ "$(cat "$scale")" = 0 ] || stop ufs-clock
        }
        [ "$action" = 11 ] || guard_clock
        holders=$(ls -A "$s/holders") || stop unreadable-holders
        [ -z "$holders" ] || stop in-use
        $b awk '$3=="8:10" {busy=1} END {exit (NR==0 || busy)}' /proc/self/mountinfo || stop mounted
        [ "$($b blockdev --getro "$n")" = 0 ] || stop already-ro
        hex() { dd if="$n" bs=1 skip="$1" count="$2" 2>/dev/null | hexdump -ve '1/1 "%02x"'; }
        [ "$(hex 1080 2)" = 53ef ] && [ "$(hex 1024 4)" = 0040e200 ] || stop wrong-superblock
        [ "$(hex 1128 32)" = @ROOT_UUID@53504143454445423133000000000000 ] || stop wrong-id
        [ "$(hex 1248 8)" = 0800000000000000 ] || stop wrong-journal
        mount -t tmpfs -o size=8m,nosuid,nodev,noexec tmpfs /root || stop no-ram
        show() { $b tail -n 9 "$1" | tr -cd '\012\040-\176' | $b fold -w 61 | $b tail -n 14; }
        p=skip
        if [ "$action" != 11 ]; then
            echo 'REPAIRING userdata (-fp). Do not power off.'
            # An ash redirection failure must never be interpreted as fsck exit 1.
            if { /bin/e2fsck -fp -E nodiscard "$n"; p=$?; } </dev/null >/root/preen 2>&1; then
                :
            else
                stop preen-log-error
            fi
            $b sync || stop "PREEN=$p SYNC ERROR"
        fi
        if [ "$action" != auto ]; then
            $b blockdev --setro "$n" && [ "$($b blockdev --getro "$n")" = 1 ] || stop "PREEN=$p RO LOCK FAILED"
        fi
        [ "$action" = 11 ] || show /root/preen
        case "$p" in skip|0|1|2|3|4|5|6|7) ;; *) stop "PREEN=$p VERIFY=SKIPPED";; esac
        echo 'VERIFYING userdata (read only)...'
        /bin/e2fsck -fn -E nodiscard "$n" </dev/null >/root/check 2>&1
        v=$?
        show /root/check
        result=STOP
        case "$p:$v:$(hex 1082 2)" in [0-3]:0:0100|skip:0:0100)
            # Incompat feature bit 2 means the journal still needs replay.
            case "$(hex 1120 1)" in ?[012389ab]) result=CLEAN;; esac;;
        esac
        echo "PREEN=$p VERIFY=$v $result"
        if [ "$action" = auto ]; then
            case "$p:$result" in 0:CLEAN|1:CLEAN) ;; *) stop unsafe-to-mount ;; esac
            [ "$(cat "$scale")" = 0 ] || stop ufs-clock
            umount /root || stop check-logs-busy
            checked_node=$n
            return 0
        else
            sleep 135
            stop end-of-recovery
        fi
        ;;
    *) stop menu-error ;;
esac
}
if [ "$auto_fsck:$choice" = 1:10 ]; then
    # A child cannot resume PID 1 after an error. No retry or mount on failure.
    ( stop() { echo "SPACEWAR: $*"; exit 42; }; run_recovery 10 )
    if [ "$?" != 0 ]; then
        echo 'Debian blocked. Recovery in 8 s.'
        sleep 8
        /bin/menu --failed
        choice=$?
        case "$choice" in
            11|12|13|14)
                # A failed pass can leave only our tmpfs here, never ext4.
                if grep -q ' /root ' /proc/self/mountinfo; then
                    umount /root || stop check-logs-busy
                fi
                run_recovery "$choice" ;;
        esac
        stop recovery-only
    fi
    checked_node=/dev/sda10
else
    run_recovery "$choice"
fi
