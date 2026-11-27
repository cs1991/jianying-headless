"""The Windows package smoke explicitly exercises Jianying native export."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import smoke_test


class SmokeExportRouteTests(unittest.TestCase):
    def test_smoke_preserves_the_platform_default_export_route(self):
        command = smoke_test.export_command(Path('build'), Path('export'))
        self.assertNotIn('--backend', command)
        self.assertEqual(command[-4:], ['--build', 'build', '--out', 'export'])


if __name__ == '__main__':
    unittest.main()
