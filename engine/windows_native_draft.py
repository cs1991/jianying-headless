"""Build and register a flattened, native Jianying draft on Windows."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
import ctypes
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid

import ffmpeg_tools
import native_fonts
import windows_export
import windows_portable as portable
import windows_multitrack
import windows_native_resources
import windows_runtime as runtime
from bundle_runtime import skill_scripts_directory

ROOT = Path(__file__).resolve().parent.parent
BLUEPRINT_PATH = ROOT / 'engine' / 'windows-blueprint-11.6.0.14552.json'
BLUEPRINT_SHA256 = '8b3a7769da67689addb21bbcb6184ea3c2a1228d319b220d7cac46e68ddf4343'
SCHEMA = 'jy14-windows-native-draft/v1'
MICROS = 1_000_000
RESOURCE_NAME = 'flat-render.mp4'
MAX_DRAFT_NAME_UTF16_UNITS = 50
WINDOWS_SOUND_ASSETS = {
    '啵1': {'relative': 'assets/sfx/啵1.wav',
            'sha256': '66a85ac8a7670769f931b27b37d83d8aaf1a548e43bf7c775b772e55de0ad449',
            'size': 5376},
}
UUID_PATTERN = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.I)
INVALID_WINDOWS_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

@contextmanager
def _windows_shared_runtime():
    import native_edit

    names = ('nd', 'native_media_path')
    before = {name: getattr(native_edit.j, name) for name in names}
    native_edit.j.nd = runtime
    native_edit.j.native_media_path = runtime.native_media_path
    try:
        yield
    finally:
        for name, value in before.items():
            setattr(native_edit.j, name, value)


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
    import native_edit
    from runtime_profiles import validate_timeline_schema

    validate_timeline_schema(timeline, runtime.PROFILE)
    return native_edit.basic_validation(timeline)


def identifier():
    return str(uuid.uuid4()).upper()


def digest(path):
    return runtime.digest(path)


def write_new(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(value if isinstance(value, bytes) else runtime.packed(value))
        stream.flush()
        os.fsync(stream.fileno())


def read_json(path):
    return portable.read_json(path)


def files_manifest(folder):
    return portable.files_manifest(folder)


def plan_name(value):
    require(isinstance(value, str) and value.strip() == value and value,
            'Draft name is required')
    try:
        utf16_units = len(value.encode('utf-16-le')) // 2
    except UnicodeEncodeError as error:
        raise ValueError('Draft name must contain valid Unicode') from error
    require(utf16_units <= MAX_DRAFT_NAME_UTF16_UNITS,
            'Draft name exceeds Jianying 11.6 50 UTF-16 code-unit limit')
    require(value not in {'.', '..'}
            and not value.startswith('.') and not value.endswith((' ', '.'))
            and not INVALID_WINDOWS_NAME.search(value),
            'Draft name must be one valid Windows directory name')
    device_name = value.split('.', 1)[0].upper()
    require(device_name not in {'CON', 'PRN', 'AUX', 'NUL'} and
            not re.fullmatch(r'(?:COM|LPT)[1-9]', device_name),
            'Draft name is reserved by Windows')
    return value


def blueprint():
    require(BLUEPRINT_PATH.is_file() and not BLUEPRINT_PATH.is_symlink(),
            'Reviewed Windows 11.6 draft blueprint is unavailable')
    require(digest(BLUEPRINT_PATH) == BLUEPRINT_SHA256,
            'Windows draft blueprint changed; review its provenance')
    value = read_json(BLUEPRINT_PATH)
    require(value.get('schema') == 'jy14-windows-native-blueprint/v1'
            and value.get('app_version') == runtime.APP_VERSION,
            'Unsupported Windows draft blueprint')
    return value


def rekey(value, identities):
    if isinstance(value, dict):
        return {key: rekey(item, identities) for key, item in value.items()}
    if isinstance(value, list):
        return [rekey(item, identities) for item in value]
    if isinstance(value, str) and UUID_PATTERN.fullmatch(value):
        return identities.setdefault(value, identifier())
    return value


def media_library_record(path, material, now, duration, width, height):
    seconds = duration / MICROS
    return {'ai_group_type': '', 'create_time': now // MICROS, 'duration': duration,
            'enter_from': 0, 'extra_info': path.name, 'file_Path': path.as_posix(),
            'height': height, 'id': material['local_material_id'], 'import_time': now // MICROS,
            'import_time_ms': now, 'item_source': 1, 'material_color_tag': '', 'md5': '',
            'metetype': 'video', 'roughcut_time_range': {'duration': duration, 'start': 0},
            'sub_time_range': {'duration': -1, 'start': -1}, 'type': 0, 'width': width}


def make_multitrack_metadata(plan, target, timeline_id, assets, now, duration):
    bp = blueprint()
    metadata = rekey(deepcopy(bp['metadata_template']), {})
    metadata.update(draft_id=identifier(), draft_name=plan['name'],
                    draft_fold_path=target.as_posix(), draft_root_path=str(runtime.DRAFT_ROOT),
                    tm_draft_create=now, tm_draft_modified=now, tm_duration=duration,
                    draft_materials_copied_info=[], draft_segment_extra_info=[])
    groups = metadata.get('draft_materials', [])
    for group in groups:
        group['value'] = []
    video_group = next((group for group in groups if group.get('type') == 0), None)
    if video_group is None:
        video_group = {'type': 0, 'value': []}
        groups.insert(0, video_group)
    video_group['value'].extend(windows_multitrack.library_record(asset, now)
                                for asset in assets.values())
    metadata['draft_materials'] = groups
    return metadata


def build_timeline(plan, target, duration, render_media, bp):
    identities = {}
    content = rekey(deepcopy(bp['content_template']), identities)
    track = rekey(deepcopy(bp['track_template']), identities)
    segment = rekey(deepcopy(bp['segment_template']), identities)
    material = rekey(deepcopy(bp['video_material_template']), identities)
    extra_materials = rekey(deepcopy(bp['extra_materials']), identities)

    resource_path = (target / 'Resources' / RESOURCE_NAME).as_posix()
    content['id'] = identifier()
    content['version'] = 360000
    content['new_version'] = '189.0.0'
    content['duration'] = duration
    content['fps'] = float(plan['canvas']['fps'])
    content['canvas_config'].update(width=plan['canvas']['width'], height=plan['canvas']['height'])
    content['tracks'] = []
    content['materials'] = {key: [] for key in content['materials']}

    material.update(path=resource_path, duration=duration,
                    material_name=RESOURCE_NAME, type='video',
                    width=plan['canvas']['width'], height=plan['canvas']['height'],
                    has_audio=bool(render_media.get('audio')),
                    local_material_id=identifier())
    segment.update(id=identifier(), material_id=material['id'], speed=1.0, volume=1.0,
                   target_timerange={'start': 0, 'duration': duration},
                   source_timerange={'start': 0, 'duration': duration},
                   track_render_index=0, render_index=0)
    track.update(id=identifier(), segments=[segment])
    content['tracks'].append(track)
    content['materials'].setdefault('videos', []).append(material)
    for entry in extra_materials:
        content['materials'].setdefault(entry['bucket'], []).append(entry['item'])

    return content, material


def make_metadata(plan, target, timeline_id, material, now, duration):
    bp = blueprint()
    metadata = rekey(deepcopy(bp['metadata_template']), {})
    metadata['draft_id'] = identifier()
    metadata['draft_name'] = plan['name']
    metadata['draft_fold_path'] = target.as_posix()
    metadata['draft_root_path'] = str(runtime.DRAFT_ROOT)
    metadata['draft_cover'] = 'draft_cover.jpg'
    metadata['tm_draft_create'] = now
    metadata['tm_draft_modified'] = now
    metadata['tm_duration'] = duration
    metadata['draft_materials_copied_info'] = []
    metadata['draft_segment_extra_info'] = []
    groups = metadata.get('draft_materials', [])
    for group in groups:
        group['value'] = []
    video_group = next((group for group in groups if group.get('type') == 0), None)
    if video_group is None:
        video_group = {'type': 0, 'value': []}
        groups.insert(0, video_group)
    video_group['value'].append(media_library_record(
        target / 'Resources' / RESOURCE_NAME, material, now, duration,
        plan['canvas']['width'], plan['canvas']['height']))
    metadata['draft_materials'] = groups
    return metadata


def _write_sidecars(folder, bp, timeline, metadata, material, now, duration):
    timeline_id = timeline['id']
    layout = rekey(deepcopy(bp['timeline_layout_template']), {})
    layout['activeTimeline'] = timeline_id
    for dock in layout.get('dockItems', []):
        dock['timelineIds'] = [timeline_id]
        dock['timelineNames'] = ['时间线01']
    write_new(folder / 'draft_virtual_store.json', {
        **rekey(deepcopy(bp['virtual_store_template']), {}),
        'draft_materials': [],
        'draft_virtual_store': [
            {'type': 0, 'value': [{'creation_time': 0, 'display_name': '', 'filter_type': 0,
                                  'id': '', 'import_time': 0, 'import_time_us': 0,
                                  'material_color_tag': '', 'sort_sub_type': 0, 'sort_type': 0,
                                  'subdraft_filter_type': 0}]},
            {'type': 1, 'value': [{'child_id': item.get('local_material_id', item.get('local_id')), 'parent_id': ''}
                                  for item in (material if isinstance(material, list) else [material])]},
            {'type': 2, 'value': []}]})
    write_new(folder / 'timeline_layout.json', layout)
    write_new(folder / 'draft_settings', bp['draft_settings_template'].replace(
        'draft_create_time=0', 'draft_create_time=' + str(now // MICROS)).replace(
        'draft_last_edit_time=0', 'draft_last_edit_time=' + str(now // MICROS)).encode('utf-8'))
    agency = deepcopy(bp['agency_config'])
    agency['video_resolution'] = plan_resolution(timeline)
    write_new(folder / 'draft_agency_config.json', agency)
    write_new(folder / 'draft_biz_config.json', b'')
    legacy = rekey(deepcopy(bp['legacy_template']), {})
    legacy.update(id=identifier(), duration=0, tracks=[], materials={}, fps=float(timeline['fps']))
    write_new(folder / 'template.tmp', legacy)
    (folder / '.locked').open('xb').close()
    for name in ('.backup', 'adjust_mask', 'common_attachment', 'matting', 'qr_upload', 'smart_crop'):
        (folder / name).mkdir()


def plan_resolution(timeline):
    return int(timeline['canvas_config']['height'])


def sound_mapping(values):
    result = {}
    for value in values:
        name, separator, source = value.partition('=')
        require(separator and name == '啵1' and name not in result and source,
                'Use --sound 啵1=ABSOLUTE_AUDIO_PATH once for each sound name')
        path = portable.regular_file(source, 'Sound')
        result[name] = str(path)
    return result


def packaged_sound(name):
    require(name in WINDOWS_SOUND_ASSETS, 'Unknown packaged Windows sound name')
    asset = WINDOWS_SOUND_ASSETS[name]
    path = ROOT / asset['relative']
    require(path.is_file() and not path.is_symlink()
            and path.stat().st_size == asset['size']
            and portable.digest(path) == asset['sha256'],
            'Packaged Windows sound changed or is unavailable')
    return path.resolve(strict=True)


def from_compiled(compiled_path, name, output, sound_paths=(), ffprobe=None):
    scripts = skill_scripts_directory(ROOT)
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from edit_plan import validate_compiled

    compiled = portable.read_json(compiled_path)
    validate_compiled(compiled)
    plan_name(name)
    mappings = sound_mapping(sound_paths)
    cues = compiled.get('sfx', [])
    for sound_name in {cue.get('name') for cue in cues}:
        if sound_name in WINDOWS_SOUND_ASSETS and sound_name not in mappings:
            mappings[sound_name] = str(packaged_sound(sound_name))
    require(not cues or all(cue.get('name') in mappings for cue in cues),
            'Map each sound without a packaged Windows default with --sound NAME=PATH')
    ffprobe = ffmpeg_tools.resolve_tool('ffprobe', ffprobe, 'JIANYING_FFPROBE')
    source = portable.probe(compiled['source'], ffprobe)
    require(source['kind'] == 'video', 'Compiled source must be a video file')
    plan = {'schema': portable.PLAN_SCHEMA, 'name': name,
            'canvas': {'width': source['width'], 'height': source['height'], 'fps': compiled['fps']},
            'tracks': [
                {'type': 'video', 'name': '口播', 'segments': [
                    {'source': compiled['source'], 'start_us': span['target_start_us'],
                     'duration_us': span['target_duration_us'],
                     'source_start_us': span['source_start_us'],
                     'source_duration_us': span['source_duration_us'],
                     'speed': compiled['speed'], 'volume': compiled['voice_volume']}
                    for span in compiled['ranges']]},
                {'type': 'text', 'name': '字幕', 'segments': [
                    {'start_us': subtitle['start_us'],
                     'duration_us': subtitle['end_us'] - subtitle['start_us'],
                     'text': subtitle['text']}
                    for subtitle in compiled['subtitles']]}]}
    tracks = []
    adjustments = []
    for cue in sorted(cues, key=lambda value: value['start_us']):
        audio = portable.probe(mappings[cue['name']], ffprobe)
        require(audio['kind'] == 'audio', 'Sound mapping must point to an audio-only file')
        span = min(cue['duration_us'], audio['duration_us'])
        segment = {'source': mappings[cue['name']], 'start_us': cue['start_us'],
                   'duration_us': span, 'volume': cue['volume']}
        track = next((item for item in tracks
                      if item['segments'][-1]['start_us'] + item['segments'][-1]['duration_us']
                      <= segment['start_us']), None)
        if track is None:
            track = {'type': 'audio', 'name': '本地音效 ' + str(len(tracks) + 1), 'segments': []}
            tracks.append(track)
        track['segments'].append(segment)
        if span != cue['duration_us']:
            adjustments.append({'name': cue['name'], 'start_us': cue['start_us'],
                                'compiled_duration_us': cue['duration_us'],
                                'decoded_audio_duration_us': span})
    plan['tracks'].extend(tracks)
    portable.validate_plan(plan, ffprobe)
    output = Path(output)
    require(output.is_absolute(), 'Plan output must be an absolute path')
    portable.write_new(output, plan)
    openverse = compiled.get('openverse_sfx', [])
    command = None
    if openverse:
        audio_output = output.with_name(output.stem + '-openverse.json')
        work = output.parent / (output.stem + '-openverse-work')
        script = skill_scripts_directory(ROOT) / 'openverse_sfx.py'
        command = [sys.executable, str(script), 'add', '--compiled', str(Path(compiled_path).resolve()),
                   '--plan', str(output), '--out', str(audio_output), '--work', str(work)]
    return {'status': 'converted-with-openverse-cues' if openverse else 'converted',
            'plan': str(output), 'live_written': False,
            'local_sound_tracks': len(tracks), 'native_library_registration_created': False,
            'sound_duration_adjustments': adjustments,
            'openverse_cues_pending': len(openverse), 'openverse_add_command': command}


def inspect_local_sound(name, source=None, ffprobe=None):
    require(name == '啵1', 'Unknown cached sound name')
    bundled = source is None
    source = packaged_sound(name) if bundled else source
    ffprobe = ffmpeg_tools.resolve_tool('ffprobe', ffprobe, 'JIANYING_FFPROBE')
    asset = portable.probe(source, ffprobe)
    require(asset['kind'] == 'audio', 'Cached sound source must contain audio only')
    return {'status': 'verified-local-audio', 'name': name, 'source': asset['source'],
            'sha256': asset['sha256'], 'size': asset['size'],
            'duration_us': asset['duration_us'], 'packaged_default': bundled,
            'native_library_registration_created': False}


def create_cover(path, output, ffmpeg):
    command = [str(ffmpeg), '-v', 'error', '-n', '-i', str(path), '-frames:v', '1',
               '-vf', 'scale=320:-2', str(output)]
    result = subprocess.run(command, capture_output=True, timeout=60,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    require(result.returncode == 0 and output.is_file(), 'Could not create the Jianying draft cover')


def _native_preview_plan(plan):
    render_plan = deepcopy(plan)
    render_plan['tracks'] = [deepcopy(track) for track in plan['tracks']
                             if track['type'] not in {'effect', 'filter'}]
    for track in render_plan['tracks']:
        if track.get('type') == 'text':
            for segment in track['segments']:
                segment.pop('text_effect', None)
    return render_plan


def build(plan_path, out, ffmpeg=None, ffprobe=None, font=None, crf=18, preset='medium', timeout=600,
          backend='native-multitrack'):
    require(backend in {'flattened', 'native-multitrack'}, 'Unknown Windows native draft backend')
    if backend == 'native-multitrack':
        windows_multitrack.validate_features(read_json(plan_path))
    runtime_info = runtime.doctor()
    plan_path = portable.regular_file(plan_path, 'Plan')
    original_digest = digest(plan_path)
    plan = read_json(plan_path)
    name = plan_name(plan.get('name'))
    fallback_font = (windows_multitrack.plan_fallback_font(plan, font)
                     if backend == 'native-multitrack' else None)
    target = runtime.DRAFT_ROOT / name
    require(not target.exists() and not target.is_symlink(), 'Draft target already exists')
    out = portable.new_work_directory(out)
    out.mkdir(parents=True)
    render_build = out / 'render-build'
    render_plan_path = plan_path
    omitted_native_effects = []
    omitted_native_filters = []
    omitted_native_text_effects = []
    if backend == 'native-multitrack':
        omitted_native_effects = sorted({segment['name'] for track in plan['tracks']
                                         if track['type'] == 'effect'
                                         for segment in track['segments']})
        omitted_native_filters = sorted({segment['name'] for track in plan['tracks']
                                         if track['type'] == 'filter'
                                         for segment in track['segments']})
        omitted_native_text_effects = sorted({segment['text_effect']['name']
                                              for track in plan['tracks']
                                              if track['type'] == 'text'
                                              for segment in track['segments']
                                              if 'text_effect' in segment})
        if omitted_native_effects or omitted_native_filters or omitted_native_text_effects:
            render_plan = _native_preview_plan(plan)
            render_plan_path = out / 'native-render-plan.json'
            write_new(render_plan_path, runtime.packed(render_plan))
    portable.build(render_plan_path, render_build, ffprobe)
    render_export = out / 'render-export'
    render_font = font
    if fallback_font is not None:
        render_font = fallback_font['source']
    export_record = windows_export.run(render_build, render_export, ffmpeg, ffprobe,
                                      render_font, crf, preset, timeout)
    _, portable_record, render_timeline = portable.verify_build(render_build)
    require(digest(plan_path) == original_digest, 'Plan changed during the Windows render build')
    render_path = render_export / 'render.mp4'
    require(digest(render_path) == export_record['output_sha256'],
            'Rendered MP4 differs from its complete-decode record')
    media = export_record['media']
    render_media = {'audio': any(stream.get('codec_type') == 'audio'
                                 for stream in media.get('streams', []))}

    folder = out / 'draft'
    folder.mkdir()
    (folder / 'Resources').mkdir()
    bp = blueprint()
    media_assets = {}
    font_assets = {}
    native_resource_records = []
    if backend == 'flattened':
        resource = folder / 'Resources' / RESOURCE_NAME
        shutil.copyfile(render_path, resource)
        require(digest(resource) == export_record['output_sha256'],
                'Copied render differs from its verified source')
        timeline, material = build_timeline(plan, target, portable_record['duration_us'], render_media, bp)
        sidecar_materials = material
        cover_source = resource
    else:
        windows_multitrack.validate_features(plan)
        ffprobe_path = ffmpeg_tools.resolve_tool('ffprobe', ffprobe, 'JIANYING_FFPROBE')
        media_assets = windows_multitrack.inspect_media(plan, ffprobe_path)
        font_assets = native_fonts.collect_plan(plan)
        windows_multitrack.copy_assets(media_assets.values(), folder)
        windows_multitrack.copy_assets(list(font_assets.values()) +
                                       ([fallback_font] if fallback_font else []), folder)
        native_resource_records = windows_native_resources.prepare(plan, folder)
        timeline, registrations = windows_multitrack.build_timeline(
            plan, media_assets, target, bp, font_assets, fallback_font)
        write_new(folder / 'key_value.json', registrations)
        sidecar_materials = list(media_assets.values())
        portable.write_new(out / 'expected-timeline.json', timeline)
        cover_asset = next((asset for asset in media_assets.values() if asset['kind'] == 'video'), None)
        require(cover_asset is not None, 'Native multi-track draft needs a video source for its cover')
        cover_source = folder / cover_asset['relative']

    timeline_id = timeline['id']
    now = time.time_ns() // 1000
    helper = runtime.helper()
    helper._encrypt_metadata_from_memory(runtime.packed(timeline), folder / 'draft_content.json')
    require(helper._decrypt_metadata_in_memory(folder / 'draft_content.json') == timeline,
            'Windows draft timeline codec round-trip failed')
    content_cipher = (folder / 'draft_content.json').read_bytes()
    if backend == 'flattened':
        metadata = make_metadata(plan, target, timeline_id, material, now, portable_record['duration_us'])
    else:
        metadata = make_multitrack_metadata(plan, target, timeline_id, media_assets,
                                            now, portable_record['duration_us'])
    metadata['draft_timeline_materials_size_'] = sum(
        path.stat().st_size for path in (folder / 'Resources').rglob('*') if path.is_file()) + len(content_cipher)
    helper._encrypt_metadata_from_memory(runtime.packed(metadata), folder / 'draft_meta_info.json')
    require(helper._decrypt_metadata_in_memory(folder / 'draft_meta_info.json') == metadata,
            'Windows draft metadata codec round-trip failed')
    write_new(folder / 'template-2.tmp', content_cipher)

    ffmpeg_path = ffmpeg_tools.resolve_tool('ffmpeg', ffmpeg, 'JIANYING_FFMPEG')
    create_cover(cover_source, folder / 'draft_cover.jpg', ffmpeg_path)
    _write_sidecars(folder, bp, timeline, metadata, sidecar_materials, now,
                    portable_record['duration_us'])
    write_new(out / 'plan.json', plan_path.read_bytes())
    draft_files = files_manifest(folder)
    native_assets = list(media_assets.values()) + list(font_assets.values())
    if fallback_font:
        native_assets.append(fallback_font)
    record = {'schema': SCHEMA, 'runtime_profile': runtime_info['runtime_profile'],
              'application_sha256': runtime_info['application_sha256'],
              'videoeditor_sha256': runtime_info['videoeditor_sha256'],
              'blueprint_sha256': BLUEPRINT_SHA256, 'draft_name': name,
              'native_backend': backend,
              'target': str(target), 'draft_id': metadata['draft_id'],
              'timeline_id': timeline_id, 'duration_us': portable_record['duration_us'],
              'fps': plan['canvas']['fps'], 'canvas': plan['canvas'],
              'plan_sha256': digest(out / 'plan.json'),
              'render_build': 'render-build', 'render_build_sha256': digest(render_build / 'build.json'),
              'render_export': 'render-export', 'render_sha256': export_record['output_sha256'],
              'render_size': render_path.stat().st_size, 'draft_files': draft_files,
              'native_assets': [{'relative': item['relative'], 'sha256': item['sha256'],
                                'size': item['size'], 'local_id': item.get('local_id')}
                               for item in native_assets],
              'native_resources': native_resource_records,
              'media_dependencies': windows_multitrack.material_dependencies(
                  timeline, media_assets, font_assets, fallback_font, target,
                  native_resource_records)
                  if backend == 'native-multitrack' else [],
              'expected_timeline_sha256': digest(out / 'expected-timeline.json')
                  if backend == 'native-multitrack' else None,
              'native_effects': omitted_native_effects,
              'native_effects_omitted_from_ffmpeg_preview': bool(omitted_native_effects),
              'native_filters': omitted_native_filters,
              'native_filters_omitted_from_ffmpeg_preview': bool(omitted_native_filters),
              'native_text_effects': omitted_native_text_effects,
              'native_text_effects_omitted_from_ffmpeg_preview': bool(omitted_native_text_effects),
              'native_editable_draft': True,
              'editability': ('native multi-track video/audio/text/filter/effect clips'
                              if backend == 'native-multitrack' else
                              'single flattened clip; source tracks are rendered into one video segment'),
              'full_decode_passed': export_record['full_decode_passed'],
              'ui_preparation_used': False, 'live_written': False}
    write_new(out / 'build.json', record)
    verify_build(out)
    return {'status': 'built', 'build': str(out), 'target': str(target),
            'duration_us': record['duration_us'], 'native_editable_draft': True,
            'editability': record['editability'], 'full_decode_passed': True,
            'live_written': False}


def verify_native_filter_preview_note(record, plan):
    expected_filters = sorted({segment['name'] for track in plan['tracks']
                               if track['type'] == 'filter'
                               for segment in track['segments']})
    require(record.get('native_filters', []) == expected_filters
            and record.get('native_filters_omitted_from_ffmpeg_preview', False) is bool(expected_filters),
            'Native filter preview note differs from the plan')


def verify_native_text_effect_preview_note(record, plan):
    expected = sorted({segment['text_effect']['name'] for track in plan['tracks']
                       if track['type'] == 'text' for segment in track['segments']
                       if 'text_effect' in segment})
    require(record.get('native_text_effects', []) == expected
            and record.get('native_text_effects_omitted_from_ffmpeg_preview', False) is bool(expected),
            'Native text-effect preview note differs from the plan')


def _verify_multitrack_build(out, record, folder, content, metadata, target):
    expected_path = out / 'expected-timeline.json'
    require(digest(expected_path) == record.get('expected_timeline_sha256'),
            'Expected Windows multi-track timeline changed')
    expected = portable.read_json(expected_path)
    require(content == expected, 'Encrypted Windows multi-track timeline differs from its build')
    import native_edit
    from runtime_profiles import validate_timeline_schema
    validate_timeline_schema(content, runtime.PROFILE)
    native_edit.basic_validation(content)
    plan = read_json(out / 'plan.json')
    windows_multitrack.validate_features(plan)
    expected_effects = sorted({segment['name'] for track in plan['tracks']
                               if track['type'] == 'effect'
                               for segment in track['segments']})
    require(record.get('native_effects', []) == expected_effects
            and record.get('native_effects_omitted_from_ffmpeg_preview') is bool(expected_effects),
            'Native effect preview note differs from the plan')
    verify_native_filter_preview_note(record, plan)
    verify_native_text_effect_preview_note(record, plan)
    require(len(content.get('tracks', [])) == len(plan['tracks']),
            'Native multi-track count differs from its plan')
    for actual, wanted in zip(content['tracks'], plan['tracks']):
        require(actual.get('type') == wanted['type']
                and len(actual.get('segments', [])) == len(wanted['segments']),
                'Native track kind or segment count differs from its plan')
    dependencies = record.get('media_dependencies')
    require(isinstance(dependencies, list) and dependencies,
            'Native multi-track dependency inventory is missing')
    recorded_assets = record.get('native_assets')
    require(isinstance(recorded_assets, list) and recorded_assets,
            'Native multi-track asset inventory is missing')
    asset_manifest = windows_multitrack.verify_asset_manifest(folder, recorded_assets)
    resource_manifest = windows_native_resources.verify_files(
        record.get('native_resources', []), folder, plan)
    windows_native_resources.verify_bindings(
        content, plan, target, record.get('native_resources', []))
    media_assets = {item['relative']: item['sha256'] for item in recorded_assets
                    if item.get('local_id')}
    dependency_media = {item['relative']: item['sha256'] for item in dependencies
                        if item.get('relative', '').startswith('Resources/headless-media/')}
    require(dependency_media == media_assets,
            'Native multi-track media dependencies differ from the asset inventory')
    combined_manifest = {**asset_manifest, **resource_manifest}
    require(all(any(name == item['relative'] or name.startswith(item['relative'] + '/')
                    for name in combined_manifest) for item in dependencies),
            'Native multi-track dependency is absent from the asset inventory')
    for dependency in dependencies:
        relative = Path(dependency['relative'])
        require(relative.parts and not relative.is_absolute() and '..' not in relative.parts,
                'Unsafe native multi-track dependency path')
        path = folder / relative
        require(path.is_file() and not path.is_symlink()
                and runtime.digest(path) == dependency['sha256']
                and path.stat().st_size == dependency['size'],
                'Native multi-track dependency changed')
    materials = {item.get('local_material_id'): item
                 for bucket in ('videos', 'audios')
                 for item in content.get('materials', {}).get(bucket, [])}
    resolved_target = target.resolve()
    for item in materials.values():
        path = runtime.native_media_path(item.get('path', ''), target)
        require(resolved_target in path.parents,
                'Native multi-track material path is not draft-local')
        copied = folder / path.relative_to(resolved_target)
        require(copied.is_file() and not copied.is_symlink(),
                'Native multi-track material is missing from the build package')
    library = [item for group in metadata.get('draft_materials', [])
               if group.get('type') == 0 for item in group.get('value', [])]
    require({item.get('id') for item in library} == set(materials)
            and len(library) == len(materials),
            'Native multi-track local media-library registration differs')
    require(metadata.get('draft_id') == record.get('draft_id')
            and metadata.get('draft_name') == record.get('draft_name')
            and _normalized_path(metadata.get('draft_fold_path', '')) == _normalized_path(target)
            and _normalized_path(metadata.get('draft_root_path', '')) ==
            _normalized_path(runtime.DRAFT_ROOT)
            and metadata.get('tm_duration') == record.get('duration_us'),
            'Native multi-track draft metadata identity changed')


def verify_build(out):
    out = Path(out).resolve(strict=True)
    record = read_json(out / 'build.json')
    require(record.get('schema') == SCHEMA, 'Expected a verified Windows native draft build')
    require(record.get('runtime_profile') == runtime.PROFILE
            and record.get('application_sha256') == runtime.EXE_SHA256
            and record.get('videoeditor_sha256') == runtime.VIDEOEDITOR_SHA256
            and record.get('blueprint_sha256') == BLUEPRINT_SHA256,
            'Windows draft runtime provenance changed')
    require(digest(out / 'plan.json') == record.get('plan_sha256'), 'Plan changed after build')
    name = plan_name(record.get('draft_name'))
    target = runtime.DRAFT_ROOT / name
    require(record.get('target') == str(target), 'Windows draft target differs from its plan')
    render_build_relative = portable.relative_to(out / record['render_build'], out)
    render_build = (out / render_build_relative).resolve(strict=True)
    _, render_record, render_timeline = portable.verify_build(render_build)
    require(digest(render_build / 'build.json') == record.get('render_build_sha256'),
            'Portable render build changed')
    render_export_relative = portable.relative_to(out / record['render_export'], out)
    render_export = (out / render_export_relative).resolve(strict=True)
    export_record = read_json(render_export / 'result.json')
    require(export_record.get('schema') == windows_export.SCHEMA
            and export_record.get('status') == 'encoded-and-decoded'
            and export_record.get('full_decode_passed') is True
            and export_record.get('output_sha256') == record.get('render_sha256'),
            'FFmpeg render/export evidence is incomplete')
    require(render_record.get('duration_us') == record.get('duration_us')
            and render_timeline.get('fps') == record.get('fps'),
            'Windows rendered timeline differs from the native draft record')

    folder = (out / 'draft').resolve(strict=True)
    require(files_manifest(folder) == record.get('draft_files'), 'Draft package changed after build')
    helper = runtime.helper()
    content = helper._decrypt_metadata_in_memory(folder / 'draft_content.json')
    metadata = helper._decrypt_metadata_in_memory(folder / 'draft_meta_info.json')
    require(content.get('id') == record.get('timeline_id')
            and content.get('version') == 360000 and content.get('new_version') == '189.0.0',
            'Native Windows timeline schema or ID changed')
    require(content.get('fps') == float(record.get('fps'))
            and content.get('duration') == record.get('duration_us')
            and content.get('canvas_config', {}).get('width') == record['canvas']['width']
            and content.get('canvas_config', {}).get('height') == record['canvas']['height'],
            'Native timeline dimensions, frame rate, or duration changed')
    backend = record.get('native_backend', 'flattened')
    if backend == 'flattened':
        resource = folder / 'Resources' / RESOURCE_NAME
        require(digest(resource) == record.get('render_sha256')
                and resource.stat().st_size == record.get('render_size'),
                'Draft media differs from the verified rendered output')
        tracks = content.get('tracks', [])
        require(len(tracks) == 1 and tracks[0].get('type') == 'video'
                and len(tracks[0].get('segments', [])) == 1,
                'Windows native draft must contain one flattened main-track segment')
        segment = tracks[0]['segments'][0]
        videos = content.get('materials', {}).get('videos', [])
        video = next((item for item in videos if item.get('id') == segment.get('material_id')), None)
        require(video is not None and video.get('path') ==
                (target / 'Resources' / RESOURCE_NAME).as_posix()
                and video.get('duration') == record.get('duration_us'),
                'Native video segment has an invalid material dependency')
        require(segment.get('target_timerange') == {'start': 0, 'duration': record['duration_us']}
                and segment.get('source_timerange') == {'start': 0, 'duration': record['duration_us']},
                'Native video timing differs from the rendered duration')
    else:
        require(backend == 'native-multitrack', 'Unknown Windows native build backend')
        _verify_multitrack_build(out, record, folder, content, metadata, target)
    require(metadata.get('draft_id') == record.get('draft_id')
            and metadata.get('draft_name') == name
            and metadata.get('draft_fold_path') == target.as_posix()
            and metadata.get('draft_root_path') == str(runtime.DRAFT_ROOT),
            'Native Windows draft metadata identity changed')
    return out, record, content


def _verify_multitrack_live(target, record, content, metadata, expected_timeline):
    require(isinstance(expected_timeline, dict), 'Expected native multi-track timeline is missing')
    import native_edit
    from runtime_profiles import validate_timeline_schema
    validate_timeline_schema(content, runtime.PROFILE)
    expected, omitted_defaults = normalize_windows_saved_defaults(
        expected_timeline, content)
    expected = windows_multitrack.normalize_paths(expected, target)
    actual = windows_multitrack.normalize_paths(content, target)
    provenance_fields = normalize_windows_saved_provenance(expected, actual)
    expected_text_effect_ids = {item.get('id') for item in
                                expected.get('materials', {}).get('effects', [])
                                if item.get('type') == 'text_effect'}
    windows_native_resources.normalize_duplicate_text_effect_materials(
        actual, expected_text_effect_ids)
    native_edit.basic_validation(actual)
    quantized = []
    tolerance = (1_000_000 + int(float(record['fps'])) - 1) // int(float(record['fps']))
    resource_records = record.get('native_resources', [])
    windows_native_resources.verify_recorded_files(resource_records, target)
    windows_native_resources.normalize_saved_timeline(
        expected, actual, target, resource_records)
    native_edit.compare_saved_timeline(expected, actual, runtime.PROFILE,
                                       frame_tolerance=tolerance, quantized=quantized)
    resource_bindings = windows_native_resources.verify_live_bindings(
        actual, expected, target, resource_records)
    dependencies = {item['relative']: item for item in record.get('media_dependencies', [])}
    require(dependencies, 'Native multi-track dependency inventory is missing')
    for relative, item in dependencies.items():
        path = target / Path(relative)
        require(path.is_file() and not path.is_symlink()
                and runtime.digest(path) == item['sha256']
                and path.stat().st_size == item['size'],
                'Published native multi-track dependency changed')
    materials = {item.get('local_material_id'): item
                 for bucket in ('videos', 'audios')
                 for item in content.get('materials', {}).get(bucket, [])}
    for material in materials.values():
        path = runtime.native_media_path(material.get('path', ''), target)
        require(path.is_file() and path.parent.is_relative_to(target.resolve()),
                'Published native multi-track material path is not draft-local')
    library = [item for group in metadata.get('draft_materials', [])
               if group.get('type') == 0 for item in group.get('value', [])]
    require({item.get('id') for item in library} == set(materials)
            and len(library) == len(materials),
            'Published native multi-track media-library registration differs')
    return quantized, omitted_defaults, provenance_fields, resource_bindings


def normalize_windows_saved_defaults(expected, actual):
    """Normalize only root defaults observed omitted by Windows Jianying 11.6."""
    expected = deepcopy(expected)
    old_platform = expected.get('platform', {})
    new_platform = actual.get('platform', {})
    save_stamp = actual.get('last_modified_platform', {})
    app_version = runtime.APP_VERSION.rsplit('.', 1)[0]
    observed_save = (
        runtime.PROFILE == 'jy14-headless-windows-11.6.0.14552'
        and expected.get('new_version') == actual.get('new_version') == '189.0.0'
        and expected.get('version') == actual.get('version') == 360000
        and old_platform.get('os') == new_platform.get('os') == 'windows'
        and old_platform.get('app_version') == new_platform.get('app_version') == app_version
        and save_stamp.get('os') == 'windows'
        and save_stamp.get('app_version') == app_version)
    if not observed_save:
        return expected, []
    omitted = []
    defaults = {
        ('color_space',): -1,
        ('draft_type',): 'video',
        ('source',): 'default',
        ('config', 'adjust_max_index'): 1,
        ('config', 'combination_max_index'): 1,
        ('config', 'extract_audio_last_index'): 1,
        ('config', 'lyrics_sync'): True,
        ('config', 'maintrack_adsorb'): True,
        ('config', 'multi_language_current'): 'none',
        ('config', 'multi_language_main'): 'none',
        ('config', 'multi_language_mode'): 'none',
        ('config', 'original_sound_last_index'): 1,
        ('config', 'record_audio_last_index'): 1,
        ('config', 'sticker_max_index'): 1,
        ('config', 'subtitle_sync'): True,
        ('function_assistant_info', 'auto_adjust_fixed_value'): 50,
        ('function_assistant_info', 'color_correction_fixed_value'): 50,
        ('function_assistant_info', 'fps', 'den'): 1,
    }
    for path, default in defaults.items():
        expected_parent, actual_parent = expected, actual
        actual_context_exists = True
        for key in path[:-1]:
            expected_parent = expected_parent.get(key, {}) if isinstance(expected_parent, dict) else {}
            if not isinstance(actual_parent, dict) or key not in actual_parent:
                actual_context_exists = False
                break
            actual_parent = actual_parent[key]
        key = path[-1]
        if (actual_context_exists and isinstance(actual_parent, dict)
                and key not in actual_parent and expected_parent.get(key) == default):
            del expected_parent[key]
            omitted.append('/' + '/'.join(path))
    return expected, omitted


def normalize_windows_saved_provenance(expected, actual):
    """Accept only Windows 11.6's observed empty-to-machine device stamps."""
    stamp = actual.get('last_modified_platform', {})
    expected_stamp = expected.get('last_modified_platform', {})
    platform = actual.get('platform', {})
    expected_platform = expected.get('platform', {})
    app_version = runtime.APP_VERSION.rsplit('.', 1)[0]
    observed_save = (
        runtime.PROFILE == 'jy14-headless-windows-11.6.0.14552'
        and expected.get('new_version') == actual.get('new_version') == '189.0.0'
        and expected.get('version') == actual.get('version') == 360000
        and expected.get('platform', {}).get('os') == 'windows'
        and actual.get('platform', {}).get('os') == 'windows'
        and stamp.get('os') == 'windows'
        and stamp.get('app_version') == app_version
        and expected_stamp.get('app_version') == app_version)
    if not observed_save:
        return []
    changed = []
    for key in ('device_id', 'mac_address'):
        old = expected_platform.get(key)
        old_stamp = expected_stamp.get(key)
        new = stamp.get(key)
        new_platform = platform.get(key)
        if old == old_stamp == '' and new == new_platform and new != old:
            require(isinstance(new, str) and 0 < len(new) <= 256,
                    'Invalid Windows saved provenance field: ' + key)
            expected_platform[key] = new
            expected_stamp[key] = new
            changed.append(key)
    return changed


def verify_live_package(target, record, content, metadata, expected_timeline=None):
    target = Path(target)
    target_info = target.lstat()
    require(stat.S_ISDIR(target_info.st_mode) and not target.is_symlink()
            and not getattr(target_info, 'st_file_attributes', 0) & 0x400,
            'Published Windows Jianying draft folder is unavailable')
    root = target.resolve(strict=True)
    for path in root.rglob('*'):
        info = path.lstat()
        require(not path.is_symlink()
                and not getattr(info, 'st_file_attributes', 0) & 0x400,
                'Published draft contains a reparse point: ' + str(path))
        if path.is_dir():
            continue
        require(path.is_file() and path.resolve().is_relative_to(root),
                'Published draft contains a nonregular or external file')
    require(content.get('id') == record.get('timeline_id')
            and content.get('version') == 360000
            and content.get('new_version') == '189.0.0'
            and content.get('duration') == record.get('duration_us'),
            'Published timeline identity or duration changed')
    fps = content.get('fps')
    require((fps is None or fps == float(record['fps']))
            and content.get('canvas_config', {}).get('width') == record['canvas']['width']
            and content.get('canvas_config', {}).get('height') == record['canvas']['height'],
            'Published timeline dimensions or frame rate changed')

    duration = record['duration_us']
    backend = record.get('native_backend', 'flattened')
    resource = None
    quantized = []
    omitted_defaults = []
    provenance_fields = []
    native_resource_bindings = []
    if backend == 'flattened':
        resource = runtime._regular_file(target / 'Resources' / RESOURCE_NAME, 'Published render')
        require(digest(resource) == record.get('render_sha256')
                and resource.stat().st_size == record.get('render_size'),
                'Published draft media differs from the verified rendered output')
        tracks = content.get('tracks', [])
        require(len(tracks) == 1 and tracks[0].get('type') == 'video'
                and len(tracks[0].get('segments', [])) == 1,
                'Published Windows draft must contain one flattened main-track segment')
        segment = tracks[0]['segments'][0]
        for field in ('target_timerange', 'source_timerange'):
            timing = segment.get(field, {})
            require(isinstance(timing, dict) and timing.get('start', 0) == 0
                    and timing.get('duration') == duration,
                    'Published video segment timing differs from the rendered duration')
        videos = content.get('materials', {}).get('videos', [])
        video = next((item for item in videos if item.get('id') == segment.get('material_id')), None)
        require(video is not None and video.get('duration') == duration
                and video.get('width') == record['canvas']['width']
                and video.get('height') == record['canvas']['height'],
                'Published video segment has an invalid material dependency')
        media_path = str(video.get('path', '')).replace('\\', '/').casefold()
        require(media_path.endswith('/resources/' + RESOURCE_NAME.casefold()),
                'Published video material no longer points to its bundled render')
    else:
        require(backend == 'native-multitrack', 'Unknown Windows native build backend')
        quantized, omitted_defaults, provenance_fields, native_resource_bindings = _verify_multitrack_live(
            target, record, content, metadata, expected_timeline)

    target_path = target.as_posix()
    require(metadata.get('draft_id') == record.get('draft_id')
            and metadata.get('draft_name') == record.get('draft_name')
            and _normalized_path(metadata.get('draft_fold_path', '')) == _normalized_path(target)
            and _normalized_path(metadata.get('draft_root_path', '')) ==
            _normalized_path(runtime.DRAFT_ROOT)
            and metadata.get('tm_duration') == duration,
            'Published Windows draft metadata identity changed')
    library_records = [item for group in metadata.get('draft_materials', [])
                       if group.get('type') == 0 for item in group.get('value', [])]
    if backend == 'flattened':
        require(len(library_records) == 1
                and library_records[0].get('id') == video.get('local_material_id')
                and library_records[0].get('duration') == duration
                and str(library_records[0].get('file_Path', '')).replace('\\', '/') ==
                './Resources/' + RESOURCE_NAME,
                'Published media-library identity changed')
    require(metadata.get('draft_timeline_materials_size_', 0) > 0,
            'Published draft material size is invalid')
    return {'target': str(target), 'draft_id': record['draft_id'],
            'timeline_id': record['timeline_id'], 'duration_us': duration,
            'tracks': len(content.get('tracks', [])), 'native_editable_draft': True,
            'editability': record['editability'],
            'resource_sha256': digest(resource) if resource else None,
            'render_size': resource.stat().st_size if resource else None,
            'metadata_size': metadata['draft_timeline_materials_size_'],
            'frame_quantization': quantized,
            'native_defaults_omitted': omitted_defaults,
            'native_resource_bindings': native_resource_bindings,
            'native_save_device_fields_restamped': provenance_fields}


def verify_live_index(root, record, target, metadata):
    require(_normalized_path(root.get('root_path', '')) ==
            _normalized_path(runtime.DRAFT_ROOT), 'Jianying home-index root path changed')
    entries = [entry for entry in root.get('all_draft_store', [])
               if entry.get('draft_id') == record['draft_id']
               and _normalized_path(entry.get('draft_fold_path', '')) == _normalized_path(target)]
    require(len(entries) == 1, 'Published draft is absent or duplicated in the Jianying home index')
    entry = entries[0]
    require(_normalized_path(entry.get('draft_json_file', '')) ==
            _normalized_path(target / 'draft_content.json')
            and entry.get('draft_name') == record['draft_name']
            and entry.get('draft_timeline_materials_size') ==
            metadata.get('draft_timeline_materials_size_'),
            'Published draft home-index identity changed')
    return entry


def index_entry(metadata, target):
    entry = {key: deepcopy(value) for key, value in metadata.items()
             if key.startswith(('draft_', 'tm_', 'cloud_', 'pippit_'))
             and key not in {'draft_materials', 'draft_materials_copied_info',
                             'draft_segment_extra_info', 'draft_enterprise_info',
                             'draft_timeline_materials_size_'}}
    entry.update(draft_cover=str(target / 'draft_cover.jpg'),
                 draft_json_file=str(target / 'draft_content.json'),
                 draft_timeline_materials_size=metadata['draft_timeline_materials_size_'],
                 streaming_edit_draft_ready=True)
    return entry


def _replace_existing_file(destination, replacement):
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    function = kernel32.ReplaceFileW
    function.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                         ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
    function.restype = ctypes.c_int
    if not function(str(destination), str(replacement), None, 0x2, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def _normalized_path(value):
    return os.path.normcase(os.path.abspath(str(value)))


def publish(out, audit, resume=False):
    out, record, _ = verify_build(out)
    helper = runtime.helper()
    runtime_info = helper._validate_runtime_environment()
    require(runtime_info['runtime_profile'] == record.get('runtime_profile'),
            'Installed Jianying runtime differs from this build')
    helper._ensure_editor_closed(True)
    target = Path(record['target'])
    require(target.parent.resolve() == runtime.DRAFT_ROOT.resolve()
            and not target.is_symlink(), 'Invalid Windows Jianying draft target')
    require(target.exists() == resume,
            'Use resume-publish only for an unchanged already-staged draft')
    if resume:
        require(target.is_dir() and files_manifest(target) == record['draft_files'],
                'Resume refused because the staged draft differs from this build')
    audit = portable.new_work_directory(audit)
    lock, identity = helper._acquire_directory_transaction_lock(runtime.DRAFT_ROOT)
    phase = 'locked'
    temporary = stage = None
    try:
        root_path = runtime.DRAFT_ROOT / 'root_meta_info.json'
        root = helper._snapshot_file(root_path, 'home index')
        original = helper._parse_strict_json(root.content, 'home index')
        require(_normalized_path(original.get('root_path', '')) ==
                _normalized_path(runtime.DRAFT_ROOT), 'Home index root path mismatch')
        require(isinstance(original.get('all_draft_store'), list)
                and type(original.get('draft_ids')) is int,
                'Unexpected Jianying home index schema')
        conflicts = [entry for entry in original['all_draft_store']
                     if _normalized_path(entry.get('draft_fold_path', '')) == _normalized_path(target)
                     or entry.get('draft_id') == record['draft_id']]
        if conflicts:
            require(resume and len(conflicts) == 1
                    and conflicts[0].get('draft_id') == record['draft_id']
                    and _normalized_path(conflicts[0].get('draft_fold_path', '')) == _normalized_path(target),
                    'Draft registration conflicts with an existing home entry')
            result = verify_live(out)
            result.update(status='already_registered', index_written=False, audit=str(audit))
            write_new(audit / 'result.json', result)
            return result

        metadata = helper._decrypt_metadata_in_memory(out / 'draft' / 'draft_meta_info.json')
        updated = deepcopy(original)
        updated['all_draft_store'].insert(0, index_entry(metadata, target))
        updated['draft_ids'] += 1
        payload = runtime.packed(updated)
        temporary = runtime.DRAFT_ROOT / ('.root_meta_info.headless-' + uuid.uuid4().hex + '.tmp')
        write_new(temporary, payload)
        write_new(audit / 'root_meta_info.original.json', root.content)

        if not resume:
            stage = runtime.DRAFT_ROOT / ('.jy14-headless-' + uuid.uuid4().hex)
            shutil.copytree(out / 'draft', stage, copy_function=shutil.copy2)
            require(files_manifest(stage) == record['draft_files'], 'Staged Windows draft differs from build')
            helper._ensure_editor_closed(True)
            helper._revalidate_snapshot(root, 'before placing the draft')
            require(runtime._directory_identity(runtime.DRAFT_ROOT) == identity,
                    'Draft root identity changed during publishing')
            os.rename(stage, target)
            phase = 'draft_placed'

        write_new(audit / 'prepared.json', {'target': str(target),
                                            'index_sha256': digest(temporary),
                                            'resumed': resume})
        helper._ensure_editor_closed(True)
        helper._revalidate_snapshot(root, 'immediately before home-index replacement')
        require(files_manifest(target) == record['draft_files'],
                'Published Windows draft changed before registration')
        require(temporary.read_bytes() == payload, 'Prepared Windows home index changed')
        _replace_existing_file(root_path, temporary)
        temporary = None
        phase = 'index_replaced'
        after = read_json(root_path)
        require(after == updated and after['all_draft_store'][1:] == original['all_draft_store'],
                'Unrelated home-index entries changed')
        result = verify_live(out)
        result.update(status='created', audit=str(audit), index_written=True,
                      original_index_sha256=root.sha256, current_index_sha256=digest(root_path),
                      ui_preparation_used=False)
        write_new(audit / 'result.json', result)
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
            write_new(audit / 'failure.json', failure)
        except OSError:
            pass
        raise ValueError('Windows publish failed at ' + phase + ': ' + str(error)
                         + '; audit retained at ' + str(audit)) from error
    finally:
        helper._release_directory_transaction_lock(lock)


@_with_windows_shared_runtime
def verify_live(out):
    out, record, _ = verify_build(out)
    target = Path(record['target'])
    runtime_info = runtime.doctor()
    require(runtime_info['runtime_profile'] == record.get('runtime_profile')
            and runtime_info['application_sha256'] == record.get('application_sha256')
            and runtime_info['videoeditor_sha256'] == record.get('videoeditor_sha256'),
            'Installed Jianying runtime differs from this build')
    helper = runtime.helper()
    content = helper._decrypt_metadata_in_memory(target / 'draft_content.json')
    metadata = helper._decrypt_metadata_in_memory(target / 'draft_meta_info.json')
    expected = (portable.read_json(out / 'expected-timeline.json')
                if record.get('native_backend') == 'native-multitrack' else None)
    result = verify_live_package(target, record, content, metadata, expected)
    root = read_json(runtime.DRAFT_ROOT / 'root_meta_info.json')
    verify_live_index(root, record, target, metadata)
    result.update(status='verified', files_sha256=digest(target / 'draft_content.json'))
    return result


@_with_windows_shared_runtime
def inspect_draft(value, out):
    runtime_info = runtime.doctor()
    helper = runtime.helper()
    helper._ensure_editor_closed(True)
    root = Path(runtime.DRAFT_ROOT).resolve(strict=True)
    source = Path(value)
    require(source.is_absolute() and not source.is_symlink() and source.is_dir(),
            'Expected an absolute Windows Jianying draft directory')
    source = source.resolve(strict=True)
    require(source.parent == root, 'Draft must be a direct child of the Jianying draft root')
    before = files_manifest(source)
    content = helper._decrypt_metadata_in_memory(source / 'draft_content.json')
    metadata = helper._decrypt_metadata_in_memory(source / 'draft_meta_info.json')
    windows_native_resources.normalize_duplicate_text_effect_materials(content)
    require(metadata.get('draft_id') and metadata.get('draft_name'),
            'Draft metadata identity is incomplete')
    draft_path = metadata.get('draft_fold_path')
    require(isinstance(draft_path, str) and Path(draft_path).resolve() == source,
            'Draft metadata path does not match its folder')
    require(isinstance(content.get('id'), str) and content['id'],
            'Draft timeline identity is missing')
    require(isinstance(content.get('tracks'), list) and
            isinstance(content.get('materials'), dict), 'Draft timeline structure is invalid')

    materials = {}
    for bucket, values in content['materials'].items():
        require(isinstance(values, list), 'Draft material bucket is invalid')
        for material in values:
            require(isinstance(material, dict) and isinstance(material.get('id'), str)
                    and material['id'] not in materials, 'Draft material identity is invalid or duplicated')
            materials[material['id']] = (bucket, material)

    from windows_compound import check_sidecars, graph, validate as validate_compound
    validate_compound(content, _basic_windows_validation)
    nested_timelines = []
    for owner, child in graph(content):
        if owner is None:
            continue
        child_materials = {item['id']: (bucket, item)
                           for bucket, values in child.get('materials', {}).items()
                           if isinstance(values, list) for item in values}
        child_tracks = []
        for child_track in child.get('tracks', []):
            child_segments = []
            for child_segment in child_track.get('segments', []):
                bucket, material = child_materials[child_segment['material_id']]
                item = {'id': child_segment['id'], 'material_id': child_segment['material_id'],
                        'material_bucket': bucket, 'material_type': material.get('type'),
                        'target_timerange': child_segment.get('target_timerange', {}),
                        'source_timerange': child_segment.get('source_timerange', {}),
                        'speed': child_segment.get('speed', 1), 'volume': child_segment.get('volume', 1)}
                if bucket == 'texts':
                    item['text'] = runtime._parse_strict_json(
                        material['content'].encode('utf-8'), 'Nested text material').get('text', '')
                child_segments.append(item)
            child_tracks.append({'id': child_track['id'], 'type': child_track.get('type'),
                                 'name': child_track.get('name', ''), 'segments': child_segments})
        nested_timelines.append({'id': child['id'], 'name': child.get('name', ''),
                                 'owner_material_id': owner['id'],
                                 'duration_us': child.get('duration', 0), 'tracks': child_tracks})
    import native_edit
    checked_sidecars = check_sidecars(content, source, source, native_edit.preserved)

    seen = set(materials)
    tracks = []
    timeline_end = 0
    for track in content['tracks']:
        require(isinstance(track, dict) and isinstance(track.get('id'), str)
                and track['id'] not in seen, 'Draft track identity is invalid or duplicated')
        seen.add(track['id'])
        require(isinstance(track.get('segments'), list), 'Draft track segments are invalid')
        segments = []
        for segment in track['segments']:
            require(isinstance(segment, dict) and isinstance(segment.get('id'), str)
                    and segment['id'] not in seen, 'Draft segment identity is invalid or duplicated')
            seen.add(segment['id'])
            material_id = segment.get('material_id')
            require(material_id in materials, 'Draft segment has a dangling material reference')
            extra_refs = segment.get('extra_material_refs', [])
            require(isinstance(extra_refs, list) and
                    all(isinstance(ref, str) and ref in materials for ref in extra_refs),
                    'Draft segment has a dangling extra material reference')
            target_range = segment.get('target_timerange')
            source_range = segment.get('source_timerange', {})
            require(isinstance(target_range, dict) and isinstance(source_range, dict),
                    'Draft segment time range is invalid')
            start = portable.integer(target_range.get('start', 0), 'Segment start')
            duration = portable.integer(target_range.get('duration'), 'Segment duration', 1)
            timeline_end = max(timeline_end, start + duration)
            bucket, material = materials[material_id]
            item = {'id': segment['id'], 'material_id': material_id,
                    'material_bucket': bucket, 'material_type': material.get('type'),
                    'target_timerange': {'start': start, 'duration': duration},
                    'source_timerange': {
                        'start': portable.integer(source_range.get('start', 0), 'Source start'),
                        'duration': portable.integer(source_range.get('duration', duration),
                                                     'Source duration', 1)},
                    'speed': segment.get('speed', 1), 'volume': segment.get('volume', 1),
                    'extra_material_refs': len(extra_refs),
                    'keyframe_channels': len(segment.get('common_keyframes', []))}
            if bucket == 'texts':
                text_content = material.get('content')
                require(isinstance(text_content, str), 'Draft text material is invalid')
                text_material = runtime._parse_strict_json(text_content.encode('utf-8'), 'Text material')
                item['text'] = text_material.get('text', '')
            segments.append(item)
        tracks.append({'id': track['id'], 'type': track.get('type'),
                       'name': track.get('name', ''), 'segments': segments})

    require(files_manifest(source) == before, 'Draft changed while it was inspected')
    output = Path(out)
    require(output.is_absolute() and not output.exists() and not output.is_symlink(),
            'Inspection output must be a new absolute file')
    output = output.resolve()
    require(source not in output.parents and root not in output.parents,
            'Inspection output cannot be inside the live draft tree')
    report = {'schema': 'jy14-windows-draft-inspection/v1', 'read_only': True,
              'source_written': False, 'runtime_profile': runtime_info['runtime_profile'],
              'draft': {'path': str(source), 'id': metadata['draft_id'],
                        'name': metadata['draft_name']},
              'timeline': {'id': content['id'], 'duration_us': timeline_end,
                           'declared_duration_us': content.get('duration'),
                           'fps': content.get('fps', 30),
                           'canvas': content.get('canvas_config', {}),
                           'tracks': tracks, 'nested_timelines': nested_timelines,
                           'compound_sidecars': checked_sidecars},
              'source_files': before}
    write_new(output, report)
    return {'status': 'inspected', 'inspection': str(output),
            'tracks': len(tracks), 'source_written': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('doctor')
    inspect = sub.add_parser('inspect')
    inspect.add_argument('--draft', required=True)
    inspect.add_argument('--out', required=True)
    create = sub.add_parser('build')
    create.add_argument('--plan', required=True)
    create.add_argument('--out', required=True)
    create.add_argument('--font')
    create.add_argument('--ffmpeg')
    create.add_argument('--ffprobe')
    create.add_argument('--crf', type=int, default=18)
    create.add_argument('--preset', default='medium')
    create.add_argument('--timeout', type=int, default=600)
    create.add_argument('--backend', choices=('flattened', 'native-multitrack'), default='native-multitrack')
    verify = sub.add_parser('verify-build')
    verify.add_argument('--build', required=True)
    live = sub.add_parser('verify-live')
    live.add_argument('--build', required=True)
    live.add_argument('--report')
    convert = sub.add_parser('from-compiled')
    convert.add_argument('--compiled', required=True)
    convert.add_argument('--name', required=True)
    convert.add_argument('--out', required=True)
    convert.add_argument('--sound', action='append', default=[])
    convert.add_argument('--ffprobe')
    sound = sub.add_parser('cached-sound')
    sound.add_argument('--name', required=True)
    sound.add_argument('--source', help='validate a local override instead of the packaged default')
    sound.add_argument('--ffprobe')
    create = sub.add_parser('create')
    create.add_argument('--plan', required=True)
    create.add_argument('--work', required=True)
    create.add_argument('--font')
    create.add_argument('--ffmpeg')
    create.add_argument('--ffprobe')
    create.add_argument('--crf', type=int, default=18)
    create.add_argument('--preset', default='medium')
    create.add_argument('--timeout', type=int, default=600)
    create.add_argument('--backend', choices=('flattened', 'native-multitrack'), default='native-multitrack')
    for name in ('publish', 'resume-publish'):
        command = sub.add_parser(name)
        command.add_argument('--build', required=True)
        command.add_argument('--audit', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'doctor':
            result = runtime.doctor()
        elif args.command == 'inspect':
            result = inspect_draft(args.draft, args.out)
        elif args.command == 'build':
            result = build(args.plan, args.out, args.ffmpeg, args.ffprobe, args.font,
                           args.crf, args.preset, args.timeout, args.backend)
        elif args.command == 'verify-build':
            _, result, _ = verify_build(args.build)
        elif args.command == 'verify-live':
            result = verify_live(args.build)
            if args.report:
                write_new(args.report, result)
        elif args.command == 'from-compiled':
            result = from_compiled(args.compiled, args.name, args.out, args.sound, args.ffprobe)
        elif args.command == 'cached-sound':
            result = inspect_local_sound(args.name, args.source, args.ffprobe)
        elif args.command == 'create':
            work = portable.new_work_directory(args.work)
            work.mkdir(parents=True)
            build(args.plan, work / 'build', args.ffmpeg, args.ffprobe, args.font,
                  args.crf, args.preset, args.timeout, args.backend)
            result = publish(work / 'build', work / 'audit')
        else:
            result = publish(args.build, args.audit, resume=args.command == 'resume-publish')
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        print('Windows native draft failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
