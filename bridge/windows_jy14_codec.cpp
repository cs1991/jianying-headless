#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <io.h>

#include <cstdio>
#include <iostream>
#include <stdexcept>
#include <string>

namespace lvve {
class EncryptUtils {};
}

namespace {

constexpr std::size_t kMaxInputBytes = 256U * 1024U * 1024U;

template <typename Function>
Function Resolve(HMODULE module, const char* name) {
  auto* address = GetProcAddress(module, name);
  if (address == nullptr) {
    throw std::runtime_error(std::string("missing videoeditor export: ") + name);
  }
  return reinterpret_cast<Function>(address);
}

std::string ReadInput() {
  std::string input;
  char buffer[64U * 1024U];
  while (std::cin) {
    std::cin.read(buffer, sizeof(buffer));
    const auto size = static_cast<std::size_t>(std::cin.gcount());
    if (size > kMaxInputBytes - input.size()) {
      throw std::runtime_error("input exceeds 256 MiB");
    }
    input.append(buffer, size);
  }
  if (!std::cin.eof()) {
    throw std::runtime_error("failed reading input");
  }
  if (input.empty()) {
    throw std::runtime_error("input is empty");
  }
  return input;
}

void WriteOutput(HANDLE output_handle, const std::string& output) {
  if (output.empty()) {
    throw std::runtime_error("codec returned empty output");
  }
  std::size_t offset = 0;
  while (offset < output.size()) {
    const DWORD size = static_cast<DWORD>(
        (output.size() - offset) > MAXDWORD ? MAXDWORD : output.size() - offset);
    DWORD written = 0;
    if (!WriteFile(output_handle, output.data() + offset, size, &written, nullptr) ||
        written == 0) {
      throw std::runtime_error("failed writing output");
    }
    offset += written;
  }
}

std::wstring ResolveLibraryPath(const wchar_t* argument) {
  if (argument == nullptr || argument[0] == L'\0') {
    throw std::runtime_error("videoeditor.dll path is required");
  }
  const DWORD required = GetFullPathNameW(argument, 0, nullptr, nullptr);
  if (required == 0) {
    throw std::runtime_error("cannot resolve videoeditor.dll path");
  }
  std::wstring result(required, L'\0');
  const DWORD written = GetFullPathNameW(argument, required, result.data(), nullptr);
  if (written == 0 || written >= required) {
    throw std::runtime_error("cannot resolve videoeditor.dll path");
  }
  result.resize(written);
  return result;
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
  if (argc != 3 || (std::wstring(argv[1]) != L"decrypt" &&
                    std::wstring(argv[1]) != L"encrypt")) {
    std::cerr << "usage: windows_jy14_codec.exe decrypt|encrypt VIDEOEDITOR_DLL\n";
    return 64;
  }

  HMODULE module = nullptr;
  HANDLE output_handle = INVALID_HANDLE_VALUE;
  try {
    const HANDLE stdout_handle = GetStdHandle(STD_OUTPUT_HANDLE);
    if (stdout_handle == nullptr || stdout_handle == INVALID_HANDLE_VALUE ||
        !DuplicateHandle(GetCurrentProcess(), stdout_handle, GetCurrentProcess(),
                         &output_handle, 0, TRUE, DUPLICATE_SAME_ACCESS) ||
        _dup2(_fileno(stderr), _fileno(stdout)) != 0) {
      throw std::runtime_error("cannot separate codec output from library logs");
    }
    const std::wstring dll_path = ResolveLibraryPath(argv[2]);
    module = LoadLibraryExW(dll_path.c_str(), nullptr,
                            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR |
                                LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    if (module == nullptr) {
      throw std::runtime_error("LoadLibraryExW(videoeditor.dll) failed");
    }

    using Enable = void(__fastcall*)(lvve::EncryptUtils*, bool);
    using Decrypt = void(__fastcall*)(lvve::EncryptUtils*, std::string*,
                                      const std::string&, const std::string&,
                                      bool&);
    using Encrypt = void(__fastcall*)(lvve::EncryptUtils*, std::string*,
                                      const std::string&);
    const auto enable = Resolve<Enable>(module, "?enable@EncryptUtils@lvve@@QEAAX_N@Z");
    const auto decrypt = Resolve<Decrypt>(
        module,
        "?decrypt@EncryptUtils@lvve@@QEAA?AV?$basic_string@DU?$char_traits@D@std@@V?$allocator@D@2@@std@@AEBV34@0AEA_N@Z");
    const auto encrypt = Resolve<Encrypt>(
        module,
        "?encrypt@EncryptUtils@lvve@@QEAA?AV?$basic_string@DU?$char_traits@D@std@@V?$allocator@D@2@@std@@AEBV34@@Z");

    lvve::EncryptUtils codec{};
    enable(&codec, true);
    const std::string input = ReadInput();
    std::string output;
    if (std::wstring(argv[1]) == L"decrypt") {
      bool valid = false;
      decrypt(&codec, &output, input, "{}", valid);
      if (!valid) {
        throw std::runtime_error("videoeditor.dll rejected encrypted input");
      }
    } else {
      encrypt(&codec, &output, input);
    }
    WriteOutput(output_handle, output);
    CloseHandle(output_handle);
    FreeLibrary(module);
    return 0;
  } catch (const std::exception& error) {
    if (output_handle != INVALID_HANDLE_VALUE) {
      CloseHandle(output_handle);
    }
    if (module != nullptr) {
      FreeLibrary(module);
    }
    std::cerr << "windows_jy14_codec: " << error.what() << "\n";
    return 1;
  }
}
