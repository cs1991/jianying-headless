"""Build, verify and register an isolated Windows native-draft edit copy."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
from functools import wraps
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import time
import uuid

import ffmpeg_tools
import jy14_headless as native_builder
import native_edit as shared
import windows_compound as compound
import native_fonts as fonts
import runtime_profiles
import windows_native_draft as native
import windows_native_resources
import windows_portable as portable
import windows_runtime as runtime

SCHEMA = 'jy14-windows-edit-build/v1'
PLAN_SCHEMA = 'jy14-edit-plan/v1'
WINDOWS_PLACEHOLDER = '##_draftpath_placeholder_'

# The shared operation layer is data-oriented. Bind its filesystem/runtime calls
# to the reviewed Windows adapter while keeping the macOS entrypoint unchanged.
_ORIGINAL_LIBRARY_RECORD = shared.j.library_record


@contextmanager
def _windows_shared_runtime():
    names = ('nd', 'native_media_path', 'probe', 'library_record')
    before = {name: getattr(shared.j, name) for name in names}
    old_font_resolver = native_builder.native_media_path
    shared.j.nd = runtime
    shared.j.native_media_path = windows_media_path
    shared.j.probe = probe_media
    shared.j.library_record = library_record
    native_builder.native_media_path = windows_media_path
    try:
        yield
    finally:
        for name, value in before.items():
            setattr(shared.j, name, value)
        native_builder.native_media_path = old_font_resolver


def _with_windows_shared_runtime(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _windows_shared_runtime():
            return function(*args, **kwargs)
    return wrapped


def require(value, message):
    if not value:
        raise ValueError(message)


def _basic_windows_validation(timeline):
    runtime_profiles.validate_timeline_schema(timeline, runtime.PROFILE)
    return shared.basic_validation(timeline)


def normalized_path(value):
    return os.path.normcase(os.path.abspath(str(value)))


def windows_media_path(value, target):
    return runtime.native_media_path(value, target)


def probe_media(path):
    ffprobe = ffmpeg_tools.resolve_tool('ffprobe', None, 'JIANYING_FFPROBE')
    asset = portable.probe(path, ffprobe)
    suffix = Path(asset['source']).suffix.lower()
    if asset['kind'] == 'audio':
        media_type = 'music'
    elif suffix == '.gif':
        media_type = 'gif'
    elif asset['still']:
        media_type = 'photo'
    else:
        media_type = 'video'
    asset['media_type'] = media_type
    return asset


def library_record(asset, target, now):
    return _ORIGINAL_LIBRARY_RECORD(asset, target, now)


def write_owned(path, payload):
    path = Path(path)
    require(not path.is_symlink(), 'Symlink in task-owned edit copy')
    data = payload if isinstance(payload, bytes) else runtime.packed(payload)
    if path.exists():
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
                'Edit output must be a regular non-reparse file')
        with path.open('wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())


def source_directory(value):
    path = Path(value)
    require(path.is_absolute() and not path.is_symlink() and path.is_dir(),
            'Expected an absolute Windows Jianying draft directory')
    path = path.resolve(strict=True)
    require(path.parent == runtime.DRAFT_ROOT.resolve(strict=True),
            'Source must be a direct child of the Windows Jianying draft root')
    return path


def content_paths(folder, timeline_id):
    paths = [folder / 'draft_content.json', folder / 'template-2.tmp']
    nested = folder / 'Timelines' / timeline_id
    paths.extend((nested / 'draft_content.json', nested / 'template-2.tmp'))
    return [path for path in paths if path.is_file()]


def load_source(value, *, require_closed=True):
    runtime_info = runtime.doctor()
    require(runtime_info['runtime_profile'] == runtime_profiles.WINDOWS_EDIT_PROFILE,
            'Windows edit profile differs from the reviewed 11.6 runtime')
    helper = runtime.helper()
    helper._ensure_editor_closed(require_closed)
    source = source_directory(value)
    files = portable.files_manifest(source)
    require('draft_content.json' in files and 'draft_meta_info.json' in files,
            'Windows draft is missing active timeline metadata')
    timeline = helper._decrypt_metadata_in_memory(source / 'draft_content.json')
    metadata = helper._decrypt_metadata_in_memory(source / 'draft_meta_info.json')
    windows_native_resources.normalize_duplicate_text_effect_materials(timeline)
    require(metadata.get('draft_id') and metadata.get('draft_name'),
            'Windows draft identity is incomplete')
    require(normalized_path(metadata.get('draft_fold_path', '')) == normalized_path(source),
            'Windows draft metadata path differs from its folder')
    require(normalized_path(metadata.get('draft_root_path', '')) == normalized_path(runtime.DRAFT_ROOT),
            'Windows draft root metadata differs from the installed profile')
    require(isinstance(timeline.get('id'), str) and timeline['id'],
            'Windows timeline identity is missing')
    runtime_profiles.validate_timeline_schema(timeline, runtime.PROFILE)
    compound.validate(timeline, _basic_windows_validation)
    if timeline.get('materials', {}).get('drafts'):
        compound.check_sidecars(timeline, source, source, shared.preserved)
    for _, nested in compound.graph(timeline):
        runtime_profiles.validate_timeline_schema(nested, runtime.PROFILE)
    project_path = source / 'Timelines' / 'project.json'
    project = portable.read_json(project_path) if project_path.is_file() else None
    if project is not None:
        require(project.get('main_timeline_id') == timeline['id']
                and len(project.get('timelines', [])) == 1
                and project['timelines'][0].get('id') == timeline['id'],
                'Windows multi-timeline project needs a dedicated compatibility profile')
    active_mirrors = content_paths(source, timeline['id'])
    require(active_mirrors and len({runtime.digest(path) for path in active_mirrors}) == 1,
            'Active Windows timeline mirrors disagree')
    for key in ('tm_draft_cloud_entry_id', 'tm_draft_cloud_parent_entry_id', 'tm_draft_cloud_space_id'):
        require(metadata.get(key, -1) in (-1, 0, '', None),
                'Cloud identity cannot be copied by the local editor')
    require(not metadata.get('cloud_draft_sync') and not metadata.get('draft_is_cloud_temp_draft')
            and not metadata.get('draft_is_pippit_draft'),
            'Cloud-linked drafts need a separate local-copy workflow')
    require(portable.files_manifest(source) == files, 'Source draft changed while it was read')
    return source, files, timeline, metadata, project, runtime_info


@_with_windows_shared_runtime
def inspect(value, out):
    result = native.inspect_draft(value, out)
    report = portable.read_json(out)
    source = report['source_files']
    preconditions = {
        'draft_path': report['draft']['path'],
        'draft_id': report['draft']['id'],
        'timeline_sha256': source['draft_content.json']['sha256'],
    }
    report['edit_plan_source'] = preconditions
    write_owned(out, report)
    return {**result, 'edit_backend': 'windows-native-copy', 'source_written': False,
            'edit_plan_source': preconditions}


def _copy_media_assets(assets, folder):
    for asset in assets:
        destination = folder / asset['relative']
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            with Path(asset['source']).open('rb') as src, destination.open('xb') as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
        require(runtime.digest(destination) == asset['sha256'] == runtime.digest(asset['source']),
                'Edit asset bytes changed while copying')


def _asset_path(material, target, folder, replacements):
    replacement = next((asset for asset in replacements
                        if asset['local_id'] == material.get('local_material_id')), None)
    if replacement:
        return Path(replacement['source']), replacement
    native_path = windows_media_path(material['path'], target)
    if target in native_path.parents:
        return folder / native_path.relative_to(target), None
    return native_path, None


def _update_virtual_store(folder, assets, source, target):
    path = folder / 'draft_virtual_store.json'
    if not path.is_file():
        return
    value = shared.rebase(portable.read_json(path), source, target)
    if not assets:
        write_owned(path, value)
        return
    groups = value.get('draft_virtual_store', [])
    children = next((group.get('value') for group in groups if group.get('type') == 1), None)
    require(isinstance(children, list), 'Windows media store has no local child list')
    existing = {item.get('child_id') for item in children if isinstance(item, dict)}
    children.extend({'child_id': asset['local_id'], 'parent_id': ''}
                    for asset in assets if asset['local_id'] not in existing)
    write_owned(path, value)


def _update_key_value(folder, timeline, applied, assets, source, target):
    path = folder / 'key_value.json'
    if not path.is_file():
        return
    value = shared.rebase(portable.read_json(path), source, target)
    for operation in applied:
        if operation['op'] == 'duplicate_segment' and operation['id'] in value:
            item = deepcopy(value[operation['id']])
            if isinstance(item, dict) and 'segmentId' in item:
                item['segmentId'] = operation['created_segment_id']
            value[operation['created_segment_id']] = item
        elif operation['op'] == 'remove_segment':
            value.pop(operation['id'], None)
    by_local_id = {asset['local_id']: asset for asset in assets}
    if by_local_id:
        registration = shared.j.blueprint()['local_registration']
        for segment_timeline, _, segment in compound.all_segments(timeline):
            material = shared.material_index(segment_timeline)[segment['material_id']][1]
            asset = by_local_id.get(material.get('local_material_id'))
            if asset:
                item = deepcopy(registration)
                item.update(segmentId=segment['id'], materialId=asset['sha256'][:32],
                            materialName=Path(asset['source']).name, rank='1')
                value[segment['id']] = item
    write_owned(path, value)


def _write_timeline_mirrors(folder, timeline_id, cipher):
    paths = content_paths(folder, timeline_id)
    require(paths and folder / 'draft_content.json' in paths,
            'Windows draft has no active root timeline file')
    for path in paths:
        write_owned(path, cipher)
    for path in (folder / 'draft_content.json.bak',
                 folder / 'Timelines' / timeline_id / 'draft_content.json.bak'):
        if path.is_file():
            write_owned(path, cipher)


def _write_project(folder, project, now, source, target):
    if project is None:
        return None
    result = shared.rebase(deepcopy(project), source, target)
    result.update(id=native.identifier(), create_time=now, update_time=now)
    write_owned(folder / 'Timelines' / 'project.json', result)
    backup = folder / 'Timelines' / 'project.json.bak'
    if backup.is_file():
        write_owned(backup, result)
    return result


@_with_windows_shared_runtime
def build(plan_path, out):
    plan_path = portable.regular_file(plan_path, 'Edit plan')
    plan_hash = runtime.digest(plan_path)
    plan = portable.read_json(plan_path)
    require(plan.get('schema') == PLAN_SCHEMA, 'Unsupported Windows edit plan schema')
    require(set(plan) == {'schema', 'source', 'name', 'operations'},
            'Windows edit plan has unsupported fields')
    require(isinstance(plan.get('source'), dict)
            and set(plan['source']) == {'draft_path', 'draft_id', 'timeline_sha256'},
            'Windows edit source preconditions are incomplete')
    name = native.plan_name(plan.get('name'))
    source, source_files, original, original_meta, original_project, runtime_info = load_source(
        plan['source']['draft_path'])
    require(plan['source']['draft_id'] == original_meta['draft_id']
            and plan['source']['timeline_sha256'] == source_files['draft_content.json']['sha256'],
            'Stale Windows source draft preconditions')
    target = runtime.DRAFT_ROOT / name
    require(not target.exists() and not target.is_symlink(), 'Windows edit-copy target already exists')
    timeline = shared.rebase(deepcopy(original), source, target)
    metadata = shared.rebase(deepcopy(original_meta), source, target)
    fonts.rebase_existing(timeline, source, target)
    assets, applied = shared.apply_operations(timeline, metadata, plan['operations'], target,
                                              compound_create=compound.wrap_all)
    font_assets = fonts.collect_edit_assets(timeline, source, target,
                                           (op['font_asset'] for op in applied if 'font_asset' in op))
    out = portable.new_work_directory(out)
    out.mkdir(parents=True)
    folder = out / 'draft'
    shutil.copytree(source, folder, copy_function=shutil.copy2)
    require(portable.files_manifest(folder) == source_files
            and portable.files_manifest(source) == source_files,
            'Windows source/copy changed during snapshot')
    _copy_media_assets(assets + font_assets, folder)
    compound_sidecars = compound.write_sidecars(
        timeline, target, folder, source, write_owned, shared.rebase)
    now = time.time_ns() // 1000
    metadata.update(draft_id=native.identifier(), draft_name=name,
                    draft_fold_path=target.as_posix(), draft_root_path=runtime.DRAFT_ROOT.as_posix(),
                    tm_draft_create=now, tm_draft_modified=now, tm_duration=timeline['duration'])
    project = _write_project(folder, original_project, now, source, target)

    _update_key_value(folder, timeline, applied, assets, source, target)
    _update_virtual_store(folder, assets, source, target)
    for relative in ('timeline_layout.json',):
        path = folder / relative
        if path.is_file():
            write_owned(path, shared.rebase(portable.read_json(path), source, target))

    helper = runtime.helper()
    content_temp = out / 'edited-content.cipher'
    helper._encrypt_metadata_from_memory(runtime.packed(timeline), content_temp)
    content_cipher = content_temp.read_bytes()
    _write_timeline_mirrors(folder, timeline['id'], content_cipher)
    metadata['draft_timeline_materials_size_'] = sum(
        path.stat().st_size for path in (folder / 'Resources').rglob('*') if path.is_file()) + len(content_cipher)
    metadata_temp = out / 'edited-metadata.cipher'
    helper._encrypt_metadata_from_memory(runtime.packed(metadata), metadata_temp)
    write_owned(folder / 'draft_meta_info.json', metadata_temp.read_bytes())

    dependencies = {}
    replacement_by_id = {asset['local_id']: asset for asset in assets}
    for segment_timeline, _, segment in compound.all_segments(timeline):
        material = shared.material_index(segment_timeline)[segment['material_id']][1]
        if material.get('type') not in {'video', 'photo', 'gif', 'extract_music'} or not material.get('path'):
            continue
        source_path, replacement = _asset_path(material, target, folder, assets)
        info = probe_media(source_path)
        if replacement:
            require(info['sha256'] == replacement['sha256'], 'Replacement media changed after snapshot')
        old_timeline = next((old for _, old in compound.graph(original)
                             if any(item['id'] == segment['id']
                                    for _, item in shared.segments(old).values())), original)
        padding = shared.validate_media_interval(
            segment, info, old_timeline, bool(replacement),
            next((op['id'] for op in applied if op.get('created_segment_id') == segment['id']), None))
        require(padding == 0, 'Windows media interval exceeds its verified source duration')
        native_path = windows_media_path(material['path'], target)
        dependencies[str(native_path)] = {'path': str(native_path), 'sha256': info['sha256'], 'size': info['size']}

    require(runtime.digest(plan_path) == plan_hash, 'Edit plan changed while it was processed')
    require(portable.files_manifest(source) == source_files, 'Windows source draft changed during edit build')
    source_after = helper._decrypt_metadata_in_memory(source / 'draft_content.json')
    windows_native_resources.normalize_duplicate_text_effect_materials(source_after)
    require(source_after == original, 'Windows source timeline changed during edit build')
    plan_copy = out / 'plan.json'
    portable.write_new(plan_copy, plan)
    portable.write_new(out / 'source-timeline.json', original)
    portable.write_new(out / 'expected-timeline.json', timeline)
    portable.write_new(out / 'expected-metadata.json', metadata)
    draft_files = portable.files_manifest(folder)
    resource_files = {name: info['sha256'] for name, info in draft_files.items()
                      if name.startswith('Resources/')}
    record = {
        'schema': SCHEMA,
        'runtime_profile': runtime_info['runtime_profile'],
        'application_sha256': runtime_info['application_sha256'],
        'videoeditor_sha256': runtime_info['videoeditor_sha256'],
        'draft_name': name, 'target': str(target), 'draft_id': metadata['draft_id'],
        'timeline_id': timeline['id'], 'project_id': project.get('id') if project else None,
        'duration_us': timeline['duration'], 'source': str(source),
        'source_files': source_files, 'draft_files': draft_files,
        'resource_files': resource_files, 'media_dependencies': list(dependencies.values()),
        'new_assets': assets, 'font_assets': font_assets, 'operations': applied,
        'compound_sidecars': compound_sidecars,
        'plan_sha256': runtime.digest(plan_copy),
        'expected_timeline_sha256': runtime.digest(out / 'expected-timeline.json'),
        'expected_metadata_sha256': runtime.digest(out / 'expected-metadata.json'),
        'source_content_sha256': source_files['draft_content.json']['sha256'],
        'unknown_fields_preserved_before_native_save': True,
        'source_written': False, 'live_written': False,
    }
    portable.write_new(out / 'build.json', record)
    verify_build(out)
    return {'status': 'edited-copy-built', 'build': str(out), 'operations': len(applied),
            'duration_us': timeline['duration'], 'tracks': len(timeline['tracks']),
            'source_written': False, 'live_written': False}


@_with_windows_shared_runtime
def verify_build(out):
    out = Path(out).resolve(strict=True)
    record = portable.read_json(out / 'build.json')
    require(record.get('schema') == SCHEMA, 'Expected a Windows edit-copy build')
    runtime_info = runtime.doctor()
    require(record.get('runtime_profile') == runtime.PROFILE
            and runtime_info['application_sha256'] == record.get('application_sha256')
            and runtime_info['videoeditor_sha256'] == record.get('videoeditor_sha256'),
            'Windows edit runtime differs from the build profile')
    plan_path = out / 'plan.json'
    timeline_path = out / 'expected-timeline.json'
    metadata_path = out / 'expected-metadata.json'
    require(runtime.digest(plan_path) == record.get('plan_sha256')
            and runtime.digest(timeline_path) == record.get('expected_timeline_sha256')
            and runtime.digest(metadata_path) == record.get('expected_metadata_sha256'),
            'Windows edit evidence changed after build')
    require(portable.files_manifest(out / 'draft') == record.get('draft_files'),
            'Windows edit-copy files changed after build')
    plan = portable.read_json(plan_path)
    require(record.get('target') == str(runtime.DRAFT_ROOT / native.plan_name(plan.get('name'))),
            'Windows edit target differs from its plan')
    expected = portable.read_json(timeline_path)
    expected_metadata = portable.read_json(metadata_path)
    helper = runtime.helper()
    content = helper._decrypt_metadata_in_memory(out / 'draft' / 'draft_content.json')
    metadata = helper._decrypt_metadata_in_memory(out / 'draft' / 'draft_meta_info.json')
    require(content == expected and metadata == expected_metadata,
            'Windows edit-copy metadata differs from the expected structure')
    runtime_profiles.validate_timeline_schema(content, runtime.PROFILE)
    compound.validate(content, _basic_windows_validation)
    checked_compounds = compound.check_sidecars(
        content, Path(record['target']), out / 'draft', shared.preserved)
    require(len(checked_compounds) == len(record.get('compound_sidecars', [])),
            'Windows compound sidecar count differs from the build')
    mirrors = content_paths(out / 'draft', content['id'])
    require(mirrors and len({runtime.digest(path) for path in mirrors}) == 1,
            'Windows edit-copy timeline mirrors disagree')
    require(portable.files_manifest(Path(record['source'])) == record['source_files'],
            'Windows source draft changed since edit build')
    for item in record['media_dependencies']:
        path = Path(item['path'])
        target = Path(record['target'])
        if target in path.parents:
            path = out / 'draft' / path.relative_to(target)
        require(path.is_file() and not path.is_symlink()
                and runtime.digest(path) == item['sha256'],
                'Windows edit media dependency changed')
    return record


def _native_empty(value):
    return (value is None or value is False or type(value) in (int, float) and value == 0
            or value == '' or value == [] or value == {})


def _default_compound_aux(bucket, node):
    expected_type = {
        'canvases': 'canvas_color',
        'placeholder_infos': 'placeholder_info',
        'speeds': 'speed',
        'vocal_separations': 'vocal_separation',
    }.get(bucket)
    if bucket not in {'canvases', 'material_colors', 'placeholder_infos', 'sound_channel_mappings',
                      'speeds', 'vocal_separations'}:
        return False
    if expected_type is not None and node.get('type') != expected_type:
        return False
    if bucket == 'sound_channel_mappings' and node.get('type', '') not in ('', 'none'):
        return False
    for key, value in node.items():
        if key in {'id', 'type'}:
            continue
        if bucket == 'placeholder_infos' and key == 'meta_type' and value == 'none':
            continue
        if bucket == 'material_colors' and key == 'gradient_angle' and value == 90:
            if (node.get('is_gradient') is False and node.get('is_color_clip') is False
                    and not node.get('gradient_colors') and not node.get('gradient_percents')
                    and not node.get('solid_color')):
                continue
            return False
        if bucket == 'speeds' and key == 'speed' and type(value) in (int, float) and value == 1:
            continue
        if bucket == 'speeds' and key == 'mode' and type(value) is int and value == 0:
            continue
        if bucket == 'speeds' and key == 'curve_speed' and value is None:
            continue
        if not _native_empty(value):
            return False
    return True


def _wrapper_default_missing(key, value, path, parent):
    if _native_empty(value):
        return True
    if key == 'crop' and value == {
            'lower_left_x': 0, 'lower_left_y': 1, 'lower_right_x': 1, 'lower_right_y': 1,
            'upper_left_x': 0, 'upper_left_y': 0, 'upper_right_x': 1, 'upper_right_y': 0}:
        return True
    if key == 'uniform_scale' and value == {'on': True, 'value': 1}:
        return True
    if path.startswith('/materials/videos/'):
        if key == 'crop_ratio' and value == 'free':
            return True
        if key in {'aigc_type', 'picture_from'} and value == 'none':
            return True
        if key == 'crop_scale' and type(value) in (int, float) and value == 1:
            return True
        if key == 'live_photo_timestamp' and type(value) is int and value == -1:
            return True
    if path.startswith('/tracks/') and key == 'template_scene' and value == 'default':
        return True
    if path.endswith('/clip/alpha') and type(value) in (int, float) and value == 1:
        return True
    if (path.endswith(('/clip/scale/x', '/clip/scale/y', '/uniform_scale/value'))
            and type(value) in (int, float) and value == 1):
        return True
    if path.endswith('/uniform_scale/on') and value is True:
        return True
    if path.endswith('/visible') and value is True:
        return True
    if path.endswith('/last_nonzero_volume') and type(value) in (int, float) and value == 1:
        return True
    if key in {'enable_adjust', 'enable_color_curves', 'enable_color_wheels',
               'enable_hsl_curves', 'enable_lut', 'enable_video_mask'} and value is True:
        return True
    if path.endswith('/hdr_settings/intensity') and type(value) in (int, float) and value == 1:
        return True
    if path.endswith('/hdr_settings/nits') and type(value) is int and value == 1000:
        return True
    if key == 'gradient_angle' and type(value) is int and value == 90:
        return (parent.get('is_gradient') is False and parent.get('is_color_clip') is False
                and not parent.get('gradient_colors') and not parent.get('gradient_percents')
                and not parent.get('solid_color'))
    return False


def _prune_windows_wrapper_defaults(expected, actual, path=''):
    for key in list(expected):
        current = path + '/' + key
        if key not in actual:
            if _wrapper_default_missing(key, expected[key], current, expected):
                del expected[key]
            continue
        left, right = expected[key], actual[key]
        if isinstance(left, dict) and isinstance(right, dict):
            if key in {'crop', 'uniform_scale'} and not right and _wrapper_default_missing(
                    key, left, current, expected):
                expected[key] = {}
            else:
                _prune_windows_wrapper_defaults(left, right, current)


def normalize_saved_compound_wrappers(expected, actual):
    """Normalize only the native Windows synthetic-video wrapper and its default refs."""
    before, after = deepcopy(expected), deepcopy(actual)
    actual_timelines = {timeline['id']: timeline for _, timeline in compound.graph(after)}
    normalizations = []
    auxiliary_buckets = {'canvases', 'material_colors', 'placeholder_infos',
                         'sound_channel_mappings', 'speeds', 'vocal_separations'}
    for _, timeline in compound.graph(before):
        saved = actual_timelines.get(timeline['id'])
        if saved is None:
            continue
        expected_materials = {
            node['id']: (bucket, node)
            for bucket, nodes in timeline.get('materials', {}).items()
            for node in nodes if isinstance(node, dict) and node.get('id')
        }
        actual_materials = {
            node['id']: (bucket, node)
            for bucket, nodes in saved.get('materials', {}).items()
            for node in nodes if isinstance(node, dict) and node.get('id')
        }
        actual_tracks = {track['id']: track for track in saved.get('tracks', [])}
        for owner in timeline.get('materials', {}).get('drafts', []):
            saved_owner = actual_materials.get(owner.get('id'), ('', {}))[1]
            if (owner.get('type') != 'combination' or saved_owner.get('type') != 'combination'
                    or owner.get('draft', {}).get('id') != saved_owner.get('draft', {}).get('id')):
                continue
            for track in timeline.get('tracks', []):
                saved_track = actual_tracks.get(track.get('id'))
                if saved_track is None:
                    continue
                saved_segments = {segment['id']: segment for segment in saved_track.get('segments', [])}
                for segment in track.get('segments', []):
                    refs = segment.get('extra_material_refs', [])
                    if owner['id'] not in refs:
                        continue
                    saved_segment = saved_segments.get(segment.get('id'))
                    video = expected_materials.get(segment.get('material_id'), ('', {}))[1]
                    saved_video = actual_materials.get(segment.get('material_id'), ('', {}))[1]
                    if not (saved_segment is not None and video.get('type') == saved_video.get('type') == 'video'
                            and video.get('extra_type_option') == saved_video.get('extra_type_option') == 2
                            and not video.get('path') and not saved_video.get('path')
                            and not video.get('local_material_id') and not saved_video.get('local_material_id')
                            and not video.get('material_id') and not saved_video.get('material_id')):
                        continue
                    saved_refs = saved_segment.get('extra_material_refs', [])
                    if (len(refs) != len(set(refs)) or len(saved_refs) != len(set(saved_refs))
                            or set(refs) != set(saved_refs)):
                        continue
                    auxiliary = [ref for ref in refs if ref != owner['id']]
                    if not all(
                            ref in expected_materials and ref in actual_materials
                            and expected_materials[ref][0] == actual_materials[ref][0]
                            and expected_materials[ref][0] in auxiliary_buckets
                            and _default_compound_aux(*expected_materials[ref])
                            and _default_compound_aux(*actual_materials[ref])
                            for ref in auxiliary):
                        continue

                    segment['extra_material_refs'] = list(saved_refs)
                    _prune_windows_wrapper_defaults(
                        video, saved_video, '/materials/videos/' + segment['material_id'])
                    _prune_windows_wrapper_defaults(
                        segment, saved_segment,
                        '/tracks/' + track['id'] + '/segments/' + segment['id'])
                    for ref in auxiliary:
                        bucket, node = expected_materials[ref]
                        saved_node = actual_materials[ref][1]
                        _prune_windows_wrapper_defaults(
                            node, saved_node, '/materials/' + bucket + '/' + ref)
                        if (bucket == 'sound_channel_mappings' and node.get('type') == ''
                                and saved_node.get('type') == 'none'):
                            node['type'] = 'none'
                    normalizations.append({'timeline_id': timeline['id'],
                                           'segment_id': segment['id'],
                                           'default_refs_reordered': refs != saved_refs,
                                           'default_fields_pruned_by_native_save': True})
    return before, after, normalizations


@_with_windows_shared_runtime
def verify_live(out):
    out = Path(out).resolve(strict=True)
    record = verify_build(out)
    helper = runtime.helper()
    helper._ensure_editor_closed(True)
    target = Path(record['target'])
    require(target.parent.resolve(strict=True) == runtime.DRAFT_ROOT.resolve(strict=True)
            and target.is_dir() and not target.is_symlink(),
            'Windows edit copy is missing from the Jianying draft root')
    content = helper._decrypt_metadata_in_memory(target / 'draft_content.json')
    metadata = helper._decrypt_metadata_in_memory(target / 'draft_meta_info.json')
    require(metadata.get('draft_id') == record['draft_id']
            and metadata.get('draft_name') == record['draft_name']
            and normalized_path(metadata.get('draft_fold_path', '')) == normalized_path(target),
            'Windows edit-copy identity changed')
    expected = portable.read_json(out / 'expected-timeline.json')
    expected_text_effect_ids = {item.get('id') for item in
                                expected.get('materials', {}).get('effects', [])
                                if item.get('type') == 'text_effect'}
    windows_native_resources.normalize_duplicate_text_effect_materials(
        content, expected_text_effect_ids)
    runtime_profiles.validate_timeline_schema(content, runtime.PROFILE)
    compound.validate(content, _basic_windows_validation)
    quantized = []
    frame_tolerance = math.ceil(1_000_000 / expected.get('fps', 30))
    expected_saved, actual_saved, compound_save_normalizations = \
        normalize_saved_compound_wrappers(expected, content)
    expected_paths = compound.normalize_paths(expected_saved, target)
    actual_paths = compound.normalize_paths(actual_saved, target)
    shared.compare_saved_timeline(expected_paths, actual_paths, runtime.PROFILE,
                                  frame_tolerance=frame_tolerance, quantized=quantized)
    checked_compounds = compound.check_sidecars(
        content, target, target, shared.preserved)
    require(len(checked_compounds) == len(record.get('compound_sidecars', [])),
            'Windows compound sidecars changed after native save')
    mirrors = content_paths(target, content['id'])
    require(mirrors and len({runtime.digest(path) for path in mirrors}) == 1,
            'Windows edit-copy active mirrors disagree')
    for item in record['media_dependencies']:
        path = Path(item['path'])
        require(path.is_file() and runtime.digest(path) == item['sha256'],
                'Windows edit-copy media dependency changed')
    require(portable.files_manifest(Path(record['source'])) == record['source_files'],
            'Windows source draft changed after edit build')
    root = portable.read_json(runtime.DRAFT_ROOT / 'root_meta_info.json')
    entries = [entry for entry in root.get('all_draft_store', [])
               if entry.get('draft_id') == record['draft_id']
               and normalized_path(entry.get('draft_fold_path', '')) == normalized_path(target)]
    require(len(entries) == 1, 'Windows edit copy is absent or duplicated in the home index')
    return {'status': 'verified', 'draft': str(target), 'operations': len(record['operations']),
            'duration_us': content.get('duration'), 'tracks': len(content.get('tracks', [])),
            'source_files_unchanged': True, 'preserved_fields_verified': True,
            'active_mirrors_equal': True, 'frame_quantization': quantized,
            'compound_save_normalizations': compound_save_normalizations,
            'compound_sidecars_verified': checked_compounds,
            'home_index_entries': len(entries), 'native_ui_acceptance':
            'open, save, exit and cold-reopen verification is separate'}


@_with_windows_shared_runtime
def publish(out, audit, resume=False):
    out = Path(out).resolve(strict=True)
    record = verify_build(out)
    compound.require_publishable(
        portable.read_json(out / 'expected-timeline.json'))
    helper = runtime.helper()
    runtime_info = helper._validate_runtime_environment()
    require(runtime_info['runtime_profile'] == record['runtime_profile'],
            'Installed Jianying runtime differs from this edit build')
    helper._ensure_editor_closed(True)
    target = Path(record['target'])
    require(target.parent.resolve(strict=True) == runtime.DRAFT_ROOT.resolve(strict=True)
            and not target.is_symlink(), 'Invalid Windows edit-copy target')
    require(target.exists() == resume,
            'Use resume-publish only for an unchanged already-staged Windows edit copy')
    if resume:
        require(target.is_dir() and portable.files_manifest(target) == record['draft_files'],
                'Resume refused because the staged Windows edit copy changed')
    audit = portable.new_work_directory(audit)
    lock, identity = helper._acquire_directory_transaction_lock(runtime.DRAFT_ROOT,
                                                                 'Windows draft root')
    temporary = stage = None
    phase = 'locked'
    try:
        root_path = runtime.DRAFT_ROOT / 'root_meta_info.json'
        root_snapshot = helper._snapshot_file(root_path, 'Jianying home index')
        original = helper._parse_strict_json(root_snapshot.content, 'Jianying home index')
        require(normalized_path(original.get('root_path', '')) == normalized_path(runtime.DRAFT_ROOT)
                and isinstance(original.get('all_draft_store'), list)
                and type(original.get('draft_ids')) is int,
                'Unexpected Windows Jianying home-index schema')
        conflicts = [entry for entry in original['all_draft_store']
                     if normalized_path(entry.get('draft_fold_path', '')) == normalized_path(target)
                     or entry.get('draft_id') == record['draft_id']]
        if conflicts:
            require(resume and len(conflicts) == 1
                    and conflicts[0].get('draft_id') == record['draft_id']
                    and normalized_path(conflicts[0].get('draft_fold_path', '')) == normalized_path(target),
                    'Windows edit-copy registration conflicts with an existing home entry')
            result = verify_live(out)
            result.update(status='already_registered', index_written=False, audit=str(audit))
            portable.write_new(audit / 'result.json', result)
            return result

        metadata = helper._decrypt_metadata_in_memory(out / 'draft' / 'draft_meta_info.json')
        updated = deepcopy(original)
        updated['all_draft_store'].insert(0, native.index_entry(metadata, target))
        updated['draft_ids'] += 1
        payload = runtime.packed(updated)
        temporary = runtime.DRAFT_ROOT / ('.root_meta_info.edit-' + uuid.uuid4().hex + '.tmp')
        write_owned(temporary, payload)
        portable.write_new(audit / 'root_meta_info.original.json', root_snapshot.content)

        if not resume:
            stage = runtime.DRAFT_ROOT / ('.jy14-edit-' + uuid.uuid4().hex)
            shutil.copytree(out / 'draft', stage, copy_function=shutil.copy2)
            require(portable.files_manifest(stage) == record['draft_files'],
                    'Staged Windows edit copy differs from its build')
            helper._ensure_editor_closed(True)
            helper._revalidate_snapshot(root_snapshot, 'before placing the edit copy')
            require(runtime._directory_identity(runtime.DRAFT_ROOT) == identity,
                    'Windows draft root changed during edit publishing')
            os.rename(stage, target)
            phase = 'draft_placed'

        portable.write_new(audit / 'prepared.json', {
            'target': str(target), 'index_sha256': runtime.digest(temporary), 'resumed': resume})
        helper._ensure_editor_closed(True)
        helper._revalidate_snapshot(root_snapshot, 'before Windows home-index replacement')
        require(portable.files_manifest(target) == record['draft_files'],
                'Windows edit copy changed before registration')
        require(temporary.read_bytes() == payload, 'Prepared Windows home index changed')
        native._replace_existing_file(root_path, temporary)
        temporary = None
        phase = 'index_replaced'
        after = portable.read_json(root_path)
        require(after == updated and after['all_draft_store'][1:] == original['all_draft_store'],
                'Unrelated Jianying home-index entries changed')
        result = verify_live(out)
        result.update(status='created', audit=str(audit), index_written=True,
                      original_index_sha256=root_snapshot.sha256,
                      current_index_sha256=runtime.digest(root_path))
        portable.write_new(audit / 'result.json', result)
        return result
    except Exception as error:
        failure = {'status': 'failed', 'phase': phase, 'resumed': resume,
                   'target': str(target), 'index_replaced': phase == 'index_replaced',
                   'temporary_index': str(temporary) if temporary else None,
                   'staged_draft': str(stage) if stage else None,
                   'recovery': 'verify-live or resume-publish' if phase in {'draft_placed', 'index_replaced'}
                   else 'publish after resolving the cause',
                   'error': str(error), 'files_deleted': False}
        try:
            portable.write_new(audit / 'failure.json', failure)
        except OSError:
            pass
        raise ValueError('Windows edit publish failed at ' + phase + ': ' + str(error)
                         + '; audit retained at ' + str(audit)) from error
    finally:
        helper._release_directory_transaction_lock(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    item = sub.add_parser('inspect')
    item.add_argument('--draft', required=True)
    item.add_argument('--out', required=True)
    item = sub.add_parser('build')
    item.add_argument('--plan', required=True)
    item.add_argument('--out', required=True)
    for name in ('verify-build', 'verify', 'verify-live'):
        item = sub.add_parser(name)
        item.add_argument('--build', required=True)
        item.add_argument('--report')
    for name in ('publish', 'resume-publish'):
        item = sub.add_parser(name)
        item.add_argument('--build', required=True)
        item.add_argument('--audit', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'inspect':
            result = inspect(args.draft, args.out)
        elif args.command == 'build':
            result = build(args.plan, args.out)
        elif args.command == 'verify-build':
            record = verify_build(args.build)
            result = {'status': 'verified', 'name': record['draft_name'],
                      'source_written': False, 'live_written': False}
        elif args.command in {'verify', 'verify-live'}:
            result = verify_live(args.build)
        else:
            result = publish(args.build, args.audit, resume=args.command == 'resume-publish')
        if getattr(args, 'report', None):
            portable.write_new(args.report, result)
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        print('Windows edit failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
