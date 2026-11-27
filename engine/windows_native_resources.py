"""Windows 11.6 resource bindings backed by byte-matched local captures."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import uuid

import native_resources as catalog
import windows_runtime as runtime

WINDOWS_CATALOG_PATH = Path(__file__).with_name('windows-native-resource-catalog-11.6.0.14552.json')
WINDOWS_CATALOG_SHA256 = '9ff1c5b2c23266739f5cea94f92c1d44bca6dd070ca63da07f301e57bf6e4ae2'
MASK_KEYS = frozenset('mask/' + shape for shape in catalog.SHAPES)
TRANSITION_KEYS = frozenset({'transition/dissolve'})
TEXT_EFFECT_KEYS = frozenset({'text-effect/\u7efc\u827a-\u88c2\u7f1d\u82b1\u5b57'})
SUPPORTED_KEYS = (MASK_KEYS | TRANSITION_KEYS | TEXT_EFFECT_KEYS
                  | {'effect/\u6447\u6446', 'filter/\u8d85\u6e05\u81ea\u7136'})
_CATALOG_DEFINITION = catalog.definition


def require(value, message):
    if not value:
        raise ValueError(message)


def _windows_catalog():
    require(WINDOWS_CATALOG_PATH.is_file() and not WINDOWS_CATALOG_PATH.is_symlink(),
            'Windows native resource catalog is unavailable')
    raw = WINDOWS_CATALOG_PATH.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == WINDOWS_CATALOG_SHA256,
            'Windows native resource catalog changed; review capture provenance')
    data = json.loads(raw)
    require(data.get('schema') == 'jy14-windows-native-resource-catalog/v1'
            and data.get('runtime_profile') == runtime.PROFILE,
            'Windows native resource catalog profile changed')
    return data


def _entry(key):
    require(key in SUPPORTED_KEYS, 'Windows 11.6 has no reviewed native resource: ' + str(key))
    if key in MASK_KEYS or key in TRANSITION_KEYS:
        return _CATALOG_DEFINITION(key)
    entry = _windows_catalog()['resources'].get(key)
    require(isinstance(entry, dict), 'Windows native resource has no reviewed local capture: ' + key)
    return deepcopy(entry)


def _resource_type(entry):
    return entry['material'].get('resource_type', entry['material'].get('type'))


def _resource_identity(entry):
    return entry['material']['resource_id'], _resource_type(entry)


def _source(entry):
    cache_path = Path(entry['source'])
    user_data = runtime.USER_DATA_ROOT
    cache_root = (user_data / 'Cache').resolve()
    if cache_path.is_absolute():
        components = cache_path.parts
        cache_indexes = [index for index, part in enumerate(components)
                         if part.casefold() == 'cache']
        require(len(cache_indexes) == 1 and cache_indexes[0] + 2 < len(components),
                'Windows native resource cache path is unsafe')
        source = user_data / Path(*components[cache_indexes[0]:])
    else:
        require('..' not in cache_path.parts,
                'Windows native resource cache path is unsafe')
        source = user_data / cache_path
    require(source.is_dir() and not source.is_symlink(),
            'Windows native resource cache is unavailable')
    source = source.resolve(strict=True)
    require(source.is_relative_to(cache_root), 'Windows native resource cache path escaped Cache')
    return source


def _source_reference_path(entry):
    """Keep the configured User Data spelling for paths stored in Jianying drafts."""
    cache_path = Path(entry['source'])
    user_data = runtime.USER_DATA_ROOT
    if cache_path.is_absolute():
        components = cache_path.parts
        cache_indexes = [index for index, part in enumerate(components)
                         if part.casefold() == 'cache']
        require(len(cache_indexes) == 1 and cache_indexes[0] + 2 < len(components),
                'Windows native resource cache path is unsafe')
        reference = user_data / Path(*components[cache_indexes[0]:])
    else:
        reference = user_data / cache_path
    require(reference.resolve(strict=True) == _source(entry),
            'Windows native resource reference path changed identity')
    return reference


def _path_spelling(path):
    return Path(path).as_posix().casefold()


def _resolved_path_spelling(path):
    return Path(path).resolve().as_posix().casefold()


def _manifest(folder):
    result = {}
    folder = Path(folder)
    for path in sorted(folder.rglob('*')):
        info = path.lstat()
        require(not path.is_symlink(), 'Windows native resource contains a symlink')
        if stat.S_ISDIR(info.st_mode):
            continue
        require(stat.S_ISREG(info.st_mode), 'Windows native resource contains a nonregular file')
        result[path.relative_to(folder).as_posix()] = {
            'sha256': runtime.digest(path), 'size': info.st_size}
    return result


def _tree_hash(files):
    payload = json.dumps(files, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(payload).hexdigest()


def keys_for_plan(plan):
    keys = {'mask/' + segment['mask']['shape']
            for track in plan['tracks'] for segment in track['segments']
            if 'mask' in segment}
    keys.update(track['type'] + '/' + segment['name'] for track in plan['tracks']
                if track.get('type') in {'filter', 'effect'} for segment in track['segments'])
    keys.update('transition/' + segment['transition_out']['name']
                for track in plan['tracks'] for segment in track['segments']
                if 'transition_out' in segment)
    keys.update('text-effect/' + segment['text_effect']['name']
                for track in plan['tracks'] for segment in track['segments']
                if 'text_effect' in segment)
    require(keys <= SUPPORTED_KEYS, 'Windows native resource plan contains an unsupported resource')
    return sorted(keys)


def prepare(plan, folder):
    keys = keys_for_plan(plan)
    if not keys:
        return []
    runtime_info = runtime.doctor()
    require(runtime_info['runtime_profile'] == runtime.PROFILE,
            'Windows native resource runtime differs from the pinned Jianying 11.6 profile')
    records = []
    for key in keys:
        entry = _entry(key)
        source = _source(entry)
        files = _manifest(source)
        require(files == entry['files'] and _tree_hash(files) == entry['tree_sha256'],
                'Windows native resource bytes differ from the reviewed identity: ' + key)
        relative = catalog.relative_path(entry)
        destination = Path(folder) / relative
        require(not destination.exists() and not destination.is_symlink(),
                'Windows native resource destination already exists')
        destination.mkdir(parents=True)
        for name in entry['files']:
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with (source / name).open('rb') as src, target.open('xb') as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
        require(_manifest(destination) == entry['files'],
                'Copied Windows native resource differs from its identity: ' + key)
        records.append({'key': key, 'relative': relative,
                        'tree_sha256': entry['tree_sha256'], 'files': entry['files'],
                        'resource_id': entry['material']['resource_id'],
                        'resource_type': _resource_type(entry),
                        'capture_profile': runtime.PROFILE,
                        'origin': 'windows-11.6-local-cache-byte-match'})
    return records


@contextmanager
def use_windows_capture_identity():
    catalog.definition = _entry
    try:
        yield
    finally:
        catalog.definition = _CATALOG_DEFINITION


def _effect_material(key, target, material_id, spec):
    entry = _entry(key)
    parameters = entry['parameters']
    requested = spec.get('params', {})
    require(isinstance(requested, dict) and not set(requested) - set(parameters),
            'Unsupported Windows native effect parameters')
    material = deepcopy(entry['material'])
    material['id'] = material_id
    material['path'] = str((Path(target) / catalog.relative_path(entry)).resolve())
    values = {config['field']: requested.get(name, config['default'])
              for name, config in parameters.items()}
    require({item['name'] for item in material.get('adjust_params', [])} == set(values),
            'Windows effect parameter capture changed')
    for item in material['adjust_params']:
        item['value'] = values[item['name']]
    return material


def _filter_material(key, target, material_id, spec):
    entry = _entry(key)
    material = deepcopy(entry['material'])
    material['id'] = material_id
    material['path'] = str((Path(target) / catalog.relative_path(entry)).resolve())
    material['value'] = spec.get('intensity', 1.0)
    return material


def _text_effect_material(key, target, material_id):
    entry = _entry(key)
    material = deepcopy(entry['material'])
    material['id'] = material_id
    material['path'] = str((Path(target) / catalog.relative_path(entry)).resolve())
    return material


def apply_text_effects(timeline, plan, target):
    for track_index, wanted_track in enumerate(plan['tracks']):
        if wanted_track.get('type') != 'text':
            continue
        for segment_index, spec in enumerate(wanted_track['segments']):
            if 'text_effect' not in spec:
                continue
            key = 'text-effect/' + spec['text_effect']['name']
            entry = _entry(key)
            cache_path = _source(entry)
            files = _manifest(cache_path)
            require(files == entry['files'] and _tree_hash(files) == entry['tree_sha256'],
                    'Windows text-effect cache package changed')
            material_id = str(uuid.uuid4()).upper()
            material = _text_effect_material(key, target, material_id)
            segment = timeline['tracks'][track_index]['segments'][segment_index]
            text = next((item for item in timeline.get('materials', {}).get('texts', [])
                         if item.get('id') == segment.get('material_id')), None)
            require(text is not None, 'Windows text effect has no text material')
            content = json.loads(text['content'])
            require(isinstance(content.get('styles'), list) and content['styles'],
                    'Windows text effect has no rich-text styles')
            for style in content['styles']:
                require(isinstance(style, dict), 'Windows text effect style is malformed')
                style['effectStyle'] = {
                    'id': material['resource_id'],
                    'path': _source_reference_path(entry).as_posix()}
                style.pop('strokes', None)
            text['content'] = json.dumps(content, ensure_ascii=False, separators=(',', ':'))
            timeline.setdefault('materials', {}).setdefault('effects', []).append(material)
            segment.setdefault('extra_material_refs', []).append(material_id)


def append_native_resource_tracks(timeline, plan, target):
    result = {}
    for track_index, wanted_track in enumerate(plan['tracks']):
        kind = wanted_track.get('type')
        if kind not in {'filter', 'effect'}:
            continue
        first_key = kind + '/' + wanted_track['segments'][0]['name']
        track = deepcopy(_entry(first_key)['track_template'])
        track.update(id=str(uuid.uuid4()).upper(), segments=[],
                     name=wanted_track.get('name', kind), is_default_name=False)
        for spec in wanted_track['segments']:
            key = kind + '/' + spec['name']
            material_id = str(uuid.uuid4()).upper()
            material = (_filter_material(key, target, material_id, spec) if kind == 'filter'
                        else _effect_material(key, target, material_id, spec))
            segment = deepcopy(_entry(key)['segment_template'])
            segment.update(id=str(uuid.uuid4()).upper(), material_id=material_id,
                           track_render_index=track_index,
                           target_timerange={'start': spec.get('start_us', 0),
                                             'duration': spec['duration_us']})
            bucket = 'effects' if kind == 'filter' else 'video_effects'
            timeline.setdefault('materials', {}).setdefault(bucket, []).append(material)
            track['segments'].append(segment)
            timeline['duration'] = max(timeline.get('duration', 0),
                                       spec.get('start_us', 0) + spec['duration_us'])
        result[track_index] = track
    return result


def verify_files(records, folder, plan):
    keys = keys_for_plan(plan)
    require([item.get('key') for item in records] == keys,
            'Windows native resource inventory differs from plan')
    return verify_recorded_files(records, folder)


def verify_recorded_files(records, folder):
    require([item.get('key') for item in records] == sorted(
        {item.get('key') for item in records}),
        'Windows native resource inventory is duplicated or unordered')
    result = {}
    for record in records:
        entry = _entry(record['key'])
        require(record.get('relative') == catalog.relative_path(entry)
                and record.get('tree_sha256') == entry['tree_sha256']
                and record.get('files') == entry['files']
                and record.get('resource_id') == entry['material']['resource_id']
                and record.get('resource_type') == _resource_type(entry)
                and record.get('capture_profile') == runtime.PROFILE,
                'Windows native resource identity record changed')
        actual = _manifest(Path(folder) / record['relative'])
        require(actual == entry['files'] and _tree_hash(actual) == entry['tree_sha256'],
                'Windows native resource package changed')
        result.update({(Path(record['relative']) / name).as_posix(): info['sha256']
                       for name, info in actual.items()})
    return result


def _verify_transition_bindings(timeline, plan, target, records, allow_native_cache=False):
    wanted = [(track_index, segment_index, segment['transition_out'])
              for track_index, track in enumerate(plan['tracks'])
              for segment_index, segment in enumerate(track['segments'])
              if 'transition_out' in segment]
    expected_keys = {key for key in keys_for_plan(plan) if key.startswith('transition/')}
    materials = timeline.get('materials', {}).get('transitions', [])
    material_index = {item.get('id'): item for item in materials}
    require(None not in material_index and len(material_index) == len(materials),
            'Duplicate Windows transition material ID')
    require(len(materials) == len(wanted), 'Windows transition material inventory differs from plan')
    by_key = {record['key']: record for record in records}
    used_ids = set()
    used_keys = set()
    tolerance = max(1, int(1_000_000 / plan['canvas']['fps'] + .999999))
    for track_index, segment_index, spec in wanted:
        require(track_index == 0 and plan['tracks'][track_index].get('type') == 'video',
                'Windows transitions must belong to the main video track')
        key = 'transition/' + spec['name']
        entry = _entry(key)
        segment = timeline['tracks'][track_index]['segments'][segment_index]
        refs = [ref for ref in segment.get('extra_material_refs', []) if ref in material_index]
        require(len(refs) == 1, 'Windows transition segment reference changed')
        material_id = refs[0]
        require(material_id not in used_ids, 'Windows transition material is referenced more than once')
        material = material_index[material_id]
        for field, value in entry['material'].items():
            require(material.get(field) == value,
                    'Windows transition resource identity changed: ' + field)
        expected_duration = spec['duration_us']
        require(type(material.get('duration')) is int
                and abs(material['duration'] - expected_duration) <= tolerance,
                'Windows transition duration changed')
        record = by_key.get(key)
        require(record is not None, 'Windows transition has no reviewed resource record')
        wanted_path = (Path(target) / record['relative']).resolve()
        actual_path = Path(material.get('path', '')).resolve()
        if actual_path == wanted_path:
            location = 'draft-owned'
        else:
            cache_path = _source(entry)
            require(allow_native_cache and actual_path == cache_path
                    and _manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Windows transition path is outside its verified package/cache')
            location = 'native-cache'
        used_ids.add(material_id)
        used_keys.add(key)
    require(used_ids == set(material_index), 'Unplanned Windows transition material appeared')
    require(used_keys == expected_keys, 'Windows transition resources are not referenced by the timeline')
    return [{'key': key, 'location': 'verified'} for key in sorted(used_keys)]


def _verify_effect_bindings(timeline, plan, target, records, allow_native_cache=False):
    by_key = {record['key']: record for record in records}
    expected_keys = {key for key in keys_for_plan(plan) if key.startswith('effect/')}
    expected_materials = timeline.get('materials', {}).get('video_effects', [])
    material_index = {item.get('id'): item for item in expected_materials}
    require(None not in material_index and len(material_index) == len(expected_materials),
            'Duplicate Windows video-effect material ID')
    used_ids = set()
    used_keys = set()
    for track_index, (track, wanted_track) in enumerate(zip(timeline.get('tracks', []), plan['tracks'])):
        if wanted_track.get('type') != 'effect':
            continue
        require(track.get('type') == 'effect'
                and len(track.get('segments', [])) == len(wanted_track['segments']),
                'Windows effect track structure differs from plan')
        track_entry = _entry('effect/' + wanted_track['segments'][0]['name'])
        expected_track = deepcopy(track_entry['track_template'])
        expected_track.update(id=track.get('id'), segments=track['segments'],
                              name=wanted_track.get('name', 'effect'), is_default_name=False)
        require(track == expected_track, 'Windows effect track identity changed')
        for segment, wanted in zip(track['segments'], wanted_track['segments']):
            key = 'effect/' + wanted['name']
            entry = _entry(key)
            material_id = segment.get('material_id')
            require(material_id in material_index and material_id not in used_ids,
                    'Windows effect material reference is missing or duplicated')
            expected_segment = deepcopy(entry['segment_template'])
            expected_segment.update(id=segment.get('id'), material_id=material_id,
                                    track_render_index=track_index,
                                    target_timerange={'start': wanted.get('start_us', 0),
                                                      'duration': wanted['duration_us']})
            require(segment == expected_segment, 'Windows effect segment differs from plan')
            expected_material = _effect_material(key, target, material_id, wanted)
            actual_material = material_index[material_id]
            expected_path = Path(expected_material['path']).resolve()
            actual_path = Path(actual_material.get('path', '')).resolve()
            if actual_path == expected_path:
                location = 'draft-owned'
            else:
                cache_path = _source(entry)
                require(allow_native_cache and actual_path == cache_path
                        and _manifest(cache_path) == entry['files']
                        and _tree_hash(entry['files']) == entry['tree_sha256'],
                        'Windows effect path is outside its verified package/cache')
                location = 'native-cache'
            expected_material['path'] = actual_material['path']
            require(actual_material == expected_material,
                    'Windows effect material identity or parameters changed')
            used_ids.add(material_id)
            used_keys.add(key)
    require(used_ids == set(material_index), 'Unplanned Windows video-effect material appeared')
    require(used_keys == expected_keys, 'Windows native effect resources are not referenced by the timeline')
    return [{'key': key, 'location': 'verified'} for key in sorted(used_keys)]


def _verify_filter_bindings(timeline, plan, target, records, allow_native_cache=False):
    by_key = {record['key']: record for record in records}
    expected_keys = {key for key in keys_for_plan(plan) if key.startswith('filter/')}
    expected_materials = timeline.get('materials', {}).get('effects', [])
    material_index = {item.get('id'): item for item in expected_materials
                      if item.get('type') == 'filter'}
    filters = [item for item in expected_materials if item.get('type') == 'filter']
    require(None not in material_index and len(material_index) == len(filters),
            'Duplicate Windows filter material ID')
    used_ids = set()
    used_keys = set()
    for track_index, (track, wanted_track) in enumerate(zip(timeline.get('tracks', []), plan['tracks'])):
        if wanted_track.get('type') != 'filter':
            continue
        require(track.get('type') == 'filter'
                and len(track.get('segments', [])) == len(wanted_track['segments']),
                'Windows filter track structure differs from plan')
        first_key = 'filter/' + wanted_track['segments'][0]['name']
        expected_track = deepcopy(_entry(first_key)['track_template'])
        expected_track.update(id=track.get('id'), segments=track['segments'],
                              name=wanted_track.get('name', 'filter'), is_default_name=False)
        require(track == expected_track, 'Windows filter track identity changed')
        for segment, wanted in zip(track['segments'], wanted_track['segments']):
            key = 'filter/' + wanted['name']
            entry = _entry(key)
            material_id = segment.get('material_id')
            require(material_id in material_index and material_id not in used_ids,
                    'Windows filter material reference is missing or duplicated')
            expected_segment = deepcopy(entry['segment_template'])
            expected_segment.update(id=segment.get('id'), material_id=material_id,
                                    track_render_index=track_index,
                                    target_timerange={'start': wanted.get('start_us', 0),
                                                      'duration': wanted['duration_us']})
            require(segment == expected_segment, 'Windows filter segment differs from plan')
            expected_material = _filter_material(key, target, material_id, wanted)
            actual_material = material_index[material_id]
            expected_path = Path(expected_material['path']).resolve()
            actual_path = Path(actual_material.get('path', '')).resolve()
            if actual_path == expected_path:
                location = 'draft-owned'
            else:
                cache_path = _source(entry)
                require(allow_native_cache and actual_path == cache_path
                        and _manifest(cache_path) == entry['files']
                        and _tree_hash(entry['files']) == entry['tree_sha256'],
                        'Windows filter path is outside its verified package/cache')
                location = 'native-cache'
            expected_material['path'] = actual_material['path']
            require(actual_material == expected_material,
                    'Windows filter material identity or intensity changed')
            used_ids.add(material_id)
            used_keys.add(key)
    require(used_ids == set(material_index), 'Unplanned Windows filter material appeared')
    require(used_keys == expected_keys, 'Windows native filter resources are not referenced by the timeline')
    return [{'key': key, 'location': 'verified'} for key in sorted(used_keys)]


def _verify_text_effect_bindings(timeline, plan, target, records, allow_native_cache=False):
    by_key = {record['key']: record for record in records}
    expected_keys = {key for key in keys_for_plan(plan) if key.startswith('text-effect/')}
    materials = [item for item in timeline.get('materials', {}).get('effects', [])
                 if item.get('type') == 'text_effect']
    material_index = {item.get('id'): item for item in materials}
    require(None not in material_index and len(material_index) == len(materials),
            'Duplicate Windows text-effect material ID')
    texts = timeline.get('materials', {}).get('texts', [])
    text_index = {item.get('id'): item for item in texts}
    require(None not in text_index and len(text_index) == len(texts),
            'Duplicate Windows text material ID')
    wanted_segments = [(track_index, segment_index, spec)
                       for track_index, track in enumerate(plan['tracks'])
                       if track.get('type') == 'text'
                       for segment_index, spec in enumerate(track['segments'])
                       if 'text_effect' in spec]
    require(len(materials) == len(wanted_segments),
            'Windows text-effect material inventory differs from plan')
    used_ids = set()
    used_keys = set()
    for track_index, segment_index, spec in wanted_segments:
        key = 'text-effect/' + spec['text_effect']['name']
        entry = _entry(key)
        record = next((item for item in records if item['key'] == key), None)
        require(record is not None, 'Windows text effect has no package record')
        segment = timeline['tracks'][track_index]['segments'][segment_index]
        refs = [ref for ref in segment.get('extra_material_refs', []) if ref in material_index]
        require(len(refs) == 1 and refs[0] not in used_ids,
                'Windows text-effect segment reference changed')
        material_id = refs[0]
        wanted_material = _text_effect_material(key, target, material_id)
        actual_material = material_index[material_id]
        wanted_path = Path(wanted_material['path']).resolve()
        actual_path = Path(actual_material.get('path', '')).resolve()
        if actual_path != wanted_path:
            cache_path = _source(entry)
            require(allow_native_cache and actual_path == cache_path
                    and _manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Windows text-effect path is outside its verified package/cache')
        wanted_material['path'] = actual_material['path']
        require(actual_material == wanted_material,
                'Windows text-effect material identity changed')
        text = text_index.get(segment.get('material_id'))
        require(text is not None, 'Windows text effect lost its text material')
        content = json.loads(text['content'])
        require(isinstance(content.get('styles'), list) and content['styles'],
                'Windows text-effect rich-text styles disappeared')
        for style in content['styles']:
            effect_style = style.get('effectStyle', {})
            style_path = _path_spelling(effect_style.get('path', ''))
            wanted_style_path = Path(target) / record['relative']
            cache_reference_path = _source_reference_path(entry)
            cache_path = _source(entry)
            require(effect_style.get('id') == actual_material['resource_id']
                    and style_path in {_path_spelling(wanted_style_path),
                                       _path_spelling(cache_reference_path)}
                    and not style.get('strokes'),
                    'Windows text style effect binding changed')
            if style_path == _path_spelling(cache_reference_path):
                require(_manifest(cache_path) == entry['files']
                        and _tree_hash(entry['files']) == entry['tree_sha256'],
                        'Windows text style cache package changed')
        used_ids.add(material_id)
        used_keys.add(key)
    require(used_ids == set(material_index),
            'Unplanned Windows text-effect material appeared')
    require(used_keys == expected_keys,
            'Windows text-effect resources are not referenced by the timeline')
    return [{'key': key, 'location': 'verified'} for key in sorted(used_keys)]


def normalize_duplicate_text_effect_materials(timeline, allowed_ids=None):
    """Collapse only the exact duplicate text-effect records observed after UI save."""
    effects = timeline.get('materials', {}).get('effects', [])
    groups = {}
    for index, item in enumerate(effects):
        if item.get('type') == 'text_effect':
            require(isinstance(item.get('id'), str) and item['id'],
                    'Windows text-effect material identity is missing')
            groups.setdefault(item['id'], []).append((index, item))
    duplicate_ids = set()
    for material_id, copies in groups.items():
        if allowed_ids is not None:
            require(material_id in allowed_ids,
                    'Unplanned duplicate Windows text-effect material appeared')
        require(len(copies) in {1, 2},
                'Windows text-effect material has an unobserved duplicate count')
        if len(copies) == 2:
            require(copies[0][1] == copies[1][1],
                    'Windows text-effect duplicate material contents differ')
            duplicate_ids.add(material_id)
    if duplicate_ids:
        seen = set()
        normalized_effects = []
        for item in effects:
            material_id = item.get('id')
            if item.get('type') == 'text_effect' and material_id in duplicate_ids:
                if material_id in seen:
                    continue
                seen.add(material_id)
            normalized_effects.append(item)
        timeline['materials']['effects'] = normalized_effects
    normalized = []
    for track in timeline.get('tracks', []):
        for segment in track.get('segments', []):
            refs = segment.get('extra_material_refs', [])
            for material_id in groups:
                positions = [index for index, ref in enumerate(refs) if ref == material_id]
                require(len(positions) in {0, 1, 2},
                        'Windows text-effect reference has an unobserved duplicate count')
                if len(positions) == 2:
                    require(positions[1] == positions[0] + 1,
                            'Windows text-effect duplicate references are not adjacent')
                    del refs[positions[1]]
                    normalized.append({'segment_id': segment.get('id'),
                                       'material_id': material_id,
                                       'normalization': 'duplicate_text_effect_reference'})
    for material_id in sorted(duplicate_ids):
        normalized.append({'material_id': material_id,
                           'normalization': 'duplicate_text_effect_material'})
    return normalized


def verify_bindings(timeline, plan, target, records):
    by_key = {record['key']: record for record in records}
    expected_keys = set(keys_for_plan(plan))
    require(set(by_key) == expected_keys, 'Windows resource bindings do not cover the plan')
    require(len(timeline.get('tracks', [])) == len(plan['tracks']),
            'Windows native track count differs from plan')
    index = {node['id']: node for node in timeline.get('materials', {}).get('common_mask', [])}
    require(len(index) == len(timeline.get('materials', {}).get('common_mask', [])),
            'Duplicate Windows mask material ID')
    used = set()
    for track, wanted_track in zip(timeline.get('tracks', []), plan['tracks']):
        require(len(track.get('segments', [])) == len(wanted_track['segments']),
                'Windows mask segment count differs from plan')
        for segment, wanted in zip(track['segments'], wanted_track['segments']):
            wanted_mask = wanted.get('mask')
            refs = [index[ref] for ref in segment.get('extra_material_refs', []) if ref in index]
            if wanted_mask is None:
                require(not refs, 'Unplanned Windows native mask reference')
                continue
            key = 'mask/' + wanted_mask['shape']
            entry = _entry(key)
            matches = [item for item in refs if item.get('resource_id') == entry['material']['resource_id']
                       and item.get('resource_type') == entry['material']['resource_type']]
            require(len(matches) == 1, 'Windows native mask resource binding changed')
            material = matches[0]
            for field, value in entry['material'].items():
                if field not in {'path', 'config'}:
                    require(material.get(field) == value,
                            'Windows native mask material identity changed: ' + field)
            import native_motion
            with use_windows_capture_identity():
                expected_config = native_motion.mask_config(wanted_mask)
            require(material.get('config') == expected_config,
                    'Windows native mask parameters changed')
            expected_path = (Path(target) / by_key[key]['relative']).resolve()
            require(Path(material.get('path', '')).resolve() == expected_path,
                    'Windows native mask path is not draft-local')
            require(segment.get('enable_video_mask') is True,
                    'Windows native mask is disabled')
            used.add(key)
    expected_mask_keys = {key for key in expected_keys if key.startswith('mask/')}
    require(used == expected_mask_keys,
            'Windows native mask resources are not referenced by the timeline')
    transition_bindings = _verify_transition_bindings(timeline, plan, target, records)
    effect_bindings = _verify_effect_bindings(timeline, plan, target, records)
    filter_bindings = _verify_filter_bindings(timeline, plan, target, records)
    text_effect_bindings = _verify_text_effect_bindings(timeline, plan, target, records)
    return sorted(used | {item['key'] for item in effect_bindings}
                  | {item['key'] for item in filter_bindings}
                  | {item['key'] for item in transition_bindings}
                  | {item['key'] for item in text_effect_bindings})


def _normalize_saved_effect_paths(expected, actual, target, records):
    expected_materials = {item['id']: item for item in
                          expected.get('materials', {}).get('video_effects', [])}
    actual_materials = {item['id']: item for item in
                        actual.get('materials', {}).get('video_effects', [])}
    require(set(actual_materials) == set(expected_materials),
            'Saved Windows effect material inventory changed')
    records_by_identity = {(item['resource_id'], item['resource_type']): item
                           for item in records if item['key'].startswith('effect/')}
    locations = []
    for material_id, wanted in expected_materials.items():
        identity = (wanted.get('resource_id'), wanted.get('type'))
        record = records_by_identity.get(identity)
        require(record is not None, 'Saved Windows effect has no matching capture record')
        entry = _entry(record['key'])
        wanted_path = (Path(target) / record['relative']).resolve()
        require(Path(wanted.get('path', '')).resolve() == wanted_path,
                'Expected Windows effect path differs from its build package')
        got = actual_materials[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        if actual_path == wanted_path:
            location = 'draft-owned'
        else:
            cache_path = _source(entry)
            require(actual_path == cache_path and _manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Saved Windows effect path is outside its verified package/cache')
            location = 'native-cache'
        wanted['path'] = got['path']
        if location != 'draft-owned':
            locations.append({'material_id': material_id, 'key': record['key'],
                              'location': location})
    return locations


def _normalize_saved_filter_paths(expected, actual, target, records):
    expected_materials = {item['id']: item for item in
                          expected.get('materials', {}).get('effects', [])
                          if item.get('type') == 'filter'}
    actual_materials = {item['id']: item for item in
                        actual.get('materials', {}).get('effects', [])
                        if item.get('type') == 'filter'}
    require(set(actual_materials) == set(expected_materials),
            'Saved Windows filter material inventory changed')
    records_by_identity = {(item['resource_id'], item['resource_type']): item
                           for item in records if item['key'].startswith('filter/')}
    locations = []
    for material_id, wanted in expected_materials.items():
        record = records_by_identity.get((wanted.get('resource_id'), wanted.get('type')))
        require(record is not None, 'Saved Windows filter has no matching capture record')
        entry = _entry(record['key'])
        wanted_path = (Path(target) / record['relative']).resolve()
        require(Path(wanted.get('path', '')).resolve() == wanted_path,
                'Expected Windows filter path differs from its build package')
        got = actual_materials[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        if actual_path == wanted_path:
            location = 'draft-owned'
        else:
            cache_path = _source(entry)
            require(actual_path == cache_path and _manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Saved Windows filter path is outside its verified package/cache')
            location = 'native-cache'
        wanted['path'] = got['path']
        if location != 'draft-owned':
            locations.append({'material_id': material_id, 'key': record['key'],
                              'location': location})
    return locations


def _normalize_saved_text_effect_paths(expected, actual, target, records):
    expected_materials = {item['id']: item for item in
                          expected.get('materials', {}).get('effects', [])
                          if item.get('type') == 'text_effect'}
    actual_materials = {item['id']: item for item in
                        actual.get('materials', {}).get('effects', [])
                        if item.get('type') == 'text_effect'}
    require(set(actual_materials) == set(expected_materials),
            'Saved Windows text-effect material inventory changed')
    records_by_identity = {(item['resource_id'], item['resource_type']): item
                           for item in records if item['key'].startswith('text-effect/')}
    expected_segments = {segment.get('id'): segment
                         for track in expected.get('tracks', [])
                         for segment in track.get('segments', [])}
    actual_segments = {segment.get('id'): segment
                       for track in actual.get('tracks', [])
                       for segment in track.get('segments', [])}
    expected_texts = {item.get('id'): item for item in
                      expected.get('materials', {}).get('texts', [])}
    actual_texts = {item.get('id'): item for item in
                    actual.get('materials', {}).get('texts', [])}
    locations = []
    for material_id, wanted in expected_materials.items():
        record = records_by_identity.get((wanted.get('resource_id'), wanted.get('type')))
        require(record is not None, 'Saved Windows text effect has no matching capture record')
        entry = _entry(record['key'])
        wanted_path = (Path(target) / record['relative']).resolve()
        require(Path(wanted.get('path', '')).resolve() == wanted_path,
                'Expected Windows text-effect path differs from its build package')
        cache_path = _source(entry)
        cache_reference_path = _source_reference_path(entry)
        got = actual_materials[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        if actual_path == wanted_path:
            location = 'draft-owned'
        else:
            require(actual_path == cache_path and _manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Saved Windows text-effect path is outside its verified package/cache')
            location = 'native-cache'
        wanted['path'] = got['path']

        linked_segments = [segment_id for segment_id, segment in expected_segments.items()
                           if material_id in segment.get('extra_material_refs', [])]
        require(len(linked_segments) == 1,
                'Expected Windows text effect must belong to one text segment')
        segment_id = linked_segments[0]
        saved_segment = actual_segments.get(segment_id)
        require(saved_segment is not None
                and saved_segment.get('material_id') == expected_segments[segment_id].get('material_id'),
                'Saved Windows text-effect segment identity changed')
        text_id = expected_segments[segment_id]['material_id']
        wanted_text = expected_texts.get(text_id)
        got_text = actual_texts.get(text_id)
        require(wanted_text is not None and got_text is not None,
                'Saved Windows text-effect text material changed')
        wanted_content = json.loads(wanted_text['content'])
        got_content = json.loads(got_text['content'])
        require(len(wanted_content.get('styles', [])) == len(got_content.get('styles', [])),
                'Saved Windows text-effect style count changed')
        for expected_style, actual_style in zip(wanted_content['styles'], got_content['styles']):
            expected_effect_style = expected_style.get('effectStyle', {})
            actual_effect_style = actual_style.get('effectStyle', {})
            actual_style_path = _path_spelling(actual_effect_style.get('path', ''))
            require(expected_effect_style.get('id') == entry['material']['resource_id']
                    and actual_effect_style.get('id') == entry['material']['resource_id']
                    and actual_style_path in {_path_spelling(wanted_path),
                                              _path_spelling(cache_reference_path)},
                    'Saved Windows text style effect identity or path changed')
            if actual_style_path == _path_spelling(cache_reference_path):
                require(_manifest(cache_path) == entry['files']
                        and _tree_hash(entry['files']) == entry['tree_sha256'],
                        'Saved Windows text style cache package changed')
            expected_style['effectStyle']['path'] = actual_effect_style['path']
        wanted_text['content'] = json.dumps(
            wanted_content, ensure_ascii=False, separators=(',', ':'), sort_keys=True)
        got_text['content'] = json.dumps(
            got_content, ensure_ascii=False, separators=(',', ':'), sort_keys=True)
        if location != 'draft-owned':
            locations.append({'material_id': material_id, 'key': record['key'],
                              'location': location})
    return locations


def _normalize_saved_filter_defaults(expected, actual):
    expected_tracks = [track for track in expected.get('tracks', [])
                       if track.get('type') == 'filter']
    actual_tracks = [track for track in actual.get('tracks', [])
                     if track.get('type') == 'filter']
    require(len(actual_tracks) == len(expected_tracks),
            'Saved Windows filter track inventory changed')
    actual_by_id = {track.get('id'): track for track in actual_tracks}
    require(None not in actual_by_id and len(actual_by_id) == len(actual_tracks),
            'Saved Windows filter track identity is duplicated')
    changes = []
    for expected_track in expected_tracks:
        actual_track = actual_by_id.get(expected_track.get('id'))
        require(actual_track is not None, 'Saved Windows filter track identity changed')
        expected_segments = expected_track.get('segments', [])
        actual_segments = actual_track.get('segments', [])
        require(len(actual_segments) == len(expected_segments),
                'Saved Windows filter segment inventory changed')
        actual_segment_by_id = {segment.get('id'): segment for segment in actual_segments}
        require(None not in actual_segment_by_id
                and len(actual_segment_by_id) == len(actual_segments),
                'Saved Windows filter segment identity is duplicated')
        for expected_segment in expected_segments:
            actual_segment = actual_segment_by_id.get(expected_segment.get('id'))
            require(actual_segment is not None
                    and actual_segment.get('material_id') == expected_segment.get('material_id'),
                    'Saved Windows filter segment reference changed')
            expected_range = expected_segment.get('target_timerange')
            actual_range = actual_segment.get('target_timerange')
            require(isinstance(expected_range, dict) and isinstance(actual_range, dict),
                    'Saved Windows filter target range is missing')
            if 'start' not in actual_range and 'start' in expected_range:
                require(type(expected_range['start']) is int and expected_range['start'] == 0
                        and actual_range == {key: value for key, value in expected_range.items()
                                             if key != 'start'},
                        'Windows Jianying omitted a nondefault filter start value')
                del expected_range['start']
                changes.append({'segment_id': expected_segment.get('id'),
                                'key': 'filter/save-normalization',
                                'observed': ['target_timerange.start=0 omitted']})
    return changes


def _normalize_saved_transition_paths(expected, actual, target, records):
    expected_materials = {item['id']: item for item in
                          expected.get('materials', {}).get('transitions', [])}
    actual_materials = {item['id']: item for item in
                        actual.get('materials', {}).get('transitions', [])}
    require(set(actual_materials) == set(expected_materials),
            'Saved Windows transition material inventory changed')
    records_by_identity = {(item['resource_id'], item['resource_type']): item
                           for item in records if item['key'].startswith('transition/')}
    locations = []
    for material_id, wanted in expected_materials.items():
        record = records_by_identity.get((wanted.get('resource_id'), wanted.get('type')))
        require(record is not None, 'Saved Windows transition has no matching capture record')
        entry = _entry(record['key'])
        wanted_path = (Path(target) / record['relative']).resolve()
        require(Path(wanted.get('path', '')).resolve() == wanted_path,
                'Expected Windows transition path differs from its build package')
        got = actual_materials[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        if actual_path == wanted_path:
            location = 'draft-owned'
        else:
            cache_path = _source(entry)
            require(actual_path == cache_path and _manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Saved Windows transition path is outside its verified package/cache')
            location = 'native-cache'
        wanted['path'] = got['path']
        if location != 'draft-owned':
            locations.append({'material_id': material_id, 'key': record['key'],
                              'location': location})
    return locations


def normalize_saved_timeline(expected, actual, target, records):
    """Accept only observed Windows mask defaults and exact resource-cache rewrites."""
    expected_text_effect_ids = {item.get('id') for item in
                                expected.get('materials', {}).get('effects', [])
                                if item.get('type') == 'text_effect'}
    duplicate_changes = normalize_duplicate_text_effect_materials(
        actual, expected_text_effect_ids)
    records_by_identity = {(item['resource_id'], item['resource_type']): item
                          for item in records}
    expected_materials = {item['id']: item for item in
                          expected.get('materials', {}).get('common_mask', [])}
    actual_materials = {item['id']: item for item in
                        actual.get('materials', {}).get('common_mask', [])}
    require(set(actual_materials) == set(expected_materials),
            'Saved Windows mask material inventory changed')
    defaults = {'aspectRatio': 1, 'centerX': 0, 'centerY': 0, 'invert': False,
                'rotation': 0, 'roundCorner': 0, 'height': 1}
    locations = list(duplicate_changes)
    for material_id, wanted in expected_materials.items():
        identity = (wanted.get('resource_id'), wanted.get('resource_type'))
        record = records_by_identity.get(identity)
        require(record is not None, 'Saved Windows mask has no matching capture record')
        entry = _entry(record['key'])
        wanted_path = (Path(target) / record['relative']).resolve()
        require(Path(wanted.get('path', '')).resolve() == wanted_path,
                'Expected Windows mask path differs from its build package')
        got = actual_materials[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        if actual_path == wanted_path:
            location = 'draft-owned'
        else:
            cache_path = _source(entry)
            require(actual_path == cache_path and _manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Saved Windows mask path is outside its verified package/cache')
            location = 'native-cache'
        wanted_config = wanted.get('config')
        actual_config = got.get('config')
        require(isinstance(wanted_config, dict) and isinstance(actual_config, dict),
                'Saved Windows mask config is missing')
        omitted = []
        for field, value in defaults.items():
            if field in wanted_config and field not in actual_config:
                require(type(wanted_config[field]) is type(value) and wanted_config[field] == value,
                        'Saved Windows mask omitted a nondefault config value: ' + field)
                del wanted_config[field]
                omitted.append(field)
        wanted['path'] = got['path']
        if omitted or location != 'draft-owned':
            locations.append({'material_id': material_id, 'key': record['key'],
                              'location': location, 'omitted_defaults': omitted})

    if expected_materials:
        actual_segments = {
            segment.get('id'): segment
            for track in actual.get('tracks', [])
            for segment in track.get('segments', [])
        }
        expected_segments = {
            segment.get('id'): segment
            for track in expected.get('tracks', [])
            for segment in track.get('segments', [])
        }
        require(None not in actual_segments and None not in expected_segments
                and len(actual_segments) == sum(len(track.get('segments', []))
                                                for track in actual.get('tracks', []))
                and len(expected_segments) == sum(len(track.get('segments', []))
                                                  for track in expected.get('tracks', [])),
                'Windows mask save comparison requires unique segment identities')
        for segment_id, wanted in expected_segments.items():
            refs = wanted.get('extra_material_refs', [])
            mask_refs = [ref for ref in refs if ref in expected_materials]
            if not mask_refs:
                continue
            require(len(mask_refs) == 1 and segment_id in actual_segments,
                    'Saved Windows mask segment identity changed')
            saved = actual_segments[segment_id]
            saved_refs = saved.get('extra_material_refs', [])
            saved_mask_refs = [ref for ref in saved_refs if ref in actual_materials]
            require(saved_mask_refs == mask_refs,
                    'Saved Windows mask segment reference changed')

            normalized = []
            if 'enable_video_mask' not in saved:
                require(wanted.get('enable_video_mask') is True,
                        'Windows Jianying omitted a nondefault video-mask enabled value')
                del wanted['enable_video_mask']
                normalized.append('enable_video_mask=true')

            if refs != saved_refs:
                require(len(refs) == len(saved_refs) == len(set(refs)) == len(set(saved_refs))
                        and set(refs) == set(saved_refs)
                        and refs[-1] == mask_refs[0]
                        and len(saved_refs) > 2 and saved_refs[2] == mask_refs[0]
                        and [ref for ref in refs if ref != mask_refs[0]]
                            == [ref for ref in saved_refs if ref != mask_refs[0]],
                        'Windows Jianying changed non-mask references or mask reference position')
                wanted['extra_material_refs'] = list(saved_refs)
                normalized.append('mask_reference_to_index_2')

            if normalized:
                locations.append({'segment_id': segment_id, 'key': 'mask/save-normalization',
                                  'observed': normalized})

    expected_transitions = {item['id']: item for item in
                            expected.get('materials', {}).get('transitions', [])}
    actual_transitions = {item['id']: item for item in
                          actual.get('materials', {}).get('transitions', [])}
    require(set(actual_transitions) == set(expected_transitions),
            'Saved Windows transition material inventory changed')
    if expected_transitions:
        actual_segments = {
            segment.get('id'): segment
            for track in actual.get('tracks', [])
            for segment in track.get('segments', [])
        }
        expected_segments = {
            segment.get('id'): segment
            for track in expected.get('tracks', [])
            for segment in track.get('segments', [])
        }
        require(None not in actual_segments and None not in expected_segments
                and len(actual_segments) == sum(len(track.get('segments', []))
                                                for track in actual.get('tracks', []))
                and len(expected_segments) == sum(len(track.get('segments', []))
                                                  for track in expected.get('tracks', [])),
                'Windows transition save comparison requires unique segment identities')
        for segment_id, wanted in expected_segments.items():
            refs = wanted.get('extra_material_refs', [])
            transition_refs = [ref for ref in refs if ref in expected_transitions]
            if not transition_refs:
                continue
            require(len(transition_refs) == 1 and segment_id in actual_segments,
                    'Saved Windows transition segment identity changed')
            saved_refs = actual_segments[segment_id].get('extra_material_refs', [])
            saved_transition_refs = [ref for ref in saved_refs if ref in actual_transitions]
            require(saved_transition_refs == transition_refs,
                    'Saved Windows transition segment reference changed')
            if refs == saved_refs:
                continue
            transition_id = transition_refs[0]
            require(len(refs) == len(saved_refs) == len(set(refs)) == len(set(saved_refs))
                    and set(refs) == set(saved_refs)
                    and refs[-1] == transition_id
                    and len(saved_refs) > 2 and saved_refs[2] == transition_id
                    and [ref for ref in refs if ref != transition_id]
                        == [ref for ref in saved_refs if ref != transition_id],
                    'Windows Jianying changed non-transition references or transition reference position')
            wanted['extra_material_refs'] = list(saved_refs)
            locations.append({'segment_id': segment_id, 'key': 'transition/save-normalization',
                              'observed': ['transition_reference_to_index_2']})
    locations.extend(_normalize_saved_filter_defaults(expected, actual))
    locations.extend(_normalize_saved_effect_paths(expected, actual, target, records))
    locations.extend(_normalize_saved_filter_paths(expected, actual, target, records))
    locations.extend(_normalize_saved_transition_paths(expected, actual, target, records))
    locations.extend(_normalize_saved_text_effect_paths(expected, actual, target, records))
    return locations


def verify_live_bindings(actual, expected, target, records):
    record_by_key = {item['key']: item for item in records}
    require(len(record_by_key) == len(records), 'Published Windows resource records are duplicated')
    expected_materials = {item['id']: item for item in
                          expected.get('materials', {}).get('common_mask', [])}
    actual_materials = {item['id']: item for item in
                        actual.get('materials', {}).get('common_mask', [])}
    require(set(actual_materials) == set(expected_materials),
            'Published Windows mask material inventory changed')
    for material_id, wanted in expected_materials.items():
        record = next((item for item in records
                       if item['resource_id'] == wanted.get('resource_id')
                       and item['resource_type'] == wanted.get('resource_type')), None)
        require(record is not None, 'Published Windows mask has no resource record')
        got = actual_materials[material_id]
        entry = _entry(record['key'])
        wanted_path = (Path(target) / record_by_key[record['key']]['relative']).resolve()
        actual_path = Path(got.get('path', '')).resolve()
        cache_path = _source(entry)
        if actual_path == cache_path:
            require(_manifest(cache_path) == entry['files'],
                    'Published Windows mask cache package changed')
        else:
            require(actual_path == wanted_path,
                    'Published Windows mask path is outside its draft/cache binding')
        require(got.get('resource_id') == wanted.get('resource_id')
                and got.get('resource_type') == wanted.get('resource_type')
                and actual_path in {wanted_path, cache_path},
                'Published Windows mask binding changed')
    expected_transitions = {item['id']: item for item in
                            expected.get('materials', {}).get('transitions', [])}
    actual_transitions = {item['id']: item for item in
                          actual.get('materials', {}).get('transitions', [])}
    require(set(actual_transitions) == set(expected_transitions),
            'Published Windows transition material inventory changed')
    transition_records = {(item['resource_id'], item['resource_type']): item
                          for item in records if item['key'].startswith('transition/')}
    for material_id, wanted in expected_transitions.items():
        record = transition_records.get((wanted.get('resource_id'), wanted.get('type')))
        require(record is not None, 'Published Windows transition has no resource record')
        entry = _entry(record['key'])
        got = actual_transitions[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        wanted_path = (Path(target) / record['relative']).resolve()
        cache_path = _source(entry)
        if actual_path == cache_path:
            require(_manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Published Windows transition cache package changed')
        else:
            require(actual_path == wanted_path,
                    'Published Windows transition path is outside its draft/cache binding')
        require({**got, 'path': wanted.get('path')} == wanted
                and actual_path in {wanted_path, cache_path},
                'Published Windows transition material binding changed')

    expected_segments = {segment['id']: segment
                         for track in expected.get('tracks', [])
                         for segment in track.get('segments', [])}
    actual_segments = {segment['id']: segment
                       for track in actual.get('tracks', [])
                       for segment in track.get('segments', [])}
    require(set(actual_segments) == set(expected_segments),
            'Published Windows mask segment inventory changed')
    for segment_id, wanted in expected_segments.items():
        for expected_materials_for_kind, actual_materials_for_kind, label in (
                (expected_materials, actual_materials, 'mask'),
                (expected_transitions, actual_transitions, 'transition')):
            refs = [ref for ref in wanted.get('extra_material_refs', [])
                    if ref in expected_materials_for_kind]
            got_refs = [ref for ref in actual_segments[segment_id].get('extra_material_refs', [])
                        if ref in actual_materials_for_kind]
            require(refs == got_refs,
                    'Published Windows ' + label + ' segment reference changed')

    expected_effects = {item['id']: item for item in
                        expected.get('materials', {}).get('video_effects', [])}
    actual_effects = {item['id']: item for item in
                      actual.get('materials', {}).get('video_effects', [])}
    require(set(actual_effects) == set(expected_effects),
            'Published Windows effect material inventory changed')
    records_by_identity = {(item['resource_id'], item['resource_type']): item
                           for item in records if item['key'].startswith('effect/')}
    for material_id, wanted in expected_effects.items():
        record = records_by_identity.get((wanted.get('resource_id'), wanted.get('type')))
        require(record is not None, 'Published Windows effect has no resource record')
        entry = _entry(record['key'])
        got = actual_effects[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        wanted_path = (Path(target) / record['relative']).resolve()
        cache_path = _source(entry)
        if actual_path == cache_path:
            require(_manifest(cache_path) == entry['files'],
                    'Published Windows effect cache package changed')
        else:
            require(actual_path == wanted_path,
                    'Published Windows effect path is outside its draft/cache binding')
        require(got == wanted and actual_path in {wanted_path, cache_path},
                'Published Windows effect material binding changed')

    expected_effect_segments = {
        segment['id']: segment for track in expected.get('tracks', [])
        if track.get('type') == 'effect' for segment in track.get('segments', [])}
    actual_effect_segments = {
        segment['id']: segment for track in actual.get('tracks', [])
        if track.get('type') == 'effect' for segment in track.get('segments', [])}
    require(set(actual_effect_segments) == set(expected_effect_segments)
            and all(actual_effect_segments[key].get('material_id')
                    == expected_effect_segments[key].get('material_id')
                    for key in expected_effect_segments),
            'Published Windows effect segment references changed')

    expected_filters = {item['id']: item for item in
                        expected.get('materials', {}).get('effects', [])
                        if item.get('type') == 'filter'}
    actual_filters = {item['id']: item for item in
                      actual.get('materials', {}).get('effects', [])
                      if item.get('type') == 'filter'}
    require(set(actual_filters) == set(expected_filters),
            'Published Windows filter material inventory changed')
    filter_records = {(item['resource_id'], item['resource_type']): item
                      for item in records if item['key'].startswith('filter/')}
    for material_id, wanted in expected_filters.items():
        record = filter_records.get((wanted.get('resource_id'), wanted.get('type')))
        require(record is not None, 'Published Windows filter has no resource record')
        entry = _entry(record['key'])
        got = actual_filters[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        wanted_path = (Path(target) / record['relative']).resolve()
        cache_path = _source(entry)
        if actual_path == cache_path:
            require(_manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Published Windows filter cache package changed')
        else:
            require(actual_path == wanted_path,
                    'Published Windows filter path is outside its draft/cache binding')
        require(got == wanted and actual_path in {wanted_path, cache_path},
                'Published Windows filter material binding changed')

    expected_filter_tracks = [track for track in expected.get('tracks', [])
                              if track.get('type') == 'filter']
    actual_filter_tracks = [track for track in actual.get('tracks', [])
                            if track.get('type') == 'filter']
    require(len(actual_filter_tracks) == len(expected_filter_tracks),
            'Published Windows filter track inventory changed')
    for wanted_track, got_track in zip(expected_filter_tracks, actual_filter_tracks):
        require(wanted_track == got_track,
                'Published Windows filter track or segment references changed')

    expected_text_effects = {item['id']: item for item in
                             expected.get('materials', {}).get('effects', [])
                             if item.get('type') == 'text_effect'}
    actual_text_effects = {item['id']: item for item in
                           actual.get('materials', {}).get('effects', [])
                           if item.get('type') == 'text_effect'}
    require(set(actual_text_effects) == set(expected_text_effects),
            'Published Windows text-effect material inventory changed')
    text_effect_records = {(item['resource_id'], item['resource_type']): item
                           for item in records if item['key'].startswith('text-effect/')}
    for material_id, wanted in expected_text_effects.items():
        record = text_effect_records.get((wanted.get('resource_id'), wanted.get('type')))
        require(record is not None, 'Published Windows text effect has no resource record')
        entry = _entry(record['key'])
        got = actual_text_effects[material_id]
        actual_path = Path(got.get('path', '')).resolve()
        wanted_path = (Path(target) / record['relative']).resolve()
        cache_path = _source(entry)
        if actual_path == cache_path:
            require(_manifest(cache_path) == entry['files']
                    and _tree_hash(entry['files']) == entry['tree_sha256'],
                    'Published Windows text-effect cache package changed')
        else:
            require(actual_path == wanted_path,
                    'Published Windows text-effect path is outside its draft/cache binding')
        require({**got, 'path': wanted.get('path')} == wanted
                and actual_path in {wanted_path, cache_path},
                'Published Windows text-effect material binding changed')

    for segment_id, wanted in expected_segments.items():
        refs = [ref for ref in wanted.get('extra_material_refs', [])
                if ref in expected_text_effects]
        got_refs = [ref for ref in actual_segments[segment_id].get('extra_material_refs', [])
                    if ref in actual_text_effects]
        require(refs == got_refs,
                'Published Windows text-effect segment reference changed')
    expected_texts = {item['id']: item for item in
                      expected.get('materials', {}).get('texts', [])}
    actual_texts = {item['id']: item for item in
                    actual.get('materials', {}).get('texts', [])}
    require(set(actual_texts) == set(expected_texts),
            'Published Windows text material inventory changed')
    effect_id_to_paths = {}
    effect_id_to_cache = {}
    for item in expected_text_effects.values():
        record = text_effect_records.get((item.get('resource_id'), item.get('type')))
        require(record is not None, 'Published Windows text effect has no resource record')
        entry = _entry(record['key'])
        cache_path = _source(entry)
        effect_id_to_paths[item['resource_id']] = {
            _resolved_path_spelling(Path(target) / record['relative']),
            _path_spelling(_source_reference_path(entry))}
        effect_id_to_cache[item['resource_id']] = (
            cache_path, _source_reference_path(entry), entry)
    for material_id, wanted in expected_texts.items():
        expected_content = json.loads(wanted['content'])
        actual_content = json.loads(actual_texts[material_id]['content'])
        require(len(actual_content.get('styles', [])) == len(expected_content.get('styles', [])),
                'Published Windows text style count changed')
        for expected_style, style in zip(expected_content['styles'], actual_content['styles']):
            expected_effect_style = expected_style.get('effectStyle')
            effect_style = style.get('effectStyle')
            require(bool(effect_style) == bool(expected_effect_style),
                    'Published Windows text style effect presence changed')
            if expected_effect_style:
                allowed_paths = effect_id_to_paths.get(effect_style.get('id'))
                actual_effect_path = _path_spelling(effect_style.get('path', ''))
                actual_resolved_path = _resolved_path_spelling(effect_style.get('path', ''))
                require(effect_style.get('id') == expected_effect_style.get('id')
                        and allowed_paths is not None
                        and (actual_effect_path in allowed_paths
                             or actual_resolved_path in allowed_paths),
                        'Published Windows text style is detached from its native effect')
                cache_path, cache_reference_path, entry = effect_id_to_cache[
                    expected_effect_style['id']]
                if actual_effect_path == _path_spelling(cache_reference_path):
                    require(_manifest(cache_path) == entry['files']
                            and _tree_hash(entry['files']) == entry['tree_sha256'],
                            'Published Windows text style cache package changed')
    return sorted(record_by_key)


def dependencies(records, target):
    result = []
    for record in records:
        root = Path(target) / record['relative']
        for name, info in record['files'].items():
            relative = (Path(record['relative']) / name).as_posix()
            result.append({'path': str((root / name).resolve()), 'relative': relative,
                           'sha256': info['sha256'], 'size': info['size'], 'local_id': None})
    return result
