"""Resolve integrity-pinned runtime helpers in a standalone Skill bundle."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

SCHEMA = 'juxing-jianying-edit-runtime/v1'
MANIFEST_NAME = 'runtime-binaries.json'


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def manifest_path(root):
    return Path(root) / MANIFEST_NAME


def has_manifest(root):
    path = manifest_path(root)
    return path.exists() or path.is_symlink()


def _manifest(root):
    path = manifest_path(root)
    if not path.is_file() or path.is_symlink():
        raise ValueError('Runtime bundle manifest is missing or not a regular file')
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError('Runtime bundle manifest is invalid') from error
    if not isinstance(value, dict) or value.get('schema') != SCHEMA:
        raise ValueError('Unsupported runtime bundle manifest')
    return value


def skill_scripts_directory(root):
    root = Path(root)
    for candidate in (root / 'scripts', root / 'skills' / 'juxing-jianying-edit' / 'scripts'):
        if candidate.is_dir() and not candidate.is_symlink():
            return candidate
    raise ValueError('Bundled Skill scripts directory is unavailable')


def artifact(root, name, platform, architecture, runtime_profile, application_sha256=None):
    """Return a verified packaged helper, or None for a development checkout."""
    root = Path(root).resolve(strict=True)
    if not has_manifest(root):
        return None
    value = _manifest(root)
    if (value.get('platform') != platform or value.get('architecture') != architecture or
            value.get('runtime_profile') != runtime_profile):
        raise ValueError('Runtime bundle does not match this operating system/profile')
    if application_sha256 is not None and value.get('application_sha256') != application_sha256:
        raise ValueError('Runtime bundle application fingerprint differs')
    artifacts = value.get('artifacts')
    entry = artifacts.get(name) if isinstance(artifacts, dict) else None
    if not isinstance(entry, dict):
        raise ValueError('Runtime bundle helper is not listed: ' + name)
    value_path = entry.get('path')
    if not isinstance(value_path, str):
        raise ValueError('Runtime bundle helper path is invalid')
    relative = Path(value_path)
    if not relative.parts or relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Runtime bundle helper path is invalid')
    helper = root / relative
    if not helper.is_file() or helper.is_symlink() or not helper.resolve(strict=True).is_relative_to(root):
        raise ValueError('Runtime bundle helper is missing or outside the package')
    expected = entry.get('sha256')
    if not isinstance(expected, str) or digest(helper) != expected:
        raise ValueError('Runtime bundle helper hash differs: ' + name)
    sources = entry.get('source_files')
    if not isinstance(sources, dict) or not sources:
        raise ValueError('Runtime bundle helper has no source fingerprint')
    for source_name, source_hash in sources.items():
        source_relative = Path(source_name)
        if source_relative.is_absolute() or '..' in source_relative.parts:
            raise ValueError('Runtime bundle source path is invalid')
        source = root / source_relative
        if not source.is_file() or source.is_symlink() or digest(source) != source_hash:
            raise ValueError('Runtime bundle helper source differs: ' + source_name)
    return helper.resolve(strict=True)
