#!/usr/bin/env python3
"""Build the standalone Windows x64 juxing-jianying-edit Skill package."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'engine'))
import package_skill_common as package
import windows_runtime
from build_windows_codec import build_codec
from build_windows_native_export import build_export_helper


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, help='New absolute ZIP output path')
    args = parser.parse_args(argv)
    output = args.out or package.default_output('windows', 'x64')
    artifacts = [
        {'name': 'metadata_codec', 'source': build_codec(),
         'path': 'prebuilt/windows-x64/windows_jy14_codec.exe',
         'source_files': ['bridge/windows_jy14_codec.cpp']},
        {'name': 'native_export', 'source': build_export_helper(),
         'path': 'prebuilt/windows-x64/windows-native-export.exe',
         'source_files': ['engine/windows_native_export.cpp']},
    ]
    result = package.create_package(
        'windows', 'x64', windows_runtime.PROFILE, windows_runtime.VIDEOEDITOR_SHA256,
        windows_runtime.EXE_SHA256, artifacts, output,
        {'compiler': 'MSVC x64', 'built_on_target_platform': True})
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
