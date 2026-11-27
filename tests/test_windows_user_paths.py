"""Portable regressions for user-configured drafts and local font defaults."""
import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import windows_runtime as runtime
import windows_multitrack as multitrack
import windows_native_resources as resources
import windows_portable as portable
import windows_export as export


class WindowsUserPathTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.user_data = self.root / 'User Data'
        self.settings = self.user_data / 'Config/globalSetting'
        self.settings.parent.mkdir(parents=True)

    def setting(self, path):
        self.settings.write_text('[General]\ncurrentCustomDraftPath=' + path + '\n', encoding='utf-8-sig')

    def test_default_and_empty_setting(self):
        expected = self.user_data / 'Projects/com.lveditor.draft'
        self.assertEqual(runtime.resolve_draft_root(self.user_data, {}), expected)
        self.setting('')
        self.assertEqual(runtime.resolve_draft_root(self.user_data, {}), expected)

    def test_custom_chinese_path_and_qt_backslash_escaping(self):
        custom = self.root / '用户 草稿 %目录' / 'com.lveditor.draft'
        self.setting('"' + str(custom).replace('\\', '\\\\') + '"')
        self.assertEqual(runtime.resolve_draft_root(self.user_data, {}), custom)
        self.assertFalse(custom.exists(), 'Discovery must never create a live directory')

    def test_environment_override_and_bad_custom_paths(self):
        custom = self.root / 'Custom'
        self.setting('relative/bad')
        with self.assertRaisesRegex(ValueError, 'absolute path'):
            runtime.resolve_draft_root(self.user_data, {})
        self.assertEqual(runtime.resolve_draft_root(self.user_data,
                         {'JIANYING_DRAFT_ROOT': str(custom)}), custom)
        with self.assertRaises(ValueError):
            runtime.resolve_draft_root(self.user_data, {'JIANYING_DRAFT_ROOT': ''})

    def test_bad_settings_are_not_silently_redirected(self):
        self.settings.write_text('not an ini', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'settings'):
            runtime.resolve_draft_root(self.user_data, {})

    def test_module_path_follows_updated_settings(self):
        with patch.object(runtime, 'USER_DATA_ROOT', self.user_data), patch.dict(os.environ, {}, clear=True):
            for name in ('first', '第二个'):
                custom = self.root / name
                self.setting(str(custom).replace('\\', '\\\\'))
                self.assertEqual(runtime.DRAFT_ROOT, custom)

    def test_build_output_is_blocked_inside_custom_drafts(self):
        custom = self.root / 'Custom'
        self.setting(str(custom).replace('\\', '\\\\'))
        with patch.object(runtime, 'USER_DATA_ROOT', self.user_data), patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, 'outside the live draft root'):
                runtime.fresh_directory(custom / 'build')
        self.assertFalse(custom.exists())

    def test_resource_cache_is_independent_of_custom_drafts(self):
        cache = self.user_data / 'Cache/artistEffect/resource'
        cache.mkdir(parents=True)
        entry = {'source': 'Cache/artistEffect/resource'}
        with patch.object(runtime, 'USER_DATA_ROOT', self.user_data), \
                patch.object(runtime, 'DRAFT_ROOT', self.root / 'other-drive-drafts'):
            self.assertEqual(resources._source(entry), cache.resolve())
            self.assertEqual(resources._source_reference_path(entry), cache)


class WindowsFallbackFontTests(unittest.TestCase):
    def plan(self, segments):
        return {'tracks': [{'type': 'text', 'segments': segments}]}

    def test_explicit_fonts_do_not_access_application_default(self):
        with patch.object(multitrack, 'default_font_asset', side_effect=AssertionError('unexpected default')):
            self.assertIsNone(multitrack.plan_fallback_font(self.plan([{'font_path': 'custom.ttf'}])))
            self.assertIsNone(multitrack.plan_fallback_font({'tracks': []}))

    def test_cli_font_applies_to_native_default_and_preview(self):
        asset = {'source': 'chosen.ttf'}
        with patch.object(multitrack.native_fonts, 'asset_for', return_value=asset) as inspect:
            self.assertEqual(multitrack.plan_fallback_font(self.plan([{}, {'font_path': 'other.ttf'}]),
                                                         'chosen.ttf'), asset)
        inspect.assert_called_once_with('chosen.ttf')

    def test_missing_app_font_falls_back_to_system_font_and_is_copied(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            system = root / 'Windows/Fonts'
            system.mkdir(parents=True)
            source = system / 'msyh.ttc'
            source.write_bytes(b'ttcf' + b'fixture-font' * 3)
            original = source.read_bytes()
            with patch.object(runtime, 'APP_ROOT', root / 'missing-app'), \
                    patch.dict(os.environ, {'WINDIR': str(root / 'Windows')}):
                asset = multitrack.default_font_asset()
            self.assertEqual(asset['format'], 'ttc')
            self.assertEqual(asset['collection_face_index'], 0)
            multitrack.copy_assets([asset], root / 'draft')
            self.assertEqual((root / 'draft' / asset['relative']).read_bytes(), original)
            self.assertEqual(source.read_bytes(), original)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg tools required')
class FullRangeInputExportTests(unittest.TestCase):
    def test_full_range_input_is_range_converted_not_relabelled(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'work', prefix='full-range-regression-') as temporary:
            root = Path(temporary)
            source = root / 'source.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                "nullsrc=size=64x48:rate=30:duration=1,geq=lum='if(lt(X,W/2),0,255)':cb=128:cr=128",
                '-c:v', 'libx264', '-pix_fmt', 'yuvj420p', '-color_range', 'pc', str(source)],
                check=True, capture_output=True)
            original = runtime.digest(source)
            probed = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams',
                                                        '-of', 'json', str(source)]))
            self.assertEqual(probed['streams'][0]['pix_fmt'], 'yuvj420p')
            plan = {'schema': 'jy14-headless-plan/v1', 'name': 'full-range',
                    'canvas': {'width': 64, 'height': 48, 'fps': 30},
                    'tracks': [{'type': 'video', 'name': 'main', 'segments': [{
                        'source': str(source), 'start_us': 0, 'duration_us': 1_000_000}]}]}
            path = root / 'plan.json'
            path.write_text(json.dumps(plan), encoding='utf-8')
            portable.build(path, root / 'build')
            result = export.run(root / 'build', root / 'export', crf=0)
            self.assertTrue(result['full_decode_passed'])
            video = next(s for s in result['media']['streams'] if s['codec_type'] == 'video')
            self.assertEqual(video['pix_fmt'], 'yuv420p')
            output_probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error',
                '-show_streams', '-of', 'json', str(root / 'export/render.mp4')]))
            # H.264 may omit the default limited-range VUI flag entirely.
            self.assertIn(output_probe['streams'][0].get('color_range'), (None, 'tv'))
            frame = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(root / 'export/render.mp4'),
                '-frames:v', '1', '-pix_fmt', 'yuv420p', '-f', 'rawvideo', '-'])
            self.assertAlmostEqual(frame[24 * 64 + 8], 16, delta=2)
            self.assertAlmostEqual(frame[24 * 64 + 56], 235, delta=2)
            self.assertEqual(runtime.digest(source), original)


if __name__ == '__main__':
    unittest.main()
