"""v1.3 rollback cleans up only known obsolete experimental iPlayer files.

These tests create synthetic paths; no real sudoers, block devices, accounts,
packages or NAS data is modified.
"""
import ast
import io
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr

ROOT=pathlib.Path(__file__).resolve().parents[1]
INSTALLER=(ROOT/'src/pinas/installer.py').read_text(encoding='utf-8')
UI=(ROOT/'src/pinas/web_ui.py').read_text(encoding='utf-8')

def cleanup():
    tree=ast.parse(INSTALLER)
    node=next(n for n in tree.body if isinstance(n,ast.FunctionDef)
              and n.name=='retire_experimental_iplayer')
    scope={'Path':pathlib.Path,'sys':sys}
    exec(compile(ast.Module(body=[node],type_ignores=[]),'installer-extracted','exec'),scope)
    return scope['retire_experimental_iplayer']

class RollbackTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=pathlib.Path(self.temp.name)
        self.target=root/'opt/pinas'
        self.helper_dir=root/'usr/local/libexec'
        self.sudo_dir=root/'etc/sudoers.d'
        for path in (self.target/'modules',self.helper_dir,self.sudo_dir):
            path.mkdir(parents=True)
        self.module=self.target/'modules/iplayer.py'
        self.helper=self.helper_dir/'pinas-iplayer'
        self.rule=self.sudo_dir/'pinas-iplayer'
        self.other=self.sudo_dir/'pinas-nas-share'
        self.other.write_text('unrelated rule\n')
        self.module.write_text('"""Optional, on-demand get_iplayer integration; no background daemon."""\nmore data\n')
        self.helper.write_text('#!/usr/bin/env python3\n# Root helper validates every destination; get_iplayer itself runs unprivileged.\nmore code\n')
        self.rule.write_text('pinas ALL=(root) NOPASSWD: '+', '.join(
            '/usr/local/libexec/pinas-iplayer '+name
            for name in ('status','install','refresh','search','download'))+'\n')

    def run_cleanup(self):
        cleanup()(self.target,helper_root=self.helper_dir,sudo_root=self.sudo_dir)

    def test_removes_exact_experimental_helper_sudo_rule_and_module(self):
        self.run_cleanup()
        for path in (self.module,self.helper,self.rule):
            self.assertFalse(path.exists(),str(path))
        self.assertEqual(self.other.read_text(),'unrelated rule\n')
        self.run_cleanup()  # Safe to repeat after a GUI restart/upgrade.

    def test_preserves_unrecognised_or_customised_files(self):
        self.rule.write_text('a locally customised rule\n')
        self.helper.write_text('#!/usr/bin/env python3\n# independent program\n')
        self.module.write_text('"""User-owned iPlayer module"""\n')
        stderr=io.StringIO()
        with redirect_stderr(stderr):
            self.run_cleanup()
        self.assertTrue(self.rule.is_file())
        self.assertTrue(self.helper.is_file())
        self.assertTrue(self.module.is_file())
        self.assertEqual(stderr.getvalue().count('left untouched:'),3)

    def test_preserves_symlinks_and_works_without_beta_installed(self):
        self.rule.unlink()
        self.rule.symlink_to(self.other)
        self.helper.unlink();self.module.unlink()
        self.run_cleanup()
        self.assertTrue(self.rule.is_symlink())
        self.assertEqual(self.other.read_text(),'unrelated rule\n')

    def test_updater_extraction_applies_cleanup_without_touching_packages(self):
        self.assertIn('retire_experimental_iplayer(target)',INSTALLER)
        self.assertIn('expand_modules(target)',INSTALLER)
        section=INSTALLER.split('def retire_experimental_iplayer',1)[1].split('def install_acl_monitor',1)[0]
        self.assertNotIn('apt-get',section)
        self.assertNotIn('userdel',section)
        self.assertNotIn('shutil.rmtree',section)
        self.assertNotIn('rm -rf',section)
        self.assertNotIn('pinas-media',section)
        self.assertNotIn("items.push('iPlayer')",UI)
        self.assertNotIn('/api/iplayer', (ROOT/'src/pinas/http_api.py').read_text())

if __name__=='__main__':
    unittest.main()
