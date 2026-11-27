"""Unit checks for Windows Jianying dialog-export acceptance."""
import json
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import windows_ui_export as ui_export
import windows_edit
import windows_runtime as runtime


def media(frames=90, brand='qt  ', audio=False):
    streams = [{
        'codec_type': 'video', 'codec_name': 'h264', 'width': 1280,
        'height': 720, 'r_frame_rate': '30/1', 'nb_read_frames': str(frames),
    }]
    if audio:
        streams.append({'codec_type': 'audio', 'codec_name': 'aac'})
    return {'format': {'duration': '3.000000', 'tags': {'major_brand': brand}},
            'streams': streams}


class WindowsUIExportAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.settings = {'width': 1280, 'height': 720, 'fps': 30.0}

    def test_accepts_exact_frames_from_jianying_quicktime_mp4(self):
        result = ui_export.validate_media(media(), self.settings, 3_000_000, False)
        self.assertEqual(result['major_brand'], 'qt  ')
        self.assertEqual(result['frames'], 90)
        self.assertEqual(result['frame_policy'], 'exact-aligned')

    def test_accepts_mp4_brands_and_required_aac(self):
        for brand in ('isom', 'mp41', 'mp42', 'qt  '):
            result = ui_export.validate_media(media(brand=brand, audio=True),
                                              self.settings, 3_000_000, True)
            self.assertEqual(result['audio_codec'], 'aac')

    def test_rejects_missing_tail_frame(self):
        with self.assertRaisesRegex(ValueError, 'frame count'):
            ui_export.validate_media(media(frames=89), self.settings, 3_000_000, False)

    def test_rejects_unreviewed_container_canvas_rate_or_codec(self):
        with self.assertRaisesRegex(ValueError, 'container'):
            ui_export.validate_media(media(brand='3gp6'), self.settings, 3_000_000, False)
        wrong_canvas = media()
        wrong_canvas['streams'][0]['width'] = 640
        with self.assertRaisesRegex(ValueError, 'canvas'):
            ui_export.validate_media(wrong_canvas, self.settings, 3_000_000, False)
        wrong_rate = media()
        wrong_rate['streams'][0]['r_frame_rate'] = '25/1'
        with self.assertRaisesRegex(ValueError, 'frame rate'):
            ui_export.validate_media(wrong_rate, self.settings, 3_000_000, False)
        wrong_codec = media()
        wrong_codec['streams'][0]['codec_name'] = 'hevc'
        with self.assertRaisesRegex(ValueError, 'H.264'):
            ui_export.validate_media(wrong_codec, self.settings, 3_000_000, False)

    def test_rejects_missing_or_duplicate_required_audio(self):
        with self.assertRaisesRegex(ValueError, 'audio stream'):
            ui_export.validate_media(media(), self.settings, 3_000_000, True)
        duplicate = media(audio=True)
        duplicate['streams'].append({'codec_type': 'audio', 'codec_name': 'aac'})
        with self.assertRaisesRegex(ValueError, 'audio stream'):
            ui_export.validate_media(duplicate, self.settings, 3_000_000, True)

    def test_edit_build_is_selected_for_windows_ui_export(self):
        content = {
            'id': '11111111-1111-4111-8111-111111111111', 'duration': 3_000_000,
            'fps': 30, 'canvas_config': {'width': 1280, 'height': 720},
            'tracks': [{'type': 'video', 'segments': [{'material_id': 'video'}]}],
            'materials': {'videos': [{'id': 'video', 'has_audio': False}]},
        }
        record = {'schema': windows_edit.SCHEMA, 'runtime_profile': runtime.PROFILE,
                  'target': 'C:/Jianying/Draft', 'draft_name': 'Draft'}
        helper = Mock()
        helper._decrypt_metadata_in_memory.return_value = content
        with tempfile.TemporaryDirectory(prefix='windows-ui-edit-build-') as folder:
            build = Path(folder)
            (build / 'build.json').write_text(json.dumps({'schema': windows_edit.SCHEMA}),
                                              encoding='utf-8')
            with patch.object(windows_edit, 'verify_build', return_value=record), \
                    patch.object(runtime, 'doctor', return_value={'runtime_profile': runtime.PROFILE}), \
                    patch.object(runtime, 'helper', return_value=helper):
                result = ui_export.content_for(build)
        self.assertEqual(result[-1], 'edit-build')
        self.assertEqual(result[4]['format'], 'MP4')
        self.assertFalse(result[5])

    def test_compound_child_audio_track_is_expected_in_ui_export(self):
        child = {'id': 'child', 'tracks': [{'type': 'audio', 'segments': []}],
                 'materials': {}}
        content = {'id': 'root', 'tracks': [
            {'type': 'video', 'segments': [{'material_id': 'placeholder'}]}],
            'materials': {
                'videos': [{'id': 'placeholder', 'has_audio': False}],
                'drafts': [{'id': 'owner', 'type': 'combination',
                            'combination_type': 'none', 'combination_id': 'combo',
                            'draft': child}],
            }}

        self.assertTrue(ui_export.has_audio(content))

    def test_compound_child_video_audio_is_expected_in_ui_export(self):
        child = {
            'id': 'child',
            'tracks': [{'type': 'video', 'segments': [{'material_id': 'video'}]}],
            'materials': {'videos': [{'id': 'video', 'has_audio': True}]},
        }
        content = {
            'id': 'root', 'tracks': [],
            'materials': {'drafts': [{'id': 'owner', 'type': 'combination',
                                      'combination_type': 'none',
                                      'combination_id': 'combo', 'draft': child}]},
        }

        self.assertTrue(ui_export.has_audio(content))


if __name__ == '__main__':
    unittest.main()
