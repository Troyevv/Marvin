#include <windows.h>
#include <Velopack.h>

#include <filesystem>
#include <fstream>
#include <string>

namespace {
// Before Python starts, use the same compact JSON emitted by language.save.
bool russian(const std::filesystem::path& data, const wchar_t* exe) {
    if (exe) {
        const auto current = data.parent_path() / L"MarvinApp" / L"current";
        const auto root = std::filesystem::path(exe).parent_path();
        const auto profile = (_wcsicmp(current.c_str(), root.c_str()) == 0
                              ? data / L"installed" : data) / L"user";
        std::ifstream file(profile / L"ui-language.json", std::ios::binary);
        if (file) {
            char bytes[1025]{};
            file.read(bytes, sizeof(bytes));
            std::string value(bytes, static_cast<size_t>(file.gcount()));
            const auto start = value.find_first_not_of(" \t\r\n", value.find(':') + 1);
            return start == std::string::npos || value.compare(start, 4, "\"en\"") != 0;
        }
        std::error_code error;
        if (std::filesystem::exists(profile / L"core.sqlite", error)) return true;
    }
    return PRIMARYLANGID(GetUserDefaultUILanguage()) == LANG_RUSSIAN;
}

int startup_error(const wchar_t* message, const wchar_t* translated, DWORD code,
                  const wchar_t* exe = nullptr) {
    bool ru = PRIMARYLANGID(GetUserDefaultUILanguage()) == LANG_RUSSIAN;
    wchar_t local_app_data[32768];
    const DWORD length = GetEnvironmentVariableW(
        L"LOCALAPPDATA", local_app_data, ARRAYSIZE(local_app_data));
    if (length && length < ARRAYSIZE(local_app_data)) {
        const auto dir = std::filesystem::path(local_app_data) / L"Marvin";
        std::error_code error;
        ru = russian(dir, exe);
        std::filesystem::create_directories(dir, error);
        std::ofstream log(dir / L"launcher.log", std::ios::app);
        log << "Marvin.exe: Windows error " << code << '\n';
    }
    const std::wstring detail = std::wstring(ru ? translated : message) + L" (" +
        std::to_wstring(code) + L")";
    MessageBoxW(nullptr, detail.c_str(), L"Marvin", MB_OK | MB_ICONERROR);
    return 1;
}
}

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR arguments, int) {
    vpkc_app_set_auto_apply_on_startup(false);
    vpkc_app_run(nullptr);
    wchar_t path[32768];
    const DWORD length = GetModuleFileNameW(nullptr, path, ARRAYSIZE(path));
    if (!length || length >= ARRAYSIZE(path)) {
        return startup_error(L"Cannot locate Marvin.exe",
                             L"\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043d\u0430\u0439\u0442\u0438 Marvin.exe", GetLastError());
    }
    const auto python = std::filesystem::path(path).parent_path() / L"python" / L"python.exe";
    std::wstring command = L"\"" + python.wstring() + L"\" -I -m marvin._windows_launcher";
    if (*arguments) {
        command += L" ";
        command += arguments;
    }

    STARTUPINFOW startup{};
    startup.cb = sizeof(startup);
    PROCESS_INFORMATION child{};
    if (!CreateProcessW(python.c_str(), command.data(), nullptr, nullptr, FALSE,
                        CREATE_NO_WINDOW, nullptr, nullptr, &startup, &child)) {
        return startup_error(L"Cannot start Marvin. Extract the entire ZIP archive",
                             L"\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u044c Marvin. \u0420\u0430\u0441\u043f\u0430\u043a\u0443\u0439\u0442\u0435 ZIP-\u0430\u0440\u0445\u0438\u0432 \u0446\u0435\u043b\u0438\u043a\u043e\u043c", GetLastError(), path);
    }
    CloseHandle(child.hThread);
    const DWORD wait = WaitForSingleObject(child.hProcess, INFINITE);
    DWORD result = 0;
    const BOOL exited = wait == WAIT_OBJECT_0 && GetExitCodeProcess(child.hProcess, &result);
    const DWORD error = exited ? result : GetLastError();
    CloseHandle(child.hProcess);
    // The Python bootstrap reports exceptions itself using these two exit codes.
    if (exited && result == 67) {
        return 1;
    }
    if (exited && result == 68) {
        return 2;
    }
    if (!exited || result != 0) {
        return startup_error(L"Marvin exited unexpectedly",
                             L"Marvin \u043d\u0435\u043e\u0436\u0438\u0434\u0430\u043d\u043d\u043e \u0437\u0430\u0432\u0435\u0440\u0448\u0438\u043b \u0440\u0430\u0431\u043e\u0442\u0443", error, path);
    }
    return 0;
}
