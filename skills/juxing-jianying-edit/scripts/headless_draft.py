#!/usr/bin/env python3
"""Pinned entrypoint for the bundled juxing-jianying-edit runtime."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys

def project_root():
    configured = os.environ.get('JIANYING_HEADLESS_ROOT')
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            raise SystemExit('JIANYING_HEADLESS_ROOT must be an absolute checkout path')
        candidates = [path.resolve()]
    else:
        candidates = list(Path(__file__).resolve().parents)
    for path in candidates:
        marker = path / 'project.json'
        if marker.is_file() and not marker.is_symlink():
            try:
                identity = json.loads(marker.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if identity.get('id') == 'jianying-headless' and identity.get('schema') == 'jianying-headless-project/v1':
                return path
    raise SystemExit('Juxing Jianying Skill runtime is unavailable; install the complete platform package.')


PROJECT_ROOT = project_root()
BACKEND = PROJECT_ROOT / 'engine'
BUNDLE_MANIFEST_SHA256 = None
_bundle_manifest = PROJECT_ROOT / 'runtime-binaries.json'
if _bundle_manifest.exists() or _bundle_manifest.is_symlink():
    if (BUNDLE_MANIFEST_SHA256 is None or _bundle_manifest.is_symlink() or
            hashlib.sha256(_bundle_manifest.read_bytes()).hexdigest() != BUNDLE_MANIFEST_SHA256):
        raise SystemExit('Runtime bundle manifest changed or is not pinned')
elif BUNDLE_MANIFEST_SHA256 is not None:
    raise SystemExit('Pinned runtime bundle manifest is missing')
PINS = {
    'caption_layout.py': '4457d848f15dfe71b67f7c81d22e8749b3243a534c774bf6298ba7bed1cc16b9',
    'windows_native_asr.py': '33fc293557b91dcb05fef3efc3bd00dd4f56adebd216ed60d562b83acd6bd90c',
    'native_fonts.py': '7a55aa5d039700e070c4f3c9d95328592f6e4d4013904f28fa6a22549c2ea841',
    'runtime_profiles.py': 'c2f6b3f3a355bfaacaa7408034e6ec5f6b8f8cd598a3c44841b2d63d6d3567d9',
    'jy14_headless.py': 'fdcde97a6c18a731a0c538f39f152f5009d94cbbaaef35e2f523b0dfd960a0af',
    'native_motion.py': '5d743caaa38c921779166e5663d36f72a0c3fdb130a690ac3942a7adcf62d6c2',
    'native_effects.py': 'c46b2fc9221dd613f220564b752e532f8f3753dd5595aaffc24f41d5236e4e97',
    'native_resources.py': '9bddfbb1cd688cebd69ac49f9bbf63c242522d9666a2ef7b412fe097113f68f2',
    'native_visual_effects.py': '15df7e56cc7d575a552c180e72ec712f136c618d271b2f3ad2d32dd5929e844c',
    'native-resource-catalog.json': '97af2df27463a9183fb1aa8f2ef534b37a644cb196f340fe88fdc50b456abde9',
    'native_compound.py': 'd65c3456de279e9a84f2ab6c1841b39eede293264606d1a29de6643d97b6c242',
    'compound-blueprint.json': '9cba9435053280abf9072d5eaccb8586c841b11dac6854b32daf9cbdba76af8e',
    'native_edit.py': '7be38d4a6ceca8429bb844d5171eebfe3b3626a6db9d4d0b10f3d852da09320b',
    'native_export.py': '2feb6186397d84967295e1f4880d3c1d95332565f9b381007c620c4238c0ef24',
    'ui_export.py': '2d3d6a1812ef3c394e5404294dd5de17f828c3ec3e4548f604dcbff87e51186c',
    'native_export.cpp': 'c60da6c65f5bb7ac733b8f5b619401be3921f9254b953a55903d4e7566156379',
    'headless_runtime.py': 'ba1e0aa8b94ba49c9fb966f73cd6dbfa6b4f4981d3f08a5377568a9b92bd9650',
    'blueprint.json': '91f7eddad5bff9af23eb88b53713c180e3e3d4054edd469140cfa9aa56bc1dc9',
    'windows_portable.py': '58d3e8f2a1bc4728b99b0f692e8c21d72ba0c674585f90b6dc0c0e5ac8169de3',
    'windows_export.py': 'dd722a617f585ee6109c7ead0cfac6a75e98c1743e5acacabb7cab32a14438bf',
    'windows_native_export.py': 'e9fb1887831c35c146fd7f253b76a1ee57b3575e5f3134742c1c55d19995adeb',
    'windows_native_export.cpp': 'ac0b3d9d96f23986ff30aa0c987892ee626d9a9057d2d628788cd2e2cc23d504',
    'ffmpeg_graph.py': '91f4c0f2e892274118bc25c593da32815cd9c8793c803ebfdfc863aa7e85337b',
    'ffmpeg_tools.py': '8d5c31518c8698b0646d93c9387153cf00f41ad61c318752eb96e1679926474a',
    'windows_native_draft.py': 'd21bec2bad625a6cd2ef58d8e22f60cc34092f18f1b7506262351a6b3d0d057f',
    'windows_ui_export.py': '096a1ca2ab5b03e9e63362e7a4b2dfab8b1fd7ad8e3f8dd0c7752ffb43bfafdf',
    'windows_runtime.py': 'a0adfb49dd2a93844b564803077216a6cf518236b461c47d8f7b1e2a4e5ab472',
    'windows_multitrack.py': '3be5283d6a60ea6b2ccddd0f83244f02d20a6dbeccf2dce667dc7f7c1452df96',
    'windows_native_resources.py': '761256b91387d23a648458d611ceac4c5c49e43d82628dfc862257e2a624ced5',
    'windows-native-resource-catalog-11.6.0.14552.json': '9ff1c5b2c23266739f5cea94f92c1d44bca6dd070ca63da07f301e57bf6e4ae2',
    'windows_edit.py': '83ed3e374a8f1164c2f7f43391d2ab89bcbf6635526f2a8f4f44a8ea9b5137d1',
    'windows_compound.py': '02ae8245a001126bda11c50e5600bc0199771fa786fc1201ddcde3bc723051e9',
    'bundle_runtime.py': 'b1eeaf9091b4e373c4b9aebfd2a6c8e0bca0e0daabbe8f70800c60af435ac8bc',
    'windows-blueprint-11.6.0.14552.json': '8b3a7769da67689addb21bbcb6184ea3c2a1228d319b220d7cac46e68ddf4343',
}

PROJECT_PINS = {
    'bridge/windows_jy14_codec.cpp': '870e8a390ecff8314eb184536fb62c0a70dcfa54c68477cd04c665148b40e2c6',
    'tools/build_windows_codec.py': '98034b54288396ca66f2cd14e6dcfd0def43c36e8d5cc768186bf6f901f437d6',
    'tools/build_windows_native_export.py': 'acf20944d23aa07702a789b5c5cb66ce67e96d85f200a7a9d9c151efce21f50c',
}

for name, expected in PINS.items():
    path = BACKEND / name
    if not path.is_file() or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit('Headless component changed or unavailable; reverify before updating the pin: ' + name)

for name, expected in PROJECT_PINS.items():
    path = PROJECT_ROOT / name
    if not path.is_file() or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise SystemExit('Headless project source changed or unavailable; reverify before updating the pin: ' + name)

sys.path.insert(0, str(BACKEND))
entrypoint = 'jy14_headless.py'
command = sys.argv[1] if len(sys.argv) > 1 else None
if command == 'edit':
    entrypoint = 'windows_edit.py' if os.name == 'nt' else 'native_edit.py'
    del sys.argv[1]
elif command == 'export':
    requested = None
    if '--backend' in sys.argv:
        index = sys.argv.index('--backend')
        if index + 1 >= len(sys.argv):
            raise SystemExit('--backend needs a value')
        requested = sys.argv[index + 1]
        del sys.argv[index:index + 2]
    if requested not in {None, 'native', 'windows-ffmpeg'}:
        raise SystemExit('Unsupported export backend: ' + requested)
    if os.name == 'nt' and requested in {None, 'native'}:
        entrypoint = 'windows_native_export.py'
    else:
        entrypoint = 'windows_export.py' if requested == 'windows-ffmpeg' else 'native_export.py'
    del sys.argv[1]
elif command == 'ui-export':
    entrypoint = 'windows_ui_export.py' if os.name == 'nt' else 'ui_export.py'
    del sys.argv[1]
elif command == 'captions':
    if os.name != 'nt':
        raise SystemExit('Native captions currently require the Windows 11.6.0.14552 profile')
    entrypoint = 'windows_native_asr.py'
    del sys.argv[1]
elif os.name == 'nt':
    if command in {'render-doctor', 'render-build', 'render-verify-build'}:
        entrypoint = 'windows_portable.py'
        sys.argv[1] = command.removeprefix('render-')
    elif command == 'render-export':
        entrypoint = 'windows_export.py'
        del sys.argv[1]
    elif command in {None, '--help', '-h', 'doctor', 'build', 'verify-build',
                     'verify-live', 'verify', 'inspect', 'publish', 'resume-publish', 'create',
                     'from-compiled', 'cached-sound'}:
        entrypoint = 'windows_native_draft.py'
        if command == 'verify':
            sys.argv[1] = 'verify-live'
        if command is None:
            sys.argv.append('--help')
    else:
        raise SystemExit('Unknown Windows command: ' + str(command))
runpy.run_path(str(BACKEND / entrypoint), run_name='__main__')
