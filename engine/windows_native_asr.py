"""Pinned Jianying offline speech SDK: hidden worker, timed captions, plan mapping.

No editor process, UI automation, account cache or external ASR service is used.
The installed SDK and models stay in the user's Jianying installation.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import ctypes
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import time
import uuid

import ffmpeg_tools
import windows_runtime as runtime

SCHEMA = 'jy14-windows-native-asr/v1'
SDK_SHA256 = 'c8475352494da3c7b120a7f10587fcc9b42200bff83543670cc1c0dd2aafb72b'
MODEL_RELATIVE = 'Resources/models/media_search/asr'
MODEL_SHA256 = {
    'ptl.idx': 'e408ce1093f0b5351a5306380261a794a32382be3e6551c63a02efe4be34a10d',
    'ptl.dat': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
    'ptl_1.idx': 'fe89a14abbac849ab93d09250e4b830eb93cc53eb654ddaf7ca79e08102d7b9d',
    'ptl_1.dat': 'a37fb45b87d5213f679d69f63209825f40ffaf35cda5d17acf1a3dced459b4a4',
    'ptl_2.idx': 'deb1fe36731d212b239461052eefb90b2a9b03658b15095480b4bf46cfc75a43',
    'ptl_2.dat': 'ccc6badc8fe1fea01985e3efb9967b2efd2d0e85e3e01a38a02bb68bc85bafe4',
    'ptl_3.idx': '0b1ab2c5ffe29b4375675133de5ff2f9f05570b309534aebc813ac3bd5f0810d',
    'ptl_3.dat': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
}
SAMPLE_RATE = 16000
MAX_SECONDS = 7200
MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * MAX_SECONDS
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def require(value, message):
    if not value:
        raise ValueError(message)


def write_json(path, value):
    with Path(path).open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
        stream.write('\n')


def _install_hint(value, command=False):
    """Read a registry path, never execute an uninstall/icon command."""
    if not isinstance(value, str) or not value.strip() or len(value) > 32768:
        return None
    value = os.path.expandvars(value.strip())
    if command:
        match = re.match(r'^\s*(?:"([^"]+\.exe)"|(.+?\.exe))(?:\s|,|$)', value, re.I)
        if not match:
            return None
        path = Path(match.group(1) or match.group(2)).parent
    else:
        path = Path(value.strip('"'))
    return path if path.is_absolute() and '..' not in path.parts else None


def _registry_install_roots():
    """Bounded, read-only exact-version uninstall inventory; no drive scan."""
    if os.name != 'nt':
        return []
    import winreg
    roots = []
    key_name = r'Software\Microsoft\Windows\CurrentVersion\Uninstall'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key_name, 0, winreg.KEY_READ | view) as parent:
                    for index in range(min(winreg.QueryInfoKey(parent)[0], 4096)):
                        try:
                            name = winreg.EnumKey(parent, index)
                            with winreg.OpenKey(parent, name) as child:
                                def value(key):
                                    try:
                                        return winreg.QueryValueEx(child, key)[0]
                                    except OSError:
                                        return ''
                                title, version = value('DisplayName'), value('DisplayVersion')
                                if not isinstance(title, str) or not any(
                                        token in title.lower() for token in ('jianying', '剪映')):
                                    continue
                                if version != runtime.APP_VERSION:
                                    continue
                                for key, command in (('InstallLocation', False), ('DisplayIcon', True),
                                                     ('UninstallString', True)):
                                    root = _install_hint(value(key), command)
                                    if root is not None:
                                        roots.append(root)
                        except OSError:
                            continue
            except OSError:
                continue
    return roots


def discover(root=None):
    """List checked local copies; a complete matching copy is recommended."""
    candidates = []
    selected = root if root is not None else os.environ.get('JIANYING_APP_ROOT')
    if selected is not None:
        path = _install_hint(str(selected))
        require(path is not None, 'Jianying app root must be absolute')
        candidates.append(path)
    # Registry inventory describes the installed application, not a relocated
    # binary-only copy. All choices still undergo exact component/model hashes.
    for hint in _registry_install_roots():
        candidates.extend((hint, hint / runtime.APP_VERSION, hint / 'Apps' / runtime.APP_VERSION))
    candidates.append(runtime.APP_ROOT)
    for name, default in (('LOCALAPPDATA', runtime.USER_DATA_ROOT.parent.parent),
                          ('PROGRAMDATA', 'C:/ProgramData'), ('PROGRAMFILES', 'C:/Program Files')):
        base = Path(os.environ.get(name, default)) / 'JianyingPro'
        candidates.extend((base / 'Apps' / runtime.APP_VERSION, base / runtime.APP_VERSION))
    checked, seen = [], set()
    for candidate in candidates:
        path = candidate.resolve()
        key = str(path).casefold()
        if key in seen:
            continue
        seen.add(key)
        # Avoid listing installer parent folders and every nonexistent default.
        if not (path / 'JianyingPro.exe').is_file() and not (
                selected is not None and path == Path(selected).resolve()) and path != runtime.APP_ROOT.resolve():
            continue
        try:
            profile = _check_root(path)
            checked.append({'app_root': str(path), 'ready': True, 'profile': profile})
        except (ValueError, OSError) as error:
            checked.append({'app_root': str(path), 'ready': False, 'error': str(error)})
    ready = [item['app_root'] for item in checked if item['ready']]
    return {'app_version': runtime.APP_VERSION, 'headless': True, 'network': False,
            'installations': checked, 'recommended_app_root': ready[0] if ready else None,
            'ready': bool(ready)}


def app_root(value=None):
    raw = value if value is not None else os.environ.get('JIANYING_APP_ROOT')
    if raw is None:
        inventory = discover()
        raw = inventory['recommended_app_root']
        require(raw is not None, 'No complete matching local ASR installation found; '
                'run captions discover for checked locations. No editor launch is needed.')
    require(isinstance(raw, (str, Path)) and str(raw), 'Jianying app root must be absolute')
    path = Path(raw).expanduser()
    require(path.is_absolute() and '..' not in path.parts, 'Jianying app root must be absolute')
    return path.resolve()


def _check_root(root):
    require(os.name == 'nt' and ctypes.sizeof(ctypes.c_void_p) == 8,
            'Native ASR requires Windows x64 Python')
    pins = {'JianyingPro.exe': runtime.EXE_SHA256,
            'videoeditor.dll': runtime.VIDEOEDITOR_SHA256, 'speechsdk.dll': SDK_SHA256}
    pins.update({MODEL_RELATIVE + '/' + name: digest for name, digest in MODEL_SHA256.items()})
    for relative, expected in pins.items():
        path = root / relative
        require(path.is_file() and not path.is_symlink(), 'ASR component missing: ' + relative)
        require(runtime.digest(path) == expected, 'ASR component fingerprint differs: ' + relative)
    return {'app_root': str(root), 'app_version': runtime.APP_VERSION,
            'sdk_sha256': SDK_SHA256, 'model_sha256': MODEL_SHA256,
            'backend': 'jianying-speechsdk-offline', 'headless': True, 'network': False,
            'validated_language': 'zh', 'ready': True}


def doctor(root=None):
    root = app_root(root)
    try:
        return _check_root(root)
    except (ValueError, OSError) as error:
        raise ValueError(str(error) + '; selected app root: ' + str(root) +
                         '. Run captions discover to find a complete matching local copy, '
                         'then use --app-root or JIANYING_APP_ROOT. No editor launch is needed.') from error


def _number(value, label):
    require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
            'Invalid ASR time: ' + label)
    return value


def normalize_result(raw, duration_us):
    """Only final SDK utterances/words supply text and timing; no guessed timestamps."""
    require(type(duration_us) is int and duration_us > 0, 'Audio duration must be positive')
    require(isinstance(raw, dict) and isinstance(raw.get('result'), list) and
            len(raw['result']) == 1, 'Unexpected native ASR final-result shape')
    result = raw['result'][0]
    require(isinstance(result, dict) and isinstance(result.get('text'), str) and
            isinstance(result.get('utterances'), list), 'Invalid native ASR result')
    captions = []
    last_end = 0
    for utterance in result['utterances']:
        require(isinstance(utterance, dict) and isinstance(utterance.get('text'), str),
                'Invalid native ASR utterance')
        start = round(_number(utterance.get('start_time'), 'start_time') * 1000)
        end = round(_number(utterance.get('end_time'), 'end_time') * 1000)
        require(start < end and start >= last_end and end <= duration_us + 500_000,
                'Native ASR utterance timestamps are out of bounds or overlap')
        end = min(end, duration_us)
        text = utterance['text'].strip()
        words = []
        for word in utterance.get('words', []):
            require(isinstance(word, dict) and isinstance(word.get('text'), str), 'Invalid ASR word')
            left = round(_number(word.get('start_time'), 'word.start_time') * 1000)
            right = round(_number(word.get('end_time'), 'word.end_time') * 1000)
            require(start <= left <= right <= end + 500_000, 'ASR word timestamps are out of bounds')
            if left < end and word['text']:
                words.append({'text': word['text'], 'start_us': left, 'end_us': min(right, end)})
        if text and start < end:
            captions.append({'text': text, 'start_us': start, 'end_us': end, 'words': words})
            last_end = end
    require(not result['text'].strip() or captions,
            'Native ASR returned text without timed utterances')
    return captions


def caption_track(captions, name='识别字幕'):
    return {'type': 'text', 'name': name, 'segments': [
        {'start_us': row['start_us'], 'duration_us': row['end_us'] - row['start_us'],
         'text': row['text']} for row in captions]}


def srt_text(captions):
    def stamp(micros):
        milliseconds = micros // 1000
        hours, milliseconds = divmod(milliseconds, 3_600_000)
        minutes, milliseconds = divmod(milliseconds, 60_000)
        seconds, milliseconds = divmod(milliseconds, 1000)
        return f'{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}'
    return ''.join(f'{index}\n{stamp(row["start_us"])} --> {stamp(row["end_us"])}\n'
                   f'{row["text"].replace(chr(13), "").strip()}\n\n'
                   for index, row in enumerate(captions, 1))


def _sdk_recognize(root, pcm, timeout):
    """Worker only: C API ABI checked against the exact shipped SDK wrappers.

    FeedAudioToEngine consumes s16 PCM and a SAMPLE COUNT (not byte length).
    ASR is asynchronous: CreateHandle + callback, not FetchResult/ProcessAudio.
    """
    doctor(root)
    directory = os.add_dll_directory(str(root))
    sdk = ctypes.CDLL(str(root / 'speechsdk.dll'))
    callback_type = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p,
                                    ctypes.c_int, ctypes.c_void_p)
    events = queue.Queue()

    @callback_type
    def callback(code, data, size, userdata):
        if code == 1201:  # partial results; final event 1204 contains the full transcript
            return
        if size < 0 or size > 16 * 1024 * 1024:
            events.put((-1, b'Invalid native callback length'))
        else:
            events.put((code, ctypes.string_at(data, size) if data and size else b''))

    def api(name, result, *args):
        function = getattr(sdk, 'SpeechSDK_' + name)
        function.restype, function.argtypes = result, list(args)
        return function

    void = ctypes.c_void_p
    integer = ctypes.c_int
    string = ctypes.c_char_p
    create = api('CreateHandle', integer, ctypes.POINTER(void), callback_type, void)
    destroy = api('DestroyHandle', integer, void)
    setters = {
        str: api('SetOptionString', ctypes.c_bool, void, string, string),
        int: api('SetOptionInt', ctypes.c_bool, void, string, integer),
        bool: api('SetOptionBoolean', ctypes.c_bool, void, string, ctypes.c_bool),
    }
    init = api('InitEngine', integer, void)
    directive = api('SendDirectiveToEngine', integer, void, integer, string)
    feed = api('FeedAudioToEngine', integer, void, void, integer)
    handle = void()
    require(create(ctypes.byref(handle), callback, None) == 0 and handle.value,
            'Native ASR handle creation failed')
    deadline = time.monotonic() + timeout
    final = None
    stopped = False
    recent = []

    def receive():
        nonlocal final, stopped
        require(time.monotonic() < deadline, 'Native ASR timed out')
        try:
            code, data = events.get(timeout=min(.2, max(.001, deadline - time.monotonic())))
        except queue.Empty:
            return None
        require(code != -1, 'Invalid native callback length')
        if code == 1204:
            final = json.loads(data.decode('utf-8'))
        elif code == 1002:
            stopped = True
        recent.append({'code': code, 'bytes': len(data)})
        del recent[:-32]
        return code

    try:
        options = {'engine_name': 'asr', 'asr_work_mode': 0x800,
                   'asr_off_resource_path': str(root / MODEL_RELATIVE),
                   'recorder_data_source_type': 'Stream', 'sample_rate': SAMPLE_RATE,
                   'sample_bits': 16, 'channel': 1, 'asr_show_utterances': True,
                   'asr_show_words': True, 'asr_show_punctuation': True,
                   'asr_auto_stop': False, 'asr_scenario': 1, 'log_level': '4'}
        for key, value in options.items():
            argument = value.encode('utf-8') if isinstance(value, str) else value
            require(setters[type(value)](handle, key.encode('ascii'), argument),
                    'Native ASR option rejected: ' + key)
        require(init(handle) == 0, 'Native ASR initialization failed')
        require(directive(handle, 1000, str(uuid.uuid4()).encode('ascii')) == 0,
                'Native ASR start failed')
        while receive() != 1001:
            require(not stopped, 'Native ASR stopped before starting')
        with Path(pcm).open('rb') as stream:
            while data := stream.read(3200):
                require(time.monotonic() < deadline and not stopped, 'Native ASR interrupted while feeding')
                require(len(data) % 2 == 0, 'Native ASR needs aligned s16 PCM')
                buffer = ctypes.create_string_buffer(data)
                require(feed(handle, buffer, len(data) // 2) == 0, 'Native ASR audio feed failed')
        require(directive(handle, 1100, b'') == 0, 'Native ASR end-of-audio failed')
        while not stopped:
            receive()
        require(final is not None, 'Native ASR stopped without a final result; events=' + repr(recent))
        return final
    finally:
        if not stopped:
            directive(handle, 1001, b'')
        destroy(handle)
        # Keep callback, DLL and search-directory cookie alive through destruction.
        directory.close()


def recognize(media, work, root=None, timeout=600, ffmpeg=None):
    require(type(timeout) in (float, int) and math.isfinite(timeout) and 1 <= timeout <= 86400,
            'ASR timeout must be 1..86400 seconds')
    profile = doctor(root)
    root = Path(profile['app_root'])
    source = Path(media).resolve()
    require(source.is_file(), 'ASR media is not a regular file')
    source_hash = runtime.digest(source)
    work = Path(work).resolve()
    require(not work.is_relative_to(root), 'ASR work directory must be outside the app installation')
    executable = ffmpeg_tools.resolve_tool('ffmpeg', ffmpeg, 'JIANYING_FFMPEG')
    work.mkdir(parents=True, exist_ok=False)
    pcm = work / 'audio.s16le'
    command = [str(executable), '-nostdin', '-v', 'error', '-i', str(source),
               '-map', '0:a:0', '-vn', '-ar', str(SAMPLE_RATE), '-ac', '1',
               '-t', str(MAX_SECONDS + 1 / SAMPLE_RATE), '-f', 's16le', str(pcm)]
    with (work / 'ffmpeg.log').open('xb') as log:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                timeout=timeout, creationflags=CREATE_NO_WINDOW)
    require(result.returncode == 0, 'ASR audio extraction failed; see ffmpeg.log')
    size = pcm.stat().st_size
    require(0 < size <= MAX_AUDIO_BYTES and size % 2 == 0,
            'ASR supports nonempty audio up to two hours per invocation')
    duration_us = round(size * 1_000_000 / (SAMPLE_RATE * 2))
    # Local worker owns native threads and crash containment; no window is created.
    command = [sys.executable, str(Path(__file__).resolve()), '_worker', '--app-root', str(root),
               '--pcm', str(pcm), '--result', str(work / 'sdk-result.json'), '--timeout', str(timeout)]
    with (work / 'sdk.log').open('xb') as log:
        try:
            result = subprocess.run(command, cwd=work, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=log, timeout=timeout + 5, creationflags=CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as error:
            raise TimeoutError('Native ASR worker timed out; evidence retained in work directory') from error
    require(result.returncode == 0, 'Native ASR worker failed; see sdk.log')
    require(runtime.digest(source) == source_hash, 'ASR source changed during recognition')
    raw = json.loads((work / 'sdk-result.json').read_text(encoding='utf-8'))
    captions = normalize_result(raw, duration_us)
    report = {'schema': SCHEMA, 'profile': profile, 'source': str(source),
              'source_sha256': source_hash, 'audio_duration_us': duration_us,
              'source_unchanged': True, 'no_speech': not captions, 'captions': captions}
    write_json(work / 'caption-track.json', caption_track(captions))
    with (work / 'subtitles.srt').open('x', encoding='utf-8', newline='\n') as stream:
        stream.write(srt_text(captions))
    write_json(work / 'recognition.json', report)
    return report


def map_to_plan(plan, report, track_index=None, name='识别字幕', *,
                layout_settings=None, phrases=None, layout_evidence=None):
    require(report.get('schema') == SCHEMA, 'Expected a native ASR recognition report')
    require(plan.get('schema') == 'jy14-headless-plan/v1' and isinstance(plan.get('tracks'), list),
            'Expected a headless plan with tracks')
    require(all(isinstance(track, dict) for track in plan['tracks']), 'Invalid plan track')
    require(name and not any(track.get('name') == name for track in plan['tracks']),
            'Caption track name already exists or is empty')
    source = Path(report['source']).resolve()
    require(source.is_file() and runtime.digest(source) == report['source_sha256'],
            'Recognized source is missing or changed')
    if track_index is not None:
        require(type(track_index) is int and 0 <= track_index < len(plan['tracks']), 'Invalid track index')
    selected = [plan['tracks'][track_index]] if track_index is not None else plan['tracks']
    mapped = []
    matches = 0
    for track in selected:
        if track.get('type') not in {'video', 'audio'}:
            continue
        for segment in track.get('segments', []):
            require(isinstance(segment, dict), 'Invalid plan segment')
            if not segment.get('source') or Path(segment['source']).resolve() != source:
                continue
            matches += 1
            start = segment.get('start_us')
            duration = segment.get('duration_us')
            left = segment.get('source_start_us', 0)
            length = segment.get('source_duration_us', duration)
            require(all(type(x) is int for x in (start, duration, left, length)) and
                    start >= 0 and left >= 0 and duration > 0 and length > 0,
                    'Caption mapping requires positive integer source/timeline ranges')
            require(not segment.get('reverse') and not segment.get('speed_curve'),
                    'Caption mapping supports forward constant-speed clips only')
            speed = segment.get('speed', 1)
            require(type(speed) in (int, float) and math.isfinite(speed) and .1 <= speed <= 8 and
                    abs(length / speed - duration) <= 2,
                    'Caption source and timeline ranges disagree with speed')
            require(left + length <= report['audio_duration_us'] + 1000,
                    'Caption source clip exceeds the recognized audio')
            right = left + length
            for caption in report['captions']:
                begin, end = max(left, caption['start_us']), min(right, caption['end_us'])
                if begin >= end:
                    continue
                text = caption['text']
                selected_words = caption.get('words', [])
                if begin != caption['start_us'] or end != caption['end_us']:
                    require(caption.get('words'), 'Trimmed utterance needs native word timestamps')
                    selected_words = [word for word in caption['words']
                                      if begin <= (word['start_us'] + word['end_us']) / 2 < end]
                    text = ''.join(word['text'] for word in selected_words)
                if not text.strip():
                    continue
                a = start + round((begin - left) * duration / length)
                b = start + round((end - left) * duration / length)
                if a < b:
                    words = [{'text': word['text'],
                              'start_us': max(a, start + round((word['start_us'] - left) * duration / length)),
                              'end_us': min(b, start + round((word['end_us'] - left) * duration / length))}
                             for word in selected_words]
                    mapped.append({'text': text, 'start_us': a, 'end_us': b, 'words': words})
    require(matches, 'Recognized source is absent from the selected plan tracks')
    mapped.sort(key=lambda row: row['start_us'])
    require(all(a['end_us'] <= b['start_us'] for a, b in zip(mapped, mapped[1:])),
            'Mapped captions overlap; select one source track with --track-index')
    output = deepcopy(plan)
    if layout_settings is not None:
        import caption_layout
        segments, evidence = caption_layout.layout(mapped, plan.get('canvas'), layout_settings, phrases)
        if layout_evidence is not None:
            layout_evidence.update(evidence)
        if segments:
            output['tracks'].append({'type': 'text', 'name': name, 'segments': segments})
    elif mapped:
        output['tracks'].append(caption_track(mapped, name))
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description='Jianying native offline ASR, with no editor UI')
    commands = parser.add_subparsers(dest='command', required=True)
    find = commands.add_parser('discover', help='Check registered/default installations for complete native ASR')
    find.add_argument('--app-root', help='Include the currently selected directory in diagnostics')
    check = commands.add_parser('doctor', help='Verify installed SDK/model fingerprints')
    check.add_argument('--app-root')
    run = commands.add_parser('recognize', help='Recognize media into SRT, words and a text track')
    run.add_argument('--media', required=True)
    run.add_argument('--work', required=True)
    run.add_argument('--app-root')
    run.add_argument('--ffmpeg')
    run.add_argument('--timeout', type=float, default=600)
    add = commands.add_parser('add-to-plan', help='Map source captions through trims and constant speeds')
    add.add_argument('--plan', required=True)
    add.add_argument('--recognition', required=True)
    add.add_argument('--output', required=True)
    add.add_argument('--track-index', type=int)
    add.add_argument('--track-name', default='识别字幕')
    add.add_argument('--single-line', action='store_true', help='Fixed-size, font-measured, timed single lines')
    add.add_argument('--font-size', type=float, default=13)
    add.add_argument('--position-x', type=float, default=0, help='Canvas pixels from center, positive right')
    add.add_argument('--position-y', type=float, default=-900, help='Canvas pixels from center, positive up')
    add.add_argument('--font-path', help='Local font; selected font is bound into the editable draft')
    add.add_argument('--margin', type=float, default=.06, help='Horizontal margin on each side, fraction of canvas')
    add.add_argument('--max-caption-seconds', type=float, default=4)
    add.add_argument('--phrases', help='JSON list of phrase lists, one list per mapped utterance')
    add.add_argument('--layout-report', help='New report path; default OUTPUT.captions.json')
    worker = commands.add_parser('_worker', help=argparse.SUPPRESS)
    worker.add_argument('--app-root', required=True)
    worker.add_argument('--pcm', required=True)
    worker.add_argument('--result', required=True)
    worker.add_argument('--timeout', type=float, required=True)
    args = parser.parse_args(argv)
    if args.command == 'discover':
        result = discover(args.app_root)
    elif args.command == 'doctor':
        result = doctor(args.app_root)
    elif args.command == 'recognize':
        report = recognize(args.media, args.work, args.app_root, args.timeout, args.ffmpeg)
        result = {'work': str(Path(args.work).resolve()), 'captions': len(report['captions']),
                  'no_speech': report['no_speech'], 'backend': report['profile']['backend']}
    elif args.command == 'add-to-plan':
        plan = json.loads(Path(args.plan).read_text(encoding='utf-8'))
        report = json.loads(Path(args.recognition).read_text(encoding='utf-8'))
        settings, phrases, evidence = None, None, {}
        report_path = None
        require(args.single_line or (not any((args.font_path, args.phrases, args.layout_report)) and
                args.font_size == 13 and args.position_x == 0 and args.position_y == -900 and
                args.margin == .06 and args.max_caption_seconds == 4),
                'Font/phrase/layout options require --single-line')
        if args.single_line:
            import caption_layout
            import windows_multitrack
            font = args.font_path
            installed_root = report.get('profile', {}).get('app_root')
            if font is None and installed_root:
                candidate = Path(installed_root) / windows_multitrack.DEFAULT_FONT
                if candidate.is_file():
                    font = str(candidate)
            if font is None:
                font = windows_multitrack.default_font_asset()['source']
            settings = caption_layout.Settings(font, args.font_size, args.position_x, args.position_y,
                                               args.margin, args.max_caption_seconds)
            if args.phrases:
                phrases = json.loads(Path(args.phrases).read_text(encoding='utf-8'))
            report_path = Path(args.layout_report) if args.layout_report else Path(args.output).with_suffix('.captions.json')
            require(report_path.resolve() != Path(args.output).resolve(), 'Layout report and plan need different paths')
            require(not report_path.exists() and not Path(args.output).exists(), 'Caption output already exists')
        updated = map_to_plan(plan, report, args.track_index, args.track_name,
                              layout_settings=settings, phrases=phrases, layout_evidence=evidence)
        if report_path:
            write_json(report_path, evidence)
        write_json(args.output, updated)
        result = {'plan': str(Path(args.output).resolve()),
                  'captions': len(updated['tracks'][-1]['segments']) if len(updated['tracks']) > len(plan['tracks']) else 0}
        if report_path:
            result['layout_report'] = str(report_path.resolve())
    else:
        root = app_root(args.app_root)
        write_json(args.result, _sdk_recognize(root, Path(args.pcm), args.timeout))
        return
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, TimeoutError, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error)) from error
