import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import windows_native_export as native_export


class WindowsNativeExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='windows-native-export-')
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_stage_timeline_rebinds_media_and_rich_text_font(self):
        build = self.root / 'build'
        source_draft = build / 'draft'
        target = self.root / 'published' / 'sample'
        (source_draft / 'Resources').mkdir(parents=True)
        (source_draft / 'Resources' / 'video.mp4').write_bytes(b'video')
        (source_draft / 'Resources' / 'audio.wav').write_bytes(b'audio')
        (source_draft / 'Resources' / 'font.ttf').write_bytes(b'font')
        job = self.root / 'job'
        job.mkdir()
        manifest = native_export.portable.files_manifest(source_draft)
        timeline = {
            'materials': {
                'videos': [{'id': 'v', 'path': str(target / 'Resources' / 'video.mp4')}],
                'audios': [],
                'texts': [{'font_path': str(target / 'Resources' / 'font.ttf'),
                           'content': json.dumps({'styles': [{'font': {
                               'path': str(target / 'Resources' / 'font.ttf')}}]})}],
                'drafts': [{'draft': {'materials': {
                    'videos': [{'id': 'child-video',
                                'path': str(target / 'Resources' / 'video.mp4')}],
                    'audios': [{'id': 'child-audio',
                                'path': str(target / 'Resources' / 'audio.wav')}],
                    'texts': [],
                }, 'tracks': [{'type': 'audio', 'segments': []}]}}],
            },
            'tracks': [],
        }
        record = {'draft_files': manifest, 'target': str(target)}

        staged, staged_draft = native_export.stage_timeline(timeline, build, record, job)

        expected_video = str(staged_draft / 'Resources' / 'video.mp4')
        expected_font = str(staged_draft / 'Resources' / 'font.ttf')
        self.assertEqual(Path(staged['materials']['videos'][0]['path']).resolve(),
                         Path(expected_video).resolve())
        self.assertEqual(Path(staged['materials']['texts'][0]['font_path']).resolve(),
                         Path(expected_font).resolve())
        embedded_font = json.loads(staged['materials']['texts'][0]['content'])['styles'][0]
        self.assertEqual(Path(embedded_font['font']['path']).resolve(), Path(expected_font).resolve())
        self.assertEqual(native_export.portable.files_manifest(staged_draft), manifest)
        self.assertTrue(native_export.expected_audio(staged))

    def test_settings_require_native_export_dimensions_and_duration(self):
        result = native_export.settings_for(
            {'duration_us': 2_000_000},
            {'canvas_config': {'width': 540, 'height': 960}, 'fps': 30}, 4_000_000, 600)
        self.assertEqual(result, {'width': 540, 'height': 960, 'fps': 30.0,
                                  'bitrate': 4_000_000, 'duration_us': 2_000_000,
                                  'timeout_seconds': 600})
        with self.assertRaisesRegex(ValueError, 'even canvas'):
            native_export.settings_for(
                {'duration_us': 2_000_000},
                {'canvas_config': {'width': 539, 'height': 960}, 'fps': 30},
                4_000_000, 600)

    def test_settings_use_jianying_default_fps_when_existing_draft_omits_it(self):
        result = native_export.settings_for(
            {'duration_us': 6_000_000},
            {'canvas_config': {'width': 540, 'height': 960}}, 4_000_000, 600)
        self.assertEqual(result['fps'], 30.0)

    def test_validate_probe_accepts_complete_native_h264_output(self):
        info = {'format': {'duration': '2.0', 'tags': {'major_brand': 'isom'}},
                'streams': [{'codec_type': 'video', 'codec_name': 'h264',
                             'width': 540, 'height': 960, 'avg_frame_rate': '30/1',
                             'nb_read_frames': '60'}]}
        settings = {'width': 540, 'height': 960, 'fps': 30.0, 'duration_us': 2_000_000}
        result = native_export.validate_probe(info, settings, False)
        self.assertEqual(result['frames'], result['expected_frames'], 60)
        self.assertEqual(result['video_codec'], 'h264')
        incomplete = json.loads(json.dumps(info))
        incomplete['streams'][0]['nb_read_frames'] = '59'
        with self.assertRaisesRegex(ValueError, 'frame count'):
            native_export.validate_probe(incomplete, settings, False)

    def test_validate_probe_checks_audio_codec_and_timing(self):
        info = {'format': {'duration': '2.0', 'tags': {'major_brand': 'isom'}},
                'streams': [{'codec_type': 'video', 'codec_name': 'h264',
                             'width': 540, 'height': 960, 'avg_frame_rate': '30/1',
                             'nb_read_frames': '60'},
                            {'codec_type': 'audio', 'codec_name': 'aac',
                             'start_time': '0.0', 'duration': '2.0'}]}
        settings = {'width': 540, 'height': 960, 'fps': 30.0, 'duration_us': 2_000_000}
        self.assertEqual(native_export.validate_probe(info, settings, True)['audio_codec'], 'aac')
        info['streams'][1]['codec_name'] = 'mp3'
        with self.assertRaisesRegex(ValueError, 'AAC'):
            native_export.validate_probe(info, settings, True)


if __name__ == '__main__':
    unittest.main()
