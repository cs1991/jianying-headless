"""Native multi-track timeline assembly for the pinned Windows Jianying build."""
from copy import deepcopy
import json
import os
from pathlib import Path
import uuid

import jy14_headless as native_builder
import native_edit
import native_fonts
import native_effects
import native_motion
import windows_portable as portable
import windows_native_resources as native_resources
import windows_runtime as runtime

STILL_CAPACITY_US = 10_800_000_000
DEFAULT_FONT = 'Resources/Font/SystemFont/zh-hans.ttf'


def require(value, message):
    if not value:
        raise ValueError(message)


def validate_features(plan):
    require(isinstance(plan, dict), 'Windows native multi-track plan must be an object')
    require(isinstance(plan.get('tracks'), list) and plan['tracks'],
            'Windows native multi-track requires at least one timeline track')
    require(all(isinstance(track, dict) for track in plan['tracks']),
            'Windows native timeline tracks must be objects')
    require(plan['tracks'][0].get('type') == 'video',
            'Windows native multi-track requires the main video track first')
    effect_tracks = [index for index, track in enumerate(plan['tracks'])
                     if track.get('type') == 'effect']
    filter_tracks = [index for index, track in enumerate(plan['tracks'])
                     if track.get('type') == 'filter']
    require(len(effect_tracks) <= 1, 'Windows native effect capture supports one effect track')
    require(len(filter_tracks) <= 1, 'Windows native filter capture supports one filter track')
    main_segments = plan['tracks'][0].get('segments')
    require(isinstance(main_segments, list) and main_segments,
            'Windows native main video track needs at least one segment')
    require(all(isinstance(segment, dict) for segment in main_segments),
            'Windows native main video segments must be objects')
    main_end = max(portable.integer(segment.get('start_us', 0), 'Main video start')
                   + portable.integer(segment.get('duration_us'), 'Main video duration', 1)
                   for segment in main_segments)
    for track_index, track in enumerate(plan.get('tracks', [])):
        kind = track.get('type')
        prior_main_end = 0
        if kind == 'video' and track_index == 0:
            for segment in main_segments:
                start = portable.integer(segment.get('start_us', 0), 'Main video start')
                duration = portable.integer(segment.get('duration_us'), 'Main video duration', 1)
                require(abs(start - prior_main_end) <= 1,
                        'Windows native main video must be continuous from time zero')
                prior_main_end = start + duration
        if kind in {'effect', 'filter'}:
            require(track.get('segments'), 'Every Windows native track needs at least one segment')
            require(isinstance(track.get('name', kind), str)
                    and track.get('name', kind).strip(), 'Track name must be text')
            prior_end = 0
            for segment in track['segments']:
                allowed = ({'start_us', 'duration_us', 'name', 'params'} if kind == 'effect'
                           else {'start_us', 'duration_us', 'name', 'intensity'})
                require(set(segment) <= allowed,
                        'Windows native ' + kind + ' segment has unsupported fields')
                key = kind + '/' + str(segment.get('name', ''))
                require(key in native_resources.SUPPORTED_KEYS,
                        'Windows native ' + kind + ' has no reviewed 11.6 capture profile')
                start = portable.integer(segment.get('start_us', 0), 'Effect start')
                duration = portable.integer(segment.get('duration_us'), 'Effect duration', 1)
                if kind == 'effect':
                    params = segment.get('params', {})
                    require(isinstance(params, dict) and not set(params) - {'speed', 'range'},
                            'Unsupported Windows native effect parameters')
                    defaults = {'speed': .5, 'range': .5}
                    for name, default in defaults.items():
                        portable.number(params.get(name, default), 'Effect ' + name, 0, 1)
                else:
                    portable.number(segment.get('intensity', 1.0), 'Filter intensity', 0, 1)
                require(start >= prior_end and start + duration <= main_end,
                        'Windows native ' + kind + ' segments must be ordered and fit the main video')
                prior_end = start + duration
            continue
        require(kind in {'video', 'audio', 'text'},
                'Windows native multi-track currently supports video, audio and text tracks')
        require(track.get('segments'), 'Every Windows native track needs at least one segment')
        for segment in track.get('segments', []):
            native_motion.validate(segment, kind)
            if 'text_effect' in segment:
                effect = segment['text_effect']
                require(kind == 'text' and isinstance(effect, dict)
                        and set(effect) == {'name'} and isinstance(effect['name'], str)
                        and 'text-effect/' + effect['name'] in native_resources.SUPPORTED_KEYS,
                        'Windows native text effect has no reviewed 11.6 capture profile')
                require(not {'color', 'border_color', 'border_width'}.intersection(segment),
                        'Captured Windows text effect owns fill and stroke')
            if 'transition_out' in segment:
                transition = segment['transition_out']
                require(track_index == 0 and kind == 'video'
                        and isinstance(transition, dict)
                        and transition.get('name') in native_effects.TRANSITIONS,
                        'Windows native transition needs a reviewed main-track resource')
            require(not (kind == 'text' and 'rotation' in segment),
                    'Windows native text rotation needs a captured Windows material profile')


def inspect_media(plan, ffprobe):
    assets = {}
    for track in plan['tracks']:
        if track['type'] in {'text', 'filter', 'effect'}:
            continue
        for segment in track['segments']:
            path = portable.regular_file(segment['source'], 'Media')
            key = str(path)
            if key in assets:
                continue
            asset = portable.probe(path, ffprobe)
            if asset['kind'] == 'audio':
                media_type = 'music'
            elif path.suffix.lower() == '.gif':
                media_type = 'gif'
            elif asset['still']:
                media_type = 'photo'
            else:
                media_type = 'video'
            decoded_duration = asset['duration_us']
            if media_type in {'photo', 'gif'}:
                asset['duration_us'] = STILL_CAPACITY_US
                asset['decoded_duration_us'] = decoded_duration
            asset.update(media_type=media_type,
                         local_id=str(uuid.uuid4()).upper(),
                         relative='Resources/headless-media/' + asset['sha256'] + path.suffix.lower())
            assets[key] = asset
    return assets


def default_font_asset(font=None):
    if font is not None:
        return native_fonts.asset_for(font)
    system_fonts = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
    candidates = [runtime.APP_ROOT / DEFAULT_FONT] + [system_fonts / name for name in
                  ('msyh.ttc', 'simhei.ttf', 'arial.ttf')]
    source = next((path for path in candidates if path.is_file()), None)
    require(source is not None, 'No local default font found; specify --font or segment font_path')
    source = runtime._regular_file(source, 'Windows default font')
    fingerprint = runtime.digest(source)
    suffix = source.suffix.lower()
    asset = {'source': str(source), 'sha256': fingerprint, 'size': source.stat().st_size,
             'format': suffix[1:], 'relative': 'Resources/headless-fonts/' + fingerprint + suffix}
    if suffix in {'.ttc', '.otc'}:
        asset['collection_face_index'] = 0
    return asset


def plan_fallback_font(plan, font=None):
    """Resolve a default only for captions that actually need one."""
    needs_default = any('font_path' not in segment for track in plan['tracks']
                        if track.get('type') == 'text' for segment in track['segments'])
    return default_font_asset(font) if needs_default else None


def copy_assets(assets, folder):
    for asset in assets:
        source = portable.regular_file(asset['source'], 'Asset source')
        require(runtime.digest(source) == asset['sha256'], 'Asset changed before copying')
        destination = folder / asset['relative']
        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists():
            with source.open('rb') as src, destination.open('xb') as dst:
                for block in iter(lambda: src.read(1024 * 1024), b''):
                    dst.write(block)
                dst.flush()
                os.fsync(dst.fileno())
        require(not destination.is_symlink()
                and runtime.digest(destination) == asset['sha256']
                and destination.stat().st_size == asset['size'],
                'Copied native asset differs from its snapshot')


def _set_default_text_font(timeline, target, fallback):
    wanted = str(target / fallback['relative'])
    changed = 0
    for material in timeline.get('materials', {}).get('texts', []):
        raw = material.get('font_path', '')
        if not raw.startswith('/Applications/VideoFusion-macOS.app/Contents/Resources/Font/'):
            continue
        content = json.loads(material['content'])
        for style in content.get('styles', []):
            font = style.get('font')
            if isinstance(font, dict) and font.get('path', '').startswith(
                    '/Applications/VideoFusion-macOS.app/Contents/Resources/Font/'):
                font['path'] = wanted
        material['font_path'] = wanted
        material['content'] = json.dumps(content, ensure_ascii=False, separators=(',', ':'))
        changed += 1
    return changed


def build_timeline(plan, assets, target, windows_blueprint, font_assets, fallback_font):
    validate_features(plan)
    native_effects.transition_audit(plan, assets)
    builder_plan = deepcopy(plan)
    builder_plan['tracks'] = [deepcopy(track) for track in plan['tracks']
                              if track['type'] not in {'filter', 'effect'}]
    for track in builder_plan['tracks']:
        if track.get('type') == 'text':
            for segment in track['segments']:
                segment.pop('text_effect', None)
    old_resolver = native_builder.native_media_path
    native_builder.native_media_path = runtime.native_media_path
    try:
        source_blueprint = native_builder.blueprint()
        with native_resources.use_windows_capture_identity():
            timeline, registrations = native_builder.timeline_for(
                builder_plan, assets, target, str(uuid.uuid4()).upper(), source_blueprint, font_assets)
    finally:
        native_builder.native_media_path = old_resolver
    base_tracks = timeline['tracks']
    resource_tracks = native_resources.append_native_resource_tracks(timeline, plan, target)
    ordered_tracks = []
    base_index = 0
    for plan_index, wanted in enumerate(plan['tracks']):
        if wanted['type'] in {'filter', 'effect'}:
            ordered_tracks.append(resource_tracks[plan_index])
        else:
            ordered_tracks.append(base_tracks[base_index])
            base_index += 1
    require(base_index == len(base_tracks) and len(ordered_tracks) == len(plan['tracks']),
            'Windows native track reconstruction differs from plan')
    for track_index, track in enumerate(ordered_tracks):
        for segment in track.get('segments', []):
            segment['track_render_index'] = track_index
            if track.get('type') == 'text':
                segment['render_index'] = 14000 + track_index
            elif track.get('type') == 'video' and track_index > 0:
                segment['render_index'] = track_index
            elif track.get('type') not in {'effect', 'filter'}:
                segment.pop('render_index', None)
    timeline['tracks'] = ordered_tracks

    windows_template = windows_blueprint['content_template']
    result = deepcopy(windows_template)
    materials = deepcopy(result.get('materials', {}))
    for bucket, nodes in timeline.get('materials', {}).items():
        materials.setdefault(bucket, []).extend(deepcopy(nodes))
    result.update(id=timeline['id'], name=plan['name'], duration=timeline['duration'],
                  fps=float(plan['canvas']['fps']),
                  canvas_config=deepcopy(timeline['canvas_config']),
                  tracks=deepcopy(timeline['tracks']), materials=materials,
                  keyframes=deepcopy(timeline.get('keyframes', result.get('keyframes', {}))),
                  new_version='189.0.0', version=360000)
    native_resources.apply_text_effects(result, plan, target)
    if fallback_font is not None:
        _set_default_text_font(result, target, fallback_font)
    native_edit.basic_validation(result)
    from runtime_profiles import validate_timeline_schema
    validate_timeline_schema(result, runtime.PROFILE)
    return result, registrations


def library_record(asset, now):
    media_type = asset['media_type']
    duration = 5_000_000 if media_type == 'photo' else asset['duration_us']
    still = media_type in {'photo', 'gif'}
    return {'ai_group_type': '', 'create_time': now // 1_000_000,
            'duration': duration, 'enter_from': 0,
            'extra_info': Path(asset['source']).name,
            'file_Path': './' + asset['relative'],
            'height': asset.get('height', 0), 'width': asset.get('width', 0),
            'id': asset['local_id'], 'import_time': now // 1_000_000,
            'import_time_ms': now, 'item_source': 1, 'material_color_tag': '',
            'md5': '', 'metetype': media_type,
            'roughcut_time_range': {'duration': -1, 'start': -1} if still else
                                   {'duration': duration, 'start': 0},
            'sub_time_range': {'duration': -1, 'start': -1}, 'type': 0}


def material_dependencies(timeline, assets, font_assets, fallback_font, target,
                          native_resource_records=()):
    records = []
    for track in timeline['tracks']:
        for segment in track['segments']:
            if track['type'] not in {'video', 'audio'}:
                continue
            material = next(item for bucket in ('videos', 'audios')
                            for item in timeline['materials'].get(bucket, [])
                            if item['id'] == segment['material_id'])
            path = runtime.native_media_path(material['path'], target)
            asset = next((item for item in assets.values()
                          if item['local_id'] == material.get('local_material_id')), None)
            require(asset is not None and path == (target / asset['relative']).resolve(),
                    'Native segment media binding differs from the asset snapshot')
            records.append({'path': str(path), 'relative': asset['relative'],
                            'sha256': asset['sha256'], 'size': asset['size'],
                            'local_id': asset['local_id']})
    fonts = list(font_assets.values()) + ([fallback_font] if fallback_font else [])
    for asset in fonts:
        records.append({'path': str((target / asset['relative']).resolve()),
                        'relative': asset['relative'], 'sha256': asset['sha256'],
                        'size': asset['size'], 'local_id': None})
    records.extend(native_resources.dependencies(native_resource_records, target))
    return records


def verify_asset_manifest(folder, assets):
    """Require the build's media/font manifest to cover every copied dependency."""
    expected = {}
    for asset in assets:
        relative = Path(asset['relative'])
        require(relative.parts and not relative.is_absolute() and '..' not in relative.parts,
                'Unsafe Windows native asset path')
        require(relative.as_posix() not in expected, 'Duplicate Windows native asset path')
        path = Path(folder) / relative
        require(path.is_file() and not path.is_symlink()
                and path.stat().st_size == asset['size']
                and runtime.digest(path) == asset['sha256'],
                'Windows native asset differs from its recorded snapshot')
        expected[relative.as_posix()] = asset['sha256']
    return expected


def normalize_paths(timeline, target):
    old_resolver = native_builder.native_media_path
    old_token = native_builder.DRAFT_PATH_TOKEN
    native_builder.native_media_path = runtime.native_media_path
    native_builder.DRAFT_PATH_TOKEN = runtime.DRAFT_PATH_PREFIX
    try:
        result = native_fonts.normalize_paths(timeline, target)
    finally:
        native_builder.native_media_path = old_resolver
        native_builder.DRAFT_PATH_TOKEN = old_token

    def visit(value, key=''):
        if isinstance(value, dict):
            return {name: visit(item, name) for name, item in value.items()}
        if isinstance(value, list):
            return [visit(item, key) for item in value]
        if isinstance(value, str) and key.lower().endswith('path') and value:
            return str(runtime.native_media_path(value, target))
        return value

    return visit(result)
