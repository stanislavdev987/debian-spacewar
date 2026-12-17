/* Tests only, invoked in a private QA mount namespace with a new empty fixture. */
#define main updater_entrypoint
#include "../dpkg_jail.c"
#undef main
static void mock_depot(int fd)
{
    callok(mkdirat(fd,STORE+1,0700),"new scratch depot");
    for(size_t i=0;i<sizeof(package_paths)/sizeof(package_paths[0]);i++){
        int obj=openat(fd,package_paths[i]+1,O_WRONLY|O_CREAT|O_EXCL,0600);
        callok(obj,"new scratch mock object");callok(write(obj,"x",1),"scratch data");close(obj);
    }
}
int main(int argc,char **argv)
{
    check(argc==2&&getuid()==0,"strict disposable invocation");
    int orig=open(argv[1],O_PATH|O_DIRECTORY);
    callok(orig,"fixture FD");
    mock_depot(orig);root_dir(orig);
    char name[PATH_MAX];inherited_name(orig,name);
    callok(unshare(CLONE_NEWNS|CLONE_NEWNET|CLONE_NEWIPC|CLONE_NEWUTS|CLONE_NEWPID),"test nested namespaces");
    callok(mount(NULL,"/",NULL,MS_REC|MS_PRIVATE,NULL),"private");
    callok(fchdir(orig),"old FD preflight");
    errno=0;
    int lost=mount("tmpfs","dev","tmpfs",0,NULL);
    check(lost==-1&&(errno==EINVAL||errno==ENOENT),"cross-namespace mount regression not reproduced");
    int local=local_generation(orig,name);
    callok(fchdir(local),"local FD preflight");
    private_tmpfs("dev","0755","1048576",MOUNT_ATTR_NOSUID|MOUNT_ATTR_NOEXEC);
    private_tmpfs("run","0755","33554432",MOUNT_ATTR_NOSUID|MOUNT_ATTR_NOEXEC|MOUNT_ATTR_NODEV);
    private_tmpfs("tmp","1777","268435456",MOUNT_ATTR_NOSUID|MOUNT_ATTR_NOEXEC|MOUNT_ATTR_NODEV);
    puts("SPACEWAR_DPKG_PRIVATE_MOUNT_NAMESPACE_FDS_PASS");
    return 0;
}
