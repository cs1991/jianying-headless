"""Build the Windows-only in-memory Jianying metadata codec bridge."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'bridge' / 'windows_jy14_codec.cpp'
CACHE = ROOT / 'work' / 'windows-native-runtime'


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def _vs_installation():
    if shutil.which('cl.exe'):
        return None
    program_files = os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')
    vswhere = Path(program_files) / 'Microsoft Visual Studio' / 'Installer' / 'vswhere.exe'
    if not vswhere.is_file():
        raise RuntimeError('MSVC x64 tools are required to build Windows native drafts')
    result = subprocess.run(
        [str(vswhere), '-latest', '-products', '*', '-requires',
         'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationPath'],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
    install = Path(result.stdout.strip()) if result.returncode == 0 and result.stdout.strip() else None
    if install is None or not install.is_dir():
        raise RuntimeError('Visual Studio C++ x64 build tools were not found')
    devcmd = install / 'Common7' / 'Tools' / 'VsDevCmd.bat'
    if not devcmd.is_file():
        raise RuntimeError('Visual Studio developer environment script is unavailable')
    return devcmd


def build_codec():
    if os.name != 'nt':
        raise RuntimeError('The Windows metadata codec can only be built on Windows')
    if not SOURCE.is_file() or SOURCE.is_symlink():
        raise RuntimeError('Windows codec source is missing or not a regular file')
    source_hash = digest(SOURCE)
    if str(ROOT / 'engine') not in sys.path:
        sys.path.insert(0, str(ROOT / 'engine'))
    import bundle_runtime
    packaged = bundle_runtime.artifact(
        ROOT, 'metadata_codec', 'windows', 'x64', 'jy14-headless-windows-11.6.0.14552')
    if packaged is not None:
        return packaged
    CACHE.mkdir(parents=True, exist_ok=True)
    executable = CACHE / ('windows_jy14_codec-' + source_hash[:16] + '.exe')
    manifest_path = executable.with_suffix('.json')
    if executable.is_file() and manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            manifest = {}
        if manifest == {'source_sha256': source_hash, 'executable_sha256': digest(executable)}:
            return executable

    temporary = executable.with_name(executable.stem + '.tmp.exe')
    object_file = executable.with_name(executable.stem + '.obj')
    devcmd = _vs_installation()
    args = [
        'cl.exe', '/nologo', '/std:c++17', '/EHsc', '/W4', '/WX', '/utf-8', '/MD',
        '/D_CRT_SECURE_NO_WARNINGS', '/Fo:' + str(object_file), '/Fe:' + str(temporary),
        str(SOURCE),
    ]
    if devcmd is None:
        command = subprocess.list2cmdline(args)
    else:
        command = 'call "' + str(devcmd) + '" -arch=x64 >nul && ' + subprocess.list2cmdline(args)
    command_line = os.environ.get('COMSPEC', 'cmd.exe') + ' /d /c ' + command
    result = subprocess.run(command_line, cwd=ROOT, capture_output=True,
                            timeout=120)
    if result.returncode != 0 or not temporary.is_file():
        details = (result.stdout + result.stderr).decode('utf-8', errors='replace')[-4000:]
        raise RuntimeError('MSVC failed to build the Windows codec bridge: ' + details)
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
        path = build_codec()
        print(json.dumps({'status': 'built', 'codec': str(path), 'sha256': digest(path)},
                         ensure_ascii=False))
    except Exception as error:
        print('Windows codec build failed: ' + str(error), file=sys.stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
