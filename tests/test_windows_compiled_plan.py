"""Windows conversion from speech plans to explicit local-media plans."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import windows_native_draft as native
import windows_portable as portable


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg is required')
class WindowsCompiledPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='windows-compiled-')
        self.root = Path(self.temp.name)
        self.video = ROOT / 'docs/media/hypit-original-preview.mp4'
        self.audio = self.root / 'sound effect.wav'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                        'sine=frequency=880:duration=1', '-y', str(self.audio)],
                       check=True, capture_output=True)
        self.compiled = {
            'schema': 'jianying-compiled-plan/v1', 'source': str(self.video),
            'source_sha256': portable.digest(self.video), 'source_duration_us': 8_000_000,
            'fps': 30, 'speed': 1, 'voice_volume': 1, 'duration_us': 2_000_000,
            'frames': 60,
            'ranges': [{'source_start_us': 0, 'source_duration_us': 2_000_000,
                        'target_start_us': 0, 'target_duration_us': 2_000_000, 'frames': 60}],
            'subtitles': [{'start_us': 0, 'end_us': 2_000_000, 'text': 'Windows 字幕'}],
            'sfx': [{'name': '啵1', 'start_us': start, 'duration_us': 366_666, 'volume': .1}
                    for start in (500_000, 600_000)],
            'openverse_sfx': [], 'bgm': False,
        }
        self.compiled_path = self.root / 'compiled.json'
        self.compiled_path.write_text(json.dumps(self.compiled, ensure_ascii=False), encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def test_sound_cues_use_the_packaged_default_mapping(self):
        output = self.root / 'plan.json'
        native.from_compiled(self.compiled_path, 'converted', output)
        plan = portable.read_json(output)
        expected = str((ROOT / 'assets/sfx/啵1.wav').resolve())
        tracks = [track for track in plan['tracks'] if track['type'] == 'audio']
        self.assertEqual(len(tracks), 2)
        self.assertTrue(all(segment['source'] == expected
                            for track in tracks for segment in track['segments']))

    def test_explicit_sound_mapping_overrides_the_packaged_default(self):
        output = self.root / 'override-plan.json'
        native.from_compiled(self.compiled_path, 'converted-override', output,
                             [f'啵1={self.audio}'])
        plan = portable.read_json(output)
        tracks = [track for track in plan['tracks'] if track['type'] == 'audio']
        self.assertTrue(all(segment['source'] == str(self.audio.resolve())
                            for track in tracks for segment in track['segments']))

    def test_compiled_subtitles_and_overlapping_local_sounds_convert(self):
        output = self.root / 'plan.json'
        result = native.from_compiled(self.compiled_path, 'converted', output,
                                      [f'啵1={self.audio}'])
        plan = portable.read_json(output)
        self.assertEqual(result['status'], 'converted')
        self.assertEqual([track['type'] for track in plan['tracks']],
                         ['video', 'text', 'audio', 'audio'])
        self.assertEqual(plan['tracks'][1]['segments'][0]['text'], 'Windows 字幕')
        self.assertEqual([track['segments'][0]['start_us'] for track in plan['tracks'][2:]],
                         [500_000, 600_000])
        self.assertFalse(result['native_library_registration_created'])

    def test_openverse_cues_are_reported_for_the_separate_local_audio_step(self):
        self.compiled['sfx'] = []
        self.compiled['openverse_sfx'] = [{
            'query': 'wind', 'start_us': 100_000, 'max_duration_us': 500_000, 'volume': .1}]
        self.compiled_path.write_text(json.dumps(self.compiled, ensure_ascii=False), encoding='utf-8')
        result = native.from_compiled(self.compiled_path, 'openverse-pending', self.root / 'openverse.json')
        self.assertEqual(result['status'], 'converted-with-openverse-cues')
        self.assertEqual(result['openverse_cues_pending'], 1)
        self.assertIn('openverse_sfx.py', result['openverse_add_command'][1])
        self.assertTrue(Path(result['plan']).is_file())

    def test_local_sound_inspection_checks_audio_content(self):
        result = native.inspect_local_sound('啵1', self.audio)
        self.assertEqual(result['status'], 'verified-local-audio')
        self.assertEqual(result['sha256'], portable.digest(self.audio))
        self.assertFalse(result['packaged_default'])

    def test_cached_sound_defaults_to_the_packaged_wav(self):
        result = native.inspect_local_sound('啵1')
        self.assertEqual(result['source'], str((ROOT / 'assets/sfx/啵1.wav').resolve()))
        self.assertEqual(result['sha256'], '66a85ac8a7670769f931b27b37d83d8aaf1a548e43bf7c775b772e55de0ad449')
        self.assertTrue(result['packaged_default'])


if __name__ == '__main__':
    unittest.main()
