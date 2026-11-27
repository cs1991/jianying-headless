"""Offline checks for the Windows existing-draft copy editor."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import native_edit as shared
import jy14_headless as native_builder
import windows_edit as edit
import native_fonts
import windows_runtime as runtime


class WindowsEditAdapterTests(unittest.TestCase):
    def test_placeholder_media_paths_resolve_inside_target(self):
        with tempfile.TemporaryDirectory(prefix='windows-edit-path-') as temp:
            target = Path(temp) / 'Draft'
            value = edit.WINDOWS_PLACEHOLDER + '11111111-1111-4111-8111-111111111111_##/Resources/a.mp4'
            self.assertEqual(edit.windows_media_path(value, target),
                             (target / 'Resources' / 'a.mp4').resolve())
            native_separators = value.replace('_##/', '_##\\').replace('/', '\\')
            self.assertEqual(edit.windows_media_path(native_separators, target),
                             (target / 'Resources' / 'a.mp4').resolve())
            with self.assertRaisesRegex(ValueError, 'Unsafe'):
                edit.windows_media_path(value.replace('Resources/a.mp4', '../outside.mp4'), target)

    def test_shared_runtime_binding_is_scoped_and_restored(self):
        original = {name: getattr(shared.j, name)
                    for name in ('nd', 'native_media_path', 'probe', 'library_record')}
        original_font_resolver = native_builder.native_media_path
        with edit._windows_shared_runtime():
            self.assertIs(shared.j.nd, runtime)
            self.assertIs(shared.j.native_media_path, edit.windows_media_path)
            self.assertIs(shared.j.probe, edit.probe_media)
            self.assertIs(shared.j.library_record, edit.library_record)
            self.assertIs(native_builder.native_media_path, edit.windows_media_path)
        for name, value in original.items():
            self.assertIs(getattr(shared.j, name), value)
        self.assertIs(native_builder.native_media_path, original_font_resolver)

    def test_font_rebase_resolves_windows_placeholder_inside_private_copy(self):
        with tempfile.TemporaryDirectory(prefix='windows-edit-font-path-') as temp:
            root = Path(temp)
            source = root / 'source'
            target = root / 'target'
            font_path = source / 'Resources' / 'Fonts' / 'local.ttf'
            font_path.parent.mkdir(parents=True)
            font_path.write_bytes(b'font fixture')
            placeholder = (edit.WINDOWS_PLACEHOLDER
                           + '11111111-1111-4111-8111-111111111111_##/Resources/Fonts/local.ttf')
            timeline = {'id': '22222222-2222-4222-8222-222222222222',
                        'materials': {'texts': [{
                            'font_path': placeholder,
                            'content': json.dumps({'styles': [{'font': {'path': placeholder}}]}),
                        }]}, 'tracks': []}
            with edit._windows_shared_runtime():
                native_fonts.rebase_existing(timeline, source.resolve(strict=True), target)
            material = timeline['materials']['texts'][0]
            self.assertEqual(material['font_path'], str(target / 'Resources/Fonts/local.ttf'))
            self.assertEqual(json.loads(material['content'])['styles'][0]['font']['path'],
                             material['font_path'])

    def test_inspect_runs_with_windows_runtime_bindings(self):
        observed = {}

        def inspect_draft(source, output):
            observed['runtime'] = shared.j.nd
            observed['media_path'] = shared.j.native_media_path
            observed['probe'] = shared.j.probe
            observed['library_record'] = shared.j.library_record
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Path(output).write_text(json.dumps({
                'schema': 'jy14-windows-draft-inspection/v1',
                'draft': {'path': str(source), 'id': 'draft-id'},
                'source_files': {'draft_content.json': {'sha256': 'a' * 64}},
            }), encoding='utf-8')
            return {'status': 'inspected'}

        original = {name: getattr(shared.j, name)
                    for name in ('nd', 'native_media_path', 'probe', 'library_record')}
        with patch.object(native := edit.native, 'inspect_draft', side_effect=inspect_draft):
            result = edit.inspect('C:/drafts/source', 'C:/work/inspection.json')
        self.assertEqual(result['edit_backend'], 'windows-native-copy')
        self.assertFalse(result['source_written'])
        self.assertIs(observed['runtime'], runtime)
        self.assertIs(observed['media_path'], edit.windows_media_path)
        self.assertIs(observed['probe'], edit.probe_media)
        self.assertIs(observed['library_record'], edit.library_record)
        for name, value in original.items():
            self.assertIs(getattr(shared.j, name), value)

    def test_inspect_emits_edit_plan_preconditions_from_ciphertext_manifest(self):
        with tempfile.TemporaryDirectory(prefix='windows-edit-inspect-contract-') as temp:
            output = Path(temp) / 'inspection.json'
            report = {
                'schema': 'jy14-windows-draft-inspection/v1',
                'draft': {'path': 'C:/Jianying/Draft', 'id': 'draft-id'},
                'source_files': {'draft_content.json': {'sha256': 'a' * 64}},
            }

            def inspect_draft(source, destination):
                Path(destination).write_text(json.dumps(report), encoding='utf-8')
                return {'status': 'inspected', 'inspection': str(destination),
                        'source_written': False}

            with patch.object(edit.native, 'inspect_draft', side_effect=inspect_draft):
                result = edit.inspect('C:/Jianying/Draft', output)
            expected = {'draft_path': 'C:/Jianying/Draft', 'draft_id': 'draft-id',
                        'timeline_sha256': 'a' * 64}
            self.assertEqual(result['edit_plan_source'], expected)
            self.assertEqual(json.loads(output.read_text(encoding='utf-8'))['edit_plan_source'], expected)

    def test_media_library_record_delegates_to_original_builder_once(self):
        asset = {'source': 'C:/media/replace.mp4', 'relative': 'Resources/replaced.mp4',
                 'kind': 'video', 'media_type': 'video', 'duration_us': 2_000_000,
                 'local_id': '11111111-1111-4111-8111-111111111111',
                 'width': 1280, 'height': 720}
        result = edit.library_record(asset, Path('C:/drafts/Copy'), 2_000_000)
        self.assertEqual(result['id'], asset['local_id'])
        self.assertEqual(result['duration'], asset['duration_us'])
        self.assertEqual(result['file_Path'].replace('\\', '/'),
                         'C:/drafts/Copy/Resources/replaced.mp4')

    def test_replacement_updates_local_key_value_registration(self):
        with tempfile.TemporaryDirectory(prefix='windows-edit-key-value-') as temp:
            folder = Path(temp)
            path = folder / 'key_value.json'
            path.write_text(json.dumps({'keep': {'value': 1}}), encoding='utf-8')
            segment_id = '22222222-2222-4222-8222-222222222222'
            material_id = '33333333-3333-4333-8333-333333333333'
            local_id = '44444444-4444-4444-8444-444444444444'
            timeline = {'id': '55555555-5555-4555-8555-555555555555',
                        'tracks': [{'segments': [{'id': segment_id, 'material_id': material_id}]}],
                        'materials': {'videos': [{'id': material_id, 'local_material_id': local_id}]}}
            asset = {'local_id': local_id, 'sha256': 'a' * 64,
                     'source': str(folder / 'replacement.mp4')}
            registration = {'segmentId': '', 'materialId': '', 'materialName': '', 'rank': ''}
            with patch.object(shared.j, 'blueprint', return_value={'local_registration': registration}):
                edit._update_key_value(folder, timeline, [], [asset], folder, folder / 'copy')
            result = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(result['keep'], {'value': 1})
            self.assertEqual(result[segment_id], {
                'segmentId': segment_id, 'materialId': 'a' * 32,
                'materialName': 'replacement.mp4', 'rank': '1'})

    def test_timeline_mirrors_and_existing_backup_are_updated_together(self):
        with tempfile.TemporaryDirectory(prefix='windows-edit-mirrors-') as temp:
            folder = Path(temp)
            nested = folder / 'Timelines' / 'timeline-id'
            nested.mkdir(parents=True)
            for name in ('draft_content.json', 'template-2.tmp', 'draft_content.json.bak'):
                (folder / name).write_bytes(b'old')
            for name in ('draft_content.json', 'template-2.tmp', 'draft_content.json.bak'):
                (nested / name).write_bytes(b'old')
            edit._write_timeline_mirrors(folder, 'timeline-id', b'new')
            for path in (folder / 'draft_content.json', folder / 'template-2.tmp',
                         folder / 'draft_content.json.bak', nested / 'draft_content.json',
                         nested / 'template-2.tmp', nested / 'draft_content.json.bak'):
                self.assertEqual(path.read_bytes(), b'new')


if __name__ == '__main__':
    unittest.main()
