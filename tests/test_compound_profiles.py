"""Runtime gates for compound structure and persistence.

Windows live registration is enabled only for the exact profile with native
save/cold-reopen evidence. Other runtimes remain closed; frozen delivery still
needs a compatible export path. No app, codec, media, draft or network is needed.
"""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import native_compound as compound  # noqa: E402
import runtime_profiles as profiles  # noqa: E402

PREFIX = profiles.PROFILE_PREFIX


class SupportedProfileTests(unittest.TestCase):
    def test_exactly_the_runtimes_with_compound_evidence(self):
        self.assertEqual(compound.SUPPORTED_PROFILES,
                         frozenset(PREFIX + v for v in ('11.4.2', '11.5.0', '11.6.0')) |
                         frozenset(('jy14-headless-windows-11.6.0.14552',)))

    def test_runtimes_without_compound_evidence_stay_out(self):
        for version in ('11.4.0', '11.5.1', '11.7.0', ''):
            with self.subTest(version=version):
                self.assertNotIn(PREFIX + version, compound.SUPPORTED_PROFILES)

    def test_every_compound_runtime_is_a_known_edit_runtime(self):
        self.assertTrue(compound.SUPPORTED_PROFILES <= profiles.EDIT_PROFILES)


class PublishProfileTests(unittest.TestCase):
    def timeline(self):
        child = {'id': 'child', 'duration': 1000, 'tracks': []}
        return {'id': 'root', 'duration': 1000,
                'materials': {'drafts': [{'id': 'combination', 'type': 'combination',
                                          'combination_id': 'combo', 'combination_type': 'none',
                                          'draft': child}]},
                'tracks': []}

    def test_registration_remains_closed_without_windows_runtime_binding(self):
        with self.assertRaises(ValueError) as caught:
            compound.require_publishable(self.timeline())
        self.assertIn('Compound live registration remains outside', str(caught.exception))

    def test_exact_windows_116_profile_can_register_valid_compound_graph(self):
        with patch.object(compound.j, 'nd', SimpleNamespace(PROFILE=compound.PERSISTENCE_PROFILE)):
            compound.require_publishable(self.timeline())

    def test_macos_compound_registration_remains_closed(self):
        with patch.object(compound.j, 'nd', SimpleNamespace(PROFILE=PREFIX + '11.6.0')):
            with self.assertRaisesRegex(ValueError, 'outside the verified persistence profile'):
                compound.require_publishable(self.timeline())

    def test_a_plain_timeline_is_still_publishable(self):
        compound.require_publishable({'id': 'root', 'duration': 1000, 'materials': {}, 'tracks': []})

    def test_compound_persistence_does_not_add_a_headless_export_runtime(self):
        self.assertNotIn(compound.PERSISTENCE_PROFILE, profiles.EXPORT_PROFILES)
        self.assertEqual(profiles.EXPORT_PROFILES,
                         frozenset(PREFIX + v for v in ('11.5.0', '11.4.2')))


if __name__ == '__main__':
    unittest.main()
