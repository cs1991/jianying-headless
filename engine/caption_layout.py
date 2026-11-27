"""Single-line caption layout from native word timing and local sfnt metrics.

No text rewriting or proportional word timing. Phrase hints are lossless line
breaks supplied by the Agent; all widths are checked again before use.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math
from pathlib import Path
import re
import unicodedata


def require(value, message):
    if not value:
        raise ValueError(message)


def clean(text):
    require(isinstance(text, str), 'Caption text must be a string')
    return ' '.join(text.split())


@dataclass(frozen=True)
class Settings:
    font_path: str
    size: float = 13
    x: float = 0
    y: float = -900
    margin: float = .06
    max_seconds: float = 4

    def validate(self, canvas):
        for name, low, high in [('size', 1, 100), ('margin', 0, .4),
                                ('max_seconds', .5, 30), ('x', -8192, 8192), ('y', -8192, 8192)]:
            value = getattr(self, name)
            require(type(value) in (int, float) and math.isfinite(value) and low <= value <= high,
                    'Invalid caption layout setting: ' + name)
        require(isinstance(canvas, dict) and all(type(canvas.get(k)) is int and
                16 <= canvas[k] <= 8192 for k in ('width', 'height')), 'Layout needs a valid canvas')
        require(abs(self.x) < canvas['width'] / 2 and abs(self.y) < canvas['height'] / 2,
                'Caption position lies outside canvas; keep the requested position and choose '
                'a compatible canvas (for example 1080x1920 for y=-900), or request another position')


class FontMetrics:
    def __init__(self, path, canvas_width, size):
        from native_fonts import inspect_font
        self.asset = inspect_font(path)
        try:
            from fontTools.ttLib import TTFont
            from fontTools.pens.boundsPen import BoundsPen
        except ImportError as error:
            raise ValueError('Single-line captions need requirements-fonts.txt') from error
        self.font = TTFont(path, fontNumber=0, lazy=False, checkChecksums=0)
        self.cmap = self.font.getBestCmap()
        self.glyphs = self.font.getGlyphSet()
        self.bounds_pen = BoundsPen
        self.units = self.font['head'].unitsPerEm
        # Windows 11.6 ordinary-text native export calibration: size 13 at
        # widths 540/1080/1920 yields em 40.625/81.25/144.444 pixels.
        # This is NOT the older FFmpeg height-percent approximation.
        self.em = size * canvas_width / 172.8

    @lru_cache(maxsize=8192)
    def glyph(self, char):
        require(ord(char) in self.cmap, 'Caption font lacks glyph U+%04X; select a suitable font' % ord(char))
        name = self.cmap[ord(char)]
        pen = self.bounds_pen(self.glyphs)
        self.glyphs[name].draw(pen)
        return self.font['hmtx'][name][0], pen.bounds

    @lru_cache(maxsize=16384)
    def measure(self, text):
        advance, left, right, bottom, top = 0, 0, 0, 0, 0
        for char in text:
            width, box = self.glyph(char)
            if box:
                left, right = min(left, advance + box[0]), max(right, advance + box[2])
                bottom, top = min(bottom, box[1]), max(top, box[3])
            advance += width
        # Guard bearings, rasterization, shaping differences and .05 stroke.
        return (max(advance, right - left) * self.em / self.units * 1.08 + self.em * .2 + 4,
                (top - bottom) * self.em / self.units + self.em * .2 + 4)

    def close(self):
        self.font.close()
        self.glyph.cache_clear()
        self.measure.cache_clear()


_LATIN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/%+@#\-]*')
_CLOSE = set('，。！？；：、,.!?;:)]}）】》」』”’')
_OPEN = set('([{（【《「『“‘')
_CLAUSE = ('但是', '所以', '因为', '如果', '然后', '不过', '而且', '并且', '接下来',
           '今天', '我们', '这是', '通过', '需要', '欢迎', '使用', '测试', '自动', '识别')


def _units(caption):
    """Align SDK words to the utterance without dropping punctuation or spaces."""
    text = clean(caption['text'])
    words = caption.get('words', [])
    require(words, 'Splitting a caption needs native word timestamps')
    tokens, offset, previous = [], 0, caption['start_us']
    for word in words:
        value = clean(word['text'])
        require(value, 'Native word text is empty')
        at = text.find(value, offset)
        gap = text[offset:at] if at >= 0 else ''
        require(at >= 0 and all(c.isspace() or unicodedata.category(c).startswith('P') for c in gap),
                'Native word text differs from utterance; review recognition before splitting')
        start, end = word['start_us'], word['end_us']
        require(type(start) is int and type(end) is int and
                caption['start_us'] <= start <= end <= caption['end_us'] and start >= previous,
                'Invalid or overlapping native word timestamps for line layout')
        if tokens:
            tokens[-1]['text'] += gap
        else:
            value = gap + value
        tokens.append({'text': value, 'start_us': start, 'end_us': end})
        previous = end
        offset = at + len(clean(word['text']))
    tail = text[offset:]
    require(all(c.isspace() or unicodedata.category(c).startswith('P') for c in tail),
            'Utterance has text without native word timing')
    tokens[-1]['text'] += tail
    # An ASR model may emit English letters and decimal digits individually.
    # Join those atoms; never split URLs, English words or decimal numbers.
    protected = [(m.start(), m.end()) for m in _LATIN.finditer(text)]
    merged, offset = [], 0
    for token in tokens:
        locked = any(a < offset < b for a, b in protected)
        char = token['text'][:1]
        locked |= bool(char and (unicodedata.combining(char) or char in ('\ufe0f', '\u200d')))
        if merged and locked:
            merged[-1]['text'] += token['text']
            merged[-1]['end_us'] = token['end_us']
        else:
            merged.append(dict(token))
        offset += len(token['text'])
    return merged


def _boundary(tokens, index):
    if index == len(tokens):
        return 0
    before = tokens[index - 1]['text'].rstrip()
    after = ''.join(t['text'] for t in tokens[index:]).lstrip()
    if not before or not after or before[-1] in _OPEN or after[0] in _CLOSE:
        return 100
    if before[-1] in '。！？.!?':
        return -8
    if before[-1] in '，；：、,;:':
        return -5
    pause = tokens[index]['start_us'] - tokens[index - 1]['end_us']
    if pause >= 250_000:
        return -4
    if after.startswith(_CLAUSE):
        return -2
    if tokens[index - 1]['text'].endswith(' '):
        return -1
    return 2


def split_caption(caption, metrics, max_width, max_height, max_us, phrases=None):
    text = clean(caption['text'])
    if not text:
        return []

    def fits(value):
        w, h = metrics.measure(value)
        return w <= max_width and h <= max_height

    # A short, already-timed utterance needs no invented word alignment.
    if phrases is None and fits(text) and caption['end_us'] - caption['start_us'] <= max_us:
        return [dict(caption, text=text)]
    tokens = _units(caption)
    n = len(tokens)
    require(n <= 2000, 'Utterance exceeds layout token limit; review native segmentation')
    bounds = [0]
    if phrases is not None:
        require(isinstance(phrases, list) and phrases and all(isinstance(p, str) and clean(p) for p in phrases),
                'Phrase hints must be a nonempty list of strings per utterance')
        # Whitespace may disappear only at a line boundary, never inside a phrase.
        cursor, collected = 0, ''
        for phrase in phrases:
            target = clean(phrase)
            collected = ''
            while cursor < n and clean(collected) != target:
                collected += tokens[cursor]['text']
                cursor += 1
            require(clean(collected) == target, 'Phrase hints must preserve text and native word boundaries')
            require(fits(target), 'Phrase hint exceeds single-line bounds; choose shorter phrases')
            require(tokens[cursor - 1]['end_us'] - tokens[bounds[-1]]['start_us'] <= max_us,
                    'Phrase hint exceeds maximum caption duration')
            bounds.append(cursor)
        require(cursor == n, 'Phrase hints leave recognized text unused')
    else:
        # Dynamic programming balances reading lengths. Punctuation and real
        # pauses outrank connective hints; width/duration remain hard limits.
        cost, following = [math.inf] * (n + 1), [None] * n
        cost[n] = 0
        for i in range(n - 1, -1, -1):
            value = ''
            for j in range(i + 1, n + 1):
                value += tokens[j - 1]['text']
                line = clean(value)
                w, h = metrics.measure(line)
                span = tokens[j - 1]['end_us'] - tokens[i]['start_us']
                if w > max_width or span > max_us:
                    break
                if h > max_height or span <= 0:
                    continue
                score = cost[j] + 8 + (1 - w / max_width) ** 2 * 5 + _boundary(tokens, j)
                if j - i == 1 and n > 1:
                    score += 5
                if score < cost[i]:
                    cost[i], following[i] = score, j
        require(following[0] is not None, 'One native word exceeds single-line bounds or duration; '
                'review the token/font/canvas while keeping the requested font size')
        while bounds[-1] < n:
            bounds.append(following[bounds[-1]])
    lines = []
    for i, j in zip(bounds, bounds[1:]):
        line = clean(''.join(t['text'] for t in tokens[i:j]))
        start = caption['start_us'] if i == 0 else tokens[i]['start_us']
        end = caption['end_us'] if j == n else tokens[j - 1]['end_us']
        require(start < end, 'Split caption has no positive native timing')
        require(end - start <= max_us, 'Split caption including utterance edges exceeds maximum duration')
        lines.append({'text': line, 'start_us': start, 'end_us': end})
    return lines


def layout(captions, canvas, settings, phrases=None):
    settings.validate(canvas)
    require(phrases is None or isinstance(phrases, list) and len(phrases) == len(captions),
            'Phrase hint count must match mapped utterance count')
    width, height = canvas['width'], canvas['height']
    max_width = width * (1 - 2 * settings.margin) - 2 * abs(settings.x)
    max_height = height - 2 * abs(settings.y)
    require(max_width > 0, 'Caption position leaves no horizontal safe area')
    metrics = FontMetrics(settings.font_path, width, settings.size)
    rows = []
    try:
        for index, caption in enumerate(captions):
            rows.extend(split_caption(caption, metrics, max_width, max_height,
                                      round(settings.max_seconds * 1_000_000),
                                      phrases[index] if phrases is not None else None))
        segments, evidence = [], []
        for row in rows:
            w, h = metrics.measure(row['text'])
            require(w <= max_width and h <= max_height, 'Caption exceeds single-line bounds')
            segments.append({'text': row['text'], 'start_us': row['start_us'],
                             'duration_us': row['end_us'] - row['start_us'], 'size': settings.size,
                             'x': settings.x * 2 / width, 'y': settings.y * 2 / height,
                             'font_path': str(Path(settings.font_path).resolve()), 'single_line': True})
            evidence.append({'text': row['text'], 'start_us': row['start_us'], 'end_us': row['end_us'],
                             'guarded_width_px': round(w, 3), 'guarded_height_px': round(h, 3)})
        return segments, {'schema': 'jy14-single-line-captions/v1', 'font': metrics.asset,
                          'font_size': settings.size, 'position_px': {'x': settings.x, 'y': settings.y},
                          'canvas': canvas, 'max_width_px': max_width, 'max_height_px': max_height,
                          'max_seconds': settings.max_seconds, 'lines': evidence,
                          'semantic_review': 'agent-phrases' if phrases is not None else 'pause-clause-heuristic',
                          'native_visual_verified': False}
    finally:
        metrics.close()
