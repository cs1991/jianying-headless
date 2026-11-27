# Windows native Jianying drafts

The Windows native workflow is validated against Jianying Pro **11.6.0.14552**
(`videoeditor.dll` and the application executable are checked by exact SHA-256).
Other releases are rejected until their draft format, codec exports and save
behavior have a separately reviewed profile.

## Requirements

- Windows x64, Python 3.9+, FFmpeg and FFprobe with H.264/AAC support.
- Jianying Pro 11.6.0.14552 installed in its standard per-user application and
  draft directories.
- Source checkout / package builder: Visual Studio C++ Build Tools with the x64
  MSVC toolset. It compiles the metadata bridge and native export helper.
- Customer using the generated `juxing-jianying-edit-windows-x64.zip`: no MSVC
  installation or local C++ compilation is required; the package contains both
  source-pinned helpers. The matching Jianying app, Python, FFmpeg and FFprobe
  remain installed locally.

## Native engine session probe

On 2026-11-05, an isolated process loaded the pinned `videoeditor.dll`, called
`Server::startup(nullptr)`, opened a session with `openSession(nullptr, ...)`,
retrieved it with `getSession`, obtained its `VeWrapper`, then closed the session
and shut down the server. The probe returned `WINDOWS_SESSION_PROBE_OK sid=1`.
That probe established only that the engine can create a session outside the
editor process. It did not load a draft or render an MP4. The later ExportService
adapter and its fixture results are documented separately under
[Native Headless Export](#native-headless-export); the session probe is not the
export acceptance evidence.

## Create and register a draft

### Custom draft locations and font defaults

The Windows runtime reads `Config/globalSetting` under Jianying's local
`User Data` directory and follows `[General] currentCustomDraftPath`, including
Qt-escaped Windows paths. Builds, local home registration, inspection, private-copy
editing and verification use that directory. `doctor` reports the selected
`draft_root`. A configured missing/invalid directory is an error, not a reason to
write into the old default location. Open/save a draft in Jianying first to
initialize the selected directory and its `root_meta_info.json`.

For an explicit location override in the current PowerShell session:

```powershell
$env:JIANYING_DRAFT_ROOT = 'D:\My Drafts\com.lveditor.draft'
python scripts\headless_draft.py doctor
```

Keep the same setting for build, publish and verification; a build targeting an
old directory is rejected after the root changes. Effect caches remain under
`User Data/Cache`, independent of the draft location.

Text segments with `font_path` use their assigned local fonts without requiring
Jianying's bundled default font. For unassigned segments, `--font` supplies the
same fallback to both native text objects and the FFmpeg preview. Otherwise the
builder tries Jianying's `zh-hans.ttf`, then Windows Microsoft YaHei, SimHei and
Arial. Fonts are copied with their original bytes and content hashes; default
TTC collections bind face 0. Explicit invalid font paths remain errors.

H.264 `yuvj420p` input is accepted directly by both the first-draft example and
the Windows build path. Source files are never rewritten; the FFmpeg preview
still uses its separately verified `yuv420p` output contract.

Use a `jy14-headless-plan/v1` plan as described in
[`headless-macos.md`](../skills/juxing-jianying-edit/references/headless-macos.md).
Media paths must be absolute Windows paths. To keep text editable in the flattened
render plan, set `font_path` on each text segment to a local font such as
`C:\Windows\Fonts\msyh.ttc`. Alternatively pass `--font` to `build` as a shared
fallback font. Static Windows TTC/OTC collections are snapshotted byte-for-byte;
font binding selects collection face 0. A synthetic `msyh.ttc` plan passed native
build, FFmpeg export, and pinned Jianying headless export, and its Chinese caption
was visible in the decoded native output. The collection's UI save/cold-reopen
behavior remains a separate acceptance item.

```powershell
python skills\juxing-jianying-edit\scripts\headless_draft.py doctor
python skills\juxing-jianying-edit\scripts\headless_draft.py build --plan D:\input\plan.json --out D:\jianying-headless\work\windows-build --font C:\Windows\Fonts\msyh.ttc --backend native-multitrack
python skills\juxing-jianying-edit\scripts\headless_draft.py verify-build --build D:\jianying-headless\work\windows-build
python skills\juxing-jianying-edit\scripts\headless_draft.py publish --build D:\jianying-headless\work\windows-build --audit D:\jianying-headless\work\windows-publish
```

By default `build` and `create` create editable video/audio/text tracks with
local media and font dependencies, matching the macOS build behavior. They also
create a verified H.264/AAC FFmpeg preview; native effects are explicitly
omitted from that preview. Use `--backend flattened` for the legacy single-track
draft, where cuts, overlays, subtitles, audio, transitions, keyframes and
effects are rendered into one video clip. The native multi-track backend
supports the six captured Windows 11.6 native
geometric masks (circle, rectangle, line, mirror, star and heart), with local
resource-package hashes recorded in the build. It also supports the single
captured video effect `摇摆`, with `speed` and `range` parameters in `[0, 1]`;
its cache package is copied into the draft and checked by per-file hashes. It
also supports the captured native filter `超清自然`, with `intensity` in
`[0, 1]`; its 21-file cache package is copied and hash-checked. This filter
opened in the UI at strength 100, was saved and cold-reopened, and passed a
second `verify-live`. The verifier accepts only the observed filter cache-path
rewrite and omission of its zero start field.
One captured text effect, `综艺-裂缝花字`, can be attached to editable rich-text
styles; its cache package, resource identity and style binding are hash-checked.
Its FFmpeg preview is explicitly marked as omitting the native effect.
A captured `transition/dissolve` resource is supported on the main video
track, with transition identity, duration, package and segment binding checks.
Windows Jianying moves each mask reference to slot 2 and omits
`enable_video_mask=true` on save; `verify-live` normalizes only those observed
changes and keeps every other reference and nondefault mask parameter strict.
Other filters, other transitions, other video effects and text effects beyond
the captured style remain unsupported by the native multi-track backend. Both backends pin the timeline,
canvas, duration and packaged dependencies in the build record. `publish`
registers a new project in the local Jianying home index; close Jianying before
running it.

The native multi-track path has offline structural/build verification and one
local Jianying 11.6 acceptance using a 6-second video/audio/two-caption fixture.
It opened with three distinct tracks, previewed, saved, exited, cold-reopened,
and passed `verify-live`. This is one fixture on the pinned runtime, not general
coverage of all media or Jianying releases.

A separate six-mask fixture opened and previewed all six native masks, then
saved and exited. `verify-live` passed against the saved draft, including the
draft-owned heart resource, five Jianying-cache resource bindings, segment
references, mask parameters and packaged resource hashes. This evidence covers
the listed mask shapes and save behavior only; it does not cover transitions,
filters, video effects or text effects.

A separate four-second, two-clip fixture with the captured Windows 11.6 native
dissolve was opened in Jianying; the transition parameter panel showed “叠化”
at 0.4 seconds. After save and application exit, `verify-live` passed and
reported `native_resource_bindings: ["transition/dissolve"]`. The verifier
accepts only the observed cache-path rewrite and transition-reference move to
slot 2, with the resource package hashes and all remaining references checked.
The draft was cold-reopened; the transition panel again showed “叠化” at 0.4
seconds. A second save and full exit passed a second `verify-live` with
`native_resource_bindings: ["transition/dissolve"]`. A fresh four-second
dissolve build also passed native headless export at 120/120 frames, H.264/AAC,
and full decode. Verified Jianying dialog export remains a separate workflow.

A separate four-second fixture with video, text and a native `摇摆` effect track
was built and published on 2026-11-05. Jianying opened and played it, the effect
track remained visible after save, full application exit and cold reopen, and a
second `verify-live` passed with `native_resource_bindings: ["effect/摇摆"]`.
The check also verified the copied shader/resource files, effect material,
parameters and timeline references. The FFmpeg preview record explicitly marks
the native effect as omitted; this acceptance is for Jianying's native effect
binding, not an FFmpeg rendering of that effect. Evidence is retained locally in
`work/windows-native-effect-acceptance-20261105/` and is not a portable test
fixture.

A separate four-second, two-video-segment fixture with the native text effect
`综艺-裂缝花字` was saved, fully exited, cold-reopened and passed `verify-live`.
The Jianying UI export then produced a verified 540x960 / 30 fps MP4 with
120/120 frames, H.264/AAC and a full decode. A 2-second frame shows the added
text layer in the output. A fresh build with the same captured style passed
native headless export at 120/120 frames, H.264/AAC and full decode. This validates
one captured style, not visual parity for other styles. Evidence is retained under
`work/windows-cached-text-effect-ui-export-r2-20261105/`.

The six-second compound fixture `Windows Compound Persist Acceptance 20261104`
was also exported through the Jianying Windows dialog after cold-reopen and
sidecar verification. `ui-export verify` accepted the 540x960 / 30 fps H.264/AAC
output with 180/180 frames and full decode; SHA-256 is
`092b7e681b49049323657cbad967cf9dac5722c4c853788771bf7bf19bfb6cba`. This
validates the dialog export path for one persisted compound fixture, not the
Windows native headless exporter. The report is retained in
`work/windows-compound-ui-export-20261106/verification.json`.

After opening the project in Jianying, inspect playback and save it. Fully exit
the editor, then check the saved project and index:

```powershell
python skills\juxing-jianying-edit\scripts\headless_draft.py verify-live --build D:\jianying-headless\work\windows-build
```

To inspect an existing local draft without changing it, fully exit Jianying and
write the JSON report outside the live draft root:

```powershell
python skills\juxing-jianying-edit\scripts\headless_draft.py inspect --draft "$env:LOCALAPPDATA\JianyingPro\User Data\Projects\com.lveditor.draft\DraftName" --out D:\jianying-headless\work\draft-inspection.json
```

The inspection checks the pinned runtime, snapshots the source file manifest,
decrypts timeline metadata in memory, summarizes tracks and segments, then
confirms the source manifest stayed unchanged. It is read-only and requires the
editor to be fully closed.

## Edit an Existing Draft Copy

`edit inspect` emits the source draft ID, root timeline hash, tracks, segments
and material IDs. Build a `jy14-edit-plan/v1` document using that snapshot, then
run `edit build` and `edit verify-build` before registration:

```powershell
python skills\juxing-jianying-edit\scripts\headless_draft.py edit inspect --draft "$env:LOCALAPPDATA\JianyingPro\User Data\Projects\com.lveditor.draft\DraftName" --out D:\jianying-headless\work\edit-inspection.json
python skills\juxing-jianying-edit\scripts\headless_draft.py edit build --plan D:\input\edit-plan.json --out D:\jianying-headless\work\edit-build
python skills\juxing-jianying-edit\scripts\headless_draft.py edit verify-build --build D:\jianying-headless\work\edit-build
python skills\juxing-jianying-edit\scripts\headless_draft.py edit publish --build D:\jianying-headless\work\edit-build --audit D:\jianying-headless\work\edit-publish
```

Supported operations share the bounded edit-plan adapter: segment timing and
transform values, text/font replacement, track rename, segment duplicate or
remove, local media replacement, existing filter intensity, and offline
compound wrapping. Cloud-linked and multi-timeline source projects are outside
this profile. The original draft is snapshotted and checked unchanged. Perform
open/save/exit/cold-reopen acceptance on the uniquely named copy before treating
an edit build as UI-verified.

One Windows 11.6.0.14552 private-copy fixture (`Windows Full Port Edit Copy
20261104`) passed UI playback/save, full exit, cold reopen and a second
`edit verify-live`. It retained three tracks and a 6-second timeline, with the
source files unchanged and exactly one home-index entry. This is fixture-level
evidence, not coverage of every edit operation or existing-project shape.

Jianying rewrites encrypted timeline files and may add timeline mirrors,
backups, and attachments when it saves. `verify-live` therefore checks the
timeline and draft IDs, single-track structure, frame rate/canvas/duration,
media-library identity, exact render hash, installed application fingerprint,
and the single matching home-index entry. It does not require saved metadata
files to remain byte-identical to the generated package.

The FFmpeg renderer supports video/audio/text, still PNG/JPEG, linear video and
volume/text-position/text-rotation keyframes, video transforms, static and
keyframed text rotation, geometric masks with feather and rounded rectangle
corners, dissolve transitions, local per-segment fonts, overlapping audio/text
tracks, and a timed `light-shake` crop-motion approximation. Captured Jianying
filters/effects/text styles and compound clips are not supported by this
renderer. Render features are
flattened into the one native video clip; they are not editable timeline
objects in Jianying. The `light-shake` approximation is not the native shader.
Render parity with the Jianying engine is not implied.

To convert a compiled speech plan, the `啵1` cue uses the packaged WAV by default:

```powershell
python skills\juxing-jianying-edit\scripts\headless_draft.py from-compiled --compiled D:\input\compiled.json --name Windows-voiceover --out D:\jianying-headless\work\voiceover-plan.json
```

Pass `--sound "啵1=D:\audio\pop.wav"` to override the packaged sound. The bundled file is
`assets\sfx\啵1.wav`; `cached-sound --name 啵1` validates that exact asset, while an optional
`--source D:\audio\pop.wav` validates a local override.

Openverse cues are retained in the command result as a separate `openverse_sfx.py add`
command. Windows `export` defaults to Jianying's native ExportService, matching the macOS
command's native-rendering behavior. `export --backend windows-ffmpeg` explicitly
selects FFmpeg and can render the preview from a verified native draft build.
For a renderer-only snapshot, use `render-build`, `render-verify-build`, and
`render-export` as described in [Windows FFmpeg export](windows-ffmpeg.md).

Compound clips can be inspected, nested edits built, and subdraft sidecars
round-tripped in an offline edit build. Compound `edit publish` is enabled only
for the pinned Windows 11.6.0.14552 profile, which passed native save, full
application exit, cold reopen, child-timeline inspection and a second save/readback
on one 6-second three-track fixture. This does not establish broad operation,
media, or release coverage. Other profiles retain the registration gate. A
separate UI-export acceptance path works for registered flattened, native
multi-track, and non-compound edit builds:

```powershell
python skills\juxing-jianying-edit\scripts\headless_draft.py ui-export plan --build D:\jianying-headless\work\windows-build --out D:\jianying-headless\work\windows-ui-export
```

Open the registered draft in Jianying, export MP4 at original resolution and
the planned frame rate into the new job directory, then run:

```powershell
python skills\juxing-jianying-edit\scripts\headless_draft.py ui-export verify --job D:\jianying-headless\work\windows-ui-export
```

The verifier checks that the live draft still matches its build, validates the
MP4 container, canvas, frame rate, frame count, H.264/AAC streams and full
decode, then reports the draft files changed by Jianying. This is a separate
evidence tier from the FFmpeg renderer and does not verify visual or listening
quality. A real Windows 11.6 acceptance passed on the three-track fixture at
540x960 / 30 fps: 180/180 frames, H.264/AAC, full decode. Close the editor's
finished dialog without sharing or publishing. Evidence is retained under
`work/windows-full-port-acceptance-ui-export/`.

## Native Headless Export

Windows can export a verified native draft or private edit-copy build through
Jianying's local ExportService without opening the editor UI:

```powershell
python skills\juxing-jianying-edit\scripts\headless_draft.py export `
  --build D:\jianying-headless\work\windows-build `
  --out D:\jianying-headless\work\windows-native-export
```

This is the default Windows `export` backend. To render the verified FFmpeg
preview instead, pass `--backend windows-ffmpeg`; `render-export` is the
renderer-only snapshot command.

The input must be a `jy14-windows-native-draft/v1` or
`jy14-windows-edit-build/v1` build that passes its complete source, runtime,
and package verification. The exporter stages the entire verified draft into
the new job directory, rebinds ordinary, embedded rich-text, and nested
compound paths to that copy, then invokes `ProjectClient::init`,
`DraftService::draftInit`, `restoreDraft`, and `ExportClient::exportStart`.
The live draft tree remains unchanged. FFmpeg is used only for the final full
decode check.

The adapter is deliberately pinned to Jianying Pro 11.6.0.14552, including the
reviewed `JianyingPro.exe`, `videoeditor.dll`, and `lyra_cli_client.dll` hashes;
other app versions fail closed. It compiles with MSVC x64 on the host. The
one-export helper is isolated in its own process because normal native engine
shutdown can hang after a completed export; it exits after the MP4 is stable,
then the Python runner checks dimensions, frame rate, exact aligned frame
count, H.264/AAC streams, duration, full decode, and unchanged build hashes.
The callback status is retained as evidence, not used as the sole completion
signal. `--backend windows-ffmpeg` remains available for render-only builds and
approximate previews; it is not Jianying-native rendering.

Fresh Windows 11.6 builds passed native headless export at 540x960, 30 fps,
with full H.264/AAC decode:

| Fixture | Duration | Frames | Native structure exercised |
| --- | ---: | ---: | --- |
| New multi-track build | 2 s | 60/60 | Video with source audio and editable text |
| Compound edit-copy | 6 s | 180/180 | Nested compound, child video/audio/text, sidecars |
| Dissolve | 4 s | 120/120 | Captured native transition |
| Native filter | 4 s | 120/120 | `超清自然` with intensity |
| Text effect | 4 s | 120/120 | `综艺-裂缝花字` rich-text binding |
| Six masks | 6 s | 180/180 | Circle, rectangle, line, mirror, star, heart |
| Video effect | 4 s | 120/120 | `摇摆` with speed/range parameters |

These are bounded fixture results, not a claim that every Jianying resource,
project, or release has been exercised. Export tests verify container,
streams, timing, frame count, decode, and source immutability; they do not
establish pixel-by-pixel visual parity or subjective audio quality.

## Reference Project

The referenced repository was checked at commit
`5404784c4d4826db18b400401980a0bedd72c45d`. Its README describes Windows
draft construction, but its checked-in scheduler imports `engine.platform_win`
and `engine.builder_win`, which are absent from that commit; it contains no
native ExportService adapter. Its Windows path/draft workflow was useful for
comparison, while this project's hash-pinned 11.6 evidence supplies the native
export ABI and acceptance boundary.

## Verification

```powershell
python tools\check_package.py
python -m unittest discover -s tests -v
python -m unittest engine.test_windows_ffmpeg -v
```

Package and unit checks cover portable logic. A release profile still requires
opening a generated draft in the matching Jianying build, saving it, fully
exiting, and passing `verify-live` after that cold reopen.
