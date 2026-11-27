"""Build the version-pinned Windows Jianying native export adapter."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'engine' / 'windows_native_export.cpp'
CACHE = ROOT / 'work' / 'windows-native-runtime'


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def build_export_helper():
    if os.name != 'nt':
        raise RuntimeError('The Windows native export adapter can only be built on Windows')
    if not SOURCE.is_file() or SOURCE.is_symlink():
        raise RuntimeError('Windows native export adapter source is unavailable')
    source_hash = digest(SOURCE)
    if str(ROOT / 'engine') not in sys.path:
        sys.path.insert(0, str(ROOT / 'engine'))
    import bundle_runtime
    packaged = bundle_runtime.artifact(
        ROOT, 'native_export', 'windows', 'x64', 'jy14-headless-windows-11.6.0.14552')
    if packaged is not None:
        return packaged
    CACHE.mkdir(parents=True, exist_ok=True)
    executable = CACHE / ('windows-native-export-' + source_hash[:16] + '.exe')
    manifest_path = executable.with_suffix('.json')
    if executable.is_file() and manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            manifest = {}
        if manifest == {'source_sha256': source_hash,
                        'executable_sha256': digest(executable)}:
            return executable

    if str(ROOT / 'tools') not in sys.path:
        sys.path.insert(0, str(ROOT / 'tools'))
    from build_windows_codec import _vs_installation

    temporary = executable.with_name(executable.stem + '.tmp.exe')
    object_file = executable.with_name(executable.stem + '.obj')
    args = ['cl.exe', '/nologo', '/std:c++17', '/EHsc', '/W4', '/WX', '/utf-8', '/MD',
            '/D_CRT_SECURE_NO_WARNINGS', '/D_WIN32_WINNT=0x0A00',
            '/Fo:' + str(object_file), '/Fe:' + str(temporary), str(SOURCE)]
    devcmd = _vs_installation()
    command = subprocess.list2cmdline(args)
    if devcmd is not None:
        command = 'call "' + str(devcmd) + '" -arch=x64 >nul && ' + command
    command_line = os.environ.get('COMSPEC', 'cmd.exe') + ' /d /c ' + command
    result = subprocess.run(command_line, cwd=ROOT, capture_output=True, timeout=180)
    if result.returncode != 0 or not temporary.is_file():
        details = (result.stdout + result.stderr).decode('utf-8', errors='replace')[-5000:]
        raise RuntimeError('MSVC failed to build the Windows native export adapter: ' + details)
    os.replace(temporary, executable)
    try:
        object_file.unlink()
    except OSError:
        pass
    manifest = {'source_sha256': source_hash, 'executable_sha256': digest(executable)}
    manifest_path.write_text(json.dumps(manifest, sort_keys=True) + '\n', encoding='utf-8')
    return executable


def main():
    try:
        executable = build_export_helper()
        print(json.dumps({'status': 'built', 'adapter': str(executable),
                          'source_sha256': digest(SOURCE),
                          'executable_sha256': digest(executable)}, ensure_ascii=False))
    except Exception as error:
        print('Windows native export adapter build failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
