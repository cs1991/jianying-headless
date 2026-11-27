"""Pure verification tests for saved Windows Jianying drafts."""
from contextlib import redirect_stdout
import inspect
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import windows_native_draft as native
import windows_runtime as runtime
import native_edit


class WindowsBuildDefaultTests(unittest.TestCase):
    def test_python_build_defaults_to_native_multitrack(self):
        self.assertEqual(inspect.signature(native.build).parameters['backend'].default,
                         'native-multitrack')

    def test_build_command_defaults_to_native_multitrack(self):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['headless_draft.py', 'build', '--plan', 'plan.json',
                                        '--out', 'build']), \
                patch.object(native, 'build', return_value={'status': 'built'}) as build, \
                redirect_stdout(output):
            native.main()
        self.assertEqual(build.call_args.args[-1], 'native-multitrack')

    def test_create_command_defaults_to_native_multitrack(self):
        with tempfile.TemporaryDirectory(prefix='windows-native-default-') as temporary:
            work = Path(temporary) / 'work'
            output = io.StringIO()
            with patch.object(sys, 'argv', ['headless_draft.py', 'create', '--plan', 'plan.json',
                                            '--work', str(work)]), \
                    patch.object(native.portable, 'new_work_directory', return_value=work), \
                    patch.object(native, 'build', return_value={'status': 'built'}) as build, \
                    patch.object(native, 'publish', return_value={'status': 'created'}), \
                    redirect_stdout(output):
                native.main()
            self.assertEqual(build.call_args.args[-1], 'native-multitrack')


class WindowsDraftNameTests(unittest.TestCase):
    def test_accepts_the_observed_jianying_name_limit(self):
        name = 'a' * native.MAX_DRAFT_NAME_UTF16_UNITS
        self.assertEqual(native.plan_name(name), name)

    def test_rejects_names_jianying_would_truncate(self):
        name = 'a' * (native.MAX_DRAFT_NAME_UTF16_UNITS + 1)
        with self.assertRaisesRegex(ValueError, '50 UTF-16 code-unit limit'):
            native.plan_name(name)

    def test_supplementary_characters_count_as_two_utf16_units(self):
        name = '\U0001f642' * 25
        self.assertEqual(native.plan_name(name), name)
        with self.assertRaisesRegex(ValueError, '50 UTF-16 code-unit limit'):
            native.plan_name(name + '\U0001f642')

    def test_unpaired_surrogates_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'valid Unicode'):
            native.plan_name('draft\ud800')


class WindowsNativeRenderPlanTests(unittest.TestCase):
    def test_preview_stripping_does_not_mutate_native_effect_plan(self):
        plan = {'tracks': [
            {'type': 'video', 'segments': [{'source': 'video.mp4'}]},
            {'type': 'text', 'segments': [{
                'text': 'title', 'text_effect': {'name': '综艺-裂缝花字'}}]},
            {'type': 'filter', 'segments': [{'name': '超清自然'}]},
            {'type': 'effect', 'segments': [{'name': '摇摆'}]},
        ]}

        preview = native._native_preview_plan(plan)

        self.assertEqual([track['type'] for track in preview['tracks']], ['video', 'text'])
        self.assertNotIn('text_effect', preview['tracks'][1]['segments'][0])
        self.assertEqual(plan['tracks'][1]['segments'][0]['text_effect'],
                         {'name': '综艺-裂缝花字'})
        self.assertEqual([track['type'] for track in plan['tracks']],
                         ['video', 'text', 'filter', 'effect'])


class WindowsSavedDefaultTests(unittest.TestCase):
    def timeline(self):
        return {
            'new_version': '189.0.0', 'version': 360000,
            'platform': {'os': 'windows', 'app_version': '11.6.0',
                         'device_id': '', 'mac_address': '', 'hard_disk_id': ''},
            'last_modified_platform': {'os': 'windows', 'app_version': '11.6.0',
                                       'device_id': '', 'mac_address': '', 'hard_disk_id': ''},
            'color_space': -1, 'draft_type': 'video', 'source': 'default',
            'config': {'adjust_max_index': 1, 'maintrack_adsorb': True},
            'function_assistant_info': {'auto_adjust_fixed_value': 50},
        }

    def test_observed_windows_116_root_defaults_are_normalized(self):
        expected = self.timeline()
        actual = self.timeline()
        actual.pop('color_space')
        actual.pop('draft_type')
        actual.pop('source')
        actual['config'].pop('adjust_max_index')
        actual['config'].pop('maintrack_adsorb')
        actual['function_assistant_info'].pop('auto_adjust_fixed_value')
        with patch.object(native.runtime, 'PROFILE', runtime.PROFILE):
            normalized, omitted = native.normalize_windows_saved_defaults(expected, actual)
        self.assertEqual(omitted, ['/color_space', '/draft_type', '/source',
                                   '/config/adjust_max_index', '/config/maintrack_adsorb',
                                   '/function_assistant_info/auto_adjust_fixed_value'])
        self.assertNotIn('color_space', normalized)
        self.assertEqual(expected['color_space'], -1)

    def test_wrong_runtime_or_save_stamp_does_not_normalize_defaults(self):
        expected = self.timeline()
        actual = self.timeline()
        actual.pop('color_space')
        actual['last_modified_platform']['app_version'] = '11.5.0'
        with patch.object(native.runtime, 'PROFILE', 'unknown-runtime'):
            normalized, omitted = native.normalize_windows_saved_defaults(expected, actual)
        self.assertEqual(normalized['color_space'], -1)
        self.assertEqual(omitted, [])

    def test_nondefault_root_value_is_not_rewritten_to_a_default(self):
        expected = self.timeline()
        expected['color_space'] = 2
        actual = self.timeline()
        actual.pop('color_space')
        with patch.object(native.runtime, 'PROFILE', runtime.PROFILE):
            normalized, omitted = native.normalize_windows_saved_defaults(expected, actual)
        self.assertEqual(normalized['color_space'], 2)
        self.assertNotIn('color_space', omitted)

    def test_windows_device_stamp_changes_are_limited_to_empty_fields(self):
        expected = self.timeline()
        expected['platform'].update(device_id='', mac_address='', hard_disk_id='')
        actual = self.timeline()
        actual['platform'].update(device_id='device', mac_address='adapter-a,adapter-b',
                                  hard_disk_id='')
        actual['last_modified_platform'].update(
            device_id='device', mac_address='adapter-a,adapter-b')
        with patch.object(native.runtime, 'PROFILE', runtime.PROFILE):
            changed = native.normalize_windows_saved_provenance(expected, actual)
        self.assertEqual(changed, ['device_id', 'mac_address'])
        self.assertEqual(expected['platform']['hard_disk_id'], '')


class WindowsNativeLiveVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='windows-native-live-')
        self.root = Path(self.temp.name)
        self.target = self.root / 'Draft'
        (self.target / 'Resources').mkdir(parents=True)
        self.media = self.target / 'Resources' / native.RESOURCE_NAME
        self.media.write_bytes(b'rendered media fixture')
        self.record = {
            'draft_name': 'Draft',
            'draft_id': '11111111-1111-4111-8111-111111111111',
            'timeline_id': '22222222-2222-4222-8222-222222222222',
            'duration_us': 3_000_000,
            'fps': 30,
            'canvas': {'width': 1280, 'height': 720},
            'render_sha256': native.digest(self.media),
            'render_size': self.media.stat().st_size,
            'editability': 'single flattened clip',
        }
        self.content = {
            'id': self.record['timeline_id'],
            'version': 360000,
            'new_version': '189.0.0',
            'duration': self.record['duration_us'],
            'canvas_config': {'width': 1280, 'height': 720},
            'tracks': [{'type': 'video', 'segments': [{
                'material_id': '33333333-3333-4333-8333-333333333333',
                'target_timerange': {'duration': 3_000_000},
                'source_timerange': {'duration': 3_000_000},
            }]}],
            'materials': {'videos': [{
                'id': '33333333-3333-4333-8333-333333333333',
                'local_material_id': '44444444-4444-4444-8444-444444444444',
                'type': 'video',
                'path': '##_draftpath_placeholder_01234567_##/Resources/flat-render.mp4',
                'duration': 3_000_000,
                'width': 1280,
                'height': 720,
            }]},
        }
        self.metadata = {
            'draft_id': self.record['draft_id'],
            'draft_name': 'Draft',
            'draft_fold_path': self.target.as_posix(),
            'draft_root_path': self.root.as_posix(),
            'tm_duration': 3_000_000,
            'draft_timeline_materials_size_': 10,
            'draft_materials': [{'type': 0, 'value': [{
                'id': '44444444-4444-4444-8444-444444444444',
                'file_Path': './Resources/flat-render.mp4',
                'duration': 3_000_000,
            }]}],
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_saved_timeline_defaults_and_placeholder_media_path_are_accepted(self):
        with patch.object(runtime, 'DRAFT_ROOT', self.root):
            result = native.verify_live_package(self.target, self.record,
                                                self.content, self.metadata)
        self.assertEqual(result['resource_sha256'], self.record['render_sha256'])
        self.assertEqual(result['tracks'], 1)

    def test_changed_render_bytes_are_rejected(self):
        self.media.write_bytes(b'different bytes')
        with self.assertRaisesRegex(ValueError, 'media differs'):
            native.verify_live_package(self.target, self.record,
                                       self.content, self.metadata)

    def test_live_package_rejects_a_symlinked_extra_file(self):
        outside = self.root / 'outside.json'
        outside.write_text('{}', encoding='utf-8')
        link = self.target / 'attached.json'
        try:
            link.symlink_to(outside)
        except OSError as error:
            self.skipTest('symlinks are unavailable: ' + str(error))
        with self.assertRaisesRegex(ValueError, 'reparse point'):
            native.verify_live_package(self.target, self.record,
                                       self.content, self.metadata)

    def test_extra_track_or_segment_is_rejected(self):
        broken = json.loads(json.dumps(self.content))
        broken['tracks'][0]['segments'].append(broken['tracks'][0]['segments'][0])
        with patch.object(runtime, 'DRAFT_ROOT', self.root), self.assertRaisesRegex(
                ValueError, 'one flattened main-track segment'):
            native.verify_live_package(self.target, self.record, broken, self.metadata)

    def test_timeline_id_or_material_library_identity_is_rejected(self):
        broken = json.loads(json.dumps(self.content))
        broken['id'] = '99999999-9999-4999-8999-999999999999'
        with patch.object(runtime, 'DRAFT_ROOT', self.root), self.assertRaisesRegex(
                ValueError, 'timeline identity'):
            native.verify_live_package(self.target, self.record, broken, self.metadata)

    def test_home_index_requires_one_matching_entry_and_size(self):
        record = self.record
        entry = {'draft_id': record['draft_id'],
                 'draft_fold_path': self.target.as_posix(),
                 'draft_json_file': str(self.target / 'draft_content.json'),
                 'draft_name': record['draft_name'],
                 'draft_timeline_materials_size': self.metadata['draft_timeline_materials_size_']}
        root = {'root_path': self.root.as_posix(), 'all_draft_store': [entry]}
        with patch.object(runtime, 'DRAFT_ROOT', self.root):
            native.verify_live_index(root, record, self.target, self.metadata)
            root['all_draft_store'].append(dict(entry))
            with self.assertRaisesRegex(ValueError, 'absent or duplicated'):
                native.verify_live_index(root, record, self.target, self.metadata)


class WindowsDraftInspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='windows-draft-inspect-')
        self.base = Path(self.temp.name)
        self.root = self.base / 'draft-root'
        self.root.mkdir()
        self.target = self.root / 'Draft'
        self.target.mkdir()
        (self.target / 'draft_content.json').write_bytes(b'encrypted timeline fixture')
        (self.target / 'draft_meta_info.json').write_bytes(b'encrypted metadata fixture')
        self.content = {
            'id': '22222222-2222-4222-8222-222222222222',
            'version': 360000,
            'new_version': '189.0.0',
            'duration': 2_000_000,
            'fps': 30,
            'canvas_config': {'width': 1280, 'height': 720},
            'materials': {
                'videos': [{'id': '33333333-3333-4333-8333-333333333333', 'type': 'video'}],
                'texts': [{'id': '44444444-4444-4444-8444-444444444444',
                           'content': json.dumps({'text': 'Windows 字幕'})}],
            },
            'tracks': [
                {'id': '55555555-5555-4555-8555-555555555555', 'type': 'video',
                 'name': '主轨', 'segments': [{
                     'id': '66666666-6666-4666-8666-666666666666',
                     'material_id': '33333333-3333-4333-8333-333333333333',
                     'target_timerange': {'start': 0, 'duration': 2_000_000},
                     'source_timerange': {'start': 0, 'duration': 2_000_000},
                 }]},
                {'id': '77777777-7777-4777-8777-777777777777', 'type': 'text',
                 'name': '字幕', 'segments': [{
                     'id': '88888888-8888-4888-8888-888888888888',
                     'material_id': '44444444-4444-4444-8444-444444444444',
                     'target_timerange': {'start': 250_000, 'duration': 1_000_000},
                 }]},
            ],
        }
        self.metadata = {'draft_id': '11111111-1111-4111-8111-111111111111',
                         'draft_name': 'Draft', 'draft_fold_path': self.target.as_posix()}

    def tearDown(self):
        self.temp.cleanup()

    def test_inspection_reports_tracks_and_leaves_source_unchanged(self):
        helper = Mock()
        observed_runtime = []

        def decrypt(path):
            observed_runtime.append(native_edit.j.nd)
            return self.content if Path(path).name == 'draft_content.json' else self.metadata

        helper._decrypt_metadata_in_memory.side_effect = decrypt
        output = self.base / 'work' / 'inspection.json'
        with patch.object(runtime, 'DRAFT_ROOT', self.root), \
                patch.object(runtime, 'doctor', return_value={'runtime_profile': runtime.PROFILE}), \
                patch.object(runtime, 'helper', return_value=helper):
            result = native.inspect_draft(self.target, output)
        report = json.loads(output.read_text(encoding='utf-8'))
        self.assertEqual(result['status'], 'inspected')
        self.assertFalse(result['source_written'])
        self.assertTrue(report['read_only'])
        self.assertEqual([track['type'] for track in report['timeline']['tracks']], ['video', 'text'])
        self.assertEqual(report['timeline']['tracks'][1]['segments'][0]['text'], 'Windows 字幕')
        self.assertEqual(report['timeline']['duration_us'], 2_000_000)
        self.assertEqual(observed_runtime, [runtime, runtime])
        helper._ensure_editor_closed.assert_called_once_with(True)

    def test_inspection_rejects_output_inside_live_draft_root(self):
        helper = Mock()
        helper._decrypt_metadata_in_memory.side_effect = lambda path: (
            self.content if Path(path).name == 'draft_content.json' else self.metadata)
        with patch.object(runtime, 'DRAFT_ROOT', self.root), \
                patch.object(runtime, 'doctor', return_value={'runtime_profile': runtime.PROFILE}), \
                patch.object(runtime, 'helper', return_value=helper), \
                self.assertRaisesRegex(ValueError, 'inside the live draft tree'):
            native.inspect_draft(self.target, self.root / 'inspection.json')


if __name__ == '__main__':
    unittest.main()
