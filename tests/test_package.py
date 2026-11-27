"""Portable packaging/IO checks; fixtures are retained under project work/."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / 'engine'), str(ROOT / 'bridge')]
import native_resources as resources
if os.name == 'nt':
    io = None
else:
    import runtime_io as io

WORK = ROOT / 'work/package-tests'
WORK.mkdir(parents=True, exist_ok=True)
ENTRY = ROOT / 'skills/juxing-jianying-edit/scripts/headless_draft.py'


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix='case-', dir=WORK))

    def cli(self, entry=ENTRY, **environment):
        env = dict(os.environ)
        env.pop('JIANYING_HEADLESS_ROOT', None)
        env.update(environment)
        return subprocess.run([sys.executable, str(entry), '--help'], env=env,
                              cwd=self.folder, capture_output=True, text=True, timeout=30)

    def test_project_checkout_is_discovered_outside_current_directory(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('verify-build', result.stdout)

    @unittest.skipUnless(os.name == 'nt', 'Windows command routing')
    def test_windows_entrypoint_routes_native_and_render_commands(self):
        for command in (['build', '--help'], ['build', '--backend', 'native-multitrack', '--help'],
                        ['export', '--help'], ['export', '--backend', 'native', '--help'],
                        ['export', '--backend', 'windows-ffmpeg', '--help'],
                        ['inspect', '--help'], ['verify-live', '--help'], ['edit', '--help'],
                        ['edit', 'inspect', '--help'], ['edit', 'build', '--help'],
                        ['edit', 'verify-build', '--help'], ['edit', 'verify-live', '--help'],
                        ['edit', 'publish', '--help'], ['edit', 'resume-publish', '--help'],
                        ['from-compiled', '--help'], ['cached-sound', '--help'],
                        ['create', '--help'], ['publish', '--help'], ['resume-publish', '--help'],
                        ['verify-build', '--help'], ['doctor', '--help'],
                        ['render-doctor', '--help'], ['render-build', '--help'],
                        ['render-verify-build', '--help'], ['render-export', '--help'],
                        ['ui-export', 'plan', '--help'], ['ui-export', 'verify', '--help'],
                         ['captions', 'discover', '--help'], ['captions', 'doctor', '--help'], ['captions', 'recognize', '--help'],
                        ['captions', 'add-to-plan', '--help']):
            with self.subTest(command=command):
                result = subprocess.run([sys.executable, str(ENTRY), *command],
                                        cwd=self.folder, capture_output=True,
                                        text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(os.name == 'nt', 'Windows export backend routing')
    def test_windows_export_defaults_to_jianying_and_ffmpeg_is_explicit(self):
        def help_for(*arguments):
            return subprocess.run([sys.executable, str(ENTRY), 'export', *arguments, '--help'],
                                  cwd=self.folder, capture_output=True, text=True, timeout=30)

        native_default = help_for()
        self.assertEqual(native_default.returncode, 0, native_default.stderr)
        self.assertIn('native renderer', native_default.stdout)

        explicit_native = help_for('--backend', 'native')
        self.assertEqual(explicit_native.returncode, 0, explicit_native.stderr)
        self.assertIn('native renderer', explicit_native.stdout)

        explicit_ffmpeg = help_for('--backend', 'windows-ffmpeg')
        self.assertEqual(explicit_ffmpeg.returncode, 0, explicit_ffmpeg.stderr)
        self.assertIn('Render a verified Windows snapshot', explicit_ffmpeg.stdout)

    @unittest.skipUnless(os.name == 'nt', 'Windows command routing')
    def test_windows_feature_documentation_does_not_label_implemented_workflows_unported(self):
        text = (ROOT / 'skills/juxing-jianying-edit/README.md').read_text(encoding='utf-8')
        for feature in ('多轨构建', '既有草稿独立副本编辑', '复合片段离线构建与回读',
                        '剪映 UI 导出计划与结果校验'):
            self.assertIn(feature, text)
        self.assertNotIn('多轨原生构建、\n既有草稿编辑、复合片段和剪映原生无界面导出仍待移植', text)

    @unittest.skipUnless(os.name == 'nt', 'Windows command routing')
    def test_windows_public_commands_are_bound_to_platform_adapters(self):
        wrapper = ENTRY.read_text(encoding='utf-8')
        expected = {
            'windows_native_draft.py': ('doctor', 'build', 'verify-build', 'verify-live',
                                        'inspect', 'publish', 'resume-publish', 'create'),
            'windows_edit.py': ('edit',),
            'windows_export.py': ('export', 'render-export'),
            'windows_portable.py': ('render-doctor', 'render-build', 'render-verify-build'),
            'windows_ui_export.py': ('ui-export',),
        }
        for backend, commands in expected.items():
            with self.subTest(backend=backend):
                self.assertIn("'" + backend + "'", wrapper)
                for command in commands:
                    self.assertIn("'" + command + "'", wrapper)
        native_cli = (ROOT / 'engine/windows_native_draft.py').read_text(encoding='utf-8')
        self.assertIn("'native-multitrack'", native_cli)
        self.assertIn("'cached-sound'", wrapper)

    def test_standalone_skill_with_configured_checkout_works(self):
        entry = self.folder / 'standalone.py'
        shutil.copyfile(ENTRY, entry)
        result = self.cli(entry, JIANYING_HEADLESS_ROOT=str(ROOT))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_configured_checkout_fails_before_output(self):
        result = self.cli(JIANYING_HEADLESS_ROOT=str(self.folder / 'missing'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('install the complete platform package', result.stderr)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_relative_checkout_is_rejected(self):
        result = self.cli(JIANYING_HEADLESS_ROOT='relative-checkout')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('absolute checkout path', result.stderr)

    def test_changed_engine_is_rejected_before_loading(self):
        shutil.copyfile(ROOT / 'project.json', self.folder / 'project.json')
        engine = self.folder / 'engine'
        engine.mkdir()
        (engine / 'jy14_headless.py').write_text('raise AssertionError("must not run")\n')
        result = self.cli(JIANYING_HEADLESS_ROOT=str(self.folder))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Headless component changed', result.stderr)
        self.assertNotIn('AssertionError', result.stderr)

    @unittest.skipIf(io is None, 'Native runtime IO is macOS-only')
    def test_strict_json_rejects_duplicate_nonfinite_and_nonobject(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'[]', b'{"x":1e999}'):
            with self.subTest(raw=raw), self.assertRaises(io.ApplyError):
                io._parse_strict_json(raw, 'fixture')
        self.assertEqual(io._parse_strict_json(b'{"x":2}', 'fixture'), {'x': 2})

    @unittest.skipIf(io is None, 'Native runtime IO is macOS-only')
    def test_snapshot_detects_same_length_changed_bytes(self):
        path = self.folder / 'snapshot.json'
        path.write_bytes(b'{"x":1}')
        snapshot = io._snapshot_file(path, 'fixture')
        io._revalidate_snapshot(snapshot, 'unchanged')
        path.write_bytes(b'{"x":2}')
        with self.assertRaises(io.ApplyError):
            io._revalidate_snapshot(snapshot, 'changed')

    @unittest.skipIf(io is None, 'Native runtime IO is macOS-only')
    def test_snapshot_rejects_symlink(self):
        original = self.folder / 'original'
        original.write_bytes(b'original')
        link = self.folder / 'link'
        link.symlink_to(original)
        with self.assertRaises(io.ApplyError):
            io._snapshot_file(link, 'fixture')

    @unittest.skipIf(os.name == 'nt', 'macOS resource catalog relocation')
    def test_catalog_relocates_paths_without_changing_resource_identity(self):
        original = json.loads((ROOT / 'engine/native-resource-catalog.json').read_bytes())
        with patch.object(resources.Path, 'home', return_value=self.folder):
            relocated = resources.catalog()
        for key, entry in relocated['resources'].items():
            prior = original['resources'][key]
            self.assertTrue(entry['source'].startswith(str(self.folder) + '/'))
            for field in ('files', 'tree_sha256', 'usage'):
                self.assertEqual(entry.get(field), prior.get(field))

    def test_catalog_home_traversal_is_rejected(self):
        bad = self.folder / 'native-resource-catalog.json'
        bad.write_text(json.dumps({'schema': 'jy14-native-resource-catalog/v1', 'source': '@home/../escape'}))
        with patch.object(resources, 'HERE', self.folder), patch.object(resources, 'CATALOG_SHA', hashlib.sha256(bad.read_bytes()).hexdigest()):
            with self.assertRaisesRegex(ValueError, 'Invalid catalog home-relative path'):
                resources.catalog()


if __name__ == '__main__':
    unittest.main()
