"""Event-driven POSIX ACL inheritance monitor for PiNAS-managed shares.

The installed systemd service runs as pinas-acl (nologin), not as the web
process. Only the Linux capabilities required to traverse protected shares and
set their ACLs are granted. No polling of file contents, package dependencies
or periodic recursive permission repairs.
"""

ACL_WATCHER_HELPER = r"""#!/usr/bin/env python3
# Dedicated, bounded inotify monitor for PiNAS-managed share folders.
import ctypes, grp, json, os, pathlib, pwd, re, select, stat, struct, subprocess, sys, time

DB=pathlib.Path('/var/lib/pinas/shares.json')
BASE=pathlib.Path('/mnt/pinas')
MAX_WATCHES=2048
MAX_MOVED_ITEMS=10000
IN_MOVED_TO=0x00000080
IN_CREATE=0x00000100
IN_DELETE_SELF=0x00000400
IN_MOVE_SELF=0x00000800
IN_Q_OVERFLOW=0x00004000
IN_IGNORED=0x00008000
IN_ISDIR=0x40000000
IN_ONLYDIR=0x01000000
IN_DONT_FOLLOW=0x02000000
MASK=IN_MOVED_TO|IN_CREATE|IN_DELETE_SELF|IN_MOVE_SELF
EVENT=struct.Struct('iIII')
libc=ctypes.CDLL(None,use_errno=True)
libc.inotify_init1.argtypes=[ctypes.c_int]
libc.inotify_init1.restype=ctypes.c_int
libc.inotify_add_watch.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_uint32]
libc.inotify_add_watch.restype=ctypes.c_int
libc.inotify_rm_watch.argtypes=[ctypes.c_int,ctypes.c_int]
libc.inotify_rm_watch.restype=ctypes.c_int

def message(text):
    print('PiNAS ACL monitor: '+str(text),file=sys.stderr,flush=True)

def db_revision():
    try:
        st=DB.stat()
        return st.st_ino,st.st_mtime_ns,st.st_size
    except OSError:return None

def managed_accounts():
    try:gid=grp.getgrnam('pinas-nas').gr_gid
    except KeyError:return set()
    return {u.pw_name for u in pwd.getpwall()
            if u.pw_gid==gid and u.pw_shell in ('/usr/sbin/nologin','/sbin/nologin')
            and re.fullmatch(r'[a-z_][a-z0-9_-]{2,31}',u.pw_name)}

def share_policy(item,accounts):
    if not isinstance(item,dict):return None
    name=item.get('name')
    folder=item.get('folder')
    if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9 _-]{0,31}',name):return None
    if not isinstance(folder,str) or '..' in pathlib.Path(folder).parts:return None
    path=pathlib.Path(folder)
    parent=path.parent
    mount=parent.parent
    if not path.is_absolute() or path.name!=name or parent.name not in ('pinas-shares','PiNAS Shares') or mount.parent!=BASE:return None
    try:
        if (not os.path.ismount(mount) or any(part.is_symlink() for part in (mount,parent,path))
            or not path.is_dir() or not parent.is_dir() or path.stat().st_uid!=0
            or parent.stat().st_uid!=0 or path.stat().st_dev!=mount.stat().st_dev
            or parent.stat().st_dev!=mount.stat().st_dev):return None
        if path.resolve(strict=True)!=path:return None
    except (OSError,ValueError):return None
    public=item.get('public',False);write=item.get('public_write',False)
    access=item.get('access')
    if type(public)!=bool or type(write)!=bool or not isinstance(access,dict):return None
    if public:
        if access:return None
        grants={'nobody':'rw' if write else 'ro'}
    else:
        if not access or len(access)>64 or not set(access).issubset(accounts) or any(p not in ('ro','rw') for p in access.values()):return None
        grants=access
    return {'path':path,'device':path.stat().st_dev,'grants':grants,
            'managed':sorted(accounts|{'nobody'}),'root':path}

def load_policies():
    try:
        items=json.loads(DB.read_text())
        accounts=managed_accounts()
        if not isinstance(items,list):return []
        result=[share_policy(item,accounts) for item in items]
        return [entry for entry in result if entry]
    except (OSError,ValueError,KeyError) as exc:
        message('Unable to read share policy: '+str(exc))
        return []

def allowed_path(path,policy):
    try:
        if path.is_symlink() or os.path.ismount(path):return False
        details=path.lstat()
        if details.st_dev!=policy['device']:return False
        if not (stat.S_ISDIR(details.st_mode) or stat.S_ISREG(details.st_mode)):return False
        if not path.is_relative_to(policy['root']):return False
        return True
    except (OSError,ValueError):return False

def acl_args(policy,is_directory):
    entries=['g::---','o::---']
    for name,level in policy['grants'].items():
        entries.append('u:'+name+':'+('rwx' if is_directory and level=='rw' else 'r-x' if is_directory else 'rw-' if level=='rw' else 'r--'))
    if is_directory:
        entries+=['d:u::rwx','d:g::---','d:o::---','d:m::rwx']
        for name,level in policy['grants'].items():
            entries.append('d:u:'+name+':'+('rwx' if level=='rw' else 'r-x'))
    return ','.join(entries)

def safe_target_fd(path,policy):
    '''Resolve each component relative to the trusted share using nofollow FDs.

    Keep the final inode open during ACL changes, so Samba users cannot swap a
    parent directory for a symlink between the initial check and setfacl.
    '''
    path=pathlib.Path(path)
    root=policy['root']
    try:parts=path.relative_to(root).parts
    except ValueError:return None
    if any(part in ('.','..') or '/' in part for part in parts):return None
    fd=None
    try:
        fd=os.open(root,os.O_PATH|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        if os.fstat(fd).st_dev!=policy['device']:return None
        for part in parts:
            nextfd=os.open(part,os.O_PATH|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
            os.close(fd);fd=nextfd
            info=os.fstat(fd)
            if info.st_dev!=policy['device'] or stat.S_ISLNK(info.st_mode):return None
        info=os.fstat(fd)
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):return None
        # openat holds the object rather than a mutable pathname.
        result=fd;fd=None
        return result
    except OSError:return None
    finally:
        if fd is not None:os.close(fd)

def set_permissions(path,policy):
    # Existing default ACLs handle regular SMB creates without any subprocess.
    # Moved-in content and new folders use a pinned inode to defeat TOCTOU.
    fd=safe_target_fd(path,policy)
    if fd is None:return False
    try:
        is_dir=stat.S_ISDIR(os.fstat(fd).st_mode)
        # Revoke old PiNAS user grants; preserve owner and unrelated identities.
        principals=','.join('u:'+name for name in policy['managed'])
        if is_dir:principals+=','+','.join('d:u:'+name for name in policy['managed'])
        fd_path='/proc/self/fd/'+str(fd)
        for option,payload in (('-x',principals),('-m',acl_args(policy,is_dir))):
            result=subprocess.run(['/usr/bin/setfacl',option,payload,fd_path],
                                  pass_fds=(fd,),capture_output=True,text=True,timeout=15,check=False)
            if result.returncode:
                message('Failed to reconcile '+str(path)+': '+result.stderr.strip()[-180:])
                return False
        return True
    finally:
        os.close(fd)

def is_allowed_dir(path,policy):
    if not allowed_path(path,policy):return False
    try:return path.is_dir()
    except OSError:return False

def scan_tree(path,policy,limit):
    # One bounded metadata-only traversal at startup, and for moved-in trees.
    stack=[path];count=0
    while stack and count<limit:
        here=stack.pop()
        if not is_allowed_dir(here,policy):continue
        count+=1
        yield here
        try:
            with os.scandir(here) as entries:
                for entry in entries:
                    # Bound both inotify watches and traversal memory, even
                    # when a folder contains millions of subdirectories.
                    if count+len(stack)>=limit:break
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(pathlib.Path(entry.path))
        except OSError:pass

class ACLMonitor:
    def __init__(self):
        self.fd=libc.inotify_init1(os.O_NONBLOCK|os.O_CLOEXEC)
        if self.fd<0:raise OSError(ctypes.get_errno(),'inotify_init1')
        self.watches={}
        self.revision=object()

    def reset(self):
        for wd in list(self.watches):
            libc.inotify_rm_watch(self.fd,wd)
        self.watches.clear()
        policies=load_policies()
        # Reserve one watcher for each managed share root before recursively
        # allocating the rest. One deep share must not starve other shares.
        for policy in policies:
            self.watch(policy['path'],policy)
        for policy in policies:
            if len(self.watches)>=MAX_WATCHES:break
            for directory in scan_tree(policy['path'],policy,MAX_WATCHES-len(self.watches)):
                if directory!=policy['path']:self.watch(directory,policy)
                if len(self.watches)>=MAX_WATCHES:break
        if len(self.watches)>=MAX_WATCHES:
            message('Watch limit reached; default ACL inheritance remains active. Use Repair Access after large bulk imports.')

    def watch(self,path,policy):
        if len(self.watches)>=MAX_WATCHES or not is_allowed_dir(path,policy):return
        wd=libc.inotify_add_watch(self.fd,os.fsencode(path),MASK|IN_ONLYDIR|IN_DONT_FOLLOW)
        if wd>=0:self.watches[wd]=(path,policy)

    def update(self):
        revision=db_revision()
        if revision!=self.revision:
            self.revision=revision
            self.reset()

    def reconcile_moved_tree(self,path,policy):
        processed=0
        for directory in scan_tree(path,policy,MAX_MOVED_ITEMS):
            set_permissions(directory,policy)
            self.watch(directory,policy)
            processed+=1
            try:
                with os.scandir(directory) as entries:
                    for item in entries:
                        if item.is_file(follow_symlinks=False):
                            set_permissions(pathlib.Path(item.path),policy)
                            processed+=1
                            if processed>=MAX_MOVED_ITEMS:break
            except OSError:pass
            if processed>=MAX_MOVED_ITEMS:break
        if processed>=MAX_MOVED_ITEMS:
            message('Moved tree exceeds bounded scan. Use Repair Access to reconcile remaining files.')

    def event(self,wd,mask,name):
        if mask&IN_Q_OVERFLOW:self.reset();return
        data=self.watches.get(wd)
        if not data:return
        if mask&(IN_IGNORED|IN_DELETE_SELF|IN_MOVE_SELF):
            self.watches.pop(wd,None);return
        if not mask&(IN_CREATE|IN_MOVED_TO) or not name or name in ('.','..'):return
        directory,policy=data
        target=directory/name
        if not allowed_path(target,policy):return
        if mask&IN_ISDIR:
            if mask&IN_MOVED_TO:self.reconcile_moved_tree(target,policy)
            else:
                set_permissions(target,policy)
                self.watch(target,policy)
        elif mask&IN_MOVED_TO:
            # New files inherit default POSIX ACLs without subprocesses.
            # Moved-in files may carry unrelated source ACLs, so reconcile.
            set_permissions(target,policy)

    def run(self):
        self.update()
        while True:
            readable,_,_=select.select([self.fd],[],[],60)
            self.update()
            if not readable:continue
            try:raw=os.read(self.fd,65536)
            except BlockingIOError:continue
            offset=0
            while offset+EVENT.size<=len(raw):
                wd,mask,cookie,length=EVENT.unpack_from(raw,offset)
                offset+=EVENT.size
                name=os.fsdecode(raw[offset:offset+length].split(b'\0',1)[0])
                offset+=length
                try:self.event(wd,mask,name)
                except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                    message('Unable to reconcile share event: '+str(exc)[-180:])

if __name__=='__main__':
    try:ACLMonitor().run()
    except Exception as exc:
        message('Stopped: '+str(exc))
        sys.exit(1)
"""
