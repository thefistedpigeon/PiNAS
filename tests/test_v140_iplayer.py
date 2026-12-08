"""PiNAS 1.4.0 optional BBC iPlayer media integration regression tests.

No downloads, package installations or real ACL changes are performed.
"""
import ast
from contextlib import redirect_stdout
import io
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
MOD=(ROOT/'src/pinas/iplayer.py').read_text(encoding='utf-8')
UI=(ROOT/'src/pinas/web_ui.py').read_text(encoding='utf-8')
API=(ROOT/'src/pinas/http_api.py').read_text(encoding='utf-8')
INSTALLER=(ROOT/'src/pinas/installer.py').read_text(encoding='utf-8')
BUILDER=(ROOT/'tools/build_release.py').read_text(encoding='utf-8')
CORE=(ROOT/'src/pinas/core.py').read_text(encoding='utf-8')
PAGE=next(ast.literal_eval(n.value) for n in ast.parse(UI).body
          if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAGE' for t in n.targets))
HELPER=next(ast.literal_eval(n.value) for n in ast.parse(MOD).body
            if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='IPLAYER_HELPER' for t in n.targets))


def scope():
    namespace={'__name__':'pinas_iplayer_unit_test'}
    exec(compile(HELPER,'pinas-iplayer','exec'),namespace)
    return namespace


class IplayerIntegrationTests(unittest.TestCase):
    def test_version_and_bundled_helper_parse(self):
        self.assertIn("VERSION='1.4.0'",CORE)
        compile(HELPER,'pinas-iplayer','exec')
        self.assertIn("'iplayer.py'",BUILDER)

    def test_no_extra_always_running_daemon_or_root_get_iplayer(self):
        self.assertIn("install_iplayer_account()",INSTALLER)
        self.assertIn("'--shell'",INSTALLER)
        self.assertIn("'/usr/sbin/nologin','pinas-iplayer'",INSTALLER)
        self.assertIn("install_privileged_helper('pinas-iplayer',IPLAYER_HELPER",INSTALLER)
        self.assertIn('["status","install","refresh","search","download"]',INSTALLER)
        self.assertNotIn("ExecStart=get_iplayer",INSTALLER)
        self.assertNotIn("install_privileged_helper('pinas-iplayer',IPLAYER_HELPER,[\"\"]",INSTALLER)
        self.assertIn("'/usr/sbin/runuser','-u','pinas-iplayer','--'",HELPER)

    def test_only_preconfigured_signed_apt_sources(self):
        self.assertIn("'/usr/bin/apt-cache','show','get-iplayer'",HELPER)
        self.assertIn("get-iplayer is unavailable in configured APT repositories",HELPER)
        self.assertIn("'/usr/bin/apt-get','install','-y','--no-install-recommends'",HELPER)
        for forbidden in ("curl | sh","wget | sh","snap install","add-apt-repository","trusted=yes"):
            self.assertNotIn(forbidden,HELPER)

    def test_media_paths_require_minidlna_movies_and_tv_root(self):
        for needle in ("/etc/minidlna.conf","media_dir",
                       "'V,'","pinas-media/(Movies|Television)",
                       "if parts=={'Movies','Television'}",
                       "os.path.ismount(mount)",
                       "fstab","mount.stat().st_dev",
                       "folder=pathlib.Path(library)/KIND[kind]",
                       "'/usr/bin/setfacl','-m','u:pinas-iplayer:rwx'"):
            self.assertIn(needle,HELPER)
        self.assertNotIn('os.chmod(folder,0o777)',HELPER)

    def test_search_escapes_regex_and_returns_pid_anchored_records(self):
        ns=scope()
        commands=[]
        ns['tool']=lambda name:'/usr/bin/get_iplayer'
        ns['as_user']=lambda cmd,seconds:(
            commands.append(cmd) or
            "Header\nPiNAS|p0012345|Example Show|Episode 1|BBC One\n"
            "PiNAS|p0012345|Example Show|Episode 1|BBC One\n"
            "PiNAS|malicious;|Invalid|Episode|BBC One\n")
        with redirect_stdout(io.StringIO()) as out:
            ns['search']({'query':'Dr (Who)'})
        import json
        result=json.loads(out.getvalue())
        self.assertEqual(len(result['results']),1)
        self.assertEqual(result['results'][0]['pid'],'p0012345')
        self.assertIn('--search=Dr\ \(Who\)',commands[0])
        self.assertIn('--type=tv',commands[0])
        self.assertIn('--listformat=PiNAS|<pid>|<name>|<episode>|<channel>',commands[0])

    def test_search_rejects_newlines_and_oversized_terms(self):
        ns=scope()
        for value in ('', 'a', 'hello\n--output=/root', 'x'*81, None):
            with self.subTest(value=value),self.assertRaises(ValueError):
                ns['search']({'query':value})

    def test_download_rejects_unlisted_or_invalid_pids_before_disk_changes(self):
        ns=scope()
        ns['libraries']=lambda:[]
        with patch.dict(ns,{'run':lambda *args,**kw:self.fail('Unexpected privileged command')}):
            for request in (
                {'pid':'bad;rm','kind':'films','library':'/mnt/pinas/x/pinas-media'},
                {'pid':'p0012345','kind':'films','library':'/etc'},
                {'pid':'p0012345','kind':'music','library':'/mnt/pinas/x/pinas-media'},
            ):
                with self.subTest(request=request),self.assertRaises(ValueError):
                    ns['download'](request)

    def test_download_routes_to_selected_movies_or_tv_folder(self):
        ns=scope()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'pinas-media'
            for name in ('Movies','Television'):(root/name).mkdir(parents=True,exist_ok=True)
            ns['libraries']=lambda:[{'id':str(root),'label':'test'}]
            ns['tool']=lambda name:'/usr/bin/'+name
            acl=[];runs=[]
            ns['run']=lambda cmd,timeout=20,env=None:(acl.append(cmd) or subprocess.CompletedProcess(cmd,0,'',''))
            ns['as_user']=lambda cmd,timeout:runs.append(cmd) or ''
            with redirect_stdout(io.StringIO()):
                ns['download']({'pid':'p0012345','kind':'films','library':str(root)})
                ns['download']({'pid':'p0012345','kind':'shows','library':str(root)})
            self.assertEqual(len(runs),2)
            self.assertEqual(acl[0][-1],str(root/'Movies'))
            self.assertEqual(acl[1][-1],str(root/'Television'))
            self.assertNotIn('--subdir',runs[0])
            self.assertIn('--subdir',runs[1])
            self.assertTrue(all('--pid=p0012345' in call for call in runs))
            self.assertTrue(all('--subtitles' in call for call in runs))

    def test_session_scoped_jobs_and_csrf_auth(self):
        self.assertIn("if path=='/api/iplayer':",API)
        self.assertIn("if s.get('role')!='admin':",API)
        self.assertIn("data.get('consent') is not True",API)
        self.assertIn("verify(password,(admin_record(cfg,s['username']) or {}).get('password',''))",API)
        self.assertIn("start_job(token,'iplayer-download',iplayer_action,'download'",API)
        self.assertIn("start_job(token,'iplayer-'+action,iplayer_action,action)",API)
        self.assertIn("if not s or not hmac.compare_digest(",API)

    def test_page_uses_shared_css_and_explicit_routing_tabs(self):
        for needle in ("if(ready)items.push('iPlayer')",
                       "if(page==='iPlayer')loadIplayer()",
                       "data-iplayer-mode=\"films\"",
                       "data-iplayer-mode=\"shows\"",
                       "Films are not a separately searchable category",
                       "I have the required TV Licence",
                       "get_iplayer is unofficial",
                       "kind:iplayerMode",
                       "library:get('iplayer-library').value",
                       "action:'search'","action:'refresh'",
                       "if(iplayerJobId)showIplayerJob()"):
            self.assertIn(needle,PAGE)
        self.assertEqual(PAGE.count('<style>'),1)
        functions=re.findall(r'\b(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(',PAGE)
        self.assertEqual(len(functions),len(set(functions)))

    @unittest.skipUnless(shutil.which('node'),'Node.js required')
    def test_browser_script_syntax(self):
        js=PAGE.split('<script>',1)[1].split('</script>',1)[0]
        result=subprocess.run(['node','--check'],input=js,text=True,capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)


if __name__=='__main__':
    unittest.main()
