"""Windows system font collection parsing and isolated snapshot checks."""
import os
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import native_fonts as fonts


@unittest.skipUnless(os.name == 'nt', 'Windows font collections are platform-specific')
class WindowsFontCollectionTests(unittest.TestCase):
    def test_microsoft_yahei_collection_is_snapshotted_as_face_zero(self):
        try:
            import fontTools  # noqa: F401
        except ImportError:
            self.skipTest('optional fontTools dependency is unavailable')
        source = Path(r'C:\Windows\Fonts\msyh.ttc')
        if not source.is_file():
            self.skipTest('Microsoft YaHei collection is unavailable')

        asset = fonts.asset_for(source)

        self.assertEqual(asset['format'], 'ttc')
        self.assertEqual(asset['collection_face_index'], 0)
        self.assertEqual(asset['postscript_name'], 'MicrosoftYaHei')
        self.assertTrue(asset['relative'].endswith('.ttc'))
        with tempfile.TemporaryDirectory(prefix='windows-font-collection-') as temporary:
            target = Path(temporary)
            fonts.copy_assets([asset], target)
            copied = target / asset['relative']
            self.assertEqual(copied.read_bytes(), source.read_bytes())

    def test_explicit_collection_replaces_the_macos_blueprint_font(self):
        source = Path(r'C:\Windows\Fonts\msyh.ttc')
        if not source.is_file():
            self.skipTest('Microsoft YaHei collection is unavailable')
        default = '/Applications/VideoFusion-macOS.app/Contents/Resources/Font/SystemFont/zh-hans.ttf'
        material = {'font_path': default, 'content': json.dumps({'styles': [
            {'font': {'id': '', 'path': default}}]})}
        asset = fonts.asset_for(source)
        with tempfile.TemporaryDirectory(prefix='windows-font-binding-') as temporary:
            target = Path(temporary)
            fonts.bind(material, asset, target)
            wanted = str(target / asset['relative'])
            self.assertEqual(material['font_path'], wanted)
            self.assertEqual(json.loads(material['content'])['styles'][0]['font']['path'], wanted)


if __name__ == '__main__':
    unittest.main()
