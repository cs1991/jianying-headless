"""Structure and offline-build checks for Windows native multi-track drafts."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import windows_multitrack as multitrack
import windows_native_resources as native_resources
import windows_native_draft as native
import windows_runtime as runtime


class WindowsNativeMultiTrackStructureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='windows-native-multitrack-')
        self.root = Path(self.temp.name)
        self.target = self.root / 'Draft'
        self.video = self.root / 'video.mp4'
        self.audio = self.root / 'audio.wav'
        self.font = self.root / 'font.ttf'
        self.assets = {
            str(self.video.resolve()): {
                'source': str(self.video), 'sha256': 'a' * 64, 'size': 100,
                'duration_us': 1_000_000, 'decoded_duration_us': 1_000_000,
                'kind': 'video', 'media_type': 'video', 'local_id': '11111111-1111-4111-8111-111111111111',
                'relative': 'Resources/headless-media/' + 'a' * 64 + '.mp4',
                'width': 1280, 'height': 720, 'has_audio': False,
            },
            str(self.audio.resolve()): {
                'source': str(self.audio), 'sha256': 'b' * 64, 'size': 100,
                'duration_us': 1_000_000, 'kind': 'audio', 'media_type': 'music',
                'local_id': '22222222-2222-4222-8222-222222222222',
                'relative': 'Resources/headless-media/' + 'b' * 64 + '.wav',
                'width': 0, 'height': 0, 'has_audio': True,
            },
        }
        self.plan = {
            'schema': 'jy14-headless-plan/v1', 'name': 'Native Multi Track Fixture',
            'canvas': {'width': 1280, 'height': 720, 'fps': 30},
            'tracks': [
                {'type': 'video', 'name': '主轨', 'segments': [{
                    'source': str(self.video), 'start_us': 0, 'duration_us': 1_000_000,
                    'source_start_us': 0, 'source_duration_us': 1_000_000,
                }]},
                {'type': 'audio', 'name': '配音', 'segments': [{
                    'source': str(self.audio), 'start_us': 0, 'duration_us': 1_000_000,
                    'source_start_us': 0, 'source_duration_us': 1_000_000,
                }]},
                {'type': 'text', 'name': '字幕', 'segments': [{
                    'start_us': 100_000, 'duration_us': 800_000, 'text': 'Windows 字幕',
                }]},
            ],
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_legacy_filter_preview_note_defaults_to_false_only_without_filters(self):
        native.verify_native_filter_preview_note({'native_filters': []}, self.plan)

        filtered_plan = json.loads(json.dumps(self.plan))
        filtered_plan['tracks'].append({
            'type': 'filter', 'name': 'Filter', 'segments': [{
                'name': '超清自然', 'start_us': 0, 'duration_us': 1_000_000,
            }],
        })
        with self.assertRaisesRegex(ValueError, 'filter preview note differs'):
            native.verify_native_filter_preview_note({'native_filters': ['超清自然']}, filtered_plan)
        native.verify_native_filter_preview_note({
            'native_filters': ['超清自然'],
            'native_filters_omitted_from_ffmpeg_preview': True,
        }, filtered_plan)

    def test_native_timeline_has_editable_video_audio_and_text_tracks(self):
        fallback = {'source': str(self.font), 'relative': 'Resources/headless-fonts/' + 'c' * 64 + '.ttf',
                    'sha256': 'c' * 64, 'size': 100, 'format': 'ttf'}
        content, registrations = multitrack.build_timeline(
            self.plan, self.assets, self.target, native.blueprint(), {}, fallback)
        self.assertEqual(content['new_version'], '189.0.0')
        self.assertEqual(content['platform']['os'], 'windows')
        self.assertEqual([track['type'] for track in content['tracks']],
                         ['video', 'audio', 'text'])
        self.assertEqual([len(track['segments']) for track in content['tracks']], [1, 1, 1])
        self.assertEqual(len(registrations), 2)
        for bucket in ('videos', 'audios'):
            material = content['materials'][bucket][0]
            resolved = runtime.native_media_path(material['path'], self.target)
            self.assertTrue(resolved.is_relative_to(self.target.resolve()))
        text = content['materials']['texts'][0]
        self.assertEqual(text['font_path'], str(self.target / fallback['relative']))
        self.assertEqual(json.loads(text['content'])['styles'][0]['font']['path'], text['font_path'])

    def test_text_rotation_keyframes_are_preserved_in_native_timeline(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][2]['segments'][0]['keyframes'] = {'rotation': [
            {'at_us': 0, 'value': 0}, {'at_us': 800_000, 'value': 45}]}
        multitrack.validate_features(plan)
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        segment = content['tracks'][2]['segments'][0]
        self.assertEqual(len(segment['common_keyframes']), 1)
        self.assertEqual(segment['common_keyframes'][0]['property_type'], 'KFTypeRotation')
        self.assertEqual(segment['common_keyframes'][0]['keyframe_list'][-1]['values'], [45])

    def test_native_multi_track_rejects_empty_or_malformed_main_video_track(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][0]['segments'] = []
        with self.assertRaisesRegex(ValueError, 'main video track needs at least one segment'):
            multitrack.validate_features(plan)
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][0]['segments'] = [None]
        with self.assertRaisesRegex(ValueError, 'main video segments must be objects'):
            multitrack.validate_features(plan)
        with self.assertRaisesRegex(ValueError, 'plan must be an object'):
            multitrack.validate_features(None)

    def test_main_video_must_be_continuous_from_zero_like_macos(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][0]['segments'][0]['start_us'] = 2
        with self.assertRaisesRegex(ValueError, 'continuous from time zero'):
            multitrack.validate_features(plan)

        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][0]['segments'] = [
            {'source': str(self.video), 'start_us': 0, 'duration_us': 500_000,
             'source_start_us': 0, 'source_duration_us': 500_000},
            {'source': str(self.video), 'start_us': 500_002, 'duration_us': 499_998,
             'source_start_us': 500_000, 'source_duration_us': 499_998},
        ]
        with self.assertRaisesRegex(ValueError, 'continuous from time zero'):
            multitrack.validate_features(plan)

        plan['tracks'][0]['segments'][1]['start_us'] = 500_000
        plan['tracks'][0]['segments'][1]['duration_us'] = 500_000
        plan['tracks'][0]['segments'][1]['source_duration_us'] = 500_000
        multitrack.validate_features(plan)

    def test_native_multi_track_accepts_only_reviewed_windows_mask_bindings(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][0]['segments'][0]['mask'] = {'shape': 'circle'}
        multitrack.validate_features(plan)
        plan['tracks'][0]['segments'][0]['transition_out'] = {
            'name': 'dissolve', 'duration_us': 100_000, 'edge_policy': 'repeat-edge'}
        multitrack.validate_features(plan)

    def _transition_plan(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][0]['segments'] = [
            {'source': str(self.video), 'start_us': 0, 'duration_us': 500_000,
             'source_start_us': 0, 'source_duration_us': 500_000,
             'transition_out': {'name': 'dissolve', 'duration_us': 200_000}},
            {'source': str(self.video), 'start_us': 500_000, 'duration_us': 500_000,
             'source_start_us': 500_000, 'source_duration_us': 500_000},
        ]
        return plan

    def _transition_record(self):
        entry = native_resources._entry('transition/dissolve')
        return {'key': 'transition/dissolve',
                'relative': native_resources.catalog.relative_path(entry),
                'tree_sha256': entry['tree_sha256'], 'files': entry['files'],
                'resource_id': entry['material']['resource_id'],
                'resource_type': entry['material']['type'],
                'capture_profile': runtime.PROFILE,
                'origin': 'windows-11.6-local-cache-byte-match'}

    def test_captured_windows_dissolve_is_an_editable_native_transition(self):
        plan = self._transition_plan()
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        record = self._transition_record()
        segment = content['tracks'][0]['segments'][0]
        material = content['materials']['transitions'][0]
        self.assertIn(material['id'], segment['extra_material_refs'])
        self.assertEqual(material['type'], 'transition')
        self.assertEqual(material['name'], '叠化')
        self.assertEqual(material['resource_id'], '6724845717472416269')
        self.assertEqual(material['duration'], 200_000)
        self.assertEqual(native_resources.verify_bindings(
            content, plan, self.target, [record]), ['transition/dissolve'])

        tampered = json.loads(json.dumps(content))
        tampered['materials']['transitions'][0]['duration'] += 100_000
        with self.assertRaisesRegex(ValueError, 'duration changed'):
            native_resources.verify_bindings(tampered, plan, self.target, [record])

        tampered = json.loads(json.dumps(content))
        tampered['tracks'][0]['segments'][0]['extra_material_refs'].clear()
        with self.assertRaisesRegex(ValueError, 'segment reference changed'):
            native_resources.verify_bindings(tampered, plan, self.target, [record])

    def _effect_plan(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'].append({'type': 'effect', 'name': '原生特效', 'segments': [{
            'start_us': 0, 'duration_us': 1_000_000, 'name': '摇摆',
            'params': {'speed': .8, 'range': .4},
        }]})
        return plan

    def _effect_record(self, name='摇摆'):
        key = 'effect/' + name
        entry = native_resources._entry(key)
        return {'key': key,
                'relative': native_resources.catalog.relative_path(entry),
                'tree_sha256': entry['tree_sha256'], 'files': entry['files'],
                'resource_id': entry['material']['resource_id'],
                'resource_type': entry['material']['type'],
                'capture_profile': runtime.PROFILE}

    def test_captured_native_effect_track_is_constructed_and_verified(self):
        plan = self._effect_plan()
        multitrack.validate_features(plan)
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        effect_track = content['tracks'][-1]
        self.assertEqual(effect_track['type'], 'effect')
        self.assertEqual(effect_track['name'], '原生特效')
        self.assertFalse(effect_track['is_default_name'])
        material = content['materials']['video_effects'][0]
        self.assertEqual(material['name'], '摇摆')
        self.assertEqual(material['resource_id'], '7399494582603468066')
        self.assertEqual({p['name']: p['value'] for p in material['adjust_params']},
                         {'effects_adjust_speed': .8, 'effects_adjust_range': .4})
        self.assertEqual(native_resources.verify_bindings(
            content, plan, self.target, [self._effect_record()]), ['effect/摇摆'])
        self.assertEqual(native_resources.verify_live_bindings(
            content, content, self.target, [self._effect_record()]), ['effect/摇摆'])

    def test_mac_light_shake_name_is_not_aliased_to_a_different_windows_effect(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'].append({'type': 'effect', 'name': '轻微抖动', 'segments': [{
            'start_us': 0, 'duration_us': 1_000_000, 'name': 'light-shake',
        }]})
        with self.assertRaisesRegex(ValueError, 'no reviewed 11.6 capture profile'):
            multitrack.validate_features(plan)

    def test_uncaptured_mac_light_shake_parameters_are_not_mapped_to_swing(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'].append({'type': 'effect', 'name': '轻微抖动', 'segments': [{
            'start_us': 0, 'duration_us': 1_000_000, 'name': 'light-shake',
            'params': {'range': .8, 'speed': .75},
        }]})
        with self.assertRaisesRegex(ValueError, 'no reviewed 11.6 capture profile'):
            multitrack.validate_features(plan)

    def test_native_effect_unknown_resource_parameters_and_duration_are_rejected(self):
        plan = self._effect_plan()
        plan['tracks'][-1]['segments'][0]['name'] = '闪光'
        with self.assertRaisesRegex(ValueError, 'no reviewed 11.6'):
            multitrack.validate_features(plan)
        plan = self._effect_plan()
        plan['tracks'][-1]['segments'][0]['params']['frequency'] = .3
        with self.assertRaisesRegex(ValueError, 'Unsupported Windows native effect parameters'):
            multitrack.validate_features(plan)
        plan = self._effect_plan()
        plan['tracks'][-1]['segments'][0]['duration_us'] = 1_100_000
        with self.assertRaisesRegex(ValueError, 'fit the main video'):
            multitrack.validate_features(plan)

    def test_native_effect_material_tampering_is_rejected(self):
        plan = self._effect_plan()
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        record = self._effect_record()
        content['materials']['video_effects'][0]['adjust_params'][0]['value'] = .3
        with self.assertRaisesRegex(ValueError, 'parameters changed'):
            native_resources.verify_bindings(content, plan, self.target, [record])

    def _filter_plan(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'].append({'type': 'filter', 'name': '原生滤镜', 'segments': [{
            'start_us': 100_000, 'duration_us': 700_000,
            'name': '超清自然', 'intensity': .65,
        }]})
        return plan

    def _filter_record(self):
        entry = native_resources._entry('filter/超清自然')
        return {'key': 'filter/超清自然',
                'relative': native_resources.catalog.relative_path(entry),
                'tree_sha256': entry['tree_sha256'], 'files': entry['files'],
                'resource_id': entry['material']['resource_id'],
                'resource_type': entry['material']['type'],
                'capture_profile': runtime.PROFILE}

    def test_captured_native_filter_track_is_constructed_and_verified(self):
        plan = self._filter_plan()
        multitrack.validate_features(plan)
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        track = content['tracks'][-1]
        self.assertEqual(track['type'], 'filter')
        self.assertEqual(track['name'], '原生滤镜')
        self.assertFalse(track['is_default_name'])
        self.assertEqual(track['segments'][0]['track_render_index'], 3)
        material = content['materials']['effects'][0]
        self.assertEqual(material['name'], '超清自然')
        self.assertEqual(material['resource_id'], '7669119365761010980')
        self.assertEqual(material['type'], 'filter')
        self.assertEqual(material['value'], .65)
        record = self._filter_record()
        self.assertEqual(native_resources.verify_bindings(
            content, plan, self.target, [record]), ['filter/超清自然'])
        self.assertEqual(native_resources.verify_live_bindings(
            content, content, self.target, [record]), ['filter/超清自然'])

    def test_native_filter_rejects_unknown_resources_parameters_and_ranges(self):
        plan = self._filter_plan()
        plan['tracks'][-1]['segments'][0]['name'] = '电影感'
        with self.assertRaisesRegex(ValueError, 'no reviewed 11.6 capture profile'):
            multitrack.validate_features(plan)
        plan = self._filter_plan()
        plan['tracks'][-1]['segments'][0]['params'] = {'amount': .5}
        with self.assertRaisesRegex(ValueError, 'unsupported fields'):
            multitrack.validate_features(plan)
        plan = self._filter_plan()
        plan['tracks'][-1]['segments'][0]['intensity'] = 1.01
        with self.assertRaisesRegex(ValueError, 'Filter intensity'):
            multitrack.validate_features(plan)
        plan = self._filter_plan()
        plan['tracks'][-1]['segments'][0]['duration_us'] = 1_100_000
        with self.assertRaisesRegex(ValueError, 'fit the main video'):
            multitrack.validate_features(plan)

    def test_native_filter_material_tampering_is_rejected(self):
        plan = self._filter_plan()
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        content['materials']['effects'][0]['value'] = .3
        with self.assertRaisesRegex(ValueError, 'intensity changed'):
            native_resources.verify_bindings(content, plan, self.target, [self._filter_record()])

    def _text_effect_plan(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][2]['segments'][0]['text_effect'] = {'name': '综艺-裂缝花字'}
        return plan

    def _text_effect_record(self):
        key = 'text-effect/综艺-裂缝花字'
        entry = native_resources._entry(key)
        return {'key': key, 'relative': native_resources.catalog.relative_path(entry),
                'tree_sha256': entry['tree_sha256'], 'files': entry['files'],
                'resource_id': entry['material']['resource_id'],
                'resource_type': entry['material']['type'],
                'capture_profile': runtime.PROFILE,
                'origin': 'windows-11.6-local-cache-byte-match'}

    def test_captured_windows_text_effect_is_bound_to_editable_text(self):
        plan = self._text_effect_plan()
        multitrack.validate_features(plan)
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        self.assertEqual(plan['tracks'][2]['segments'][0]['text_effect'],
                         {'name': '综艺-裂缝花字'})
        material = next(item for item in content['materials']['effects']
                        if item.get('type') == 'text_effect')
        self.assertEqual(material['name'], '综艺-裂缝花字')
        self.assertEqual(material['resource_id'], '7127838730483748132')
        segment = content['tracks'][2]['segments'][0]
        self.assertIn(material['id'], segment['extra_material_refs'])
        text = next(item for item in content['materials']['texts']
                    if item['id'] == segment['material_id'])
        style = json.loads(text['content'])['styles'][0]
        entry = native_resources._entry('text-effect/综艺-裂缝花字')
        self.assertEqual(style['effectStyle'],
                         {'id': material['resource_id'],
                          'path': native_resources._source_reference_path(entry).as_posix()})
        self.assertEqual(Path(style['effectStyle']['path']).resolve(),
                         native_resources._source(entry))
        self.assertNotEqual(style['effectStyle']['path'], material['path'])
        self.assertNotIn('strokes', style)
        record = self._text_effect_record()
        self.assertEqual(native_resources.verify_bindings(
            content, plan, self.target, [record]), ['text-effect/综艺-裂缝花字'])
        self.assertEqual(native_resources.verify_live_bindings(
            content, content, self.target, [record]), ['text-effect/综艺-裂缝花字'])

    def test_native_resource_tracks_preserve_plan_order_and_render_indices(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][2]['segments'][0]['text_effect'] = {'name': '综艺-裂缝花字'}
        plan['tracks'].insert(1, {'type': 'effect', 'name': '前置特效', 'segments': [{
            'start_us': 0, 'duration_us': 1_000_000, 'name': '摇摆',
        }]})
        plan['tracks'].insert(2, {'type': 'video', 'name': '画中画', 'segments': [{
            'source': str(self.video), 'start_us': 0, 'duration_us': 500_000,
            'source_start_us': 0, 'source_duration_us': 500_000, 'x': .25,
        }]})
        plan['tracks'].append({'type': 'filter', 'name': '后置滤镜', 'segments': [{
            'start_us': 0, 'duration_us': 1_000_000, 'name': '超清自然',
        }]})

        multitrack.validate_features(plan)
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)

        self.assertEqual([track['type'] for track in content['tracks']],
                         ['video', 'effect', 'video', 'audio', 'text', 'filter'])
        self.assertEqual([track['name'] for track in content['tracks']],
                         ['主轨', '前置特效', '画中画', '配音', '字幕', '后置滤镜'])
        for index, track in enumerate(content['tracks']):
            self.assertTrue(all(segment['track_render_index'] == index
                                for segment in track['segments']))
        self.assertEqual(content['tracks'][2]['segments'][0]['render_index'], 2)
        self.assertEqual(content['tracks'][4]['segments'][0]['render_index'], 14004)
        self.assertEqual(content['tracks'][1]['segments'][0]['render_index'], 11000)
        text_segment = content['tracks'][4]['segments'][0]
        text_effect = next(item for item in content['materials']['effects']
                           if item.get('type') == 'text_effect')
        self.assertIn(text_effect['id'], text_segment['extra_material_refs'])

    def test_text_effect_build_keeps_the_user_data_cache_path_spelling(self):
        plan = self._text_effect_plan()
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        entry = native_resources._entry('text-effect/综艺-裂缝花字')
        reference_path = native_resources._source_reference_path(entry)
        cache_path = native_resources._source(entry)
        self.assertEqual(reference_path,
                         runtime.USER_DATA_ROOT / 'Cache' / 'artistEffect'
                         / '7127838730483748132' / '1382f710eba23ce5baa7ca98741f4581')
        self.assertEqual(reference_path.resolve(), cache_path)
        text = next(item for item in content['materials']['texts']
                    if item.get('type') == 'text')
        built_style = json.loads(text['content'])['styles'][0]['effectStyle']
        self.assertEqual(built_style['path'], reference_path.as_posix())

        physical_path = cache_path.as_posix()
        if physical_path.casefold() != reference_path.as_posix().casefold():
            content_with_physical_path = json.loads(json.dumps(content))
            physical_text = next(item for item in content_with_physical_path['materials']['texts']
                                 if item.get('type') == 'text')
            physical_style = json.loads(physical_text['content'])
            physical_style['styles'][0]['effectStyle']['path'] = physical_path
            physical_text['content'] = json.dumps(
                physical_style, ensure_ascii=False, separators=(',', ':'))
            with self.assertRaisesRegex(ValueError, 'style effect binding changed'):
                native_resources.verify_bindings(
                    content_with_physical_path, plan, self.target, [self._text_effect_record()])

    def test_text_effect_save_normalizes_only_observed_exact_duplicates_and_cache_paths(self):
        plan = self._text_effect_plan()
        expected, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        actual = json.loads(json.dumps(expected))
        record = self._text_effect_record()
        material = next(item for item in actual['materials']['effects']
                        if item.get('type') == 'text_effect')
        material_id = material['id']
        entry = native_resources._entry(record['key'])
        cache_path = str(native_resources._source_reference_path(entry).as_posix())
        material['path'] = cache_path
        actual['materials']['effects'].append(json.loads(json.dumps(material)))
        segment = actual['tracks'][2]['segments'][0]
        segment['extra_material_refs'].append(material_id)
        text = next(item for item in actual['materials']['texts']
                    if item['id'] == segment['material_id'])
        content = json.loads(text['content'])
        content['styles'][0]['effectStyle']['path'] = cache_path
        text['content'] = json.dumps(content, ensure_ascii=False, separators=(',', ':'))

        changes = native_resources.normalize_saved_timeline(
            expected, actual, self.target, [record])
        self.assertEqual(len(actual['materials']['effects']), 1)
        self.assertEqual(segment['extra_material_refs'].count(material_id), 1)
        self.assertIn({'material_id': material_id,
                       'normalization': 'duplicate_text_effect_material'}, changes)
        self.assertIn('text-effect/综艺-裂缝花字', native_resources.verify_live_bindings(
            actual, expected, self.target, [record]))

    def test_text_effect_save_accepts_draft_style_path_with_cached_material(self):
        plan = self._text_effect_plan()
        expected, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        actual = json.loads(json.dumps(expected))
        record = self._text_effect_record()
        cache_path = native_resources._source_reference_path(
            native_resources._entry(record['key'])).as_posix()
        material = next(item for item in actual['materials']['effects']
                        if item.get('type') == 'text_effect')
        material['path'] = cache_path
        actual['materials']['effects'].append(json.loads(json.dumps(material)))
        segment = actual['tracks'][2]['segments'][0]
        segment['extra_material_refs'].append(material['id'])
        text = next(item for item in actual['materials']['texts']
                    if item['id'] == segment['material_id'])
        content = json.loads(text['content'])
        draft_resource = (self.target / record['relative']).resolve()
        content['styles'][0]['effectStyle']['path'] = str(draft_resource)
        text['content'] = json.dumps(content, ensure_ascii=False, separators=(',', ':'))

        changes = native_resources.normalize_saved_timeline(
            expected, actual, self.target, [record])
        self.assertTrue(any(item.get('location') == 'native-cache'
                            for item in changes))
        style = json.loads(next(item for item in actual['materials']['texts']
                                if item['id'] == segment['material_id']
                                )['content'])['styles'][0]['effectStyle']
        self.assertEqual(Path(style['path']).resolve(), draft_resource)
        native_resources.verify_live_bindings(actual, expected, self.target, [record])

    def test_text_effect_save_rejects_unreviewed_style_path(self):
        plan = self._text_effect_plan()
        expected, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        actual = json.loads(json.dumps(expected))
        record = self._text_effect_record()
        text = actual['materials']['texts'][0]
        content = json.loads(text['content'])
        content['styles'][0]['effectStyle']['path'] = str(self.root / 'unreviewed-resource')
        text['content'] = json.dumps(content, ensure_ascii=False, separators=(',', ':'))
        with self.assertRaisesRegex(ValueError, 'style effect identity or path changed'):
            native_resources.normalize_saved_timeline(
                expected, actual, self.target, [record])

    def test_text_effect_duplicate_material_must_be_identical_and_reference_adjacent(self):
        plan = self._text_effect_plan()
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        material = next(item for item in content['materials']['effects']
                        if item.get('type') == 'text_effect')
        content['materials']['effects'].append({**material, 'value': .5})
        with self.assertRaisesRegex(ValueError, 'contents differ'):
            native_resources.normalize_duplicate_text_effect_materials(
                content, {material['id']})

        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        material = next(item for item in content['materials']['effects']
                        if item.get('type') == 'text_effect')
        segment = content['tracks'][2]['segments'][0]
        segment['extra_material_refs'].extend(['other-ref', material['id']])
        with self.assertRaisesRegex(ValueError, 'not adjacent'):
            native_resources.normalize_duplicate_text_effect_materials(
                content, {material['id']})

    def test_saved_native_filter_cache_rewrite_is_hash_verified(self):
        plan = self._filter_plan()
        plan['tracks'][-1]['segments'][0]['start_us'] = 0
        expected, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        actual = json.loads(json.dumps(expected))
        actual['tracks'][-1]['segments'][0]['target_timerange'].pop('start')
        actual['materials']['effects'][0]['path'] = str(
            native_resources._source(native_resources._entry('filter/超清自然')))
        changes = native_resources.normalize_saved_timeline(
            expected, actual, self.target, [self._filter_record()])
        self.assertIn('filter/save-normalization', [item['key'] for item in changes])
        self.assertIn('filter/超清自然', [item['key'] for item in changes])
        self.assertEqual(native_resources.verify_live_bindings(
            actual, expected, self.target, [self._filter_record()]), ['filter/超清自然'])

    def test_saved_native_filter_rejects_nonzero_default_omission(self):
        plan = self._filter_plan()
        expected, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        actual = json.loads(json.dumps(expected))
        actual['tracks'][-1]['segments'][0]['target_timerange'].pop('start')
        with self.assertRaisesRegex(ValueError, 'nondefault filter start'):
            native_resources.normalize_saved_timeline(
                expected, actual, self.target, [self._filter_record()])

    def _saved_mask_fixture(self):
        entry = native_resources._entry('mask/circle')
        relative = 'Resources/headless-native/mask-circle'
        mask_id = 'mask-material'
        segment_id = 'video-segment'
        ref_ids = ['speed-ref', 'placeholder-ref', 'canvas-ref', 'sound-ref',
                   'color-ref', 'vocal-ref', mask_id]
        mask = {
            'id': mask_id,
            'resource_id': entry['material']['resource_id'],
            'resource_type': entry['material']['resource_type'],
            'path': str(self.target / relative),
            'config': {'width': .7, 'height': .6, 'feather': .1},
        }
        expected = {
            'materials': {'common_mask': [mask]},
            'tracks': [{'segments': [{
                'id': segment_id,
                'enable_video_mask': True,
                'extra_material_refs': ref_ids,
            }]}],
        }
        actual = json.loads(json.dumps(expected))
        actual_segment = actual['tracks'][0]['segments'][0]
        actual_segment.pop('enable_video_mask')
        actual_segment['extra_material_refs'] = [*ref_ids[:2], mask_id, *ref_ids[2:-1]]
        record = {
            'key': 'mask/circle',
            'relative': relative,
            'resource_id': mask['resource_id'],
            'resource_type': mask['resource_type'],
        }
        return expected, actual, [record], mask_id

    def test_windows_mask_save_defaults_and_observed_reference_reorder(self):
        expected, actual, records, mask_id = self._saved_mask_fixture()
        changes = native_resources.normalize_saved_timeline(
            expected, actual, self.target, records)
        expected_segment = expected['tracks'][0]['segments'][0]
        self.assertNotIn('enable_video_mask', expected_segment)
        self.assertEqual(expected_segment['extra_material_refs'],
                         actual['tracks'][0]['segments'][0]['extra_material_refs'])
        self.assertEqual(expected_segment['extra_material_refs'][2], mask_id)
        self.assertIn({'segment_id': 'video-segment', 'key': 'mask/save-normalization',
                       'observed': ['enable_video_mask=true',
                                    'mask_reference_to_index_2']}, changes)
        native_resources.verify_live_bindings(actual, expected, self.target, records)

    def test_windows_mask_save_rejects_non_mask_reference_reordering(self):
        expected, actual, records, _ = self._saved_mask_fixture()
        actual['tracks'][0]['segments'][0]['extra_material_refs'][0:2] = ['placeholder-ref', 'speed-ref']
        with self.assertRaisesRegex(ValueError, 'non-mask references'):
            native_resources.normalize_saved_timeline(expected, actual, self.target, records)

    def test_windows_mask_save_rejects_mask_position_other_than_observed_index(self):
        expected, actual, records, mask_id = self._saved_mask_fixture()
        refs = actual['tracks'][0]['segments'][0]['extra_material_refs']
        refs[2], refs[3] = refs[3], refs[2]
        self.assertEqual(refs[3], mask_id)
        with self.assertRaisesRegex(ValueError, 'mask reference position'):
            native_resources.normalize_saved_timeline(expected, actual, self.target, records)

    def test_windows_mask_enabled_false_is_not_normalized(self):
        expected, actual, records, _ = self._saved_mask_fixture()
        actual['tracks'][0]['segments'][0]['enable_video_mask'] = False
        native_resources.normalize_saved_timeline(expected, actual, self.target, records)
        self.assertIs(expected['tracks'][0]['segments'][0]['enable_video_mask'], True)
        self.assertIs(actual['tracks'][0]['segments'][0]['enable_video_mask'], False)

    def _saved_transition_fixture(self):
        entry = native_resources._entry('transition/dissolve')
        relative = 'Resources/headless-native/transition-dissolve'
        transition_id = 'transition-material'
        segment_id = 'video-segment'
        ref_ids = ['speed-ref', 'placeholder-ref', 'canvas-ref', 'sound-ref',
                   'color-ref', 'vocal-ref', transition_id]
        material = dict(entry['material'])
        material.update(id=transition_id, path=str(self.target / relative))
        expected = {
            'materials': {'transitions': [material]},
            'tracks': [{'segments': [{
                'id': segment_id,
                'extra_material_refs': ref_ids,
            }]}],
        }
        actual = json.loads(json.dumps(expected))
        actual['tracks'][0]['segments'][0]['extra_material_refs'] = [
            *ref_ids[:2], transition_id, *ref_ids[2:-1]]
        record = {
            'key': 'transition/dissolve',
            'relative': relative,
            'resource_id': material['resource_id'],
            'resource_type': native_resources._resource_type(entry),
        }
        return expected, actual, [record], transition_id

    def test_windows_transition_save_normalizes_only_observed_reference_reorder(self):
        expected, actual, records, transition_id = self._saved_transition_fixture()
        changes = native_resources.normalize_saved_timeline(
            expected, actual, self.target, records)
        refs = expected['tracks'][0]['segments'][0]['extra_material_refs']
        self.assertEqual(refs, actual['tracks'][0]['segments'][0]['extra_material_refs'])
        self.assertEqual(refs[2], transition_id)
        self.assertIn({'segment_id': 'video-segment',
                       'key': 'transition/save-normalization',
                       'observed': ['transition_reference_to_index_2']}, changes)
        self.assertEqual(native_resources.verify_live_bindings(
            actual, expected, self.target, records), ['transition/dissolve'])

    def test_windows_transition_save_rejects_other_reference_reordering(self):
        expected, actual, records, _ = self._saved_transition_fixture()
        actual['tracks'][0]['segments'][0]['extra_material_refs'][0:2] = [
            'placeholder-ref', 'speed-ref']
        with self.assertRaisesRegex(ValueError, 'non-transition references'):
            native_resources.normalize_saved_timeline(
                expected, actual, self.target, records)

    def test_windows_transition_save_rejects_unobserved_transition_position(self):
        expected, actual, records, transition_id = self._saved_transition_fixture()
        refs = actual['tracks'][0]['segments'][0]['extra_material_refs']
        refs[2], refs[3] = refs[3], refs[2]
        self.assertEqual(refs[3], transition_id)
        with self.assertRaisesRegex(ValueError, 'transition reference position'):
            native_resources.normalize_saved_timeline(
                expected, actual, self.target, records)

    @unittest.skipUnless(os.name == 'nt', 'Windows resource capture profile')
    def test_native_mask_material_and_local_package_are_verified(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][0]['segments'][0]['mask'] = {
            'shape': 'circle', 'width': .7, 'height': .6, 'feather': .1}
        draft = self.root / 'draft'
        draft.mkdir()
        records = native_resources.prepare(plan, draft)
        content, _ = multitrack.build_timeline(
            plan, self.assets, self.target, native.blueprint(), {}, None)
        verified = native_resources.verify_files(records, draft, plan)
        self.assertTrue(verified)
        self.assertEqual(native_resources.verify_bindings(
            content, plan, self.target, records), ['mask/circle'])
        mask = content['materials']['common_mask'][0]
        self.assertEqual(mask['resource_id'], records[0]['resource_id'])
        self.assertEqual(mask['config']['feather'], .1)
        first = draft / records[0]['relative'] / next(iter(records[0]['files']))
        first.write_bytes(first.read_bytes() + b'changed')
        with self.assertRaisesRegex(ValueError, 'package changed'):
            native_resources.verify_files(records, draft, plan)

    def test_native_multi_track_rejects_unknown_windows_mask_and_text_effect(self):
        plan = json.loads(json.dumps(self.plan))
        plan['tracks'][0]['segments'][0]['mask'] = {'shape': 'polygon'}
        with self.assertRaisesRegex(ValueError, 'Unsupported geometric mask shape'):
            multitrack.validate_features(plan)
        plan['tracks'][0]['segments'][0].pop('mask')
        plan['tracks'][2]['segments'][0]['text_effect'] = {'name': 'orange-outline'}
        with self.assertRaisesRegex(ValueError, 'Windows native text effect'):
            multitrack.validate_features(plan)

    def test_native_multi_track_without_text_has_no_phantom_font_dependency(self):
        self.assertEqual(multitrack.material_dependencies(
            {'tracks': [], 'materials': {}}, {}, {}, None, self.target), [])

    def test_asset_manifest_checks_hash_size_and_path_coverage(self):
        asset = {'relative': 'Resources/headless-media/media.mp4',
                 'sha256': 'a' * 64, 'size': 4}
        destination = self.root / asset['relative']
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b'data')
        asset['sha256'] = runtime.digest(destination)
        self.assertEqual(multitrack.verify_asset_manifest(self.root, [asset]),
                         {asset['relative']: asset['sha256']})
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            multitrack.verify_asset_manifest(self.root, [asset, asset])
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            multitrack.verify_asset_manifest(self.root, [{**asset, 'relative': '../media.mp4'}])


@unittest.skipUnless(os.name == 'nt' and shutil.which('ffmpeg') and shutil.which('ffprobe'),
                     'Windows Jianying and FFmpeg build tools are required')
class WindowsNativeMultiTrackBuildSmokeTests(unittest.TestCase):
    def test_offline_build_keeps_media_on_distinct_native_tracks(self):
        try:
            runtime.doctor()
        except (OSError, ValueError) as error:
            self.skipTest('Pinned Jianying runtime is unavailable: ' + str(error))
        with tempfile.TemporaryDirectory(prefix='windows-native-build-smoke-',
                                         dir=ROOT / 'work') as temp:
            root = Path(temp)
            audio = root / 'sample.wav'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'sine=frequency=880:duration=1', '-y', str(audio)],
                           check=True, capture_output=True)
            plan = {'schema': 'jy14-headless-plan/v1',
                    'name': 'Windows-Multitrack-' + uuid.uuid4().hex[:8],
                    'canvas': {'width': 1280, 'height': 720, 'fps': 30},
                    'tracks': [
                        {'type': 'video', 'name': 'Main', 'segments': [{
                            'source': str(ROOT / 'docs/media/hypit-original-preview.mp4'),
                            'start_us': 0, 'duration_us': 1_000_000,
                            'source_start_us': 0, 'source_duration_us': 1_000_000,
                        }]},
                        {'type': 'audio', 'name': 'Voice', 'segments': [{
                            'source': str(audio), 'start_us': 0, 'duration_us': 1_000_000,
                            'source_start_us': 0, 'source_duration_us': 1_000_000,
                        }]},
                        {'type': 'text', 'name': 'Caption', 'segments': [{
                            'start_us': 0, 'duration_us': 1_000_000, 'text': 'Windows native subtitle',
                        }]},
                        {'type': 'effect', 'name': 'Native effect', 'segments': [{
                            'start_us': 0, 'duration_us': 1_000_000, 'name': '摇摆',
                            'params': {'speed': .5, 'range': .5},
                        }]},
                        {'type': 'filter', 'name': 'Native filter', 'segments': [{
                            'start_us': 0, 'duration_us': 1_000_000, 'name': '超清自然',
                            'intensity': 1.0,
                        }]},
                    ]}
            plan_path = root / 'plan.json'
            plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')
            build = root / 'build'
            result = native.build(plan_path, build, backend='native-multitrack')
            _, record, content = native.verify_build(build)
            self.assertEqual(result['status'], 'built')
            self.assertEqual(record['native_backend'], 'native-multitrack')
            self.assertEqual([track['type'] for track in content['tracks']],
                             ['video', 'audio', 'text', 'effect', 'filter'])
            self.assertEqual(record['native_effects'], ['摇摆'])
            self.assertTrue(record['native_effects_omitted_from_ffmpeg_preview'])
            self.assertEqual(record['native_filters'], ['超清自然'])
            self.assertTrue(record['native_filters_omitted_from_ffmpeg_preview'])
            self.assertEqual({item['key'] for item in record['native_resources']},
                             {'effect/摇摆', 'filter/超清自然'})
            self.assertFalse((build / 'draft/Resources/flat-render.mp4').exists())
            self.assertTrue(record['full_decode_passed'])


if __name__ == '__main__':
    unittest.main()
