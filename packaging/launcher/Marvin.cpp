#include <windows.h>
#include <Velopack.h>

#include <filesystem>
#include <fstream>
#include <string>

namespace {
int startup_error(const wchar_t* message, DWORD code) {
    wchar_t local_app_data[32768];
    const DWORD length = GetEnvironmentVariableW(
        L"LOCALAPPDATA", local_app_data, ARRAYSIZE(local_app_data));
    if (length && length < ARRAYSIZE(local_app_data)) {
        const auto dir = std::filesystem::path(local_app_data) / L"Marvin";
        std::error_code error;
        std::filesystem::create_directories(dir, error);
        std::ofstream log(dir / L"launcher.log", std::ios::app);
        log << "Marvin.exe: Windows error " << code << '\n';
    }
    const std::wstring detail = std::wstring(message) + L" (" +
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
        return startup_error(L"Cannot locate Marvin.exe", GetLastError());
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
                             GetLastError());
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
        return startup_error(L"Marvin exited unexpectedly", error);
    }
    return 0;
}
