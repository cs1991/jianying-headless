"""Windows runtime profile and in-memory metadata bridge for Jianying 11.6."""
from __future__ import annotations

import ctypes
import configparser
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from types import SimpleNamespace

import ffmpeg_tools
import bundle_runtime

PROJECT_ROOT = Path(__file__).resolve().parent.parent
APP_VERSION = '11.6.0.14552'
APP_BUILD = '2f57466b453'
def resolve_app_root(environ=None):
    environ = os.environ if environ is None else environ
    raw = environ.get('JIANYING_APP_ROOT')
    if raw is not None:
        path = Path(raw)
        if not raw or not path.is_absolute() or '..' in path.parts:
            raise ValueError('JIANYING_APP_ROOT must be an absolute installed version directory')
        return path
    return Path(environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'JianyingPro/Apps' / APP_VERSION


APP_ROOT = resolve_app_root()
APP = APP_ROOT / 'JianyingPro.exe'
VIDEOEDITOR = APP_ROOT / 'videoeditor.dll'
USER_DATA_ROOT = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) / 'JianyingPro/User Data'
DEFAULT_DRAFT_ROOT = USER_DATA_ROOT / 'Projects/com.lveditor.draft'
PROFILE = 'jy14-headless-windows-' + APP_VERSION
EXE_SHA256 = '0a5bdaabd108f176c5f7a0a1d82ffb80c117ec7d72bca332e8886a232b2a7b4f'
VIDEOEDITOR_SHA256 = '8cfcbb612ccd946df974428977b1902736c1de0ae561e20c26cbd4ea86099cb1'
MAX_METADATA_BYTES = 256 * 1024 * 1024
DRAFT_PATH_PREFIX = '##_draftpath_placeholder_'


class RuntimeError(ValueError):
    pass


def resolve_draft_root(user_data=None, environ=None):
    """Follow Jianying's Qt settings; never silently fall back from a bad custom path."""
    user_data = Path(user_data) if user_data is not None else USER_DATA_ROOT
    environ = os.environ if environ is None else environ
    raw = environ.get('JIANYING_DRAFT_ROOT')
    if raw is None:
        settings = user_data / 'Config/globalSetting'
        if settings.exists():
            parser = configparser.ConfigParser(interpolation=None, strict=True)
            try:
                parser.read_string(settings.read_text(encoding='utf-8-sig'))
                raw = parser.get('General', 'currentCustomDraftPath', fallback='').strip()
            except (OSError, UnicodeError, configparser.Error) as error:
                raise RuntimeError('Could not read Jianying draft directory settings: ' + str(settings)) from error
            # QSettings INI escapes backslashes. Do not use unicode_escape: it
            # corrupts Chinese names and interprets ordinary path characters.
            if len(raw) >= 2 and raw[0] == raw[-1] == '"':
                raw = raw[1:-1]
            raw = raw.replace('\\\\', '\\')
        if not raw:
            return user_data / 'Projects/com.lveditor.draft'
    path = Path(raw)
    if not raw or not path.is_absolute() or '..' in path.parts:
        raise RuntimeError('Jianying draft directory must be an absolute path: ' + str(raw))
    return path


def __getattr__(name):
    # Resolve on use, not import: render-only commands need no editor settings,
    # and an Agent process may outlive a user changing the draft preference.
    if name == 'DRAFT_ROOT':
        return resolve_draft_root()
    raise AttributeError(name)


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def packed(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).encode('utf-8')


def native_media_path(value, target):
    if not isinstance(value, str) or not value:
        raise RuntimeError('Native media path is empty')
    target = Path(target).resolve()
    if value.startswith(DRAFT_PATH_PREFIX):
        marker = max(value.find('_##/'), value.find('_##\\'))
        if marker < len(DRAFT_PATH_PREFIX) - 3:
            raise RuntimeError('Unknown Windows draft-relative media placeholder')
        relative = Path(value[marker + 4:].replace('\\', '/').replace('/', os.sep))
        if relative.is_absolute() or '..' in relative.parts:
            raise RuntimeError('Unsafe Windows draft-relative media path')
        result = (target / relative).resolve()
        if not result.is_relative_to(target):
            raise RuntimeError('Windows draft-relative media path escaped its draft')
        return result
    path = Path(value)
    if not path.is_absolute():
        if '..' in path.parts:
            raise RuntimeError('Unsafe relative Windows media path')
        result = (target / path).resolve()
        if not result.is_relative_to(target):
            raise RuntimeError('Windows relative media path escaped its draft')
        return result
    return path.resolve()


def _build_codec():
    tools_dir = str(PROJECT_ROOT / 'tools')
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    from build_windows_codec import build_codec
    return build_codec()


def _fixed_file_version(path):
    version = ctypes.WinDLL('version', use_last_error=True)
    size = version.GetFileVersionInfoSizeW
    size.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
    size.restype = ctypes.c_ulong
    ignored = ctypes.c_ulong()
    length = size(str(path), ctypes.byref(ignored))
    if not length:
        raise RuntimeError('Jianying executable version resource is unavailable')
    buffer = ctypes.create_string_buffer(length)
    get_info = version.GetFileVersionInfoW
    get_info.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    get_info.restype = ctypes.c_int
    if not get_info(str(path), 0, length, buffer):
        raise RuntimeError('Jianying executable version resource could not be read')
    query = version.VerQueryValueW
    query.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                      ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint)]
    query.restype = ctypes.c_int
    pointer = ctypes.c_void_p()
    value_length = ctypes.c_uint()
    if not query(buffer, '\\', ctypes.byref(pointer), ctypes.byref(value_length)):
        raise RuntimeError('Jianying executable version resource is invalid')

    class FixedFileInfo(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulong) for name in (
            'dwSignature', 'dwStrucVersion', 'dwFileVersionMS', 'dwFileVersionLS',
            'dwProductVersionMS', 'dwProductVersionLS', 'dwFileFlagsMask', 'dwFileFlags',
            'dwFileOS', 'dwFileType', 'dwFileSubtype', 'dwFileDateMS', 'dwFileDateLS')]

    info = ctypes.cast(pointer, ctypes.POINTER(FixedFileInfo)).contents
    parts = (info.dwFileVersionMS >> 16, info.dwFileVersionMS & 0xffff,
             info.dwFileVersionLS >> 16, info.dwFileVersionLS & 0xffff)
    return '.'.join(str(part) for part in parts)


def _regular_file(path, label):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise RuntimeError(label + ' must be an absolute regular file')
    try:
        info = path.lstat()
    except OSError as error:
        raise RuntimeError(label + ' is unavailable') from error
    attributes = getattr(info, 'st_file_attributes', 0)
    if not stat.S_ISREG(info.st_mode) or attributes & 0x400:
        raise RuntimeError(label + ' must be a non-reparse regular file')
    return path.resolve(strict=True)


def _app_identity():
    executable = _regular_file(APP, 'JianyingPro.exe')
    library = _regular_file(VIDEOEDITOR, 'videoeditor.dll')
    version = _fixed_file_version(executable)
    if version != APP_VERSION:
        raise RuntimeError('Unsupported Jianying executable version: ' + version)
    exe_hash = digest(executable)
    dll_hash = digest(library)
    if exe_hash != EXE_SHA256 or dll_hash != VIDEOEDITOR_SHA256:
        raise RuntimeError('Jianying 11.6 application components differ from the reviewed Windows profile')
    return executable, library, exe_hash, dll_hash


def doctor():
    if os.name != 'nt':
        raise RuntimeError('The Windows native draft backend requires Windows')
    executable, library, exe_hash, dll_hash = _app_identity()
    if bundle_runtime.has_manifest(PROJECT_ROOT):
        bundle_runtime.artifact(
            PROJECT_ROOT, 'metadata_codec', 'windows', 'x64', PROFILE, dll_hash)
        bundle_runtime.artifact(
            PROJECT_ROOT, 'native_export', 'windows', 'x64', PROFILE, dll_hash)
    codec = _build_codec()
    ffmpeg = ffmpeg_tools.resolve_tool('ffmpeg', None, 'JIANYING_FFMPEG')
    ffprobe = ffmpeg_tools.resolve_tool('ffprobe', None, 'JIANYING_FFPROBE')
    draft_root = resolve_draft_root()
    _directory_identity(draft_root)
    return {'status': 'ok', 'runtime_profile': PROFILE, 'app_version': APP_VERSION,
            'app_build': APP_BUILD, 'application': str(executable),
            'application_sha256': exe_hash, 'videoeditor_sha256': dll_hash,
            'draft_root': str(draft_root), 'metadata_codec': str(codec),
            'metadata_codec_sha256': digest(codec),
            'ffmpeg_version': ffmpeg_tools.version(ffmpeg),
            'ffprobe_version': ffmpeg_tools.version(ffprobe),
            'native_editable_draft': True, 'network_called': False}


def validate_runtime():
    return doctor()


def _invoke_codec(command, data):
    _app_identity()
    executable = _build_codec()
    result = subprocess.run([str(executable), command, str(VIDEOEDITOR)], input=data,
                            capture_output=True, timeout=180, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode != 0 or not result.stdout:
        raise RuntimeError('Windows Jianying metadata ' + command + ' failed')
    if len(result.stdout) > MAX_METADATA_BYTES:
        raise RuntimeError('Jianying metadata exceeds the size limit')
    return result.stdout


def _parse_strict_json(raw, label='metadata'):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key)
            result[key] = value
        return result

    try:
        value = json.loads(raw, object_pairs_hook=pairs,
                           parse_constant=lambda item: (_ for _ in ()).throw(
                               ValueError('Nonfinite JSON number: ' + item)))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(label + ' is not valid JSON') from error
    if not isinstance(value, dict):
        raise ValueError(label + ' root must be an object')
    return value


def _decrypt_metadata_in_memory(encrypted_path):
    path = _regular_file(encrypted_path, 'Encrypted metadata')
    if path.stat().st_size <= 0 or path.stat().st_size > MAX_METADATA_BYTES:
        raise RuntimeError('Encrypted metadata size is invalid')
    raw = path.read_bytes()
    value = _parse_strict_json(_invoke_codec('decrypt', raw), path.name)
    return value


def _encrypt_metadata_from_memory(plaintext, encrypted_path):
    if not isinstance(plaintext, bytes) or not plaintext or len(plaintext) > MAX_METADATA_BYTES:
        raise RuntimeError('Metadata plaintext size is invalid')
    path = Path(encrypted_path)
    if path.exists() or path.is_symlink():
        raise RuntimeError('Encrypted output already exists')
    ciphertext = _invoke_codec('encrypt', plaintext)
    if _invoke_codec('decrypt', ciphertext) != plaintext:
        raise RuntimeError('Windows Jianying metadata codec round-trip failed')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(ciphertext)
        stream.flush()
        os.fsync(stream.fileno())


def fresh_directory(path):
    path = Path(path)
    if not path.is_absolute() or path.exists() or path.is_symlink():
        raise ValueError('Output must be a new absolute directory')
    resolved = path.resolve()
    draft_root = resolve_draft_root().resolve()
    if resolved == draft_root or draft_root in resolved.parents:
        raise ValueError('Build and audit outputs must stay outside the live draft root')
    path.mkdir(parents=True, exist_ok=False)
    return path.resolve(strict=True)


def _ensure_editor_closed(require_closed=True):
    if not require_closed:
        return
    result = subprocess.run(['tasklist.exe', '/FO', 'CSV', '/NH', '/FI',
                             'IMAGENAME eq JianyingPro.exe'], capture_output=True,
                              text=True, encoding='utf-8', errors='replace', timeout=15,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode != 0:
        raise RuntimeError('Could not determine whether Jianying is running')
    rows = list(csv.reader(io.StringIO(result.stdout)))
    if any(row and row[0].casefold() == 'jianyingpro.exe' for row in rows):
        raise RuntimeError('Save and fully exit Jianying before publishing a draft')


def _directory_identity(path):
    path = Path(path)
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError('Draft root must be a real directory')
    info = path.stat()
    if getattr(info, 'st_file_attributes', 0) & 0x400:
        raise RuntimeError('Draft root cannot be a reparse point')
    return info.st_dev, info.st_ino


def _acquire_directory_transaction_lock(path, label='draft root'):
    identity = _directory_identity(path)
    normalized = os.path.normcase(str(Path(path).resolve()))
    name = 'Local\\JianyingHeadless-' + hashlib.sha256(normalized.encode('utf-8')).hexdigest()
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    create_mutex.restype = ctypes.c_void_p
    handle = create_mutex(None, 0, name)
    if not handle:
        raise RuntimeError('Could not create ' + label + ' transaction lock')
    result = kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0)
    if result not in (0, 0x80):
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        raise RuntimeError('Another draft-root transaction is in progress')
    if _directory_identity(path) != identity:
        kernel32.ReleaseMutex(ctypes.c_void_p(handle))
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        raise RuntimeError('Draft root changed while acquiring its transaction lock')
    return handle, identity


def _release_directory_transaction_lock(handle):
    if handle:
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.ReleaseMutex(ctypes.c_void_p(handle))
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def _snapshot_file(path, label='file'):
    path = Path(path)
    if path.is_symlink():
        raise RuntimeError(label + ' cannot be a symlink')
    try:
        before = path.lstat()
        if (not stat.S_ISREG(before.st_mode) or
                getattr(before, 'st_file_attributes', 0) & 0x400):
            raise RuntimeError(label + ' must be a regular non-reparse file')
        content = path.read_bytes()
        after = path.stat()
    except OSError as error:
        raise RuntimeError(label + ' could not be snapshotted') from error
    identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
    identity_after = (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
    if identity_before != identity_after or len(content) != after.st_size:
        raise RuntimeError(label + ' changed while being read')
    return SimpleNamespace(path=path.resolve(strict=True), content=content,
                           sha256=hashlib.sha256(content).hexdigest(),
                           identity=identity_after, mode=stat.S_IMODE(after.st_mode))


def _revalidate_snapshot(snapshot, label='file'):
    current = _snapshot_file(snapshot.path, label)
    if current.identity != snapshot.identity or current.sha256 != snapshot.sha256:
        raise RuntimeError(label + ' changed after it was snapshotted')
    return current


def helper():
    _app_identity()
    return SimpleNamespace(
        _decrypt_metadata_in_memory=_decrypt_metadata_in_memory,
        _encrypt_metadata_from_memory=_encrypt_metadata_from_memory,
        _ensure_editor_closed=_ensure_editor_closed,
        _snapshot_file=_snapshot_file,
        _parse_strict_json=_parse_strict_json,
        _revalidate_snapshot=_revalidate_snapshot,
        _acquire_directory_transaction_lock=_acquire_directory_transaction_lock,
        _release_directory_transaction_lock=_release_directory_transaction_lock,
        _validate_runtime_environment=validate_runtime)
