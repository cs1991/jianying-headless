"""Windows 11.6 compound timelines and draft-local subdraft sidecars."""
from copy import deepcopy
import hashlib
import json

import native_compound as shared
import windows_runtime as runtime

CHILD_SEED = '00000000-0000-4000-8000-000000000101'
WRAPPER_ID = '00000000-0000-4000-8000-000000000102'


def require(value, message):
    if not value:
        raise ValueError(message)


def blueprint():
    import windows_native_draft as native

    source = native.blueprint()
    sidecar = deepcopy(source['content_template'])
    materials = {key: [] for key in sidecar.get('materials', {})}
    video = deepcopy(source['video_material_template'])
    video.update(type='video', path='', duration=1, width=1, height=1,
                 extra_type_option=2, local_material_id='', material_name='Compound')
    materials.setdefault('videos', []).append(video)
    extras = deepcopy(source['extra_materials'])
    for item in extras:
        materials.setdefault(item['bucket'], []).append(item['item'])
    owner = {
        'aimusic_mv_template_info': None,
        'category_id': '',
        'category_name': '',
        'combination_id': '00000000-0000-4000-8000-000000000103',
        'combination_type': 'none',
        'draft': {'id': CHILD_SEED},
        'draft_config_path': '',
        'draft_cover_path': '',
        'draft_file_path': '',
        'formula_id': '',
        'id': '00000000-0000-4000-8000-000000000104',
        'name': '',
        'precompile_combination': False,
        'type': 'combination',
    }
    materials.setdefault('drafts', []).append(owner)

    track = deepcopy(source['track_template'])
    segment = deepcopy(source['segment_template'])
    segment['material_id'] = video['id']
    segment['extra_material_refs'] = [owner['id']] + [item['item']['id'] for item in extras]
    segment['id'] = '00000000-0000-4000-8000-000000000105'
    segment['source_timerange'] = {'start': 0, 'duration': 1}
    segment['target_timerange'] = {'start': 0, 'duration': 1}
    segment['render_timerange'] = {'start': 0, 'duration': 1}
    track['id'] = '00000000-0000-4000-8000-000000000106'
    track.update(type='video', name='Compound', is_default_name=False, segments=[segment])

    sidecar.update(id=WRAPPER_ID, name='', duration=0, fps=30.0,
                   canvas_config={'width': 0, 'height': 0, 'ratio': 'original'},
                   tracks=[deepcopy(track)], materials=deepcopy(materials), keyframes={})
    subdraft_config = {
        'audio_path': '', 'cover_height': 320, 'cover_path': 'draft_cover.jpg',
        'cover_width': 180, 'create_time': 0, 'draft_json_file': 'draft_content.json',
        'id': CHILD_SEED, 'import_time_ms': 0, 'is_from_multi_timeline': False,
        'is_from_sub_draft': True, 'material_color_tag': '', 'name': '',
        'project_id': CHILD_SEED, 'rough_cut_duration': 1, 'rough_cut_start': 0,
        'source': 'timeline', 'type': 'video',
    }
    import windows_native_draft as native
    sidecar_capture = json.dumps(sidecar, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return {
        'schema': 'jy14-native-compound-blueprint/v1',
        'runtime_profile': runtime.PROFILE,
        'capture_sha256': native.BLUEPRINT_SHA256,
        'sidecar_sha256': hashlib.sha256(sidecar_capture.encode('utf-8')).hexdigest(),
        'wrapper_track': track,
        'wrapper_materials': materials,
        'sidecar': sidecar,
        'subdraft_config': subdraft_config,
        'child_seed_id': CHILD_SEED,
    }


def validate(root, basic_validation):
    return shared.validate(root, basic_validation, allow_zero_duration_wrapper=True)


def wrap_all(timeline, name, target):
    return shared.wrap_all(timeline, name, target, blueprint=blueprint(),
                           runtime_profile=runtime.PROFILE)


def paths(node, target):
    return shared.paths(node, target)


def graph(root):
    return shared.graph(root)


def all_segments(root):
    return shared.all_segments(root)


def normalize_paths(value, target):
    if isinstance(value, dict):
        return {
            key: str(runtime.native_media_path(item, target))
            if key.lower().endswith('path') and isinstance(item, str) and item
            else normalize_paths(item, target)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [normalize_paths(item, target) for item in value]
    return value


def check_sidecars(root, target, folder, preserved):
    return shared.check_sidecars(root, target, folder, preserved)


def require_publishable(root):
    return shared.require_publishable(root)


def write_sidecars(root, target, folder, source, write_owned, rebase):
    return shared.write_sidecars(root, target, folder, source, write_owned, rebase,
                                 blueprint=blueprint(), sidecar_canvas_from_child=False,
                                 native_sidecar_paths=True)
