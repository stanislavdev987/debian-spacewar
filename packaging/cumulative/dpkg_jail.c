/* SPDX-License-Identifier: MIT
 * Candidate cumulative installer sandbox. It has no device or slot operations.
 * The calling verifier owns a private, inactive same-filesystem generation FD.
 * This binary does not independently authorize that FD; the experimental main
 * requires the exact transient deposit marker and a closed list of package paths.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <grp.h>
#include <linux/audit.h>
#include <linux/capability.h>
#include <linux/filter.h>
#include <linux/mount.h>
#include <linux/openat2.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <signal.h>
#include <poll.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#if defined(__aarch64__)
#define EXPECT_ARCH AUDIT_ARCH_AARCH64
#elif defined(__x86_64__)
#define EXPECT_ARCH AUDIT_ARCH_X86_64
#else
#error "This architecture has not been reviewed"
#endif

#define STORE "/.spacewar-signed-deposit"
#define ABI "7.2.9-spacewar50091843569"
#define KV "7.2.9+spacewar50091843569-2_arm64.deb"
#define KVF(name) STORE "/" name "_" KV
static const char *package_paths[]={
    KVF("linux-dtb-spacewar"), KVF("linux-dtb-spacewar-" ABI), KVF("linux-image-spacewar"),
    KVF("linux-image-spacewar-" ABI), KVF("spacewar-initramfs"),
    KVF("spacewar-initramfs-" ABI), KVF("spacewar-boot-" ABI), KVF("spacewar-boot-manager"),
    STORE "/spacewar-bootctrl_0.2.2-3+ci50091843569_arm64.deb",
    STORE "/spacewar-desktop_0.1.0-1+ci50091843569_arm64.deb",
    STORE "/spacewar-hardware_0.1.0-1+ci50091843569_arm64.deb",
    STORE "/spacewar-system_0.1.0-1+ci50091843569_arm64.deb",
    STORE "/spacewar-workstation_0.1.1-1+ci50091843569_arm64.deb",
};
static const char *environment[]={
    "PATH=/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL=C", "HOME=/root",
    "DEBIAN_FRONTEND=noninteractive", "APT_CONFIG=" STORE "/apt.conf",
    "SYSTEMD_OFFLINE=1", NULL
};

static _Noreturn void die(const char *what)
{
    fprintf(stderr,"SPACEWAR_JAIL_REFUSED: %s (%s)\n",what,strerror(errno));
    _exit(111);
}
static void check(int pass, const char *why)
{
    if(!pass) {errno=EINVAL;die(why);}
}
static void callok(long rc,const char *why) {if(rc<0)die(why);}
static void root_dir(int fd)
{
    struct stat st, base, p;
    callok(fstat(fd,&st),"opened source FD");
    callok(stat("/",&base),"authoritative runtime root");
    check(S_ISDIR(st.st_mode)&&st.st_uid==0&&(st.st_mode&07777)==0755
          &&(base.st_dev!=st.st_dev||base.st_ino!=st.st_ino),"inactive generation only");
    callok(fstatat(fd,STORE+1,&p,AT_SYMLINK_NOFOLLOW),"owned verified depot");
    check(S_ISDIR(p.st_mode)&&p.st_uid==0&&p.st_dev==st.st_dev&&(p.st_mode&0022)==0,
          "untrusted offline depot");
    for(size_t i=0;i<sizeof(package_paths)/sizeof(package_paths[0]);i++){
        callok(fstatat(fd,package_paths[i]+1,&p,AT_SYMLINK_NOFOLLOW),"exact fixed release object");
        check(S_ISREG(p.st_mode)&&p.st_uid==0&&p.st_dev==st.st_dev&&p.st_nlink==1
              &&p.st_size>0&&p.st_size<=24*1024*1024&&(p.st_mode&0022)==0,
              "wrong offline package inode");
    }
}
static void inherited_name(int fd,char path[PATH_MAX])
{
    char proc[64];
    int n=snprintf(proc,sizeof(proc),"/proc/self/fd/%d",fd);
    check(n>0&&(size_t)n<sizeof(proc),"format already open generation path");
    ssize_t bytes=readlink(proc,path,PATH_MAX-1);
    callok(bytes,"name of already open generation");
    check(bytes>1&&bytes<PATH_MAX-1&&path[0]=='/',"absolute generation path");
    path[bytes]=0;
}
static int local_generation(int original,const char *path)
{
    /* An FD opened in the parent mount namespace still carries that parent's
     * struct mount after unshare. Linux rejects mounting atop it (EINVAL).
     * Re-open without following links, then prove the inode is the same. */
    struct open_how how={
        .flags=O_PATH|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC,
        .resolve=RESOLVE_NO_MAGICLINKS|RESOLVE_NO_SYMLINKS
    };
    int localfd=(int)syscall(SYS_openat2,AT_FDCWD,path,&how,sizeof(how));
    callok(localfd,"same-generation FD belonging to new mount namespace");
    struct stat a,b;
    callok(fstat(original,&a),"original generation fd");
    callok(fstat(localfd,&b),"namespace-local generation fd");
    check(a.st_dev==b.st_dev&&a.st_ino==b.st_ino&&a.st_mode==b.st_mode&&a.st_uid==b.st_uid
          &&a.st_gid==b.st_gid,"generation pathname changed across isolation");
    root_dir(localfd);
    return localfd;
}
static void private_tmpfs(const char *path,const char *mode,const char *size,unsigned int attrs)
{
    struct stat st;
    int where=open(path,O_PATH|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    callok(where,"runtime placeholder FD");
    callok(fstat(where,&st),"runtime placeholder identity");
    check(S_ISDIR(st.st_mode)&&st.st_uid==0,"noncanonical runtime placeholder");
    int ctx=(int)syscall(SYS_fsopen,"tmpfs",FSOPEN_CLOEXEC);
    callok(ctx,"new private tmpfs context");
    callok(syscall(SYS_fsconfig,ctx,FSCONFIG_SET_STRING,"mode",mode,0),"private tmpfs mode");
    callok(syscall(SYS_fsconfig,ctx,FSCONFIG_SET_STRING,"size",size,0),"private tmpfs size");
    callok(syscall(SYS_fsconfig,ctx,FSCONFIG_CMD_CREATE,NULL,NULL,0),"create private tmpfs");
    int mount_fd=(int)syscall(SYS_fsmount,ctx,FSMOUNT_CLOEXEC,attrs);
    callok(mount_fd,"prepare restricted private tmpfs");
    callok(syscall(SYS_move_mount,mount_fd,"",where,"",MOVE_MOUNT_F_EMPTY_PATH|MOVE_MOUNT_T_EMPTY_PATH),
           "attach tmpfs solely to validated private generation placeholder");
    close(mount_fd);close(ctx);close(where);
}
static void setup_runtime(void)
{
    struct stat st;
    /* All names are relative to the held inactive root FD before chroot, and
     * mounts live exclusively in the detached private namespace. Do not bind
     * the host /dev, /proc, /sys, or /run; the clone has only empty placeholders. */
    const char *paths[]={"dev","proc","sys","run","tmp"};
    for(size_t i=0;i<sizeof(paths)/sizeof(paths[0]);i++){
        callok(lstat(paths[i],&st),"runtime empty placeholder");
        check(S_ISDIR(st.st_mode)&&st.st_uid==0,"noncanonical placeholder");
    }
    const unsigned int restrict_flags=MOUNT_ATTR_NOSUID|MOUNT_ATTR_NOEXEC;
    private_tmpfs("dev","0755","1048576",restrict_flags);
    callok(mknod("dev/null",S_IFCHR|0666,makedev(1,3)),"null device only");
    callok(chmod("dev/null",0666),"canonical harmless device mode");
    callok(mknod("dev/zero",S_IFCHR|0666,makedev(1,5)),"zero device only");
    callok(chmod("dev/zero",0666),"canonical harmless device mode");
    callok(mknod("dev/random",S_IFCHR|0666,makedev(1,8)),"random device only");
    callok(chmod("dev/random",0666),"canonical harmless device mode");
    callok(mknod("dev/urandom",S_IFCHR|0666,makedev(1,9)),"urandom device only");
    callok(chmod("dev/urandom",0666),"canonical harmless device mode");
    private_tmpfs("run","0755","33554432",restrict_flags|MOUNT_ATTR_NODEV);
    private_tmpfs("tmp","1777","268435456",restrict_flags|MOUNT_ATTR_NODEV);
}
static int allowed_cap(int c)
{
    return c==CAP_CHOWN||c==CAP_DAC_OVERRIDE||c==CAP_FOWNER||c==CAP_FSETID||
           c==CAP_SETGID||c==CAP_SETUID||c==CAP_SETFCAP;
}
static void drop(void)
{
    struct __user_cap_header_struct h={_LINUX_CAPABILITY_VERSION_3,0};
    struct __user_cap_data_struct d[2]={{0}};
    for(int n=0;n<64;n++){
        long available=prctl(PR_CAPBSET_READ,n,0,0,0);
        if(available<0) {check(errno==EINVAL,"capability list");break;}
        if(allowed_cap(n)&&available){
            d[n/32].permitted|=1U<<(n%32);d[n/32].effective|=1U<<(n%32);
        }else callok(prctl(PR_CAPBSET_DROP,n,0,0,0),"drop capability before exec");
    }
    callok(prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0),"no new privileges");
    callok(syscall(SYS_capset,&h,&d),"restrict effective capabilities");
}
static void filter(void)
{
    struct sock_filter lines[256];size_t n=0;
#define B(code,k) (lines[n++]=(struct sock_filter)BPF_STMT(code,k))
#define J(code,k,t,f) (lines[n++]=(struct sock_filter)BPF_JUMP(code,k,t,f))
#define DENY(call) do {J(BPF_JMP|BPF_JEQ|BPF_K,SYS_##call,0,1);B(BPF_RET|BPF_K,SECCOMP_RET_ERRNO|EPERM);} while(0)
    B(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,arch));
    J(BPF_JMP|BPF_JEQ|BPF_K,EXPECT_ARCH,1,0);B(BPF_RET|BPF_K,SECCOMP_RET_KILL_PROCESS);
    B(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,nr));
#if defined(__x86_64__)
    J(BPF_JMP|BPF_JGE|BPF_K,0x40000000,0,1);B(BPF_RET|BPF_K,SECCOMP_RET_ERRNO|ENOSYS);
#endif
    DENY(mount);DENY(umount2);DENY(pivot_root);DENY(chroot);DENY(setns);DENY(unshare);
    DENY(mknodat);DENY(init_module);DENY(finit_module);DENY(delete_module);
    DENY(reboot);DENY(kexec_load);DENY(kexec_file_load);DENY(swapon);DENY(swapoff);
    DENY(keyctl);DENY(add_key);DENY(request_key);DENY(bpf);DENY(ptrace);DENY(perf_event_open);
    DENY(process_vm_readv);DENY(process_vm_writev);DENY(open_by_handle_at);
    DENY(fsopen);DENY(fsconfig);DENY(fsmount);DENY(fspick);DENY(move_mount);DENY(open_tree);DENY(mount_setattr);
    DENY(io_uring_setup);DENY(io_uring_register);DENY(io_uring_enter);
#ifdef SYS_mknod
    DENY(mknod);
#endif
#ifdef SYS_iopl
    DENY(iopl);DENY(ioperm);
#endif
    J(BPF_JMP|BPF_JEQ|BPF_K,SYS_clone3,0,1);B(BPF_RET|BPF_K,SECCOMP_RET_ERRNO|ENOSYS);
    J(BPF_JMP|BPF_JEQ|BPF_K,SYS_clone,0,4);
    B(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,args[0]));
    J(BPF_JMP|BPF_JSET|BPF_K,CLONE_NEWUSER|CLONE_NEWNS|CLONE_NEWNET|CLONE_NEWPID|CLONE_NEWIPC|CLONE_NEWUTS|CLONE_NEWCGROUP,0,1);
    B(BPF_RET|BPF_K,SECCOMP_RET_ERRNO|EPERM);
    B(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,nr));
    J(BPF_JMP|BPF_JEQ|BPF_K,SYS_socket,0,4);
    B(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,args[0]));
    J(BPF_JMP|BPF_JEQ|BPF_K,AF_UNIX,1,0);B(BPF_RET|BPF_K,SECCOMP_RET_ERRNO|EAFNOSUPPORT);
    B(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,nr));
    B(BPF_RET|BPF_K,SECCOMP_RET_ALLOW);
    check(n<sizeof(lines)/sizeof(lines[0]),"filter length");
    struct sock_fprog prog={(unsigned short)n,lines};
    callok(prctl(PR_SET_SECCOMP,SECCOMP_MODE_FILTER,&prog),"installer seccomp");
#undef DENY
#undef J
#undef B
}

int main(int argc,char **argv)
{
    check(argc==3&&geteuid()==0,"usage and privileges");
    char *end=NULL;errno=0;
    long fd=strtol(argv[1],&end,10);
    check(!errno&&end&&!*end&&fd>=3&&fd<=INT32_MAX,"generation descriptor");
    int plan=strcmp(argv[2],"plan")==0;
    check(plan||strcmp(argv[2],"apply")==0,"closed action set");
    root_dir((int)fd);
    char generation_path[PATH_MAX];inherited_name((int)fd,generation_path);
    callok(unshare(CLONE_NEWNS|CLONE_NEWNET|CLONE_NEWIPC|CLONE_NEWUTS|CLONE_NEWPID),"isolated mount, network and PID");
    callok(mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL),"privatize mount propagation");
    int localfd=local_generation((int)fd,generation_path);
    close((int)fd);
    int parent_fd=(int)syscall(SYS_pidfd_open,getpid(),0);callok(parent_fd,"parent pidfd");
    pid_t pid=fork();callok(pid,"private init");
    if(pid>0){
        close(parent_fd);
        int st;while(waitpid(pid,&st,0)<0){if(errno!=EINTR)die("sandbox wait");}
        return WIFEXITED(st)?WEXITSTATUS(st):112;
    }
    callok(prctl(PR_SET_PDEATHSIG,SIGKILL),"guest PID1 parent-bound");
    struct pollfd watch={.fd=parent_fd,.events=POLLIN};
    check(poll(&watch,1,0)==0,"parent died before guest death signal was bound");
    close(parent_fd);
    callok(fchdir(localfd),"pinned namespace-local inactive generation");
    umask(022);
    setup_runtime();
    callok(chroot("."),"generation-only root");
    callok(chdir("/"),"inside rooted working directory");
    callok(syscall(SYS_close_range,3,~0U,0),"close inherited descriptors");
    callok(setgroups(0,NULL),"clear supplementary groups");
    drop();filter();
    const char *args[40];size_t n=0;
    args[n++]="/usr/bin/apt-get";
    if(plan)args[n++]="-s";else args[n++]="-y";
    args[n++]="--no-remove";args[n++]="--no-install-recommends";
    args[n++]="-o";args[n++]="Dpkg::Options::=--force-confold";
    args[n++]="-o";args[n++]="Dpkg::Options::=--force-confdef";
    args[n++]="install";
    for(size_t i=0;i<sizeof(package_paths)/sizeof(package_paths[0]);i++)args[n++]=package_paths[i];
    args[n]=NULL;
    execve(args[0],(char *const*)args,(char *const*)environment);
    die("run verified version plan in the detached userspace");
}
