#!/usr/bin/env python3
"""Build the standalone macOS arm64 juxing-jianying-edit Skill package."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'engine'))
import package_skill_common as package
import headless_runtime
import build_toolchain


def compile_export_helper():
    source = ROOT / 'engine' / 'native_export.cpp'
    framework = headless_runtime.APP / 'Contents' / 'Frameworks'
    manifest = json.loads((ROOT / 'bridge' / 'SOURCE_MANIFEST.json').read_text(encoding='utf-8'))
    env, identity = build_toolchain.select_toolchain(manifest['reproduction_environment'])
    work = ROOT / 'work'
    work.mkdir(mode=0o700, exist_ok=True)
    job = Path(tempfile.mkdtemp(prefix='juxing-skill-macos-build-', dir=work))
    helper = job / 'native-export-helper'
    command = build_toolchain.compile_command(source, framework, helper, identity)
    result = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, timeout=180)
    if result.returncode or not helper.is_file():
        detail = (result.stdout + result.stderr).decode('utf-8', errors='replace')[-5000:]
        raise RuntimeError('Could not compile the macOS native export helper: ' + detail)
    os.chmod(helper, 0o700)
    verify = subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(helper)],
                            env=env, capture_output=True, timeout=60)
    if verify.returncode:
        raise RuntimeError('Compiled macOS native export helper signature check failed: ' +
                           verify.stderr.decode('utf-8', errors='replace')[-2000:])
    return helper, identity


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, help='New absolute ZIP output path')
    args = parser.parse_args(argv)
    if sys.platform != 'darwin' or os.uname().machine != 'arm64':
        raise SystemExit('Build this package on Apple Silicon macOS')
    build_codec = subprocess.run([sys.executable, str(ROOT / 'tools' / 'build_native_codec.py')],
                                 cwd=ROOT, capture_output=True, text=True, timeout=240)
    if build_codec.returncode:
        raise SystemExit(build_codec.stdout + build_codec.stderr)
    runtime = headless_runtime.validate_runtime()
    helper, toolchain = compile_export_helper()
    codec = ROOT / 'bridge' / 'jy14_codec_hardened_11_4'
    artifacts = [
        {'name': 'metadata_codec', 'source': codec,
         'path': 'bridge/jy14_codec_hardened_11_4',
         'source_files': ['bridge/jy14_codec.cpp', 'bridge/EncryptUtil.h',
                          'bridge/SOURCE_MANIFEST.json']},
        {'name': 'native_export', 'source': helper,
         'path': 'prebuilt/macos-arm64/native-export-helper',
         'source_files': ['engine/native_export.cpp']},
    ]
    output = args.out or package.default_output('macos', 'arm64')
    published_toolchain = {key: toolchain[key] for key in
                           ('compiler', 'sdk_version', 'linker', 'deployment_target')}
    result = package.create_package(
        'macos', 'arm64', runtime['runtime_profile'], runtime['libvideoeditor_sha256'],
        None, artifacts, output, published_toolchain)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
