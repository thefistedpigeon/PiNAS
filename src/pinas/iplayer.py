"""Optional, on-demand get_iplayer integration; no background daemon."""
import json as _iplayer_json

def iplayer_action(action,data=None):
    if action not in ('status','install','refresh','search','download'):
        raise ValueError('Unsupported iPlayer action')
    timeout={'install':420,'refresh':300,'search':100,'download':14430}.get(action,20)
    result=privileged_command('pinas-iplayer',action,
        payload=_iplayer_json.dumps(data) if data is not None else None,timeout=timeout)
    if result.returncode:
        raise RuntimeError((result.stderr.strip() or 'get_iplayer operation failed')[-650:])
    return _iplayer_json.loads(result.stdout)

IPLAYER_HELPER = r"""#!/usr/bin/env python3
# Root helper validates every destination; get_iplayer itself runs unprivileged.
import fcntl,json,os,pathlib,pwd,re,shutil,subprocess,sys,tempfile
BASE=pathlib.Path('/mnt/pinas')
CONF=pathlib.Path('/etc/minidlna.conf')
PROFILE=pathlib.Path('/var/lib/pinas-iplayer')
PID=re.compile(r'[a-z0-9]{8}\Z')
KIND={'films':'Movies','shows':'Television'}
ENV={'PATH':'/usr/bin:/usr/local/bin:/bin','HOME':str(PROFILE),'LANG':'C.UTF-8'}

def run(cmd,timeout=20,env=None):
    return subprocess.run(cmd,capture_output=True,text=True,timeout=timeout,
                          check=False,env=ENV if env is None else env)
def tool(name):
    return shutil.which(name,path='/usr/bin:/usr/local/bin')
def body():
    raw=sys.stdin.read(4097)
    if len(raw)>4096:raise ValueError('Request too large')
    value=json.loads(raw)
    if not isinstance(value,dict):raise ValueError('Invalid request')
    return value
def libraries():
    try:lines=CONF.read_text().splitlines()
    except OSError:return []
    found={}
    for line in lines:
        if line.lstrip().startswith('#') or '=' not in line:continue
        key,entry=(p.strip() for p in line.split('=',1))
        if key!='media_dir' or not entry.startswith('V,'):continue
        path=entry[2:]
        if not re.fullmatch(r'/mnt/pinas/[^/\s]+/pinas-media/(Movies|Television)',path):continue
        dest=pathlib.Path(path);library=dest.parent;mount=library.parent
        try:
            if (mount.parent!=BASE or not os.path.ismount(mount)
                or any(p.is_symlink() or not p.is_dir() for p in (mount,library,dest))
                or any(p.stat().st_uid!=0 or p.stat().st_mode & 0o022 for p in (library,dest))
                or dest.stat().st_dev!=mount.stat().st_dev):continue
            fstab=pathlib.Path('/etc/fstab').read_text().splitlines()
            if not any(len(t:=line.split())>1 and t[1]==str(mount)
                       and t[0].startswith(('UUID=','/dev/disk/by-uuid/'))
                       for line in fstab if line.strip() and not line.lstrip().startswith('#')):continue
        except OSError:continue
        found.setdefault(str(library),set()).add(dest.name)
    return [{'id':path,'label':pathlib.Path(path).parent.name}
            for path,parts in sorted(found.items()) if parts=={'Movies','Television'}]
def status():
    exe=tool('get_iplayer')
    version=''
    if exe:
        proc=run([exe,'--version'],8)
        match=re.search(r'\b\d+\.\d+(?:\.\d+)?\b',proc.stdout+' '+proc.stderr)
        if match:version=match.group()
    roots=libraries()
    print(json.dumps({'ok':True,'installed':bool(exe),'ffmpeg':bool(tool('ffmpeg')),
                      'version':version,'libraries':roots,'ready':bool(exe and tool('ffmpeg') and roots)}))
def as_user(cmd,timeout):
    if pwd.getpwnam('pinas-iplayer').pw_uid==0:raise ValueError('Invalid downloader account')
    argv=['/usr/sbin/runuser','-u','pinas-iplayer','--',*cmd]
    if timeout>3600:
        # Multi-hour downloads must never buffer stdout/stderr in Pi memory.
        with tempfile.TemporaryFile(mode='w+t',encoding='utf-8') as log:
            p=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,
                             timeout=timeout,env=ENV,check=False)
            end=log.tell()
            log.seek(max(0,end-1024))
            tail=log.read()[-1024:]
        if p.returncode:raise RuntimeError((tail or 'Download failed')[-550:])
        return ''
    p=run(argv,timeout)
    if p.returncode:raise RuntimeError((p.stderr or p.stdout or 'get_iplayer failed')[-550:])
    return p.stdout
def search(data):
    term=data.get('query')
    if not isinstance(term,str) or not 2<=len(term.strip())<=80 or any(ord(c)<32 for c in term):
        raise ValueError('Enter 2 to 80 characters to search')
    exe=tool('get_iplayer')
    if not exe:raise ValueError('get_iplayer is not installed')
    result=as_user([exe,'--profile-dir='+str(PROFILE/'profile'),'--type=tv',
        '--listformat=PiNAS|<pid>|<name>|<episode>|<channel>',
        '--search='+re.escape(term.strip())],90)
    items=[];seen=set()
    for line in result.splitlines():
        if not line.startswith('PiNAS|'):continue
        cols=line.split('|',4)
        if len(cols)!=5 or not PID.fullmatch(cols[1]) or cols[1] in seen:continue
        seen.add(cols[1])
        items.append({'pid':cols[1],'name':cols[2][:150],
                      'episode':cols[3][:160],'channel':cols[4][:60]})
        if len(items)>=80:break
    print(json.dumps({'ok':True,'results':items,'limited':len(items)>=80}))
def refresh():
    exe=tool('get_iplayer')
    if not exe:raise ValueError('Install get_iplayer first')
    as_user([exe,'--profile-dir='+str(PROFILE/'profile'),'--type=tv','--refresh'],280)
    print(json.dumps({'ok':True,'message':'BBC TV listing refreshed'}))
def install():
    if tool('get_iplayer') and tool('ffmpeg'):status();return
    cached=run(['/usr/bin/apt-cache','show','get-iplayer'])
    if cached.returncode or not cached.stdout.strip():
        raise ValueError('get-iplayer is unavailable in configured APT repositories. Follow upstream signed-package installation instructions; PiNAS will not add an untrusted repository.')
    env=os.environ.copy();env.update(PATH='/usr/sbin:/usr/bin:/sbin:/bin',DEBIAN_FRONTEND='noninteractive')
    result=run(['/usr/bin/apt-get','install','-y','--no-install-recommends',
                'get-iplayer','ffmpeg'],380,env)
    if result.returncode:raise RuntimeError((result.stderr or result.stdout)[-550:])
    status()
def download(data):
    pid=data.get('pid');kind=data.get('kind');library=data.get('library')
    if not isinstance(pid,str) or not PID.fullmatch(pid) or kind not in KIND:
        raise ValueError('Invalid programme selection')
    if not isinstance(library,str) or library not in {l['id'] for l in libraries()}:
        raise ValueError('Media library not configured in MiniDLNA')
    exe=tool('get_iplayer')
    if not exe or not tool('ffmpeg'):raise ValueError('Install get_iplayer and ffmpeg first')
    folder=pathlib.Path(library)/KIND[kind]
    if folder.is_symlink() or not folder.is_dir():raise ValueError('Invalid destination')
    # Only this specific MiniDLNA folder is writable by the service account.
    acl=run(['/usr/bin/setfacl','-m','u:pinas-iplayer:rwx','--',str(folder)])
    if acl.returncode:raise RuntimeError('Unable to grant media-folder write access')
    command=[exe,'--profile-dir='+str(PROFILE/'profile'),'--type=tv',
             '--pid='+pid,'--output='+str(folder),'--tv-quality=sd,web,hd',
             '--subtitles']
    if kind=='shows':command.append('--subdir')
    as_user(command,14400)
    print(json.dumps({'ok':True,'pid':pid,'folder':str(folder)}))
def main():
    if os.geteuid()!=0:raise ValueError('Root helper only')
    if len(sys.argv)!=2 or sys.argv[1] not in ('status','install','refresh','search','download'):
        raise ValueError('Unsupported action')
    action=sys.argv[1]
    if action=='status':status()
    elif action=='install':install()
    elif action=='refresh':refresh()
    elif action=='search':search(body())
    else:
        lock_fd=os.open('/run/lock/pinas-iplayer.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        with os.fdopen(lock_fd,'r+') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ValueError('Another download is in progress')
            download(body())
if __name__=='__main__':
    try:main()
    except Exception as error:
        print(str(error)[-650:],file=sys.stderr)
        sys.exit(1)
"""
