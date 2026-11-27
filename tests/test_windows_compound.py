"""Windows 11.6 compound wrapper, sidecar, and path round-trip tests."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import native_edit
import windows_compound as compound
import windows_edit
import windows_native_draft as native
import windows_runtime as runtime


class WindowsCompoundTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='windows-compound-')
        self.root = Path(self.temp.name)
        self.target = self.root / 'Live Draft'
        self.folder = self.root / 'Build' / 'draft'
        self.folder.mkdir(parents=True)
        (self.folder / 'draft_cover.jpg').write_bytes(b'cover-fixture')
        self.media = self.root / 'source.mp4'
        self.media.write_bytes(b'media-fixture')
        self.plan = {
            'schema': 'jy14-headless-plan/v1', 'name': 'Windows Compound Fixture',
            'canvas': {'width': 1280, 'height': 720, 'fps': 30},
            'tracks': [{'type': 'video', 'name': 'Main', 'segments': [{
                'source': str(self.media), 'start_us': 0, 'duration_us': 1_000_000,
                'source_start_us': 0, 'source_duration_us': 1_000_000,
            }]}],
        }
        self.assets = {str(self.media.resolve()): {
            'source': str(self.media), 'sha256': 'a' * 64, 'size': self.media.stat().st_size,
            'duration_us': 1_000_000, 'decoded_duration_us': 1_000_000,
            'kind': 'video', 'media_type': 'video',
            'local_id': '11111111-1111-4111-8111-111111111111',
            'relative': 'Resources/headless-media/' + 'a' * 64 + '.mp4',
            'width': 1280, 'height': 720, 'has_audio': False,
        }}

    def tearDown(self):
        self.temp.cleanup()

    def test_windows_compound_build_and_sidecars_round_trip(self):
        content, _ = windows_multitrack_build(self.plan, self.assets, self.target)
        with windows_edit._windows_shared_runtime():
            event = compound.wrap_all(content, 'Nested Windows Clip', self.target)
            compound.validate(content, native_edit.basic_validation)

            def write_owned(path, payload):
                path = Path(path)
                path.parent.mkdir(parents=True, exist_ok=True)
                data = payload if isinstance(payload, bytes) else runtime.packed(payload)
                path.write_bytes(data)

            written = compound.write_sidecars(content, self.target, self.folder,
                                               self.root / 'Source', write_owned,
                                               native_edit.rebase)
            verified = compound.check_sidecars(content, self.target, self.folder,
                                               native_edit.preserved)

        self.assertEqual(event['op'], 'create_compound')
        self.assertEqual(written, [event['created_timeline_id']])
        self.assertEqual(len(verified), 1)
        paths = verified[0]['files']
        sidecar = self.folder / paths['draft_file_path']
        self.assertEqual(sidecar.read_bytes()[:1], b'{')
        wrapper = json.loads(sidecar.read_text(encoding='utf-8'))
        owner = wrapper['materials']['drafts'][0]
        self.assertEqual(owner['draft']['id'], event['created_timeline_id'])
        self.assertTrue(Path(owner['draft_file_path']).is_absolute())
        self.assertTrue((sidecar.parent / 'sub_draft_config.json').is_file())

        child_id = owner['draft']['id']
        token = (runtime.DRAFT_PATH_PREFIX
                 + '01234567-89ab-cdef-0123-456789abcdef_##\\')
        for key, filename in compound.shared.SIDECARS.items():
            relative = Path(owner[key]).relative_to(self.target).as_posix()
            owner[key] = token + relative.replace('/', '\\')
        with windows_edit._windows_shared_runtime():
            saved_paths = compound.paths(owner, self.target)
            self.assertEqual(saved_paths['draft_file_path'],
                             (self.target / 'subdraft' / child_id / 'draft_content.json').resolve())
            self.assertEqual(compound.check_sidecars(content, self.target, self.folder,
                                                     native_edit.preserved), verified)

    def test_compound_path_normalization_matches_saved_backslash_placeholder(self):
        child_id = '11111111-1111-4111-8111-111111111111'
        target_path = self.target / 'subdraft' / child_id / 'sub_draft_config.json'
        expected = {'draft_config_path': str(target_path)}
        actual = {'draft_config_path': (
            runtime.DRAFT_PATH_PREFIX
            + '01234567-89ab-cdef-0123-456789abcdef_##\\subdraft\\'
            + child_id + '\\sub_draft_config.json')}
        with windows_edit._windows_shared_runtime():
            self.assertEqual(compound.normalize_paths(expected, self.target),
                             compound.normalize_paths(actual, self.target))

    def test_windows_native_save_wrapper_defaults_and_reordered_refs_compare(self):
        import windows_multitrack

        expected, _ = windows_multitrack.build_timeline(self.plan, self.assets,
                                                        self.target, native.blueprint(), {}, None)
        compound.wrap_all(expected, 'Native Compound', self.target)
        actual = deepcopy(expected)
        owner = actual['materials']['drafts'][0]
        segment = actual['tracks'][0]['segments'][0]
        video = next(item for item in actual['materials']['videos']
                     if item['id'] == segment['material_id'])

        refs = segment['extra_material_refs']
        segment['extra_material_refs'] = [owner['id']] + list(reversed(
            [ref for ref in refs if ref != owner['id']]))
        for key in ('enable_adjust', 'enable_color_curves', 'enable_color_wheels',
                    'enable_hsl_curves', 'enable_lut', 'enable_video_mask', 'visible',
                    'last_nonzero_volume'):
            segment.pop(key, None)
        segment['clip'].pop('alpha', None)
        segment['uniform_scale'] = {}
        segment['hdr_settings'].pop('intensity', None)
        segment['hdr_settings'].pop('nits', None)
        video.update(crop={})
        for key in ('crop_ratio', 'crop_scale', 'live_photo_timestamp', 'aigc_type', 'picture_from'):
            video.pop(key, None)

        bucket_ids = {bucket: {ref for ref in refs
                               if next((row for row in expected['materials'].get(bucket, [])
                                        if row['id'] == ref), None)}
                      for bucket in ('canvases', 'material_colors', 'placeholder_infos',
                                     'sound_channel_mappings', 'speeds', 'vocal_separations')}
        for bucket, ids in bucket_ids.items():
            for item in actual['materials'][bucket]:
                if item['id'] not in ids:
                    continue
                if bucket == 'sound_channel_mappings':
                    item_id = item['id']
                    item.clear()
                    item.update(id=item_id, type='none')
                elif bucket in {'canvases', 'placeholder_infos', 'speeds', 'vocal_separations'}:
                    item_keys = {'id', 'type'}
                    if bucket == 'placeholder_infos':
                        item_keys.add('meta_type')
                    for key in list(item):
                        if key not in item_keys:
                            item.pop(key)
                    if bucket == 'placeholder_infos':
                        item['meta_type'] = 'none'
                else:
                    item_id = item['id']
                    item.clear()
                    item['id'] = item_id

        with windows_edit._windows_shared_runtime():
            left, right, rows = windows_edit.normalize_saved_compound_wrappers(expected, actual)
            native_edit.compare_saved_timeline(
                compound.normalize_paths(left, self.target),
                compound.normalize_paths(right, self.target), runtime.PROFILE)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]['default_refs_reordered'])

        bad = deepcopy(actual)
        bad_video = next(item for item in bad['materials']['videos']
                         if item['id'] == segment['material_id'])
        bad_video.pop('material_name', None)
        with windows_edit._windows_shared_runtime():
            left, right, _ = windows_edit.normalize_saved_compound_wrappers(expected, bad)
            with self.assertRaisesRegex(ValueError, 'Preserved field disappeared'):
                native_edit.compare_saved_timeline(
                    compound.normalize_paths(left, self.target),
                    compound.normalize_paths(right, self.target), runtime.PROFILE)

    def test_zero_duration_exception_requires_observed_windows_wrapper_shape(self):
        malformed = {'id': 'wrapper', 'duration': 0,
                     'canvas_config': {'width': 1, 'height': 1},
                     'materials': {'drafts': []},
                     'tracks': [{'type': 'video', 'segments': [{}]}]}
        with self.assertRaisesRegex(ValueError, 'duration does not match'):
            compound.validate(malformed, lambda _: 2)

    def test_verified_windows_profile_allows_compound_registration(self):
        content, _ = windows_multitrack_build(self.plan, self.assets, self.target)
        compound.wrap_all(content, 'Registered Compound', self.target)
        with windows_edit._windows_shared_runtime():
            compound.require_publishable(content)


def windows_multitrack_build(plan, assets, target):
    import windows_multitrack

    return windows_multitrack.build_timeline(
        plan, assets, target, native.blueprint(), {}, None)


if __name__ == '__main__':
    unittest.main()
