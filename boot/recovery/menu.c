// SPDX-License-Identifier: MIT
// Only on-board keys, before udev. Return codes are consumed by recovery.sh.
#include <fcntl.h>
#include <limits.h>
#include <linux/input.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

enum { UP=1, DOWN=2, POWER=4 };
enum { DEBIAN=10, CHECK, OFF, REBOOT, REPAIR };
#define BITSET(a,k) ((a)[(k)/8] & (1U<<((k)%8)))
#ifndef SIM
static int fd[64];
static int keys(void) {
    int mask=0;
    for (int i=0;i<64;i++) {
        unsigned char bits[KEY_CNT/8]={0};
        if (!fd[i]) {
            char path[PATH_MAX], link[64];
            snprintf(link,sizeof link,"/sys/class/input/event%d/device",i);
            if (!realpath(link,path) || strncmp(path,"/sys/devices/platform/",22) || strstr(path,"/usb")) continue;
            snprintf(link,sizeof link,"/dev/input/event%d",i);
            int dev=open(link,O_RDONLY|O_NONBLOCK|O_CLOEXEC);
            if (dev<0) continue;
            fd[i]=dev;
        }
        if (ioctl(fd[i],EVIOCGKEY(sizeof bits),bits)<0) return -1;
        if (BITSET(bits,KEY_VOLUMEUP)) mask|=UP;
        if (BITSET(bits,KEY_VOLUMEDOWN)) mask|=DOWN;
        if (BITSET(bits,KEY_POWER)) mask|=POWER;
    }
    return mask;
}
#else
static int keys(void) { int c=getchar(); return c==EOF?0:c-'0'; }
#endif
static int tick(void) {
#ifndef SIM
    usleep(50000);
#endif
    int k=keys();
    if (k<0) exit(1);
    return k;
}
#ifdef AUTO_FSCK
#define VERSION "R3"
#define NOTE "Auto-check + repair userdata (writes)"
#else
#define VERSION "R2"
#define NOTE "No automatic repair."
#endif
int main(int argc, char **argv) {
    int failed=argc==2 && !strcmp(argv[1],"--failed");
    if (argc!=1 && !failed) return 1;
    const char *items[]={"Continue to Debian", "Check ext4 (read only)", "Power off",
                         "Reboot", "Repair ext4 (writes data)"};
    enum { COUNT=sizeof items/sizeof items[0] };
    setbuf(stdout,NULL);
    // Redraw even if the display appeared after the first console message.
    for (int i=0,held=0;!failed && i<140;i++) {
        if (i%20==0)
            printf("\033[2J\033[H\n  SPACEWAR " VERSION "\n  " NOTE "\n  Hold VOL+ for Recovery\n  Debian in %d s\n",7-i/20);
        int k=tick();
        held=k==UP ? held+1 : 0;
        if (held>=3) break;
        if (i==139) return DEBIAN;
    }
    if (failed) items[0]="Boot blocked (ext4)";
    int pos=failed?1:0, redraw=1, ready=0;
    for (int t=0;t<3600;t++) {
        if (redraw) {
            puts("\033[2J\033[HSPACEWAR  /  LINUX RECOVERY " VERSION "\n\nVolume +/- : move    Power : select\n");
            for (int j=0;j<COUNT;j++) printf(" %s %s\n",j==pos?">":" ",items[j]);
            puts("\nIdle 180s: power off. " NOTE "");
            redraw=0;
        }
        int k=tick();
        if (!k) { ready=1; continue; }
        if (!ready) continue;
        ready=0;
        t=0;
        if (k==DOWN || k==UP) { pos=(pos+(k==DOWN?1:COUNT-1))%COUNT; redraw=1; }
        if (k!=POWER) continue;
        if (failed && pos==0) continue;
        if (DEBIAN+pos!=REPAIR) return DEBIAN+pos;
        puts("\nWRITE USERDATA? Data may be lost.\nRelease all, then hold VOL+ alone for 3s. Other key cancels.");
        int released=0, held=0;
        for (int n=0;n<200;n++) {
            k=tick();
            if (!k) { released=1; held=0; continue; }
            if (!released) continue;
            if (k!=UP) break;
            if (++held==60) return REPAIR;
        }
        pos=0;
        redraw=1;
    }
    return OFF;
}
