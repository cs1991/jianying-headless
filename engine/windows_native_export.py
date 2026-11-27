"""Export a verified Windows Jianying draft with its native renderer."""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import ffmpeg_tools
import windows_native_draft
import windows_portable as portable
import windows_runtime as runtime

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = 'jy14-windows-native-export/v1'
LYRA_CLIENT_SHA256 = 'baab55170cddea6e2ba9ab0a410c9786a43967ee7b1e158d1a8d8313128df092'


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def write(path, value):
    portable.write_new(path, value)


def client_library():
    path = runtime.APP_ROOT / 'lyra_cli_client.dll'
    require(path.is_file() and not path.is_symlink(),
            'The reviewed Jianying lyra_cli_client.dll is unavailable')
    path = path.resolve(strict=True)
    fingerprint = digest(path)
    require(fingerprint == LYRA_CLIENT_SHA256,
            'Jianying lyra_cli_client.dll differs from the reviewed Windows 11.6 profile')
    return path, fingerprint


def _replace_path_prefix(value, source, destination):
    pairs = ((str(source), str(destination)),
             (source.as_posix(), destination.as_posix()))
    for old, new in pairs:
        value = re.sub(re.escape(old), lambda _: new, value, flags=re.IGNORECASE)
    return value


def iter_materials(value, bucket):
    if isinstance(value, dict):
        materials = value.get('materials')
        if isinstance(materials, dict):
            items = materials.get(bucket, [])
            if isinstance(items, list):
                yield from (item for item in items if isinstance(item, dict))
        for key, child in value.items():
            if key != 'materials':
                yield from iter_materials(child, bucket)
    elif isinstance(value, list):
        for child in value:
            yield from iter_materials(child, bucket)


def iter_tracks(value):
    if isinstance(value, dict):
        tracks = value.get('tracks')
        if isinstance(tracks, list):
            yield from (track for track in tracks if isinstance(track, dict))
        for key, child in value.items():
            if key != 'tracks':
                yield from iter_tracks(child)
    elif isinstance(value, list):
        for child in value:
            yield from iter_tracks(child)


def rebase_timeline(timeline, source_draft, staged_draft):
    """Rebind every embedded draft-local path, including rich-text JSON strings."""
    source_draft = Path(source_draft).absolute()
    staged_draft = Path(staged_draft).resolve(strict=True)

    def visit(value, key=None):
        if isinstance(value, dict):
            return {name: visit(child, name) for name, child in value.items()}
        if isinstance(value, list):
            return [visit(child, key) for child in value]
        if isinstance(value, str):
            if key == 'content':
                try:
                    embedded = json.loads(value)
                except (TypeError, ValueError):
                    embedded = None
                if isinstance(embedded, (dict, list)):
                    return json.dumps(visit(embedded), ensure_ascii=False,
                                      separators=(',', ':'))
            return _replace_path_prefix(value, source_draft, staged_draft)
        return value

    result = visit(json.loads(json.dumps(timeline, ensure_ascii=False)))
    source_forms = (str(source_draft).casefold(), source_draft.as_posix().casefold())
    encoded = json.dumps(result, ensure_ascii=False)
    require(not any(form in encoded.casefold() for form in source_forms),
            'A live draft path remained after dependency rebinding')
    return result


def stage_timeline(timeline, build, record, job):
    source_draft = Path(build) / 'draft'
    require(portable.files_manifest(source_draft) == record.get('draft_files'),
            'Verified Windows draft package changed before staging')
    staged_draft = job / 'draft'
    shutil.copytree(source_draft, staged_draft, copy_function=shutil.copyfile)
    require(portable.files_manifest(staged_draft) == record['draft_files'],
            'Staged Windows draft package differs from its verified manifest')
    staged = rebase_timeline(timeline, record['target'], staged_draft)
    for bucket in ('videos', 'audios'):
        for material in iter_materials(staged, bucket):
            raw = material.get('path')
            if not raw:
                continue
            require(isinstance(raw, str), 'Native media path must be a string')
            path = Path(raw).resolve(strict=True)
            require(path.is_relative_to(staged_draft.resolve()) and path.is_file()
                    and not path.is_symlink(), 'Native media was not rebound to the staged draft')
    for material in iter_materials(staged, 'texts'):
        raw = material.get('font_path')
        if raw:
            path = Path(raw).resolve(strict=True)
            require(path.is_relative_to(staged_draft.resolve()) and path.is_file()
                    and not path.is_symlink(), 'Native font was not rebound to the staged draft')
    return staged, staged_draft


def verified_build(build):
    build = Path(build).resolve(strict=True)
    record = portable.read_json(build / 'build.json')
    if record.get('schema') == windows_native_draft.SCHEMA:
        _, record, timeline = windows_native_draft.verify_build(build)
    else:
        import windows_edit
        require(record.get('schema') == windows_edit.SCHEMA,
                'Native export requires a verified Windows native draft or edit-copy build')
        record = windows_edit.verify_build(build)
        timeline = portable.read_json(build / 'expected-timeline.json')
        require(timeline.get('id') == record.get('timeline_id')
                and timeline.get('duration') == record.get('duration_us'),
                'Windows edit timeline identity differs from its verified build')
    return build, record, timeline


def settings_for(record, timeline, bitrate, timeout):
    canvas = timeline.get('canvas_config')
    require(isinstance(canvas, dict), 'Windows draft canvas metadata is missing')
    width, height, fps = canvas.get('width'), canvas.get('height'), timeline.get('fps', 30)
    for value, label in ((width, 'width'), (height, 'height')):
        require(type(value) is int and 16 <= value <= 7680 and value % 2 == 0,
                'Native H.264 export requires even canvas ' + label + ' in 16..7680')
    require(type(fps) in (int, float) and math.isfinite(fps) and 1 <= fps <= 120,
            'Native export frame rate must be finite and in 1..120')
    require(type(bitrate) is int and 100_000 <= bitrate <= 200_000_000,
            'Bitrate must be 100000..200000000')
    require(type(timeout) is int and 5 <= timeout <= 43200,
            'Timeout must be 5..43200 seconds')
    duration = record.get('duration_us')
    require(type(duration) is int and duration > 0, 'Windows draft duration is invalid')
    return {'width': width, 'height': height, 'fps': float(fps), 'bitrate': bitrate,
            'duration_us': duration, 'timeout_seconds': timeout}


def expected_audio(timeline):
    videos = {item.get('id'): item for item in iter_materials(timeline, 'videos')}
    tracks = list(iter_tracks(timeline))
    if any(track.get('type') == 'audio' for track in tracks):
        return True
    return any(track.get('type') == 'video' and any(
        videos.get(segment.get('material_id'), {}).get('has_audio')
        for segment in track.get('segments', [])) for track in tracks)


def validate_probe(info, settings, audio_expected):
    fmt = info.get('format', {})
    video = [item for item in info.get('streams', []) if item.get('codec_type') == 'video']
    audio = [item for item in info.get('streams', []) if item.get('codec_type') == 'audio']
    require(len(video) == 1 and video[0].get('codec_name') == 'h264',
            'Expected one H.264 video stream')
    v = video[0]
    require((v.get('width'), v.get('height')) == (settings['width'], settings['height']),
            'Native export canvas changed')
    actual_fps = Fraction(v.get('avg_frame_rate', v.get('r_frame_rate', '0/1')))
    require(abs(float(actual_fps) - settings['fps']) < 0.001,
            'Native export frame rate changed')
    frame_span = Fraction(settings['duration_us'], 1_000_000) * Fraction(str(settings['fps']))
    nearest = round(frame_span)
    aligned = abs(frame_span - nearest) <= Fraction(str(settings['fps'])) / 1_000_000
    minimum = nearest if aligned else math.floor(frame_span)
    maximum = nearest if aligned else math.ceil(frame_span)
    actual_frames = int(v.get('nb_read_frames') or v.get('nb_frames') or 0)
    require(minimum <= actual_frames <= maximum,
            f'Native frame count is incomplete or excessive: {actual_frames}, expected {minimum}..{maximum}')
    duration = float(fmt.get('duration', 0))
    expected_duration = settings['duration_us'] / 1_000_000
    require(math.isfinite(duration) and abs(duration - expected_duration) <=
            max(0.05, 1 / settings['fps']), 'Native export duration changed')
    require(len(audio) == (1 if audio_expected else 0),
            'Native export audio stream count differs from the draft')
    if audio:
        require(audio[0].get('codec_name') == 'aac', 'Expected AAC audio')
        audio_duration = float(audio[0].get('duration') or duration)
        require(abs(float(audio[0].get('start_time', 0))) <= 0.05 and
                abs(audio_duration - expected_duration) <= 0.1,
                'Native export audio timing changed')
    return {'duration_seconds': duration, 'frames': actual_frames,
            'expected_frames': nearest, 'frame_delta': actual_frames - nearest,
            'accepted_frame_range': [minimum, maximum],
            'width': int(v['width']), 'height': int(v['height']), 'fps': float(actual_fps),
            'video_codec': 'h264', 'audio_codec': 'aac' if audio else None,
            'major_brand': fmt.get('tags', {}).get('major_brand')}


def probe(executable, output, job, settings, has_audio, timeout):
    result = subprocess.run(
        [str(executable), '-v', 'error', '-count_frames', '-show_streams', '-show_format',
         '-of', 'json', str(output)], cwd=job, capture_output=True, text=True,
        encoding='utf-8', errors='replace', timeout=timeout,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    write(job / 'ffprobe.stdout.log', result.stdout.encode('utf-8'))
    write(job / 'ffprobe.stderr.log', result.stderr.encode('utf-8'))
    require(result.returncode == 0, 'ffprobe failed: ' + result.stderr.strip())
    return validate_probe(json.loads(result.stdout), settings, has_audio)


def safe_command(command, job):
    root = str(job)
    return [str(item).replace(root, '<JOB>') for item in command]


def run(build, out, bitrate=4_000_000, timeout=600, ffmpeg=None, ffprobe=None):
    require(os.name == 'nt', 'Windows native export requires Windows')
    build = Path(build).resolve(strict=True)
    build, record, timeline = verified_build(build)
    runtime_info = runtime.validate_runtime()
    require(runtime_info.get('runtime_profile') == runtime.PROFILE,
            'Windows native export runtime profile changed')
    client, client_hash = client_library()
    settings = settings_for(record, timeline, bitrate, timeout)
    job = portable.new_work_directory(out)
    job.mkdir(parents=True)
    started = time.monotonic()
    evidence = {'schema': SCHEMA, 'backend': 'windows-native', 'status': 'preparing',
                'build': str(build), 'build_sha256': digest(build / 'build.json'),
                'runtime': runtime_info, 'lyra_cli_client_sha256': client_hash,
                'settings': settings, 'renderer': 'Jianying native ExportService',
                'ui_used': False, 'live_draft_written': False,
                'native_editable_draft': True,
                'ffmpeg_used_for': 'full-decode verification only'}
    try:
        staged_timeline, staged_draft = stage_timeline(timeline, build, record, job)
        timeline_path = job / 'timeline.json'
        write(timeline_path, json.dumps(staged_timeline, ensure_ascii=False,
                                        allow_nan=False, separators=(',', ':')).encode('utf-8'))
        output = job / 'render.mp4'
        if str(ROOT / 'tools') not in sys.path:
            sys.path.insert(0, str(ROOT / 'tools'))
        from build_windows_native_export import build_export_helper
        helper = build_export_helper()
        evidence.update(helper_sha256=digest(helper),
                        adapter_source_sha256=digest(ROOT / 'engine' / 'windows_native_export.cpp'),
                        staged_draft_manifest_sha256=hashlib.sha256(
                            json.dumps(record['draft_files'], sort_keys=True,
                                       separators=(',', ':')).encode('utf-8')).hexdigest())
        command = [str(helper), str(runtime.VIDEOEDITOR), str(client), str(timeline_path), str(output),
                   str(settings['width']), str(settings['height']), str(settings['fps']),
                   str(bitrate), str(timeout)]
        with (job / 'native-export.stdout.log').open('xb') as stdout, \
                (job / 'native-export.stderr.log').open('xb') as stderr:
            result = subprocess.run(command, cwd=job, stdout=stdout, stderr=stderr,
                                    timeout=timeout + 120,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        evidence['native_export_command'] = safe_command(command, job)
        require(result.returncode == 0,
                'Jianying native export helper failed; inspect native-export.stderr.log')
        summary = (job / 'native-export.stdout.log').read_text(encoding='utf-8', errors='replace').strip()
        match = re.search(r'WINDOWS_NATIVE_EXPORT_OK sid=(\d+) tid=(\d+) callbacks=(\d+) '
                          r'callback_code=(-?\d+) export_call_returned=(\d+) bytes=(\d+)', summary)
        require(match is not None, 'Native export helper omitted its completion record')
        evidence['native_export_callback'] = {
            'calls': int(match.group(3)), 'last_code': int(match.group(4)),
            'export_call_returned': match.group(5) == '1',
            'used_as_completion_gate': False,
        }
        require(output.is_file() and not output.is_symlink() and output.stat().st_size > 0,
                'Jianying native export did not produce an MP4')

        ffmpeg_path = ffmpeg_tools.resolve_tool('ffmpeg', ffmpeg, 'JIANYING_FFMPEG')
        ffprobe_path = ffmpeg_tools.resolve_tool('ffprobe', ffprobe, 'JIANYING_FFPROBE')
        evidence.update(ffmpeg_name=ffmpeg_path.name, ffprobe_name=ffprobe_path.name,
                        ffmpeg_version=ffmpeg_tools.version(ffmpeg_path),
                        ffprobe_version=ffmpeg_tools.version(ffprobe_path))
        media = probe(ffprobe_path, output, job, settings, expected_audio(timeline),
                      min(timeout, 120))
        _, code = ffmpeg_tools.run(ffmpeg_path,
                                   ['-v', 'error', '-xerror', '-i', str(output), '-f', 'null', '-'],
                                   job / 'decode.stdout.log', job / 'decode.stderr.log',
                                   timeout, cwd=job)
        require(code == 0, 'Native MP4 did not fully decode')
        _, after_record, after_timeline = verified_build(build)
        require(after_record == record and after_timeline == timeline,
                'Source Windows draft build changed during native export')
        evidence.update(status='encoded-and-decoded', output='render.mp4',
                        output_sha256=digest(output), output_bytes=output.stat().st_size,
                        media=media, full_decode_passed=True, source_build_unchanged=True,
                        staged_draft=staged_draft.name,
                        elapsed_seconds=round(time.monotonic() - started, 3))
        write(job / 'result.json', evidence)
        return evidence
    except Exception as error:
        evidence.update(status='failed', error=str(error), partial_artifacts_retained=True,
                        elapsed_seconds=round(time.monotonic() - started, 3))
        write(job / 'result.json', evidence)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', required=True,
                        help='Verified Windows Jianying draft build; live drafts are not modified')
    parser.add_argument('--out', required=True,
                        help='New absolute directory below project work/; output is render.mp4')
    parser.add_argument('--bitrate', type=int, default=4_000_000)
    parser.add_argument('--timeout', type=int, default=600)
    parser.add_argument('--ffmpeg')
    parser.add_argument('--ffprobe')
    args = parser.parse_args()
    try:
        result = run(args.build, args.out, args.bitrate, args.timeout,
                     args.ffmpeg, args.ffprobe)
        print(json.dumps({key: result[key] for key in
                          ('status', 'output', 'full_decode_passed',
                           'source_build_unchanged', 'elapsed_seconds')}, ensure_ascii=False))
    except Exception as error:
        print('Windows native export failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
