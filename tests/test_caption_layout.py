from copy import deepcopy
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
import caption_layout as layout
import ffmpeg_graph
import jy14_headless as builder
import windows_native_asr as asr
import windows_runtime as runtime


class Metrics:
    def __init__(self, path='', width=1080, size=13):
        self.asset = {'source': str(path), 'sha256': 'fixture'}

    def measure(self, text):
        return len(text) * 80, 80

    def close(self):
        pass


def caption(text, step=200_000, start=100_000):
    return {'text': text, 'start_us': start, 'end_us': start + len(text) * step,
            'words': [{'text': ch, 'start_us': start + i * step,
                       'end_us': start + (i + 1) * step} for i, ch in enumerate(text)]}


class CaptionLayoutTests(unittest.TestCase):
    canvas = {'width': 1080, 'height': 1920, 'fps': 25}

    def run_layout(self, captions, **options):
        settings = options.pop('settings', layout.Settings('fixture.ttf'))
        with patch.object(layout, 'FontMetrics', Metrics):
            return layout.layout(captions, self.canvas, settings, **options)

    def test_default_fixed_style_and_pixel_to_normalized_position(self):
        rows, report = self.run_layout([caption('字幕测试')])
        self.assertEqual(rows[0]['size'], 13)
        self.assertEqual(rows[0]['x'], 0)
        self.assertEqual(rows[0]['y'], -.9375)
        self.assertTrue(rows[0]['single_line'])
        self.assertEqual(report['position_px'], {'x': 0, 'y': -900})
        self.assertFalse(report['native_visual_verified'])

    def test_long_utterance_is_multiple_single_lines_not_smaller_text(self):
        original = caption('今天我们测试自动识别字幕这是全程无界面的测试')
        before = deepcopy(original)
        rows, report = self.run_layout([original])
        self.assertGreater(len(rows), 1)
        self.assertEqual(''.join(r['text'] for r in rows), original['text'])
        self.assertEqual(original, before)
        starts = {w['start_us'] for w in original['words']}
        for row, evidence in zip(rows, report['lines']):
            self.assertEqual(row['size'], 13)
            self.assertNotIn('\n', row['text'])
            self.assertLessEqual(evidence['guarded_width_px'], report['max_width_px'])
            self.assertIn(row['start_us'], starts)
        self.assertEqual(report['semantic_review'], 'pause-clause-heuristic')

    def test_pause_preferred_and_no_timing_interpolation(self):
        original = caption('你好欢迎使用剪映字幕识别')
        # Longer than the width bound; real pause is between 欢迎 and 使用.
        for word in original['words'][4:]:
            word['start_us'] += 500_000
            word['end_us'] += 500_000
        original['end_us'] += 500_000
        rows, _ = self.run_layout([original])
        self.assertEqual(rows[0]['text'], '你好欢迎')
        self.assertEqual(rows[1]['start_us'], original['words'][4]['start_us'])

    def test_agent_semantic_phrases_are_lossless_and_keep_real_times(self):
        original = caption('今天我们测试自动识别字幕')
        rows, report = self.run_layout([original], phrases=[['今天我们测试', '自动识别字幕']])
        self.assertEqual([r['text'] for r in rows], ['今天我们测试', '自动识别字幕'])
        self.assertEqual(rows[1]['start_us'], original['words'][6]['start_us'])
        self.assertEqual(report['semantic_review'], 'agent-phrases')

    def test_phrase_hints_reject_rewrite_omission_overflow_and_misalignment(self):
        original = caption('今天我们测试自动识别字幕')
        for phrases in ([['今天我们删除', '自动识别字幕']], [['今天我们测试']],
                        [['今天我们测试自动识别字幕']], [], [['', '今天我们测试自动识别字幕']]):
            with self.subTest(phrases=phrases), self.assertRaises(ValueError):
                self.run_layout([original], phrases=phrases)
        original = {'text': '测试字幕', 'start_us': 0, 'end_us': 1_000_000,
                    'words': [{'text': '测试', 'start_us': 0, 'end_us': 500_000},
                              {'text': '字幕', 'start_us': 500_000, 'end_us': 1_000_000}]}
        with self.assertRaisesRegex(ValueError, 'word boundaries'):
            self.run_layout([original], phrases=[['测', '试字幕']])

    def test_punctuation_not_in_sdk_words_is_kept(self):
        original = caption('你好欢迎使用剪映字幕识别')
        original['text'] = '你好，欢迎使用剪映字幕识别。'
        rows, _ = self.run_layout([original], phrases=[['你好，', '欢迎使用剪映字幕识别。']])
        self.assertEqual(''.join(r['text'] for r in rows), original['text'])

    def test_newlines_and_whitespace_do_not_create_multiline_segments(self):
        original = caption('你好')
        original['text'] = ' 你\n好\u2028 '
        rows, _ = self.run_layout([original])
        self.assertEqual(rows[0]['text'], '你 好')

    def test_english_words_decimal_and_url_are_not_broken_into_characters(self):
        for text in ('LongEnglishTokenThatWillNotFit', '123456789.123456', 'https://example.org/path'):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'native word exceeds'):
                self.run_layout([caption(text, step=50_000)])

    def test_word_text_mismatch_does_not_drop_text(self):
        original = caption('今天我们测试自动识别字幕')
        original['words'][0]['text'] = '明'
        with self.assertRaisesRegex(ValueError, 'differs'):
            self.run_layout([original])

    def test_short_caption_without_words_is_allowed_long_one_needs_timing(self):
        short = {'text': '你好', 'start_us': 0, 'end_us': 1_000_000, 'words': []}
        self.assertEqual(len(self.run_layout([short])[0]), 1)
        short['text'] *= 10
        with self.assertRaisesRegex(ValueError, 'word timestamps'):
            self.run_layout([short])

    def test_negative_overlapping_and_reversed_native_timing_fail(self):
        for start in (-1, 0, 900_001):
            original = caption('今天我们测试自动识别字幕')
            original['words'][3]['start_us'] = start
            with self.subTest(start=start), self.assertRaises(ValueError):
                self.run_layout([original])

    def test_layout_after_trim_and_speed_uses_mapped_native_words(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'source.wav'
            source.write_bytes(b'fixture')
            original = caption('今天我们测试自动识别字幕')
            plan = {'schema': 'jy14-headless-plan/v1', 'canvas': self.canvas, 'name': 'Fixture',
                    'tracks': [{'type': 'video', 'segments': [
                        {'source': str(source), 'start_us': 1_000_000, 'duration_us': 1_200_000,
                         'source_start_us': 100_000, 'source_duration_us': 2_400_000, 'speed': 2}]}]}
            before = deepcopy(plan)
            report = {'schema': asr.SCHEMA, 'source': str(source),
                      'source_sha256': runtime.digest(source), 'audio_duration_us': 3_000_000,
                      'captions': [original]}
            with patch.object(layout, 'FontMetrics', Metrics):
                result = asr.map_to_plan(plan, report, layout_settings=layout.Settings('fixture.ttf'),
                                         phrases=[['今天我们测试', '自动识别字幕']])
            self.assertEqual(plan, before)
            rows = result['tracks'][-1]['segments']
            self.assertEqual(rows[0]['start_us'], 1_000_000)
            self.assertEqual(rows[0]['duration_us'], 600_000)
            self.assertEqual(rows[1]['start_us'], 1_600_000)
            self.assertEqual(rows[1]['size'], 13)

    def test_max_duration_is_enforced_without_equal_time_guess(self):
        original = caption('你好欢迎使用剪映', step=800_000)
        rows, _ = self.run_layout([original])
        self.assertGreater(len(rows), 1)
        self.assertTrue(all(r['duration_us'] <= 4_000_000 for r in rows))

    def test_position_outside_or_too_near_edge_fails_without_moving_text(self):
        for canvas in ({'width': 1920, 'height': 1080}, {'width': 540, 'height': 960}):
            with self.subTest(canvas=canvas), self.assertRaisesRegex(ValueError, 'outside canvas'):
                layout.Settings('fixture.ttf').validate(canvas)
        with self.assertRaisesRegex(ValueError, 'bounds'):
            self.run_layout([caption('你好')], settings=layout.Settings('fixture.ttf', y=-950))

    def test_invalid_settings_fail(self):
        for key, value in (('size', float('nan')), ('size', True), ('margin', .5),
                           ('max_seconds', 0), ('y', float('inf'))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                layout.Settings('fixture.ttf', **{key: value}).validate(self.canvas)

    def test_silence_does_not_create_invalid_empty_track(self):
        rows, evidence = self.run_layout([])
        self.assertEqual(rows, [])
        self.assertEqual(evidence['lines'], [])
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'source.wav'
            source.write_bytes(b'silence')
            plan = {'schema': 'jy14-headless-plan/v1', 'canvas': self.canvas, 'name': 'Fixture',
                    'tracks': [{'type': 'video', 'segments': [
                        {'source': str(source), 'start_us': 0, 'duration_us': 1_000_000}]}]}
            report = {'schema': asr.SCHEMA, 'source': str(source),
                      'source_sha256': runtime.digest(source), 'audio_duration_us': 1_000_000, 'captions': []}
            self.assertEqual(asr.map_to_plan(plan, report), plan)

    def test_native_material_stores_fixed_size_and_disables_wrapping(self):
        sample = next(m for bucket, m in builder.blueprint()['text']['materials'] if bucket == 'texts')
        builder.text_material(sample, {'text': '测试字幕', 'size': 13, 'single_line': True})
        self.assertEqual(sample['font_size'], 13)
        self.assertFalse(sample['force_apply_line_max_width'])
        self.assertEqual(json.loads(sample['content'])['styles'][0]['size'], 13)

    def test_preview_uses_calibrated_width_basis_for_single_line_only(self):
        self.assertEqual(ffmpeg_graph.text_pixels({'font_size': 13, 'single_line': True}, 1080, 1920), 81)
        self.assertEqual(ffmpeg_graph.text_pixels({'font_size': 13}, 1080, 1920), 250)

    def test_custom_app_root_shared_by_build_and_asr(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(runtime.resolve_app_root({'JIANYING_APP_ROOT': temp}), Path(temp))
        for value in ('', 'relative', 'D:/apps/../other'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                runtime.resolve_app_root({'JIANYING_APP_ROOT': value})

    @unittest.skipUnless(os.name == 'nt', 'Windows font fixture')
    def test_real_font_metrics_use_native_scale_and_missing_glyph_fails(self):
        font = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/simhei.ttf'
        if not font.is_file():
            self.skipTest('Windows font fixture is absent')
        metrics = layout.FontMetrics(str(font), 1080, 13)
        try:
            self.assertAlmostEqual(metrics.em, 81.25)
            w, h = metrics.measure('测试字幕')
            self.assertGreater(w, 320)
            self.assertLess(w, 400)
            self.assertLess(h, 120)
            with self.assertRaisesRegex(ValueError, 'lacks glyph'):
                metrics.measure('\U0010ffff')
        finally:
            metrics.close()


class CaptionLayoutCLITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        source = self.root / 'source.wav'
        source.write_bytes(b'fixture')
        self.plan = {'schema': 'jy14-headless-plan/v1', 'name': 'Fixture',
                     'canvas': {'width': 1080, 'height': 1920, 'fps': 25},
                     'tracks': [{'type': 'video', 'segments': [
                         {'source': str(source), 'start_us': 0, 'duration_us': 3_000_000}]}]}
        self.report = {'schema': asr.SCHEMA, 'source': str(source), 'source_sha256': runtime.digest(source),
                       'audio_duration_us': 3_000_000, 'captions': [caption('今天我们测试自动识别字幕')]}
        asr.write_json(self.root / 'plan.json', self.plan)
        asr.write_json(self.root / 'report.json', self.report)
        self.args = ['add-to-plan', '--plan', str(self.root / 'plan.json'),
                     '--recognition', str(self.root / 'report.json'), '--output', str(self.root / 'styled.json')]

    def test_cli_writes_layout_and_plan_without_changing_input_or_overwriting(self):
        asr.write_json(self.root / 'phrases.json', [['今天我们测试', '自动识别字幕']])
        args = self.args + ['--single-line', '--font-path', 'fixture.ttf', '--font-size', '13',
                            '--position-x', '0', '--position-y', '-900', '--phrases', str(self.root / 'phrases.json')]
        with patch.object(layout, 'FontMetrics', Metrics), redirect_stdout(io.StringIO()) as stdout:
            asr.main(args)
        result = json.loads(stdout.getvalue())
        self.assertEqual(result['captions'], 2)
        evidence = json.loads((self.root / 'styled.captions.json').read_text('utf8'))
        self.assertEqual(evidence['font_size'], 13)
        self.assertEqual(evidence['semantic_review'], 'agent-phrases')
        self.assertEqual(json.loads((self.root / 'plan.json').read_text('utf8')), self.plan)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            asr.main(args)

    def test_failed_layout_writes_no_success_outputs(self):
        with patch.object(layout, 'FontMetrics', Metrics), self.assertRaisesRegex(ValueError, 'outside canvas'):
            asr.main(self.args + ['--single-line', '--font-path', 'fixture.ttf', '--position-y', '-1000'])
        self.assertFalse((self.root / 'styled.json').exists())
        self.assertFalse((self.root / 'styled.captions.json').exists())

    def test_style_flag_without_single_line_is_not_silently_ignored(self):
        with self.assertRaisesRegex(ValueError, 'require --single-line'):
            asr.main(self.args + ['--font-size', '20'])


if __name__ == '__main__':
    unittest.main()
