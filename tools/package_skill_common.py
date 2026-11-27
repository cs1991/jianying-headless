"""Build a self-contained, platform-specific juxing-jianying-edit Skill archive."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / 'skills' / 'juxing-jianying-edit'
SKILL_NAME = 'juxing-jianying-edit'
PIN_MARKER = 'BUNDLE_MANIFEST_SHA256 = None'
RUNTIME_SCHEMA = 'juxing-jianying-edit-runtime/v1'
PACKAGE_LAYOUTS = {
    ('windows', 'x64'): {
        'metadata_codec': 'prebuilt/windows-x64/windows_jy14_codec.exe',
        'native_export': 'prebuilt/windows-x64/windows-native-export.exe',
    },
    ('macos', 'arm64'): {
        'metadata_codec': 'bridge/jy14_codec_hardened_11_4',
        'native_export': 'prebuilt/macos-arm64/native-export-helper',
    },
}


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def _package_path(source):
    source = Path(source).resolve()
    if source.is_relative_to(SKILL.resolve()):
        return source.relative_to(SKILL.resolve())
    if source == ROOT / 'README.md':
        return Path('docs/core-README.md')
    if source == ROOT / 'LICENSE':
        return Path('licenses/jianying-headless/LICENSE')
    if source == ROOT / 'NOTICE':
        return Path('licenses/jianying-headless/NOTICE')
    if source == ROOT / 'THIRD_PARTY_NOTICES.md':
        return Path('licenses/jianying-headless/THIRD_PARTY_NOTICES.md')
    return source.relative_to(ROOT)


def _rewrite_links(source, destination, text):
    def replace(match):
        label, target = match.group(1), match.group(2)
        if target.startswith('<') and target.endswith('>'):
            raw_target = target[1:-1]
            bracketed = True
        else:
            raw_target = target
            bracketed = False
        if '://' in raw_target or raw_target.startswith('#'):
            return match.group(0)
        path_part, separator, fragment = raw_target.partition('#')
        if not path_part:
            return match.group(0)
        source_target = (source.parent / path_part).resolve()
        if not source_target.is_relative_to(ROOT):
            return match.group(0)
        try:
            package_target = _package_path(source_target)
        except ValueError:
            return match.group(0)
        relative = posixpath.relpath(package_target.as_posix(), destination.parent.as_posix())
        rewritten = '<' + relative + '>' if bracketed else relative
        if separator:
            rewritten += '#' + fragment
        return '[' + label + '](' + rewritten + ')'

    return re.sub(r'\[([^\]]*)\]\(([^)]+)\)', replace, text)


def _copy_file(source, stage, source_root=None):
    source = Path(source)
    if source.is_symlink() or not source.is_file():
        raise ValueError('Package input is not a regular file: ' + str(source))
    destination = stage / _package_path(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() == '.md':
        text = source.read_text(encoding='utf-8')
        text = _rewrite_links(source, destination.relative_to(stage), text)
        if source.resolve() == (ROOT / 'docs/evidence/windows-ghidra-setup.md').resolve():
            text = text.replace(r'C:\Users\Administrator', '<USER_PROFILE>')
            text = text.replace('D:/software/work/apk_reverse/jdk-21.0.12+8',
                                '<LOCAL_JDK_PATH>')
        with destination.open('w', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
        shutil.copystat(source, destination)
    else:
        shutil.copy2(source, destination)
    return destination


def _copy_tree(source, stage, include):
    source = Path(source)
    for folder, directories, filenames in os.walk(source, followlinks=False):
        folder_path = Path(folder)
        for name in list(directories):
            candidate = folder_path / name
            if candidate.is_symlink():
                raise ValueError('Package input contains a symlinked directory: ' + str(candidate))
        directories[:] = [name for name in directories if name not in {'__pycache__', '.pytest_cache'}]
        for name in filenames:
            path = folder_path / name
            if path.is_symlink():
                raise ValueError('Package input contains a symlink: ' + str(path))
            if path.suffix in {'.pyc', '.pyo', '.obj', '.dll', '.dylib', '.so', '.exe'}:
                continue
            if include(path):
                _copy_file(path, stage)


def _stage_sources(stage):
    _copy_tree(SKILL, stage, lambda path: path.suffix.lower() in {
        '.md', '.py', '.yaml', '.yml', '.json', '.txt', '.license'} or
        path.name == 'LICENSE')
    _copy_tree(ROOT / 'engine', stage, lambda path: path.suffix.lower() in {
        '.py', '.json', '.cpp', '.h'} and not path.name.startswith('test_'))
    _copy_tree(ROOT / 'bridge', stage, lambda path: path.suffix.lower() in {
        '.py', '.json', '.cpp', '.h'})
    _copy_tree(ROOT / 'docs', stage, lambda path: True)
    _copy_tree(ROOT / 'examples', stage, lambda path: path.suffix.lower() in {'.json', '.md'})
    _copy_tree(ROOT / 'licenses', stage, lambda path: True)
    for name in ('build_windows_codec.py', 'build_windows_native_export.py', 'check_package.py'):
        _copy_file(ROOT / 'tools' / name, stage)
    _copy_file(ROOT / 'README.md', stage)
    _copy_file(ROOT / 'LICENSE', stage)
    _copy_file(ROOT / 'NOTICE', stage)
    _copy_file(ROOT / 'THIRD_PARTY_NOTICES.md', stage)
    fonts_requirements = ROOT / 'requirements-fonts.txt'
    if fonts_requirements.is_file():
        _copy_file(fonts_requirements, stage)
    _copy_file(ROOT / 'project.json', stage)
    project_path = stage / 'project.json'
    project = json.loads(project_path.read_text(encoding='utf-8'))
    project['skill'] = '.'
    project_path.write_text(json.dumps(project, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    audio = ROOT / 'assets' / 'sfx' / '啵1.wav'
    _copy_file(audio, stage)


def _pin_runtime_manifest(stage, manifest):
    path = stage / 'runtime-binaries.json'
    path.write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + '\n',
                    encoding='utf-8')
    manifest_hash = digest(path)
    wrapper = stage / 'scripts' / 'headless_draft.py'
    content = wrapper.read_text(encoding='utf-8')
    if content.count(PIN_MARKER) != 1:
        raise ValueError('Skill entrypoint runtime-manifest pin marker changed')
    with wrapper.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(content.replace(PIN_MARKER,
                                     "BUNDLE_MANIFEST_SHA256 = '" + manifest_hash + "'"))


def _write_archive(stage, output):
    if output.exists() or output.is_symlink():
        raise FileExistsError('Package output already exists: ' + str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(stage.rglob('*')):
            if not path.is_file():
                continue
            relative = path.relative_to(stage).as_posix()
            info = zipfile.ZipInfo(SKILL_NAME + '/' + relative)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | stat.S_IMODE(path.stat().st_mode)) << 16
            archive.writestr(info, path.read_bytes())


def _validate_artifacts(platform, architecture, application_sha256,
                        application_executable_sha256, artifact_specs):
    layout = PACKAGE_LAYOUTS.get((platform, architecture))
    if layout is None:
        raise ValueError('Unsupported package target: ' + platform + '/' + architecture)
    for value, label, optional in (
            (application_sha256, 'application_sha256', False),
            (application_executable_sha256, 'application_executable_sha256', True)):
        if value is None and optional:
            continue
        if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
            raise ValueError(label + ' must be a lowercase SHA-256 value')
    names = set()
    destinations = set()
    for spec in artifact_specs:
        name = spec.get('name')
        if name not in layout or name in names:
            raise ValueError('Unexpected or duplicate runtime artifact: ' + str(name))
        names.add(name)
        relative = Path(spec.get('path', ''))
        if (not relative.parts or relative.is_absolute() or '..' in relative.parts or
                relative.as_posix() != layout[name]):
            raise ValueError('Runtime artifact path differs from the package layout: ' + name)
        if relative.as_posix() in destinations:
            raise ValueError('Duplicate runtime artifact destination: ' + relative.as_posix())
        destinations.add(relative.as_posix())
        source = Path(spec.get('source', ''))
        if source.is_symlink() or not source.is_file() or source.stat().st_size <= 0:
            raise ValueError('Runtime artifact is not a nonempty regular file: ' + str(source))
        source_files = spec.get('source_files')
        if not isinstance(source_files, (list, tuple)) or not source_files:
            raise ValueError('Runtime artifact requires source fingerprints: ' + name)
        for source_name in source_files:
            item = Path(source_name)
            if item.is_absolute() or '..' in item.parts or not item.parts:
                raise ValueError('Runtime artifact source path is invalid: ' + str(source_name))
            source_path = ROOT / item
            if source_path.is_symlink() or not source_path.is_file():
                raise ValueError('Runtime artifact source is missing or not regular: ' + str(source_path))
    if names != set(layout):
        raise ValueError('Runtime artifact set is incomplete for ' + platform + '/' + architecture)


def create_package(platform, architecture, runtime_profile, application_sha256,
                   application_executable_sha256, artifact_specs, output, toolchain=None):
    _validate_artifacts(platform, architecture, application_sha256,
                        application_executable_sha256, artifact_specs)
    if not isinstance(runtime_profile, str) or not runtime_profile:
        raise ValueError('Runtime profile must be a nonempty string')
    if not isinstance(toolchain or {}, dict):
        raise ValueError('Toolchain metadata must be an object')
    output = Path(output).expanduser()
    if not output.is_absolute():
        raise ValueError('Package output path must be absolute')
    output = output.resolve()
    if output.exists() or output.is_symlink():
        raise FileExistsError('Package output already exists: ' + str(output))
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.juxing-jianying-edit-stage-', dir=output.parent) as temp:
        stage = Path(temp)
        _stage_sources(stage)
        artifacts = {}
        for spec in artifact_specs:
            source = Path(spec['source']).resolve(strict=True)
            destination = stage / Path(spec['path'])
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            artifacts[spec['name']] = {
                'path': Path(spec['path']).as_posix(),
                'sha256': digest(destination),
                'source_files': {Path(item).as_posix(): digest(ROOT / item)
                                 for item in spec['source_files']},
            }
        manifest = {
            'schema': RUNTIME_SCHEMA,
            'platform': platform,
            'architecture': architecture,
            'runtime_profile': runtime_profile,
            'application_sha256': application_sha256,
            'application_executable_sha256': application_executable_sha256,
            'toolchain': toolchain or {},
            'artifacts': artifacts,
        }
        _pin_runtime_manifest(stage, manifest)
        bundle_info = {'schema': 'juxing-jianying-edit-package/v1', 'name': SKILL_NAME,
                       'platform': platform, 'architecture': architecture,
                       'runtime_profile': runtime_profile}
        (stage / 'bundle-info.json').write_text(
            json.dumps(bundle_info, ensure_ascii=False, sort_keys=True, indent=2) + '\n',
            encoding='utf-8')
        check = subprocess.run([sys.executable, str(stage / 'tools' / 'check_package.py')],
                               cwd=stage, capture_output=True, text=True, timeout=120)
        if check.returncode:
            raise RuntimeError('Packaged Skill self-check failed:\n' + check.stdout + check.stderr)
        _write_archive(stage, output)
    with zipfile.ZipFile(output, 'r') as archive:
        damaged = archive.testzip()
        if damaged is not None:
            raise RuntimeError('Package archive CRC check failed at ' + damaged)
        entries = archive.namelist()
        if not entries or any(not name.startswith(SKILL_NAME + '/') for name in entries):
            raise RuntimeError('Package archive does not have a single Skill root directory')
    return {'status': 'package-built', 'package': str(output), 'bytes': output.stat().st_size,
            'platform': platform, 'architecture': architecture, 'runtime_profile': runtime_profile,
            'artifacts': {name: value['sha256'] for name, value in artifacts.items()},
            'package_sha256': digest(output)}


def default_output(platform, architecture):
    directory = ROOT / 'work' / 'packages'
    base = directory / (SKILL_NAME + '-' + platform + '-' + architecture + '.zip')
    if not base.exists() and not base.is_symlink():
        return base
    index = 2
    while True:
        candidate = base.with_name(base.stem + '-' + str(index) + base.suffix)
        if not candidate.exists() and not candidate.is_symlink():
            return candidate
        index += 1
