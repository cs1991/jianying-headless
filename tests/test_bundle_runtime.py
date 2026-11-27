"""Integrity and layout checks for packaged native helpers."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
sys.path.insert(0, str(ROOT / 'tools'))
import bundle_runtime
import package_skill_common as packaging


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class BundleRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='juxing-bundle-test-')
        self.root = Path(self.temp.name)
        self.helper = self.root / 'prebuilt' / 'helper.exe'
        self.helper.parent.mkdir()
        self.helper.write_bytes(b'fixture-helper')
        self.source = self.root / 'engine' / 'helper.cpp'
        self.source.parent.mkdir()
        self.source.write_text('int main() { return 0; }\n', encoding='utf-8')
        self.write_manifest()

    def tearDown(self):
        self.temp.cleanup()

    def write_manifest(self, **overrides):
        manifest = {
            'schema': bundle_runtime.SCHEMA,
            'platform': 'windows',
            'architecture': 'x64',
            'runtime_profile': 'fixture-profile',
            'application_sha256': 'a' * 64,
            'artifacts': {
                'native_export': {
                    'path': 'prebuilt/helper.exe',
                    'sha256': digest(self.helper),
                    'source_files': {'engine/helper.cpp': digest(self.source)},
                },
            },
        }
        manifest.update(overrides)
        (self.root / bundle_runtime.MANIFEST_NAME).write_text(
            json.dumps(manifest), encoding='utf-8')

    def test_resolves_only_matching_hash_pinned_helper(self):
        result = bundle_runtime.artifact(
            self.root, 'native_export', 'windows', 'x64', 'fixture-profile', 'a' * 64)
        self.assertEqual(result, self.helper.resolve())

    def test_rejects_profile_platform_and_application_mismatch(self):
        for args in (
                ('macos', 'x64', 'fixture-profile', 'a' * 64),
                ('windows', 'x64', 'other-profile', 'a' * 64),
                ('windows', 'x64', 'fixture-profile', 'b' * 64)):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, 'does not match|fingerprint'):
                bundle_runtime.artifact(self.root, 'native_export', *args)

    def test_rejects_changed_helper_and_source(self):
        self.helper.write_bytes(b'changed-helper')
        with self.assertRaisesRegex(ValueError, 'helper hash'):
            bundle_runtime.artifact(self.root, 'native_export', 'windows', 'x64', 'fixture-profile')
        self.write_manifest()
        self.source.write_text('changed source\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'source differs'):
            bundle_runtime.artifact(self.root, 'native_export', 'windows', 'x64', 'fixture-profile')

    def test_rejects_path_traversal(self):
        self.write_manifest(artifacts={'native_export': {
            'path': '../outside.exe', 'sha256': digest(self.helper),
            'source_files': {'engine/helper.cpp': digest(self.source)},
        }})
        with self.assertRaisesRegex(ValueError, 'path is invalid'):
            bundle_runtime.artifact(self.root, 'native_export', 'windows', 'x64', 'fixture-profile')

    def test_skill_script_directory_supports_packaged_root(self):
        scripts = self.root / 'scripts'
        scripts.mkdir()
        self.assertEqual(bundle_runtime.skill_scripts_directory(self.root), scripts)


class PackageLayoutTests(unittest.TestCase):
    def test_default_output_selects_a_new_numbered_archive(self):
        with tempfile.TemporaryDirectory(prefix='juxing-default-output-') as temp:
            root = Path(temp)
            directory = root / 'work' / 'packages'
            directory.mkdir(parents=True)
            base = directory / 'juxing-jianying-edit-windows-x64.zip'
            base.write_bytes(b'previous build')
            with patch.object(packaging, 'ROOT', root):
                self.assertEqual(packaging.default_output('windows', 'x64'),
                                 base.with_name('juxing-jianying-edit-windows-x64-2.zip'))

    def test_link_rewrite_preserves_label_when_label_equals_target(self):
        rewritten = packaging._rewrite_links(
            ROOT / 'README.md', Path('docs/core-README.md'), '[LICENSE](LICENSE)')
        self.assertEqual(rewritten, '[LICENSE](../licenses/jianying-headless/LICENSE)')

    def test_packaged_analysis_record_redacts_machine_paths(self):
        with tempfile.TemporaryDirectory(prefix='juxing-redaction-test-') as temp:
            stage = Path(temp)
            source = ROOT / 'docs/evidence/windows-ghidra-setup.md'
            destination = packaging._copy_file(source, stage)
            packaged = destination.read_text(encoding='utf-8')
            self.assertNotIn(r'C:\Users\Administrator', packaged)
            self.assertNotIn('D:/software/work/apk_reverse/jdk-21.0.12+8', packaged)
            self.assertIn('<USER_PROFILE>', packaged)
            self.assertIn('<LOCAL_JDK_PATH>', packaged)

    def test_windows_layout_requires_both_prebuilt_helpers(self):
        with tempfile.TemporaryDirectory(prefix='juxing-artifact-test-') as temp:
            binary = Path(temp) / 'helper.exe'
            binary.write_bytes(b'helper-fixture')
            specs = [
                {'name': 'metadata_codec', 'source': binary,
                 'path': 'prebuilt/windows-x64/windows_jy14_codec.exe',
                 'source_files': ['bridge/windows_jy14_codec.cpp']},
                {'name': 'native_export', 'source': binary,
                 'path': 'prebuilt/windows-x64/windows-native-export.exe',
                 'source_files': ['engine/windows_native_export.cpp']},
            ]
            packaging._validate_artifacts('windows', 'x64', 'a' * 64, 'b' * 64, specs)
            with self.assertRaisesRegex(ValueError, 'incomplete'):
                packaging._validate_artifacts('windows', 'x64', 'a' * 64, 'b' * 64, specs[:1])

    def test_macos_application_executable_hash_is_optional(self):
        with tempfile.TemporaryDirectory(prefix='juxing-artifact-test-') as temp:
            binary = Path(temp) / 'helper'
            binary.write_bytes(b'helper-fixture')
            specs = [
                {'name': 'metadata_codec', 'source': binary,
                 'path': 'bridge/jy14_codec_hardened_11_4',
                 'source_files': ['bridge/jy14_codec.cpp']},
                {'name': 'native_export', 'source': binary,
                 'path': 'prebuilt/macos-arm64/native-export-helper',
                 'source_files': ['engine/native_export.cpp']},
            ]
            packaging._validate_artifacts('macos', 'arm64', 'a' * 64, None, specs)
            specs[1]['path'] = 'prebuilt/macos-arm64/other-helper'
            with self.assertRaisesRegex(ValueError, 'path differs'):
                packaging._validate_artifacts('macos', 'arm64', 'a' * 64, None, specs)


if __name__ == '__main__':
    unittest.main()
