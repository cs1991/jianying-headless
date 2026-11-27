#!/usr/bin/env python3
"""Read-only, bounded runtime report: no account data, media paths or program uploads."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
from runtime_profiles import PROFILES, validate_identity


def report(app):
    result = {'schema': 'jianying-headless-runtime-report/v1', 'system': platform.system(),
              'macos': platform.mac_ver()[0], 'architecture': platform.machine(),
              'python': platform.python_version(), 'read_only': True, 'network_called': False}
    if platform.system() == 'Windows':
        return report_windows(app, result)
    try:
        info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
        if not isinstance(info, dict) or any(
                info.get(key) is not None and not isinstance(info[key], str)
                for key in ('CFBundleShortVersionString', 'CFBundleVersion', 'CFBundleIdentifier')):
            raise ValueError('Malformed application identity')
        result.update(app_version=info.get('CFBundleShortVersionString'),
                      app_build=info.get('CFBundleVersion'), bundle_id=info.get('CFBundleIdentifier'))
        library = app / 'Contents/Frameworks/libvideoeditor.dylib'
        sha = hashlib.sha256()
        with library.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                sha.update(block)
        result['library_sha256'] = sha.hexdigest()
        result['expected_library_sha256'] = PROFILES.get(result['app_version'])
    except (OSError, ValueError) as error:
        result.update(status='unavailable', reason=type(error).__name__,
                      next_step='Check the official Jianying installation; no personal paths are included.')
        return result
    try:
        validate_identity(info, result['library_sha256'])
        result['identity_matched'] = True
    except ValueError:
        result['identity_matched'] = False
    try:
        env = {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C'}
        verified = subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)],
                                  env=env, capture_output=True, timeout=180)
        details = subprocess.run(['/usr/bin/codesign', '-dv', '--verbose=4', str(app)],
                                 env=env, capture_output=True, text=True, timeout=30)
        team = [line.split('=', 1)[1] for line in details.stderr.splitlines()
                if line.startswith('TeamIdentifier=')]
        result['team_identifier'] = team[0] if len(team) == 1 else None
        result['official_signature_verified'] = (verified.returncode == details.returncode == 0
                                                 and team == ['X2JNK7LY8J'])
    except (OSError, subprocess.SubprocessError):
        result['official_signature_verified'] = False
    result['status'] = ('identity-verified' if result['identity_matched']
                        and result['official_signature_verified'] else 'review-required')
    result['next_step'] = ('Run doctor and the documented first-draft workflow.'
                           if result['status'] == 'identity-verified' else
                           'Share this report and the official download source, not application binaries. '
                           'Native writes remain blocked until this exact build is reviewed.')
    result['codec_or_native_workflow_verified'] = False
    return result


def verify_authenticode(path):
    class Guid(ctypes.Structure):
        _fields_ = [('data1', ctypes.c_ulong), ('data2', ctypes.c_ushort),
                    ('data3', ctypes.c_ushort), ('data4', ctypes.c_ubyte * 8)]

    class FileInfo(ctypes.Structure):
        _fields_ = [('size', ctypes.c_ulong), ('path', ctypes.c_wchar_p),
                    ('file', ctypes.c_void_p), ('known_subject', ctypes.c_void_p)]

    class Choice(ctypes.Union):
        _fields_ = [('file', ctypes.POINTER(FileInfo)), ('catalog', ctypes.c_void_p),
                    ('blob', ctypes.c_void_p), ('signer', ctypes.c_void_p),
                    ('certificate', ctypes.c_void_p)]

    class TrustData(ctypes.Structure):
        _fields_ = [('size', ctypes.c_ulong), ('policy_callback_data', ctypes.c_void_p),
                    ('sip_client_data', ctypes.c_void_p), ('ui_choice', ctypes.c_ulong),
                    ('revocation_checks', ctypes.c_ulong), ('union_choice', ctypes.c_ulong),
                    ('choice', Choice), ('state_action', ctypes.c_ulong),
                    ('state_data', ctypes.c_void_p), ('url_reference', ctypes.c_wchar_p),
                    ('provider_flags', ctypes.c_ulong), ('ui_context', ctypes.c_ulong),
                    ('signature_settings', ctypes.c_void_p)]

    try:
        import uuid
        action = Guid.from_buffer_copy(
            uuid.UUID('00AAC56B-CD44-11D0-8CC2-00C04FC295EE').bytes_le)
        file_info = FileInfo(ctypes.sizeof(FileInfo), str(Path(path)), None, None)
        choice = Choice()
        choice.file = ctypes.pointer(file_info)
        data = TrustData(ctypes.sizeof(TrustData), None, None, 2, 0, 1, choice,
                         1, None, None, 0x00001000, 0, None)
        trust = ctypes.WinDLL('wintrust', use_last_error=True).WinVerifyTrust
        trust.argtypes = [ctypes.c_void_p, ctypes.POINTER(Guid), ctypes.c_void_p]
        trust.restype = ctypes.c_long
        status = trust(None, ctypes.byref(action), ctypes.byref(data))
        data.state_action = 2
        trust(None, ctypes.byref(action), ctypes.byref(data))
        return status == 0
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def report_windows(app, result=None):
    from windows_runtime import (APP_VERSION, APP_BUILD, EXE_SHA256,
                                 VIDEOEDITOR_SHA256, VIDEOEDITOR, _fixed_file_version)
    result = dict(result or {'schema': 'jianying-headless-runtime-report/v1',
                             'system': 'Windows', 'architecture': platform.machine(),
                             'python': platform.python_version(), 'read_only': True,
                             'network_called': False})
    executable = Path(app)
    library = executable.parent / 'videoeditor.dll' if executable.name.lower() == 'jianyingpro.exe' else VIDEOEDITOR
    try:
        version = _fixed_file_version(executable)
        exe_hash = hashlib.sha256(executable.read_bytes()).hexdigest()
        dll_hash = hashlib.sha256(library.read_bytes()).hexdigest()
    except (OSError, ValueError) as error:
        result.update(status='unavailable', reason=type(error).__name__,
                      next_step='Check the installed Jianying Pro 11.6.0.14552 application.')
        return result
    matched = version == APP_VERSION and exe_hash == EXE_SHA256 and dll_hash == VIDEOEDITOR_SHA256
    result.update(app_version=version, app_build=APP_BUILD,
                  application_sha256=exe_hash, videoeditor_sha256=dll_hash,
                  expected_application_sha256=EXE_SHA256,
                  expected_videoeditor_sha256=VIDEOEDITOR_SHA256,
                  identity_matched=matched)
    result['authenticode_signature_valid'] = verify_authenticode(executable)
    result['codec_or_native_workflow_verified'] = False
    result['status'] = 'identity-verified' if matched else 'review-required'
    result['next_step'] = ('Run doctor and the documented Windows first-draft workflow.' if matched else
                           'Check the installed application version and reviewed component fingerprints.')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    default_app = (Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local')) /
                   'JianyingPro/Apps/11.6.0.14552/JianyingPro.exe'
                   if platform.system() == 'Windows' else Path('/Applications/VideoFusion-macOS.app'))
    parser.add_argument('--app', type=Path, default=default_app)
    args = parser.parse_args()
    value = report(args.app)
    print(json.dumps(value, ensure_ascii=False, indent=2))
    raise SystemExit(0 if value['status'] == 'identity-verified' else 1)
