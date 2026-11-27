"""No app, network, or native DLL execution in these deterministic unit tests."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import windows_native_asr as asr


class NativeASRTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='jy-native-asr-')
        self.folder = Path(self.temp.name)
        self.source = self.folder / 'source.wav'
        self.source.write_bytes(b'unchanged-fixture')
        self.captions = [
            {'text': '你好', 'start_us': 100_000, 'end_us': 900_000, 'words': [
                {'text': '你', 'start_us': 100_000, 'end_us': 500_000},
                {'text': '好', 'start_us': 500_000, 'end_us': 900_000}]},
            {'text': '字幕测试', 'start_us': 1_000_000, 'end_us': 1_800_000, 'words': []},
        ]
        self.report = {'schema': asr.SCHEMA, 'source': str(self.source),
                       'source_sha256': asr.runtime.digest(self.source),
                       'audio_duration_us': 2_000_000, 'captions': self.captions}
        self.plan = {'schema': 'jy14-headless-plan/v1', 'name': 'Fixture',
                     'tracks': [{'type': 'video', 'segments': [
                         {'source': str(self.source), 'start_us': 0, 'duration_us': 2_000_000}]}]}

    def tearDown(self):
        self.temp.cleanup()

    def raw(self):
        return {'result': [{'text': '你好', 'utterances': [
            {'text': '你好', 'start_time': 100, 'end_time': 900, 'words': [
                {'text': '你', 'start_time': 100, 'end_time': 500},
                {'text': '好', 'start_time': 500, 'end_time': 900}]}]}]}

    def test_final_native_timestamps_are_converted_from_ms_to_us(self):
        self.assertEqual(asr.normalize_result(self.raw(), 2_000_000), self.captions[:1])

    def test_empty_speech_is_success_without_invented_captions(self):
        self.assertEqual(asr.normalize_result({'result': [{'text': '', 'utterances': []}]}, 1), [])
        self.assertEqual(asr.srt_text([]), '')

    def test_untimed_text_is_not_reported_as_captions(self):
        with self.assertRaisesRegex(ValueError, 'without timed'):
            asr.normalize_result({'result': [{'text': 'hello', 'utterances': []}]}, 1)

    def test_malformed_and_nonfinite_native_timestamps_fail(self):
        for value in (None, True, -1, float('nan'), float('inf'), '10'):
            raw = self.raw()
            raw['result'][0]['utterances'][0]['start_time'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                asr.normalize_result(raw, 2_000_000)

    def test_native_overlap_and_out_of_range_fail(self):
        raw = self.raw()
        raw['result'][0]['utterances'] *= 2
        with self.assertRaisesRegex(ValueError, 'overlap'):
            asr.normalize_result(raw, 2_000_000)
        with self.assertRaisesRegex(ValueError, 'out of bounds'):
            asr.normalize_result(self.raw(), 200_000)

    def test_srt_and_editable_track(self):
        self.assertIn('00:00:00,100 --> 00:00:00,900\n你好', asr.srt_text(self.captions))
        track = asr.caption_track(self.captions)
        self.assertEqual(track['type'], 'text')
        self.assertEqual(track['segments'][0]['duration_us'], 800_000)

    def test_mapping_preserves_input_and_source(self):
        before = deepcopy(self.plan)
        result = asr.map_to_plan(self.plan, self.report)
        self.assertEqual(result['tracks'][-1], asr.caption_track(self.captions))
        self.assertEqual(self.plan, before)
        self.assertEqual(self.source.read_bytes(), b'unchanged-fixture')

    def test_trim_uses_only_native_words_and_maps_double_speed(self):
        segment = self.plan['tracks'][0]['segments'][0]
        segment.update(start_us=1_000_000, duration_us=250_000,
                       source_start_us=400_000, source_duration_us=500_000, speed=2)
        result = asr.map_to_plan(self.plan, self.report)['tracks'][-1]['segments']
        self.assertEqual(result, [{'text': '好', 'start_us': 1_000_000, 'duration_us': 250_000}])

    def test_trim_without_words_fails_instead_of_guessing(self):
        segment = self.plan['tracks'][0]['segments'][0]
        segment.update(source_start_us=1_100_000, duration_us=600_000)
        with self.assertRaisesRegex(ValueError, 'word timestamps'):
            asr.map_to_plan(self.plan, self.report)

    def test_multiple_occurrences_map_to_each_timeline_location(self):
        self.plan['tracks'][0]['segments'].append({
            'source': str(self.source), 'start_us': 2_000_000, 'duration_us': 2_000_000})
        captions = asr.map_to_plan(self.plan, self.report)['tracks'][-1]['segments']
        self.assertEqual(len(captions), 4)
        self.assertEqual(captions[2]['start_us'], 2_100_000)

    def test_duplicate_source_tracks_need_explicit_selection(self):
        self.plan['tracks'].append(deepcopy(self.plan['tracks'][0]))
        with self.assertRaisesRegex(ValueError, 'overlap'):
            asr.map_to_plan(self.plan, self.report)
        self.assertEqual(len(asr.map_to_plan(self.plan, self.report, 0)['tracks'][-1]['segments']), 2)
        for value in (-1, 2, True):
            with self.assertRaisesRegex(ValueError, 'track index'):
                asr.map_to_plan(self.plan, self.report, value)

    def test_changed_source_or_absent_source_fails(self):
        self.source.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            asr.map_to_plan(self.plan, self.report)

    def test_no_source_match_fails(self):
        self.plan['tracks'][0]['segments'][0]['source'] = str(self.folder / 'other.wav')
        with self.assertRaisesRegex(ValueError, 'absent'):
            asr.map_to_plan(self.plan, self.report)

    def test_existing_caption_track_is_not_replaced(self):
        self.plan['tracks'].append({'type': 'text', 'name': '识别字幕', 'segments': []})
        with self.assertRaisesRegex(ValueError, 'already exists'):
            asr.map_to_plan(self.plan, self.report)

    def test_speed_mismatch_is_not_silently_mapped(self):
        self.plan['tracks'][0]['segments'][0]['speed'] = 2
        with self.assertRaisesRegex(ValueError, 'disagree with speed'):
            asr.map_to_plan(self.plan, self.report)

    def test_json_output_does_not_overwrite(self):
        output = self.folder / 'test.json'
        asr.write_json(output, {'text': '字幕'})
        with self.assertRaises(FileExistsError):
            asr.write_json(output, {})
        self.assertEqual(json.loads(output.read_text(encoding='utf8')), {'text': '字幕'})

    @unittest.skipUnless(os.name == 'nt', 'Windows profile')
    def test_doctor_checks_all_sdk_and_model_fingerprints(self):
        root = (self.folder / 'app').resolve()
        pins = {'JianyingPro.exe': asr.runtime.EXE_SHA256,
                'videoeditor.dll': asr.runtime.VIDEOEDITOR_SHA256, 'speechsdk.dll': asr.SDK_SHA256}
        pins.update({asr.MODEL_RELATIVE + '/' + k: v for k, v in asr.MODEL_SHA256.items()})
        for name in pins:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')
        with patch.object(asr.runtime, 'digest', side_effect=lambda p: pins[Path(p).relative_to(root).as_posix()]):
            result = asr.doctor(root)
        self.assertTrue(result['headless'])
        self.assertFalse(result['network'])
        with self.assertRaisesRegex(ValueError, 'fingerprint'):
            asr.doctor(root)

    def test_recognize_uses_hidden_child_and_keeps_input(self):
        work = self.folder / 'work'
        profile = {'app_root': str(self.folder / 'app'), 'backend': 'jianying-speechsdk-offline'}
        calls = []
        def fake_run(command, **kwargs):
            calls.append((command, kwargs))
            if '_worker' in command:
                asr.write_json(work / 'sdk-result.json', self.raw())
            else:
                (work / 'audio.s16le').write_bytes(b'\0' * 64000)
            return subprocess.CompletedProcess(command, 0)
        with patch.object(asr, 'doctor', return_value=profile), \
                patch.object(asr.ffmpeg_tools, 'resolve_tool', return_value=Path('ffmpeg')), \
                patch.object(asr.subprocess, 'run', side_effect=fake_run):
            report = asr.recognize(self.source, work)
        self.assertEqual(len(report['captions']), 1)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(x[1]['creationflags'] == asr.CREATE_NO_WINDOW for x in calls))
        self.assertTrue(report['source_unchanged'])
        self.assertTrue((work / 'subtitles.srt').is_file())

    def test_invalid_timeout_does_not_start_native_process(self):
        for value in (0, -1, float('nan'), float('inf'), True, 100000):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'timeout'):
                asr.recognize(self.source, self.folder / 'work', timeout=value)

    def test_failed_native_worker_does_not_create_success_report(self):
        work = self.folder / 'failed'
        profile = {'app_root': str(self.folder / 'app')}
        def fake_run(command, **kwargs):
            if '_worker' not in command:
                (work / 'audio.s16le').write_bytes(b'\0' * 64000)
            return subprocess.CompletedProcess(command, 9 if '_worker' in command else 0)
        with patch.object(asr, 'doctor', return_value=profile), \
                patch.object(asr.ffmpeg_tools, 'resolve_tool', return_value=Path('ffmpeg')), \
                patch.object(asr.subprocess, 'run', side_effect=fake_run), \
                self.assertRaisesRegex(ValueError, 'worker failed'):
            asr.recognize(self.source, work)
        self.assertFalse((work / 'recognition.json').exists())
        self.assertTrue((work / 'sdk.log').is_file())

    def test_changed_media_during_worker_does_not_create_success_report(self):
        work = self.folder / 'changed'
        profile = {'app_root': str(self.folder / 'app')}
        def fake_run(command, **kwargs):
            if '_worker' in command:
                self.source.write_bytes(b'concurrent media change')
                asr.write_json(work / 'sdk-result.json', self.raw())
            else:
                (work / 'audio.s16le').write_bytes(b'\0' * 64000)
            return subprocess.CompletedProcess(command, 0)
        with patch.object(asr, 'doctor', return_value=profile), \
                patch.object(asr.ffmpeg_tools, 'resolve_tool', return_value=Path('ffmpeg')), \
                patch.object(asr.subprocess, 'run', side_effect=fake_run), \
                self.assertRaisesRegex(ValueError, 'source changed'):
            asr.recognize(self.source, work)
        self.assertFalse((work / 'recognition.json').exists())

    def fake_sdk(self, with_final=True):
        sdk = MagicMock()
        state = {'feeds': [], 'options': {}}
        def create(handle, callback, userdata):
            asr.ctypes.cast(handle, asr.ctypes.POINTER(asr.ctypes.c_void_p))[0] = asr.ctypes.c_void_p(1)
            state['callback'] = callback
            return 0
        def emit(code, data=b''):
            buffer = asr.ctypes.create_string_buffer(data)
            state['callback'](code, buffer, len(data), None)
        def directive(handle, command, value):
            if command == 1000:
                emit(1001)
            elif command == 1100:
                if with_final:
                    emit(1204, json.dumps(self.raw()).encode('utf8'))
                emit(1002)
            return 0
        def feed(handle, data, count):
            state['feeds'].append((count, asr.ctypes.string_at(data, count * 2)))
            return 0
        def setter(handle, name, value):
            state['options'][name] = value
            return True
        sdk.SpeechSDK_CreateHandle.side_effect = create
        sdk.SpeechSDK_InitEngine.return_value = 0
        sdk.SpeechSDK_DestroyHandle.return_value = 0
        sdk.SpeechSDK_SendDirectiveToEngine.side_effect = directive
        sdk.SpeechSDK_FeedAudioToEngine.side_effect = feed
        for kind in ('String', 'Int', 'Boolean'):
            getattr(sdk, 'SpeechSDK_SetOption' + kind).side_effect = setter
        return sdk, state

    def test_native_worker_uses_callbacks_offline_mode_and_sample_count(self):
        pcm = self.folder / 'fixture.pcm'
        pcm.write_bytes(b'\0\1' * 1700)
        sdk, state = self.fake_sdk()
        with patch.object(asr, 'doctor'), \
                patch.object(asr.ctypes, 'CDLL', return_value=sdk), \
                patch.object(asr.os, 'add_dll_directory', return_value=MagicMock(), create=True):
            result = asr._sdk_recognize(self.folder, pcm, 3)
        self.assertEqual(result, self.raw())
        self.assertEqual([count for count, data in state['feeds']], [1600, 100])
        self.assertEqual(b''.join(data for count, data in state['feeds']), pcm.read_bytes())
        self.assertEqual(state['options'][b'asr_work_mode'], 0x800)
        sdk.SpeechSDK_FetchResult.assert_not_called()
        sdk.SpeechSDK_DestroyHandle.assert_called_once()

    def test_native_worker_requires_final_callback(self):
        pcm = self.folder / 'fixture.pcm'
        pcm.write_bytes(b'\0\0')
        sdk, state = self.fake_sdk(with_final=False)
        with patch.object(asr, 'doctor'), \
                patch.object(asr.ctypes, 'CDLL', return_value=sdk), \
                patch.object(asr.os, 'add_dll_directory', return_value=MagicMock(), create=True), \
                self.assertRaisesRegex(ValueError, 'without a final result'):
            asr._sdk_recognize(self.folder, pcm, 3)
        sdk.SpeechSDK_DestroyHandle.assert_called_once()


class NativeASRDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.complete = self.root / 'installed' / asr.runtime.APP_VERSION
        self.partial = self.root / 'binary-copy' / asr.runtime.APP_VERSION
        self.default = self.root / 'absent-default'
        for path in (self.complete, self.partial):
            path.mkdir(parents=True)
            (path / 'JianyingPro.exe').write_bytes(b'fixture')

    def check(self, path):
        if Path(path) == self.complete:
            return {'app_root': str(path), 'ready': True, 'headless': True}
        raise ValueError('ASR component missing: Resources/models/media_search/asr/ptl.idx')

    def mocked_inventory(self):
        return patch.multiple(asr, _registry_install_roots=lambda: [self.complete.parent, self.complete.parent],
                              _check_root=self.check)

    def test_discovery_finds_registered_complete_copy_despite_selected_partial_copy(self):
        with self.mocked_inventory(), patch.object(asr.runtime, 'APP_ROOT', self.default):
            result = asr.discover(self.partial)
        self.assertTrue(result['ready'])
        self.assertEqual(result['recommended_app_root'], str(self.complete))
        rows = result['installations']
        self.assertEqual(len([r for r in rows if r['app_root'] == str(self.complete)]), 1)
        self.assertFalse(next(r for r in rows if r['app_root'] == str(self.partial))['ready'])
        self.assertEqual(rows[0]['app_root'], str(self.partial))

    def test_implicit_selection_uses_verified_complete_installation(self):
        with self.mocked_inventory(), patch.object(asr.runtime, 'APP_ROOT', self.default), \
                patch.dict(os.environ, {}, clear=True):
            result = asr.doctor()
        self.assertEqual(result['app_root'], str(self.complete))

    def test_explicit_and_environment_selection_are_not_silently_replaced(self):
        with self.mocked_inventory(), patch.dict(os.environ, {'JIANYING_APP_ROOT': str(self.partial)}):
            self.assertEqual(asr.app_root(), self.partial)
            with self.assertRaisesRegex(ValueError, 'captions discover'):
                asr.doctor()
            self.assertEqual(asr.app_root(self.complete), self.complete)

    def test_no_complete_installation_gives_diagnostics_not_editor_workaround(self):
        with patch.object(asr, '_registry_install_roots', return_value=[]), \
                patch.object(asr, '_check_root', side_effect=ValueError('ASR component missing')), \
                patch.object(asr.runtime, 'APP_ROOT', self.default), patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(asr.discover()['recommended_app_root'])
            with self.assertRaisesRegex(ValueError, 'captions discover'):
                asr.app_root()

    def test_blank_relative_and_parent_paths_are_rejected(self):
        for value in ('', 'relative', str(self.root / '..' / 'other')):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'absolute'):
                asr.app_root(value)

    @unittest.skipUnless(os.name == 'nt', 'Windows registry path spelling')
    def test_registry_icon_and_uninstall_paths_are_parsed_not_executed(self):
        self.assertEqual(asr._install_hint(r'"D:\App With Spaces\uninst.exe",0', True),
                         Path(r'D:\App With Spaces'))
        self.assertEqual(asr._install_hint(r'"D:\Apps\uninst.exe" /silent', True), Path(r'D:\Apps'))
        self.assertEqual(asr._install_hint(r'D:\Apps\uninst.exe /silent', True), Path(r'D:\Apps'))
        self.assertIsNone(asr._install_hint('relative.exe /silent', True))
        self.assertIsNone(asr._install_hint('powershell -command test', True))


if __name__ == '__main__':
    unittest.main()
