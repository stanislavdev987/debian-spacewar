/* Test-only interception. Names must be regular files in FIXTURE_ROOT. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
int __real_close(int);
ssize_t __real_read(int,void *,size_t);
ssize_t __real_write(int,const void *,size_t);
int __real_fsync(int);
static const char * const disks[]={"sda","sde","sdf"};
static struct seen_fd {int disk;int wr;int closed;} fds[2048];
static unsigned hits;
static const char *errkind;
static unsigned oncall;
static int errdisk=-1;
static int tracked(int fd) {
    return fd>=0 && fd<(int)(sizeof(fds)/sizeof(fds[0]));
}
static int fail_now(const char *kind,int fd) {
    if (!tracked(fd) || fds[fd].disk==0 || fds[fd].closed) return 0;
    if (!errkind || strcmp(errkind,kind) || fds[fd].disk!=errdisk+1) return 0;
    if (++hits!=oncall) return 0;
    fprintf(stderr,"INJECTED %s %s #%u\n",kind,disks[errdisk],hits);
    errno=EIO;
    return 1;
}
static int open_regular(const char *p,int flags,int idx) {
    struct stat st;
    int fd=__real_open(p,flags|O_NOFOLLOW);
    if (fd<0) return -1;
    if (!tracked(fd) || fstat(fd,&st)<0 || !S_ISREG(st.st_mode)) {
        __real_close(fd);errno=EPERM;return -1;
    }
    fds[fd]=(struct seen_fd){idx+1,(flags&O_ACCMODE)!=O_RDONLY,0};
    return fd;
}
int __wrap_open(const char *p,int mode,...) {
    const char *root=getenv("FIXTURE_ROOT"), *deny=getenv("FIXTURE_DENY");
    const char *name=getenv("DURABILITY_DISK");
    const char *date=getenv("DURABILITY_CALL");
    size_t i;
    char path[2048];
    if (!root || root[0]!='/' || mode&(O_CREAT|O_TRUNC)) {errno=EPERM;return -1;}
    errkind=getenv("DURABILITY_FAULT");
    oncall=date?(unsigned)strtoul(date,NULL,10):0;
    if (!strcmp(p,"/proc/cmdline") && (mode&O_ACCMODE)==O_RDONLY) {
        if (snprintf(path,sizeof(path),"%s/cmdline",root)>=(int)sizeof(path)) {errno=EINVAL;return -1;}
        return open_regular(path,O_RDONLY,-1);
    }
    for (i=0;i<sizeof(disks)/sizeof(disks[0]);i++) {
        if (name&&!strcmp(name,disks[i]))errdisk=(int)i;
        if (snprintf(path,sizeof(path),"%s/%s",root,disks[i])>=(int)sizeof(path))break;
        if (!strcmp(path,p)) {
            if ((mode&O_ACCMODE)!=O_RDONLY && deny && !strcmp(deny,disks[i])) {errno=EIO;return -1;}
            return open_regular(path,mode,(int)i);
        }
    }
    errno=EPERM;return -1;
}
ssize_t __wrap_read(int fd,void *b,size_t n) {
    if (n>1 && fail_now("short-read",fd)) return __real_read(fd,b,n-1);
    return __real_read(fd,b,n);
}
ssize_t __wrap_write(int fd,const void *b,size_t n) {
    if (n>1 && fail_now("short-write",fd)) return __real_write(fd,b,n-1);
    return __real_write(fd,b,n);
}
int __wrap_fsync(int fd) {
    if (fail_now("fsync",fd)) return -1;
    return __real_fsync(fd);
}
int __wrap_close(int fd) {
    int failed=0,r;
    if (tracked(fd) && fds[fd].disk) {
        if (fds[fd].closed) {
            fprintf(stderr,"DUPLICATE GPT CLOSE\n");errno=EBADF;return -1;
        }
        failed=fds[fd].wr && fail_now("close",fd);
        fds[fd].closed=1;
    }
    r=__real_close(fd); /* Simulate a delayed close error without leaking fd. */
    if (failed) {errno=EIO;return -1;}
    return r;
}
