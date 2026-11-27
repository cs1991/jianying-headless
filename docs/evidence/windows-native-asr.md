# Windows native offline ASR acceptance

Date: 2026-11-18. Profile: Jianying Pro 11.6.0.14552, Windows x64.

## Shipped-artifact and runtime evidence

- `speechsdk.dll` SHA-256:
  `c8475352494da3c7b120a7f10587fcc9b42200bff83543670cc1c0dd2aafb72b`.
  The C SDK reports version `1.1.5.3` and supports `asr`.
- Static inspection of the shipped C wrappers established handle, typed option,
  directive and callback ABI. The offline worker selector uses `asr_work_mode=0x800`.
  This build's default work mode (`0x400`) is not the selected offline path.
- Installed resources at `Resources/models/media_search/asr/ptl*.idx` and
  `ptl*.dat` load through the SDK unchanged. All eight file hashes are pinned in
  `engine/windows_native_asr.py`; neither SDK nor model files are redistributed.
- Runtime used `SpeechSDK_CreateHandle`, options, `InitEngine`, start directive
  `1000`, callback `1001`, `FeedAudioToEngine`, end-of-audio directive `1100`,
  final JSON callback `1204`, stop callback `1002`, and `DestroyHandle`.
  The callback arguments are `(int, const void*, int, void*)`.
- Feed input is 16kHz mono s16 PCM with a **sample count**, not byte count.
  This is verified with synthetic audio and native word timing. This ASR engine
  uses asynchronous callbacks; the generic SDK `FetchResult` and `ProcessAudio`
  exports are not implemented for this engine and are not used.

## Bounded acceptance

A local Windows speech-synthesis fixture (approximately 9.986 seconds) spoken in
Mandarin was recognized directly from a hidden Python worker using the installed
SDK and local models. No editor launch, window automation, account-cache read,
cloud ASR request or third-party recognition model is part of this implementation.
FFmpeg performs audio decoding only.

Observed final utterances include:

1. `你好欢迎使用简映` — 0.040–2.800 seconds.
2. `今天我们测试自动识别字幕` — 2.800–5.920 seconds.
3. `这是一个完全无界面的本地测试` — 6.200–9.200 seconds.

The source text used `剪映`; the native recognizer returned `简映`. This is a
real recognition error, not corrected evidence. Both raw final SDK JSON and
normalized word/utterance timing are retained. The test source SHA-256 was
unchanged. A separate silent-audio fixture produces empty captions.

An additional full-range `yuvj420p` synthetic video with that voice track passed
the public `captions recognize` and `captions add-to-plan` commands. A plan with
two source ranges (including 2x speed) produced three editable native text
segments, passed real native `build`/`verify-build`, and registered successfully
in an isolated custom draft root. Installed component paths were selected in the
test process; hash checks, editor-closed checks, metadata codec and registration
were real. Original media remained byte-identical. No user draft was changed.
This offline acceptance did not launch the editor for a visual cold-reopen test.

Unit tests cover time validation, no-speech, untimed/malformed results, source
integrity, hidden-process invocation, worker failure, no-overwrite outputs,
clip trimming, constant-speed mapping, repeated clips, and ambiguous overlaps.
The output text track uses the existing native editable-text plan schema.

This does not establish parity with the desktop cloud recognition button,
speaker diarization, other languages, every model/build, or long-form accuracy.
The implementation pins the inspected install instead of assuming compatibility.

## Single-line fixed-style acceptance (2026-11-18)

The public Skill CLI was run end-to-end without editor launch or UI automation:
native SDK recognition of the full-range video; phrase-aware timed splitting;
native draft build and verification; registration under an isolated Chinese-named
custom draft root; native headless export; decoded-frame pixel checks. No runtime
validation was mocked. `JIANYING_APP_ROOT` selected the real installed version,
and `JIANYING_DRAFT_ROOT` selected only the isolated test destination.

Style: size **13**, horizontal center, canvas-center pixel position **X=0/Y=-900**
on a **1080x1920** canvas. The plan stores normalized **x=0/y=-0.9375**. Both rich
text style size and material font_size are 13; automatic line wrapping is disabled
using the existing force_apply_line_max_width field. A trim/2x-speed plan generated
six editable text clips using actual native word timing and lossless Agent phrase
boundaries. Original video remained byte-identical.

Each clip was sampled from the native export. Observed white-text ink bounds
(left, top, right, bottom), in pixels:

| Text | Native ink bounds |
| --- | --- |
| 你好 | 460,1823,618,1898 |
| 欢迎使用简映 | 299,1822,781,1898 |
| 今天我们测试 | 299,1822,781,1898 |
| 自动识别字幕 | 309,1822,781,1898 |
| 这是一个 | 380,1822,700,1898 |
| 完全无界面的本地测试 | 138,1822,944,1898 |

All samples fit the horizontal 6% safe margins, have text ink center within five
pixels of (540,1860), and have only a single-line-height envelope (75–76 pixels).
The measured glyph widths remain below the layout guard. This is native-renderer
pixel evidence, not FFmpeg drawtext or JSON-only evidence. It is not an editor
save/cold-reopen test, nor universal semantic quality or arbitrary-font parity.

Separate size-13 four-Han-glyph native calibrations at canvas widths 540, 1080 and
1920 measured ink widths 159, 319 and 567 pixels. The shipped ordinary-text font
metrics correspond to em = size * canvas_width / 172.8. The single-line layout
uses actual sfnt advance/ink bounds with a conservative guard; the optional FFmpeg
preview now uses that width basis only for explicitly single-line captions.

Deterministic tests cover lossless phrase hints, punctuation absent in SDK words,
real pauses, fixed size, pixel-to-normalized coordinates, width/height limits,
word-timed trims/speeds, English/URL/decimal token integrity, missing glyphs,
invalid timings/settings, no-word failure, and silent-plan handling. Heuristic
boundaries are reported as such; the Skill requires Agent semantic review rather
than promising that a character-count rule understands every sentence.

## Multiple-install model discovery correction (2026-11-18)

A reported failure selected a binary copy whose installed-version directory had
the EXE/SDK but lacked media_search/asr/ptl.idx. The same machine's exact-version
uninstall registration pointed to another complete installation. A read-only
registry/default-directory inventory located it and validated the EXE, videoeditor,
speech SDK and all eight pinned model hashes. No model installation, file copying,
editor launch or manual recognition was needed.

`captions discover` now reports each checked location and a verified complete
recommendation. Unspecified ASR roots use this discovery; explicit roots and
environment overrides remain strict. The Skill follows discovery before recognition
and carries the selected app root into build/publish/export. Missing-file errors
point to discovery instead of suggesting a desktop button as an installation fix.
