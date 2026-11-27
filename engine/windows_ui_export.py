"""Verify MP4 output produced by Jianying's Windows export dialog."""
from __future__ import annotations

import argparse
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
import sys

import ffmpeg_tools
import windows_native_draft as native
import windows_portable as portable
import windows_runtime as runtime

SCHEMA = 'jy14-windows-ui-export/v1'
PLAN_SCHEMA = 'jy14-windows-ui-export-plan/v1'
CONTAINER_BRANDS = ('isom', 'mp41', 'mp42', 'qt  ')


def require(value, message):
    if not value:
        raise ValueError(message)


def manifest(path):
    return portable.files_manifest(path)


def has_audio(content):
    import windows_compound

    for _, timeline in windows_compound.graph(content):
        tracks = timeline.get('tracks', [])
        materials = {item['id']: item for bucket in timeline.get('materials', {}).values()
                     if isinstance(bucket, list) for item in bucket if isinstance(item, dict)}
        if any(track.get('type') == 'audio' or
               (track.get('type') == 'video' and any(
                   materials.get(segment.get('material_id'), {}).get('has_audio', False)
                   for segment in track.get('segments', [])))
               for track in tracks):
            return True
    return False


def content_for(build):
    build = Path(build).resolve(strict=True)
    record_data = portable.read_json(build / 'build.json')
    if record_data.get('schema') == native.SCHEMA:
        build, record, content = native.verify_build(build)
        build_kind = 'native-build'
    else:
        import windows_edit
        record = windows_edit.verify_build(build)
        content = runtime.helper()._decrypt_metadata_in_memory(build / 'draft' / 'draft_content.json')
        build_kind = 'edit-build'
    tracks = content.get('tracks', [])
    require(tracks, 'Cannot export an empty timeline')
    runtime_info = runtime.doctor()
    require(runtime_info['runtime_profile'] == record['runtime_profile'],
            'Build runtime differs from the installed Jianying editor')
    width = content.get('canvas_config', {}).get('width')
    height = content.get('canvas_config', {}).get('height')
    fps = content.get('fps', 30)
    require(type(width) is int and type(height) is int and width % 2 == height % 2 == 0,
            'Jianying UI MP4 export needs even canvas dimensions')
    require(type(fps) in (int, float) and math.isfinite(fps) and 1 <= fps <= 120,
            'Timeline frame rate is invalid')
    duration = content.get('duration')
    require(type(duration) is int and duration > 0, 'Timeline duration is invalid')
    audio_expected = has_audio(content)
    settings = {'width': width, 'height': height, 'fps': fps,
                'format': 'MP4', 'resolution': 'original'}
    return build, record, content, runtime_info, settings, audio_expected, build_kind


def verify_live_build(build, build_kind):
    if build_kind == 'native-build':
        return native.verify_live(build)
    import windows_edit

    return windows_edit.verify_live(build)


def plan(build, out):
    build, record, content, runtime_info, settings, audio_expected, build_kind = content_for(build)
    live = verify_live_build(build, build_kind)
    require(live.get('status') == 'verified', 'Registered draft does not match its build')
    job = Path(out)
    require(job.is_absolute() and not job.exists() and not job.is_symlink(),
            'UI export job must be a new absolute directory')
    work_root = (native.ROOT / 'work').resolve(strict=True)
    require(work_root in job.resolve().parents,
            'UI export jobs must be under the project work directory')
    require(not job.resolve().is_relative_to(build)
            and not job.resolve().is_relative_to(runtime.DRAFT_ROOT),
            'UI export job cannot be inside a build or live draft')
    target = Path(record['target'])
    job = runtime.fresh_directory(job)
    report = {
        'schema': PLAN_SCHEMA,
        'ui_used': True,
        'renderer': 'Jianying Windows export dialog',
        'build': str(build),
        'build_kind': build_kind,
        'build_sha256': runtime.digest(build / 'build.json'),
        'draft': str(target),
        'draft_name': target.name,
        'runtime': runtime_info,
        'settings': settings,
        'duration_us': content['duration'],
        'audio_expected': audio_expected,
        'expected_output': str(job / (target.name + '.mp4')),
        'accepted_container_brands': list(CONTAINER_BRANDS),
        'live_draft_matches_build': True,
        'live_readback_before_export': live,
        'draft_files_before': manifest(target),
        'draft_is_modified_by_exporting': True,
        'dialog_settings_required': {
            'format': 'MP4',
            'resolution': 'Original',
            'frame_rate': str(int(settings['fps'])) if float(settings['fps']).is_integer()
            else str(settings['fps']),
            'export_directory': str(job),
            'separate_audio_export': False,
            'enhance_resolution': False,
        },
        'operator_notes': [
            'Open the registered draft and export it without editing the timeline.',
            'Close the finished screen without sharing or publishing the video.',
        ],
    }
    portable.write_new(job / 'plan.json', report)
    return report


def probe(path):
    ffprobe = ffmpeg_tools.resolve_tool('ffprobe', None, 'JIANYING_FFPROBE')
    result = subprocess.run([str(ffprobe), '-v', 'error', '-count_frames', '-show_streams',
                             '-show_format', '-of', 'json', str(path)],
                            capture_output=True, text=True, encoding='utf-8',
                            errors='replace', timeout=120)
    require(result.returncode == 0, 'ffprobe failed: ' + result.stderr.strip())
    return json.loads(result.stdout)


def validate_media(info, settings, duration_us, audio_expected):
    fmt = info.get('format', {})
    brand = fmt.get('tags', {}).get('major_brand')
    require(brand in CONTAINER_BRANDS, 'Export is not a reviewed MP4 container: ' + str(brand))
    videos = [stream for stream in info.get('streams', []) if stream.get('codec_type') == 'video']
    audios = [stream for stream in info.get('streams', []) if stream.get('codec_type') == 'audio']
    require(len(videos) == 1 and videos[0].get('codec_name') == 'h264',
            'Expected exactly one H.264 video stream')
    video = videos[0]
    require((int(video.get('width', 0)), int(video.get('height', 0))) ==
            (settings['width'], settings['height']), 'Export canvas changed')
    rate = Fraction(video.get('r_frame_rate', '0/1'))
    require(math.isclose(float(rate), float(settings['fps']), abs_tol=.001),
            'Export frame rate changed')
    span = Fraction(duration_us, 1_000_000) * Fraction(str(settings['fps']))
    nearest = round(span)
    aligned = abs(span - nearest) <= Fraction(str(settings['fps'])) / 1_000_000
    low = nearest if aligned else math.floor(span)
    high = nearest if aligned else math.ceil(span)
    frames = int(video.get('nb_read_frames') or video.get('nb_frames') or -1)
    require(low <= frames <= high,
            f'Export frame count is incomplete or excessive: got {frames}, expected {low}..{high}')
    seconds = float(fmt.get('duration', 0))
    require(math.isfinite(seconds) and abs(seconds - duration_us / 1_000_000) <=
            max(.05, 1 / float(settings['fps'])), 'Export duration changed')
    require(len(audios) <= 1 and (not audio_expected or len(audios) == 1),
            'Expected audio stream is missing or duplicated')
    require(all(stream.get('codec_name') == 'aac' for stream in audios),
            'Unexpected audio codec')
    return {'major_brand': brand, 'duration_seconds': seconds, 'frames': frames,
            'expected_frames': nearest, 'accepted_frames': [low, high],
            'frame_policy': 'exact-aligned' if aligned else 'adjacent-fractional',
            'width': int(video['width']), 'height': int(video['height']),
            'fps': float(rate), 'video_codec': 'h264',
            'audio_codec': 'aac' if audios else None}


def verify(job, video=None, report=None):
    job = Path(job).resolve(strict=True)
    work_root = (native.ROOT / 'work').resolve(strict=True)
    require(work_root in job.parents, 'UI export job is outside the project work directory')
    document = portable.read_json(job / 'plan.json')
    require(document.get('schema') == PLAN_SCHEMA and document.get('ui_used') is True,
            'Expected a Windows UI-export plan')
    build, record, content, runtime_info, settings, audio_expected, build_kind = content_for(document['build'])
    require(document.get('build_kind') == build_kind,
            'UI-export build kind differs from its acceptance plan')
    require(runtime.digest(build / 'build.json') == document['build_sha256'],
            'Build changed after UI-export planning')
    require(record['runtime_profile'] == document['runtime']['runtime_profile']
            and runtime_info['application_sha256'] == document['runtime']['application_sha256']
            and runtime_info['videoeditor_sha256'] == document['runtime']['videoeditor_sha256'],
            'Installed Jianying runtime differs from the export plan')
    require(content['duration'] == document['duration_us']
            and settings == document['settings']
            and audio_expected == document['audio_expected'],
            'Timeline expectations differ from the export plan')
    live = verify_live_build(build, build_kind)
    require(live.get('status') == 'verified', 'Registered draft no longer matches its build')
    target = Path(record['target'])
    output = portable.regular_file(video or document['expected_output'], 'Exported MP4')
    require(output.parent == job, 'Exported MP4 must be directly inside its recorded job')
    info = probe(output)
    media = validate_media(info, settings, document['duration_us'], audio_expected)
    ffmpeg = ffmpeg_tools.resolve_tool('ffmpeg', None, 'JIANYING_FFMPEG')
    decoded = subprocess.run([str(ffmpeg), '-v', 'error', '-xerror', '-i', str(output),
                              '-f', 'null', '-'], capture_output=True, timeout=600)
    require(decoded.returncode == 0, 'UI-exported MP4 did not fully decode')
    result = {'schema': SCHEMA, 'status': 'verified', 'ui_used': True,
              'renderer': 'Jianying Windows export dialog', 'build': str(build),
              'draft': str(target), 'runtime_profile': runtime_info['runtime_profile'],
              'output': str(output), 'output_sha256': runtime.digest(output),
              'output_bytes': output.stat().st_size, 'media': media,
              'full_decode_passed': True,
              'live_readback_before_export': live,
              'draft_changes_made_by_exporting': {
                  'before': document['draft_files_before'], 'after': manifest(target),
              },
              'network_allowed': False, 'third_party_published': False}
    if report:
        portable.write_new(report, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('plan')
    create.add_argument('--build', required=True)
    create.add_argument('--out', required=True)
    check = sub.add_parser('verify')
    check.add_argument('--job', required=True)
    check.add_argument('--video')
    check.add_argument('--report')
    args = parser.parse_args()
    try:
        result = plan(args.build, args.out) if args.command == 'plan' else verify(
            args.job, args.video, args.report)
        print(json.dumps(result, ensure_ascii=False))
    except Exception as error:
        print('Windows UI export failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
