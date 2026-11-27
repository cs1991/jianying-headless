# Windows Ghidra Setup Record

Date: 2026-11-04

## Installed engine

- Ghidra: 12.1.4 (`Ghidra_12.1.4_build`)
- Official asset: `ghidra_12.1.4_PUBLIC_20260921.zip`
- Official SHA-256: `ddac49f903da9d5bac833e5cc79395098b9c33cfd3279be5f31bd00387d2d4db`
- Local install: `work/analysis-engines/ghidra_12.1.4/ghidra_12.1.4_PUBLIC`
- Java: local JDK 21.0.12 at `<LOCAL_JDK_PATH>`
- REA CLI: `rea-agents@6.4.0`, invoked through `npx`

`rea doctor --provider ghidra` reported Ghidra 12.1.4, Windows x64, the
headless analyzer, the native decompiler, and the JDK as healthy when supplied
with process-local `GHIDRA_INSTALL_DIR` and `JAVA_HOME` values. No system-wide
Java or PATH setting was changed.

## Target and analysis result

- Target: Jianying Pro 11.6.0.14552 `videoeditor.dll`
- File size: 72,547,608 bytes
- SHA-256 expected by the project's Windows runtime profile:
  `8cfcbb612ccd946df974428977b1902736c1de0ae561e20c26cbd4ea86099cb1`
- Provider setup: `rea doctor --provider ghidra` passes with process-local Ghidra/JDK
  environment values.
- PE static inventory: `pefile` confirms an x86-64 PE with 6 sections and 13,711
  export entries. Named candidates include `CreateVECreateHelper` at RVA
  `0x0162f790` and `IDraftExport` constructor/destructor symbols. Imports include
  media SDK and DraftStore symbols. These names are candidate leads only; they do
  not establish function signatures, ownership, object layout, or an export ABI.
- REA operations: both `rea analyze <videoeditor.dll> --provider ghidra` and
  `rea function <videoeditor.dll> 0x0162f790 --provider ghidra` exceeded the
  provider's 330,000 ms request limit.
- 2026-11-06 CLI recheck: the local Ghidra 12.1.4 install was selected with a
  process-scoped `GHIDRA_INSTALL_DIR`; `rea analyze <videoeditor.dll>
  --provider ghidra` again timed out at 330,000 ms in `list_documents`. The
  output file contains only the timeout diagnostic, not function Evidence.
- After that timeout, the user-requested Codex registration was applied with
  `rea setup --client codex --yes`. The tool preserved unrelated configuration,
  wrote a backup to `<USER_PROFILE>\.codex\config.toml.rea.backup`,
  and registered REA 6.4.0 with the Ghidra/JDK environment shown above. A scoped
  `rea doctor --client codex --provider ghidra --skill` check reports `healthy`.
  The active Codex process must restart before its MCP tool list can refresh.
  Existing focused Ghidra projects and previously retained REA dossiers remain
  the analysis sources for this pass.
- Direct Ghidra result: read-only headless scripts enumerated and decompiled
  focused exports, factories, vtable methods and helpers. Reports are retained in
  ignored local files `work/windows-ghidra/export-symbols-focused.txt` and
  `work/windows-ghidra/export-flow-focused.txt`; scripts are
  `work/windows-ghidra/InspectExportSymbols.java` and
  `work/windows-ghidra/InspectDraftExportFlow.java`.

### Function-level findings

- `?create@IDraftExport@lvve@@SAPEAV12@XZ` at RVA `0x0150F3C0` allocates
  `0x30` bytes and calls the `IDraftExport` constructor at RVA `0x0150E0A0`.
  This establishes a class factory shape, not a complete export workflow.
- The constructor installs a vtable at VA `0x1831FE578`, initializes shared SDK
  utility/create-helper references, and creates a `0xC30`-byte internal object.
  The vtable has a deleting destructor followed by two unnamed methods at
  `0x18150EE90` and `0x18150EAD0`. Their xrefs inside `videoeditor.dll` are the
  vtable data entries; no direct code callers were recovered in this module.
- The first unnamed method reads a large export configuration at several offsets,
  builds a video export request from a duration, destination path and callbacks,
  then enters a shared asynchronous helper. The second builds a separate request
  containing audio-format fields (including the literal `0xAC44`) and uses the
  same helper. These are consistent with separate export request paths, but exact
  method names, parameter types, field layout and callback ownership remain
  unknown.
- The shared state lookup uses the object stored at `IDraftExport + 0x8`, queries
  sequence/player state through virtual methods, and stores the string
  `SubExportEditor`. The constructor's SDK references and this lookup establish
  runtime-state dependencies; the factory alone is not a complete standalone
  export call.
- A bounded binary-string search finds `IDraftExport` names in `videoeditor.dll`
  and `VECreator.dll`. The factory-name string in `VECreator.dll` is inside its
  `.vmp2` section; this pass did not recover the host-side caller sequence or
  validate a call through the interface. The DLL's PE sections total about
  272 MB, so no whole-module auto-analysis result is claimed.
- `?export_start@NewVEWrapper@lvve@@...` at RVA `0x01629740` is a member
  function with a path-like string, `ExportConfig`, and callbacks. The body first
  stops a player object at `this + 0x5C0`, obtains sequence state through the
  object at `this + 0x118`, then invokes helper logic using state at `this +
  0x610`. It is therefore not a standalone path-to-MP4 entry point.
- `?export_cancel@NewVEWrapper@lvve@@QEAAXXZ` at RVA `0x01629730` also reads
  state at `this + 0x610`, then performs cancellation and lock/state cleanup.
- `?multi_export_start@NewVEWrapper@lvve@@...` at RVA `0x0162A6C0` accepts
  vectors of paths and `ExportConfig` plus callbacks, and operates on the same
  wrapper family.
- The selected decompilations completed. Ghidra's recovered pseudocode uses
  unresolved helper names and incomplete C++ types; it does not reveal the
  `ExportConfig` layout, wrapper construction/initialization sequence, callback
  ownership/lifetime, or required player/sequence setup.

These results are static analysis. No native-export call has been made, no output
was produced through these functions, and no guessed object offsets or ABI were
added to the runtime. Windows UI export and FFmpeg export remain separate paths;
neither is evidence that the native headless export ABI is ready.

### Isolated engine session runtime probe

On 2026-11-05, the local ignored probe `work/windows-ghidra/WindowsSessionProbe.exe`
loaded the exact pinned DLL in a separate process and called `Server::instance`,
`startup(nullptr)`, `openSession(nullptr, "jy-headless-windows-session-probe")`,
`getSession(sid)`, and `Session::getVeWrapper()`. It then closed the session,
shut down the server and unloaded the DLL. The run returned
`WINDOWS_SESSION_PROBE_OK sid=1`; logs showed `startup complete`,
`openSession sid=1`, and `getVeWrapper complete`.

This is runtime evidence for server/session/wrapper lifecycle only. The null
configuration did not open or save a project, call `prepareExportResources`,
invoke an export entry point, render media, or produce an output file. It does
not close the native exporter investigation and does not establish a usable
production ABI. The probe source and executable remain ignored local artifacts;
they are not part of the shipped package.

## 2026-11-05: CLI export-call-site follow-up

Ghidra 12.1.4 analyzed the pinned installation's `lyra_cli_client.dll`
(11,105,816 bytes, SHA-256
`baab55170cddea6e2ba9ab0a410c9786a43967ee7b1e158d1a8d8313128df092`) and
`lyra-cli.exe` (13,462,040 bytes, SHA-256
`e2b494fd543afaee5188a860bf47b285cf6494042bb7dc4c32d7cf2e728aabf4e`). The
selected caller pseudocode is retained in the ignored local artifact
`work/windows-ghidra/lyra-client-calls.txt`; the earlier CLI initialization
report is `work/windows-ghidra/lyra-cli-calls.txt`.

- `lyra_cli_client.dll` imports the exact C++ entry points from `videoeditor.dll`:
  `ExportClient::exportStart(shared_ptr<ExportStartReqStruct>, callback, bool, int)`,
  `exportAudioStart(shared_ptr<ExportAudioStartReqStruct>, callback, bool, int)`,
  and `exportCancel(shared_ptr<ExportCancelReqStruct>, callback, bool, int)`.
- Its decompiled callers include `ExportDraft`, `ExportImageDraft`, and
  `ExportAudioDraft`. Each builds an export request and callback, invokes the
  corresponding entry point with a session identifier, then observes completion
  and may cancel on timeout or failure.
- Separately, `lyra-cli.exe`'s `InitEngine` builds a `VEAdapterConfig`, calls
  `Server::openSession(..., "lyra-cli")`, initializes clients, and can call
  `ExportClient::prepareExportResources` with a 300-second wait. Static evidence
  does not yet establish how this executable's session is connected to the
  `lyra_cli_client.dll` callers above.
- Running `lyra-cli.exe --help` from PowerShell both with the editor closed and
  with Jianying's UI process open returned JSON error code `-100015`,
  `unauthorized host process`. This is an observed command result, not proof of
  which host condition failed or a reason to synthesize a process context.

This narrows the investigation but does not close native export. The request
structure layouts, supported host/client relationship, export callback result
schema, and end-to-end output remain unverified. No Windows native-export code
or ABI guess was added as a result of this follow-up.

### Pinned-runtime import/export compatibility check

A first comparison used `pefile`'s parsed export-symbol list, which stopped at
13,711 entries even though the PE export directory declares 32,996 names. That
truncated result incorrectly reported hundreds of missing imports. The check
was corrected to walk the complete `AddressOfNames` and ordinal tables from
the raw PE directory, against the exact DLL hash recorded above:

- `lyra_cli_client.dll`: all 144 named imports from `videoeditor.dll` resolve
  against the 32,996-name export table.
- `lyra-cli.exe`: all 236 named imports from `videoeditor.dll` resolve against
  the same table.
- The exact `ExportClient::exportStart`, `exportAudioStart`, `exportCancel`,
  `prepareExportResources`, and `Server::openSession` names used by those
  clients are present. Ghidra also locates the current DLL implementations at
  `0x181779650`, `0x181778850`, `0x181778a50`, `0x181779a50`, and
  `0x1819c71e0`, respectively (image base `0x180000000`).

This corrects the earlier compatibility conclusion: the pinned DLL and both
CLI components have matching named import/export surfaces. `lyra-cli.exe
--help` still returned error `-100015` (`unauthorized host process`) with the
editor both closed and open. The error path is reached when the CLI's startup
check returns a failed host result. The check queries the current process's
parent, walks up to eight ancestors, and returns `trusted_parent_process`,
`trusted_parent_process_not_found`, or `parent_process_unavailable`; the
observed shell launch did not pass the check. The exact trusted-host identity
and its supported launch flow remain unverified. This is an observed runtime
failure corroborated by static control flow, not an export ABI test.

### Partial `ExportStartReqStruct` layout evidence

Ghidra follow-up on `lyra_cli_client.dll` recovered the allocation and writes
performed by the CLI's `ExportDraft` caller. `FUN_1804b9050` allocates `0x478`
bytes for an MSVC shared allocation, places the request object at allocation
offset `0x10`, and initializes its vtable. The observed request object extent is
`0x468` bytes. Its base request fields are initialized as `ExportService`,
`exportStart`, `tid = -1`, `async = false`, and `flags = 0`. The caller writes an
output-path string at request offset `0x58`, copies an `ExportConfig` object at
`0x78`, writes the string `lyra_cli_draft_export` at `0x440`, and copies a
32-bit value at `0x460`.

The exported C++ symbol for `ExportClient::exportStart` accepts a
`shared_ptr<ExportStartReqStruct>`, a callback receiving
`shared_ptr<RespStruct>`, a boolean, and an integer. These observations recover
part of the caller-side structure, not the nested `ExportConfig` field schema,
ownership contract, session relationship, callback result semantics, or a
supported callable ABI. The object has not been instantiated from this project,
passed to the editor engine, or used to produce an MP4. Do not add a Windows
native-export adapter from these offsets alone.

### Static dispatch and callback follow-up

The retained REA dossiers map to three distinct callers: video `ExportDraft` is
`ev_128d2137f30acb8ac6893148c633f7ec4c81c6ff8b70459f8f066bce709d84c6`
(`0x1804ca690`), image `ExportImageDraft` is
`ev_4f1ad1551c6f3a155a43c2cfe85a96b42f266f80d399a9df9536cde8db2e83b2`
(`0x1804cbbf0`), and audio `ExportAudioDraft` is
`ev_9559586f1e4533e2eed6c430337ba98ed59b32ffb49a6a56ece655726f12c398`
(`0x1804c94e0`). This corrects the earlier label that assigned the image
function address to video export. The audio dossier's native value-flow is
truncated at 3,000 operations and is not used as a complete field map.

- Video and image callers construct the same `0x468`-byte request shape: base strings `ExportService` and `exportStart`, `tid = -1`, `async = false`, `flags = 0`, output path at `+0x58`, the `0x3c8`-byte `ExportConfig` at `+0x78`, a command label at `+0x440`, and a 32-bit value at `+0x460`. The labels observed are `lyra_cli_draft_export` and `lyra_cli_draft_export_image`. The audio caller constructs `ExportAudioStartReqStruct`, places its path and config in the corresponding slots, uses `exportAudioStart`, and labels it `lyra_cli_draft_export_audio`.
- The `ExportClient::exportStart` wrapper at `videoeditor.dll` VA `0x181779650` obtains `Server::instance()` and dispatches through `invokeAsync` when its boolean is true or `invokeSync` when false. The same pattern is present in `prepareExportResources`. The CLI caller passes `true`; its final integer is forwarded to the Server call. `FUN_1803c4890` forwards its `*param_2` argument to `ExportDraft`, and `ExportDraft` passes that integer unchanged to `exportStart` and `exportCancel`. This is consistent with the session id returned by `Server::openSession`, but the cross-DLL caller/session handoff has not been observed dynamically.
- Video and image wait through `FUN_1804b9560`; audio uses `FUN_1804b9330`. Their timeout paths can submit `exportCancel` with the same session integer and async mode. CLI `InitEngine` calls `prepareExportResources` with async enabled and waits up to 300 seconds; its observed failure branch logs and continues initialization. These are static call-flow facts, not evidence that preparation or export succeeds for a project.
- REA projected the `ExportConfig` constructor dossier `ev_2b4cfd7cb4057000bbd2f8dcfdbb7b4bf5fe208401c9386ce3f47e42fdea5ab4` as view `ev_ac867e727c093c1013bb511359db190b43976f7b25dfeb0d55ac04aad17a0a38`. It confirms default initialization across the `0x3c8` bytes, including strings/containers and numeric literals, but supplies no semantic member names. A fresh REA request for the config copy routine `0x1804bd850` timed out at the 330-second provider limit; the existing read-only Ghidra report shows a deep C++ copy, not a named schema.

### Callback result follow-up

A focused read of the saved `LyraClientAnalysis` Ghidra project resolved the
three `std::function<void(shared_ptr<lyra::RespStruct>)>` callback vtables and
their dispatch bodies. The script and reports are local, ignored analysis
artifacts: `work/windows-ghidra/InspectExportCallback.java`,
`export-callback-xrefs-20261105.txt`, and
`export-callback-functions-20261105.txt`. They do not modify the input DLL.

- Video callback vtable `0x18090a6b0` dispatches through `FUN_1804de870` to
  `FUN_1804beaf0`; image vtable `0x18090a720` dispatches through
  `FUN_1804de760` to `FUN_1804be6e0`. Both bodies dynamically cast the base
  response to `ExportStartRespStruct`.
- For video and image, response `+0x108` is a status discriminator: `0` updates
  progress from a double at `+0x50` (rounded and clamped to 0..100); `2` copies
  a message string at `+0x70` with size/capacity at `+0x80/+0x88`; `4` emits an
  extended event containing `sub_type`, `progress`, and an additional structured
  value; `1` is completion. Completion copies fields at `+0x58`, `+0x68`,
  `+0xd8`, and `+0xe0`, updates final progress, marks the wait state complete,
  and signals its condition variable. A null typed response records
  `exportStart returned null response` and marks an error.
- Audio callback vtable `0x18090a6e8` dispatches through `FUN_1804de6e0` to
  `FUN_1804be050`, which casts to `ExportAudioStartRespStruct`. Audio uses
  boolean response flags at `+0x108` (progress), `+0x10a` (message), and
  `+0x109` (completion), with progress at `+0x50`, message storage at
  `+0x70/+0x80/+0x88`, and completion/result fields at `+0x58`, `+0x68`,
  `+0xd8`, and `+0xe0`. Its wait state signals at context offset `+0xf0`;
  video/image signal at `+0x138`.
- These observations partially recover the result contract. Exact member names
  for opaque fields, all status meanings, error ownership, the complete callback
  capture lifetime across DLL dispatch, and `ExportConfig` semantics remain
  unresolved. The REA CLI request for `0x1804beaf0` also exceeded the provider
  limit and returned no retained Evidence; the narrow function pseudocode above
  comes from the saved Ghidra project rather than a new REA dossier.

No export request was passed into the engine and no media output was produced.
The callback work narrows the ABI gap but does not close Windows native
headless export: config semantics, resource-preparation request/response,
supported CLI host/session initialization, and end-to-end output verification
remain open. No desktop interaction was performed in this pass.

### Static resource-preparation callback follow-up

On 2026-11-05, read-only scripts inspected the existing `LyraCliAnalysis` and
`VideoeditorFull` Ghidra projects. Reports and scripts are local ignored
artifacts under `work/windows-ghidra/`: `prepare-resources-refs.txt`,
`prepare-resources-callback.txt`, `prepare-resources-lambda-body.txt`,
`prepare-resources-result-sync.txt`, `prepare-resources-entry-conversion.txt`,
`prepare-resources-success-helper.txt`, `prepare-resources-functions.txt`, and
`videoeditor-resource-functions.txt`. These are direct Ghidra observations,
not runtime evidence or retained REA Evidence dossiers. A focused REA CLI
`function` request for `0x14090e6c0` on `lyra-cli.exe` also ended with
`provider_timeout` at 330,000 ms; it produced no retained Evidence. The REA
Ghidra provider health check passed, so the timeout is recorded as a per-request
analysis limit rather than an engine setup failure.

- `FUN_140910150` in `lyra-cli.exe` constructs a `PrepareExportResourcesReqStruct`
  in a `0x98`-byte shared allocation; the request object begins at allocation
  offset `0x10` and occupies `0x88` bytes. It initializes the base request
  strings as `ExportService` and `prepareExportResources`, sets the observed
  integer at request offset `0x48` to `-1`, the byte at `0x5c` to `false`, and
  the integer at `0x50` to `0`. It copies a string from its first argument to
  request offset `0x68` (the allocation-relative destination is `+0x78`); the
  source object's semantic type and that field's declared name are unresolved.
- `InitEngine` calls the helper after opening a Server session. The call passes
  async mode `true` and the session id returned by `Server::openSession`; the
  helper waits up to 300 seconds. If its result reports failure, `InitEngine`
  logs `prepare export resources failed, continue export` and continues its
  later initialization/export path. This is a CLI static call-flow fact, not a
  claim that resource preparation succeeded for a real project.
- The request's callback object uses the lambda vtable at `0x140b5f068`.
  Vtable slot `+0x10` reaches the lambda body at `0x14090e6c0` through
  `FUN_1409113f0`; slot `+0x20` is its deleting destructor. The body casts the
  generic response to `PrepareExportResourcesRespStruct`. A null response is
  converted to `prepareExportResources returned null response`. Response
  offset `+0x50` is observed as a status discriminator: `0` takes the resource
  processing path; `1` reads an optional message flag at `+0x54` and a string
  beginning at `+0x58`, synthesizing `prepareExportResources failed` when no
  message is present. Other status values are not mapped by this pass.
- On status `0`, the callback reads a source resource vector beginning at
  response offset `+0x88`, with entries of stride `0x58`, and rebuilds another
  vector beginning at `+0xa0` with entries of stride `0x68`. Each source entry
  is converted by `FUN_14090f230`; an empty string field at entry offset `+0x10`
  produces `resource_id is empty`. The converter reads an integer at `+0x20`,
  a string-like field at `+0x28`, and additional integer fields around
  `+0x48..+0x50` to form `MaterialDownloadArgs`. These offsets are observed;
  names beyond the decompiler's recovered `resource_id` are not established.
- `FUN_14090f230` calls `ResourceCliEntry::resourceDownload` through the import
  slot at `0x140a6aff8`, validates the returned path, normalizes `/` to `\\`,
  and reports `download result path is empty or invalid` on an empty result.
  The precise downloader implementation, remote/cache behavior, ownership of
  the resulting paths, and its relationship to the export callback's result
  remain unresolved. `FUN_14090f0c0` separately performs mutex-protected
  `ResourcePrepareResult` promise completion for the null/error paths.
- Searching the existing `videoeditor.dll` Ghidra project found the exported
  `ExportClient::prepareExportResources` dispatch wrapper, but no named
  function containing the resource preparation implementation. The service
  handler and response producer therefore remain unlocated.

This narrows resource preparation but still does not establish the complete
response schema, resource identities for arbitrary effects, nested export
configuration semantics, the supported host launch contract, or a usable
headless native export call. The saved reports are decompiler output and
address-level observations; no media was rendered and no export result was
observed.

### REA `MaterialDownloadArgs` follow-up (2026-11-06)

REA 6.4.0 with the Ghidra 12.1.4 provider analyzed the pinned
`resourcecli.dll` (SHA-256
`0a8001dba409b881cdd1ab583abafb8c6cda77c97fa59568baf6673921762fac`). A
literal procedure search for `MaterialDownloadArgs` returned Evidence
`ev_44343becf5f3b50889a3b4bdc95c9cf24e4fbb8ac5d32f8a6bc239c8aeba35c2` with
three constructor overloads at `0x18003f830`, `0x18003f990`, and
`0x18003fa20`, plus a destructor and two assignment overloads.

- Function Evidence `ev_00a74d79a4bc3b69680168f5452a293f67260abbe7fcdeef6055ee5466602861`
  identifies `0x18003f830` as the move constructor. It transfers six
  MSVC-string-shaped fields at offsets `+0x00`, `+0x20`, `+0x48`, `+0x68`,
  `+0x88`, and `+0xa8`, and a 32-bit field at `+0x40`; moved-from string
  storage is reset.
- Function Evidence `ev_417dfe8331bfdc55beb2af43700c2300e3fcd30106a24fa71577652c36a71f96`
  identifies `0x18003fa20` as the default constructor. It initializes the
  `+0x40` field to `0`, leaves the strings empty except for the string at
  `+0x88`, whose default value is the two-byte text `md`.
- These constructor bodies support the field offsets used by the
  `lyra-cli.exe` resource converter. They do not establish business names for
  the other fields; the converter's `panel=complex_video_mask` write is an
  observed call-site value, not a general field definition. The overload at
  `0x18003f990` has not been classified in this pass.

The REA request for the large downloader core `0x1800cfc10` still exceeded the
provider's 330-second limit. Its retained local `-noanalysis` Ghidra
decompilation shows an `online` branch and internal helper calls, while the
constructor dossiers establish only object layout/defaults. Cache-hit rules,
network behavior, path ownership, and arbitrary resource resolution remain
unresolved. No native download or export call was made, and no desktop action
was performed in this static-analysis pass.

### Read-only draft persistence follow-up (2026-11-06)

The existing Ghidra 12.1.4 project for the pinned `videoeditor.dll` was opened
with `-readOnly -noanalysis`; a focused script inspected the draft-store path.
This report is direct Ghidra output rather than a new REA Evidence dossier:
`work/windows-ghidra/InspectDraftPersistence.java` and
`work/windows-ghidra/draft-persistence-focus-20261106-r3.txt`. No application
process or draft file was modified by this static pass.

- At image base `0x180000000`, `DraftStoreManager::LoadDrafts`
  (`0x1812ddf20`) calls `LoadRootDrafts` (`0x1812de0c0`); the latter reads root
  metadata through `DraftStoreManager::readFromMetaInfo` (`0x1812ebde0`) and
  reloads when its saved root/path state differs. This is the home-index/root
  metadata path, not by itself proof that an editable project timeline opened.
- `DraftStore::readDraftJson` (`0x1812c51d0`) calls the synchronous reader and
  then passes path-like fields in its result through
  `pathRestoreForLoad` (`0x1812c4300`). The latter takes the store mutex,
  normalizes `/` to `\\`, and contains an extended Windows path-prefix branch
  using `\\?\\`. Exact semantics for every path field were not recovered.
- `DraftStore::readRawDraftFile` (`0x1812c9250`) obtains a `DraftIO` object and
  invokes its read virtual method. `DraftIO::createIO` (`0x181267b80`) dispatches
  through the configured factory. The project also contains `createCipherV1`
  and `createPlain`, but this pass did not resolve the runtime factory choice or
  prove cipher behavior for each file class.
- Separately, `DraftUtil::load_draft` (`0x1813110c0`) constructs `DraftIO`,
  reads a string through a virtual method, calls `parse_json`
  (`0x181312120`), and converts it to `PersistentDraft` via
  `convert_to_persistent_draft` (`0x18130ffe0`). This corroborates a persisted
  model deserialization path; it does not establish the complete native editor
  timeline-open call chain.

The observations match the repository's existing Windows path/profile and
readback boundaries; they do not supply a new callable ABI, so no runtime code
was changed from these offsets. The synchronous reader implementation, the
transition from persisted model to live `Draft`, resource preparation for all
asset classes, and the Windows native headless export result remain open.
