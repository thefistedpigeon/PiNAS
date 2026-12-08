"""PiNAS 1.3.0 — first-run, ACL watcher and shared UI regressions.

No real block devices, Samba accounts or filesystem ACLs are modified.
"""
import ast
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT=pathlib.Path(__file__).resolve().parents[1]
WEB=(ROOT/'src/pinas/web_ui.py').read_text(encoding='utf-8')
CORE=(ROOT/'src/pinas/core.py').read_text(encoding='utf-8')
API=(ROOT/'src/pinas/http_api.py').read_text(encoding='utf-8')
INSTALLER=(ROOT/'src/pinas/installer.py').read_text(encoding='utf-8')
BUILDER=(ROOT/'tools/build_release.py').read_text(encoding='utf-8')
WATCHER=(ROOT/'src/pinas/share_acl_watcher.py').read_text(encoding='utf-8')
PAGE=next(ast.literal_eval(node.value) for node in ast.parse(WEB).body
          if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name)
                and t.id=='PAGE' for t in node.targets))
HELPER=next(ast.literal_eval(node.value) for node in ast.parse(WATCHER).body
            if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name)
                and t.id=='ACL_WATCHER_HELPER' for t in node.targets))


class GuidedSetupTests(unittest.TestCase):
    def test_version_and_bundling(self):
        self.assertRegex(CORE, r"VERSION='1\.[34]\.0'")
        self.assertIn("'share_acl_watcher.py'",BUILDER)
        compile(HELPER,'pinas-acl-watch','exec')

    def test_start_automatically_for_eligible_disk_only(self):
        self.assertIn("maybeBeginFirstRunSetup()",PAGE)
        self.assertIn("firstRunSetupPrompted=false",PAGE)
        self.assertIn("sessionStorage.getItem(firstRunSetupKey())==='later'",PAGE)
        self.assertIn("role!=='admin'",PAGE)
        self.assertIn("Number(info.nas_users||0)>0",PAGE)
        self.assertIn("(info.shares||[]).length",PAGE)
        self.assertIn("if(!storageReady()&&eligibleFirstRunDisks().length)openFirstRunStorageWizard()",PAGE)
        self.assertIn("else if(storageReady())openNasUserWizard({onboarding:true})",PAGE)

    def test_two_disk_paths_reuse_protected_existing_apis(self):
        self.assertIn("function openFirstRunStorageWizard(){",PAGE)
        section=PAGE.split("function openFirstRunStorageWizard(){",1)[1].split(
            "function openDiskWizard(index){",1)[0]
        for needle in ("Adopt without data loss","Erase and configure",
                       "confirmDestructiveDisk(d,'format')",
                       "action:'format',device:d.path,expected_size:Number(d.size)",
                       "filesystem:approval.filesystem,confirm:true",
                       "admin_password:approval.admin_password",
                       "await post('/api/disk-destructive'",
                       "await post('/api/storage',{device:volumes[0].path",
                       "await post('/api/storage',{device,admin_password:password})",
                       "The disk was formatted, but the mount needs attention",
                       "Do not format again",
                       "await reloadNasHardware()",
                       "openNasUserWizard({onboarding:true})"):
            self.assertIn(needle,section)
        self.assertIn("['ext4','xfs','btrfs'].includes(v.fs)",PAGE)
        self.assertLess(section.index("await post('/api/disk-destructive'"),
                        section.index("await post('/api/storage',{device:volumes[0].path"))
        self.assertNotIn("action:'wipe'",section)
        self.assertNotIn("await post('/api/disk-destructive'",section.split('adopt.onclick=async()=>{',1)[1].split('format.onclick=async()=>{',1)[0])
        # Actual backend checks remain unchanged.
        self.assertIn("if path=='/api/storage':",API)
        self.assertIn("fresh=hardware_discovery()",API)
        self.assertIn("if path=='/api/disk-destructive':",API)
        self.assertIn("'confirm':'WIPE' if action=='wipe' else 'FORMAT'",API)

    def test_first_nas_user_must_have_private_samba_home(self):
        self.assertIn("function openNasUserWizard({onboarding=false}={}){",PAGE)
        self.assertIn("onboarding?'checked disabled'",PAGE)
        self.assertIn("homeCheck.onchange();",PAGE)
        self.assertIn("create_home_share:homeCheck.checked",PAGE)
        self.assertIn("if(onboarding)showFirstRunComplete(f.get('username'))",PAGE)
        self.assertIn("create_nas_share(username,home_volume,{username:'rw'})",API)
        self.assertIn("function showFirstRunComplete(name){",PAGE)

    def test_one_style_and_unique_shared_function_names(self):
        self.assertEqual(PAGE.count('<style>'),1)
        self.assertEqual(PAGE.count('</style>'),1)
        self.assertIn('var(--font-ui)',PAGE)
        self.assertIn('var(--font-mono)',PAGE)
        self.assertIn('class="btn outline button-with-icon"',PAGE)
        self.assertIn('.onboarding-choice',PAGE)
        names=re.findall(r'\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(',PAGE)
        duplicates={n for n in names if names.count(n)>1}
        self.assertFalse(duplicates,'Duplicate JS function declarations: '+repr(duplicates))

    @unittest.skipUnless(shutil.which('node'),'Node.js required')
    def test_full_onboarding_browser_script_parses(self):
        script=PAGE.split('<script>',1)[1].split('</script>',1)[0]
        result=subprocess.run(['node','--check'],input=script,text=True,capture_output=True)
        self.assertEqual(result.returncode,0,result.stderr)


class ACLWatcherTests(unittest.TestCase):
    @staticmethod
    def namespace():
        scope={'__name__':'pinas_acl_watch_test'}
        exec(compile(HELPER,'pinas-acl-watch','exec'),scope)
        return scope

    def test_dedicated_service_account_without_new_sudo_grant(self):
        for needle in ("useradd','--system','--user-group','--no-create-home'",
                       "'/usr/sbin/nologin','pinas-acl'",
                       "User=pinas-acl",
                       "NoNewPrivileges=true",
                       "CapabilityBoundingSet=CAP_DAC_READ_SEARCH CAP_FOWNER",
                       "AmbientCapabilities=CAP_DAC_READ_SEARCH CAP_FOWNER",
                       "InaccessiblePaths=-/var/lib/pinas/config.json",
                       "MemoryMax=96M", "CPUQuota=10%", "IOSchedulingClass=idle",
                       "install_acl_monitor()",
                       "Restart=on-failure"):
            self.assertIn(needle,INSTALLER)
        self.assertNotIn("install_privileged_helper('pinas-acl",INSTALLER)

    def test_event_based_and_bounded(self):
        for needle in ("inotify_init1","IN_CREATE","IN_MOVED_TO","MAX_WATCHES=2048",
                       "MAX_MOVED_ITEMS=10000","select.select([self.fd],[],[],60)",
                       "os.scandir","follow_symlinks=False","os.path.ismount(path)",
                       "if count+len(stack)>=limit:break","if not path.is_relative_to(policy['root'])",
                       "if not mask&(IN_CREATE|IN_MOVED_TO)",
                       "New files inherit default POSIX ACLs without subprocesses",
                       "os.open(part,os.O_PATH|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)",
                       "pass_fds=(fd,)", "'/proc/self/fd/'+str(fd)"):
            self.assertIn(needle,HELPER)
        self.assertNotIn("os.chmod(",HELPER.split("def set_permissions",1)[1].split("def is_allowed_dir",1)[0])
        self.assertNotIn("'--recursive'",HELPER)
        self.assertNotIn("time.sleep(",HELPER)

    def test_permission_policies(self):
        ns=self.namespace()
        policy={'grants':{'alice':'rw','bob':'ro'}}
        directory=ns['acl_args'](policy,True)
        file=ns['acl_args'](policy,False)
        for part in ("u:alice:rwx","u:bob:r-x","d:u:alice:rwx",
                     "d:u:bob:r-x","d:g::---","d:o::---"):
            self.assertIn(part,directory)
        for part in ("u:alice:rw-","u:bob:r--","g::---","o::---"):
            self.assertIn(part,file)
        self.assertNotIn('d:u:',file)

    def test_skips_symlinks_other_filesystems_and_path_escape(self):
        ns=self.namespace()
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder)
            target=root/'one.txt';target.write_text('sample')
            bad=root/'bad.txt';bad.symlink_to(target)
            policy={'root':root,'device':root.stat().st_dev}
            self.assertTrue(ns['allowed_path'](target,policy))
            self.assertFalse(ns['allowed_path'](bad,policy))
            self.assertFalse(ns['allowed_path'](root.parent/'outside',policy))
            self.assertFalse(ns['allowed_path'](target,{**policy,'device':-1}))

    def test_acl_changes_pin_inodes_and_reject_symlink_ancestors(self):
        ns=self.namespace()
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder)
            safe=root/'folder';safe.mkdir()
            file=safe/'owned.txt';file.write_text('data')
            dangerous=root/'link';dangerous.symlink_to(safe,target_is_directory=True)
            policy={'root':root,'device':root.stat().st_dev,
                    'grants':{'alice':'rw'},'managed':['alice','nobody']}
            fd=ns['safe_target_fd'](file,policy)
            self.assertIsInstance(fd,int)
            self.assertEqual(os.fstat(fd).st_ino,file.stat().st_ino)
            os.close(fd)
            self.assertIsNone(ns['safe_target_fd'](dangerous/'owned.txt',policy))
            calls=[]
            with patch.object(ns['subprocess'],'run',side_effect=lambda *args,**kwargs:
                              calls.append((args,kwargs)) or
                              subprocess.CompletedProcess(args[0],0,'','')):
                self.assertTrue(ns['set_permissions'](file,policy))
            self.assertEqual(len(calls),2)
            self.assertTrue(all('/proc/self/fd/' in call[0][0][-1] for call in calls))
            self.assertTrue(all(len(call[1]['pass_fds'])==1 for call in calls))
            self.assertEqual(file.read_text(),'data')

    def test_watches_only_bounded_directories(self):
        ns=self.namespace()
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder)
            for i in range(20):(root/('folder-'+str(i))).mkdir()
            policy={'root':root,'device':root.stat().st_dev}
            result=list(ns['scan_tree'](root,policy,4))
            self.assertLessEqual(len(result),4)
            self.assertEqual(len(set(result)),len(result))

    def test_directory_creation_and_file_move_callbacks(self):
        ns=self.namespace()
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder)
            (root/'newdir').mkdir()
            (root/'file.txt').write_text('hello')
            policy={'root':root,'device':root.stat().st_dev,'grants':{'alice':'rw'}}
            watcher=ns['ACLMonitor'].__new__(ns['ACLMonitor'])
            watcher.watches={5:(root,policy)}
            watched=[];changed=[]
            watcher.watch=lambda path,pol:watched.append(path)
            with patch.dict(ns,{'set_permissions':lambda path,pol:changed.append(path)}):
                watcher.event(5,ns['IN_CREATE']|ns['IN_ISDIR'],'newdir')
                watcher.event(5,ns['IN_MOVED_TO'],'file.txt')
                watcher.event(5,ns['IN_CREATE'],'file.txt')
            self.assertEqual(changed,[root/'newdir',root/'file.txt'])
            self.assertEqual(watched,[root/'newdir'])


if __name__=='__main__':
    unittest.main()
