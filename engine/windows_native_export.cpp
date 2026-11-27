#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <iterator>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace lvve {
struct Draft;
struct PersistentDraft;
struct VEGlobalConfig;
namespace adapter { struct VEAdapterConfig; }
class Deserializer {
 public:
  static std::shared_ptr<PersistentDraft> deserialize_persistent_draft(const std::string&);
};
std::shared_ptr<Draft> GetDraftFromJson(const std::string&);
}

namespace lyra {
struct RespStruct {
  virtual ~RespStruct() = default;
  std::string service;
  std::string api;
  long tid = -1;
  int code = 0;
};

struct InitRespStruct;

struct ReqStruct {
  virtual ~ReqStruct() = default;
  std::string service;
  std::string api;
  long tid = -1;
  bool async = false;
  int flags = 0;
};

struct InitReqStruct : ReqStruct {
  std::string project_id;
  int main_config = -1;
  bool render_track = true;
  bool mixed_track = false;
  bool float_render = false;
  bool reserved = false;
  std::string timeline_name;
  std::shared_ptr<lvve::PersistentDraft> draft;

  InitReqStruct() {
    service = "ProjectService";
    api = "init";
  }
};

struct DraftInitReqStruct : ReqStruct {
  int input_kind = 2;
  std::string json;
  std::shared_ptr<lvve::Draft> draft;
  bool option_a = false;
  bool option_b = true;

  DraftInitReqStruct() {
    service = "DraftService";
    api = "draftInit";
  }
};

class Server {};
}

namespace {
using Instance = lyra::Server*(__fastcall*)();
using Startup = void(__fastcall*)(lyra::Server*, const lvve::VEGlobalConfig*);
using OpenSession = int(__fastcall*)(lyra::Server*, const lvve::adapter::VEAdapterConfig*,
                                     const std::string&);
using Invoke = void(__fastcall*)(lyra::Server*, std::shared_ptr<lyra::RespStruct>*,
                                 const std::shared_ptr<lyra::ReqStruct>*, int);
using ProjectInit = void(__fastcall*)(std::shared_ptr<lyra::InitRespStruct>*,
                                      const std::shared_ptr<lyra::InitReqStruct>*, int);
using GetDraft = void(__fastcall*)(std::shared_ptr<lvve::Draft>*, const std::string*);
using DeserializePersistentDraft = void(__fastcall*)(
    std::shared_ptr<lvve::PersistentDraft>*, const std::string*);
using RestoreDraft = void(__fastcall*)(int, bool, int);
using ConstructExportRequest = std::shared_ptr<void>*(__fastcall*)(std::shared_ptr<void>*);
using ExportStart = void(__fastcall*)(std::shared_ptr<lyra::ReqStruct>,
                                      const std::function<void(std::shared_ptr<lyra::RespStruct>)>&,
                                      bool, int);

constexpr std::size_t kExportOutputOffset = 0x58;
constexpr std::size_t kExportConfigOffset = 0x78;
constexpr std::size_t kExportReasonOffset = 0x440;

template <typename Function>
Function resolve(HMODULE module, const char* name) {
  auto* address = GetProcAddress(module, name);
  if (!address) throw std::runtime_error(std::string("missing export: ") + name);
  return reinterpret_cast<Function>(address);
}

void require(bool condition, const char* message) {
  if (!condition) throw std::runtime_error(message);
}

int response_code(const void* response) {
  int value = -999;
  if (response) std::memcpy(&value, static_cast<const char*>(response) + 0x4c, sizeof(value));
  return value;
}

int response_tid(const void* response) {
  int value = -1;
  if (response) std::memcpy(&value, static_cast<const char*>(response) + 0x48, sizeof(value));
  return value;
}

struct CallbackState {
  std::mutex mutex;
  std::condition_variable changed;
  int calls = 0;
  int code = -999;
  int tid = -1;
};

struct ExportCallState {
  std::mutex mutex;
  std::condition_variable changed;
  bool returned = false;
  std::string error;
};

std::vector<DLL_DIRECTORY_COOKIE> add_search_directories(const std::filesystem::path& root) {
  std::vector<DLL_DIRECTORY_COOKIE> cookies;
  auto add = [&](const std::filesystem::path& path, bool required) {
    auto cookie = AddDllDirectory(path.c_str());
    if (cookie) cookies.push_back(cookie);
    else require(!required, "AddDllDirectory(application directory) failed");
  };
  add(root, true);
  for (const auto& entry : std::filesystem::recursive_directory_iterator(
           root, std::filesystem::directory_options::skip_permission_denied)) {
    if (entry.is_directory()) add(entry.path(), false);
  }
  return cookies;
}

}

int wmain(int argc, wchar_t** argv) {
  if (argc != 10) {
    std::wcerr << L"usage: windows_native_export VIDEOEDITOR_DLL LYRA_CLI_CLIENT_DLL "
                  L"TIMELINE_JSON OUTPUT_MP4 WIDTH HEIGHT FPS BITRATE TIMEOUT_SECONDS\n";
    return 64;
  }

  static_assert(sizeof(std::string) == 0x20);
  static_assert(sizeof(lyra::ReqStruct) == 0x58);
  static_assert(sizeof(lyra::InitReqStruct) == 0xb0);
  static_assert(sizeof(lyra::DraftInitReqStruct) == 0x98);

  HMODULE engine = nullptr;
  HMODULE client = nullptr;
  std::vector<DLL_DIRECTORY_COOKIE> cookies;
  int sid = -1;
  lyra::Server* server = nullptr;
  std::shared_ptr<CallbackState> callback_state = std::make_shared<CallbackState>();
  std::shared_ptr<void> native_export_request;

  try {
    const auto engine_path = std::filesystem::canonical(argv[1]);
    const auto client_path = std::filesystem::canonical(argv[2]);
    const auto timeline_path = std::filesystem::canonical(argv[3]);
    const auto output_path = std::filesystem::absolute(argv[4]);
    std::ofstream progress(output_path.parent_path() / "native-export-progress.log",
                           std::ios::out | std::ios::trunc);
    auto mark = [&progress](const std::string& value) {
      progress << value << '\n';
      progress.flush();
    };
    mark("paths-ready");
    const auto width = std::stoi(argv[5]);
    const auto height = std::stoi(argv[6]);
    const auto fps = std::stod(argv[7]);
    const auto bitrate = std::stoi(argv[8]);
    const auto timeout_seconds = std::stoi(argv[9]);
    require(timeout_seconds >= 5 && timeout_seconds <= 43200, "invalid timeout");
    require(width >= 16 && width <= 7680 && width % 2 == 0, "invalid canvas width");
    require(height >= 16 && height <= 7680 && height % 2 == 0, "invalid canvas height");
    require(fps >= 1.0 && fps <= 120.0, "invalid frame rate");
    require(bitrate >= 100000 && bitrate <= 200000000, "invalid bitrate");
    require(engine_path.parent_path() == client_path.parent_path(),
            "Jianying modules must share one application directory");
    require(!std::filesystem::exists(output_path), "output file already exists");
    std::filesystem::create_directories(output_path.parent_path());

    cookies = add_search_directories(engine_path.parent_path());
    std::wstring process_path = engine_path.parent_path().wstring() + L";";
    const DWORD old_length = GetEnvironmentVariableW(L"PATH", nullptr, 0);
    if (old_length > 1) {
      std::wstring old_path(old_length, L'\0');
      const DWORD written = GetEnvironmentVariableW(L"PATH", old_path.data(), old_length);
      if (written < old_length) {
        old_path.resize(written);
        process_path += old_path;
      }
    }
    require(SetEnvironmentVariableW(L"PATH", process_path.c_str()) != 0,
            "SetEnvironmentVariableW(PATH) failed");
    require(SetDllDirectoryW(engine_path.parent_path().c_str()) != 0,
            "SetDllDirectoryW(application directory) failed");
    engine = LoadLibraryExW(engine_path.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    require(engine != nullptr, "LoadLibraryExW(videoeditor.dll) failed");
    client = LoadLibraryExW(client_path.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    require(client != nullptr, "LoadLibraryExW(lyra_cli_client.dll) failed");
    mark("modules-loaded");

    std::ifstream input(timeline_path, std::ios::binary);
    const std::string timeline((std::istreambuf_iterator<char>(input)),
                               std::istreambuf_iterator<char>());
    require(!timeline.empty(), "timeline JSON is empty");

    const auto instance = resolve<Instance>(engine, "?instance@Server@lyra@@SAPEAU12@XZ");
    const auto startup = resolve<Startup>(engine,
        "?startup@Server@lyra@@QEAAXPEBUVEGlobalConfig@lvve@@@Z");
    const auto open_session = resolve<OpenSession>(engine,
        "?openSession@Server@lyra@@QEAAJPEBUVEAdapterConfig@adapter@lvve@@AEBV?$basic_string@DU?$char_traits@D@std@@V?$allocator@D@2@@std@@@Z");
    const auto invoke = resolve<Invoke>(engine,
        "?invoke@Server@lyra@@QEAA?AV?$shared_ptr@URespStruct@lyra@@@std@@V?$shared_ptr@UReqStruct@lyra@@@4@J@Z");
    const auto project_init = resolve<ProjectInit>(engine,
        "?init@ProjectClient@@SA?AV?$shared_ptr@UInitRespStruct@lyra@@@std@@V?$shared_ptr@UInitReqStruct@lyra@@@3@J@Z");
    const auto get_draft = resolve<GetDraft>(engine,
        "?GetDraftFromJson@lvve@@YA?AV?$shared_ptr@VDraft@lvve@@@std@@AEBV?$basic_string@DU?$char_traits@D@std@@V?$allocator@D@2@@3@@Z");
    const auto deserialize = resolve<DeserializePersistentDraft>(engine,
        "?deserialize_persistent_draft@Deserializer@lvve@@SA?AV?$shared_ptr@VPersistentDraft@lvve@@@std@@AEBV?$basic_string@DU?$char_traits@D@std@@V?$allocator@D@2@@4@@Z");
    constexpr std::uintptr_t kExportRequestConstructorRva = 0x4b9050;
    const auto construct_export_request = reinterpret_cast<ConstructExportRequest>(
        reinterpret_cast<std::uintptr_t>(client) + kExportRequestConstructorRva);
    const auto export_start = resolve<ExportStart>(engine,
        "?exportStart@ExportClient@@SAXV?$shared_ptr@UExportStartReqStruct@lyra@@@std@@AEBV?$function@$$A6AXV?$shared_ptr@URespStruct@lyra@@@std@@@Z@3@_NJ@Z");

    server = instance();
    require(server != nullptr, "Server::instance returned null");
    startup(server, nullptr);
    sid = open_session(server, nullptr, "jy-headless-native-export");
    require(sid >= 0, "Server::openSession returned an invalid session id");
    mark("session-opened");

    std::shared_ptr<lvve::PersistentDraft> persistent;
    deserialize(&persistent, &timeline);
    require(bool(persistent), "persistent draft decode failed");
    std::shared_ptr<lvve::Draft> runtime_draft;
    get_draft(&runtime_draft, &timeline);
    require(bool(runtime_draft), "runtime draft decode failed");

    auto project = std::make_shared<lyra::InitReqStruct>();
    project->project_id = "jy-headless-native-export-" + std::to_string(GetCurrentProcessId());
    project->timeline_name = project->project_id;
    project->draft = std::move(persistent);
    std::shared_ptr<lyra::InitRespStruct> initialized;
    project_init(&initialized, &project, sid);
    require(bool(initialized), "ProjectClient::init returned an empty response");
    const int timeline_id = response_tid(initialized.get());
    require(response_code(initialized.get()) == 0 && timeline_id >= 0,
            "ProjectClient::init failed");
    mark("project-initialized");

    auto binding = std::make_shared<lyra::DraftInitReqStruct>();
    binding->tid = timeline_id;
    binding->draft = std::move(runtime_draft);
    std::shared_ptr<lyra::ReqStruct> binding_request = binding;
    std::shared_ptr<lyra::RespStruct> bound;
    invoke(server, &bound, &binding_request, sid);
    require(bool(bound) && response_code(bound.get()) == 0,
            "DraftService::draftInit failed");
    mark("draft-bound");
    std::cerr << "TIMELINE_READY sid=" << sid << " tid=" << timeline_id << '\n';

    constexpr std::uintptr_t kRestoreDraftRva = 0x11fe250;
    const auto restore_draft = reinterpret_cast<RestoreDraft>(
        reinterpret_cast<std::uintptr_t>(engine) + kRestoreDraftRva);
    restore_draft(sid, true, timeline_id);
    mark("draft-restored");
    std::cerr << "RESTORE_DRAFT_SENT sid=" << sid << " tid=" << timeline_id << '\n';
    std::this_thread::sleep_for(std::chrono::seconds(5));

    require(construct_export_request(&native_export_request) == &native_export_request &&
                native_export_request,
            "ExportStartReqStruct constructor returned an empty shared_ptr");
    auto* object = static_cast<char*>(native_export_request.get());
    require(*reinterpret_cast<std::int32_t*>(object + 0x48) == -1,
            "ExportStartReqStruct constructor tid differs from the reviewed Windows default");
    auto* output = reinterpret_cast<std::string*>(object + kExportOutputOffset);
    *output = output_path.string();
    auto* reason = reinterpret_cast<std::string*>(object + kExportReasonOffset);
    *reason = "jy-headless-windows-native-export";
    *reinterpret_cast<std::int32_t*>(object + 0x460) = 0;
    auto* config = object + kExportConfigOffset;
    require(config + 0x3c8 == object + kExportReasonOffset,
            "ExportConfig layout differs from the captured Windows x64 profile");
    const std::int32_t export_width = width;
    const std::int32_t export_height = height;
    const std::int32_t export_bitrate = bitrate;
    const double export_fps = fps;
    std::memcpy(config + 0x47, &export_width, sizeof(export_width));
    std::memcpy(config + 0x4b, &export_height, sizeof(export_height));
    std::memcpy(config + 0x52, &export_fps, sizeof(export_fps));
    std::memcpy(config + 0x66, &export_bitrate, sizeof(export_bitrate));
    std::shared_ptr<lyra::ReqStruct> request(
        native_export_request, reinterpret_cast<lyra::ReqStruct*>(object));

    std::function<void(std::shared_ptr<lyra::RespStruct>)> callback =
        [callback_state](std::shared_ptr<lyra::RespStruct> response) {
          std::lock_guard<std::mutex> guard(callback_state->mutex);
          ++callback_state->calls;
          callback_state->code = response_code(response.get());
          callback_state->tid = response_tid(response.get());
          if (callback_state->calls == 1 || callback_state->calls % 1000 == 0) {
            std::cerr << "EXPORT_CALLBACK calls=" << callback_state->calls
                      << " tid=" << callback_state->tid
                      << " code=" << callback_state->code << '\n';
          }
          callback_state->changed.notify_all();
        };
    auto export_call = std::make_shared<ExportCallState>();
    std::thread([export_call, export_start, request, callback, sid]() {
      try {
        export_start(request, callback, true, sid);
      } catch (const std::exception& error) {
        std::lock_guard<std::mutex> guard(export_call->mutex);
        export_call->error = error.what();
      } catch (...) {
        std::lock_guard<std::mutex> guard(export_call->mutex);
        export_call->error = "unknown exception from ExportClient::exportStart";
      }
      {
        std::lock_guard<std::mutex> guard(export_call->mutex);
        export_call->returned = true;
      }
      export_call->changed.notify_all();
    }).detach();
    mark("export-start-dispatched");
    std::cerr << "EXPORT_START_DISPATCHED output=" << output_path.string() << '\n';

    const auto deadline = std::chrono::steady_clock::now() +
                          std::chrono::seconds(timeout_seconds);
    std::uintmax_t last_size = 0;
    int stable_samples = 0;
    int polls = 0;
    while (std::chrono::steady_clock::now() < deadline) {
      {
        std::unique_lock<std::mutex> lock(callback_state->mutex);
        callback_state->changed.wait_for(lock, std::chrono::milliseconds(400));
      }
      if (std::filesystem::is_regular_file(output_path)) {
        const auto size = std::filesystem::file_size(output_path);
        if (size > 0 && size == last_size) ++stable_samples;
        else stable_samples = 0;
        last_size = size;
        if (stable_samples >= 8) break;
      }
      if (++polls % 20 == 0) {
        mark("polls=" + std::to_string(polls) + " stable=" +
             std::to_string(stable_samples) + " bytes=" + std::to_string(last_size));
      }
      std::this_thread::sleep_for(std::chrono::milliseconds(350));
    }
    mark("output-stable=" + std::to_string(stable_samples));

    int callback_calls = 0;
    int callback_code = -999;
    {
      std::lock_guard<std::mutex> guard(callback_state->mutex);
      callback_calls = callback_state->calls;
      callback_code = callback_state->code;
    }
    require(std::filesystem::is_regular_file(output_path) &&
                std::filesystem::file_size(output_path) > 0 && stable_samples >= 8,
            "native export output did not become stable before timeout");
    bool export_call_returned = false;
    {
      std::unique_lock<std::mutex> lock(export_call->mutex);
      export_call->changed.wait_for(lock, std::chrono::seconds(2),
                                    [&]() { return export_call->returned; });
      if (!export_call->error.empty())
        throw std::runtime_error("ExportClient::exportStart failed: " + export_call->error);
      export_call_returned = export_call->returned;
    }
    mark("export-call-returned=" + std::to_string(export_call_returned));
    std::cout << "WINDOWS_NATIVE_EXPORT_OK sid=" << sid
              << " tid=" << timeline_id
              << " callbacks=" << callback_calls
              << " callback_code=" << callback_code
              << " export_call_returned=" << (export_call_returned ? 1 : 0)
              << " bytes=" << std::filesystem::file_size(output_path)
              << " output=" << output_path.string() << '\n';
    std::cout.flush();
    std::cerr.flush();
    mark("completion-record-written");
    if (!TerminateProcess(GetCurrentProcess(), 0)) return 1;
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "WINDOWS_NATIVE_EXPORT_FAILED: " << error.what() << '\n';
    std::cerr.flush();
    if (!TerminateProcess(GetCurrentProcess(), 1)) return 1;
    return 1;
  }
}
