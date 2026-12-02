// A single fixed Windows registry action. Build x64 with the static CRT.
#define _WIN32_WINNT 0x0A00
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <tlhelp32.h>
#include <bcrypt.h>
#include <cstdint>
#include <cstring>
#include <cwchar>
#include <string>

#include <ctime>
#pragma comment(lib, "advapi32.lib")
#pragma comment(lib, "bcrypt.lib")

#pragma pack(push, 1)
struct Ticket {
    char magic[4];
    BYTE operation[16], manifest[32];
    uint64_t expires;
    BYTE slot, before, after;
};
#pragma pack(pop)
static_assert(sizeof(Ticket) == 63);

static bool hex(const wchar_t *s, size_t n) {
    return wcslen(s) == n && wcsspn(s, L"0123456789abcdef") == n;
}

static bool hashMatches(const Ticket &t, const wchar_t *expected) {
    BCRYPT_ALG_HANDLE alg{};
    BYTE digest[32];
    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr,
                                    0) != 0)
        return false;
    BCRYPT_HASH_HANDLE hash{};
    NTSTATUS status = BCryptCreateHash(alg, &hash, nullptr, 0, nullptr, 0, 0);
    if (status == 0) {
        status = BCryptHashData(hash, (PUCHAR)&t, sizeof(t), 0);
        if (status == 0)
            status = BCryptFinishHash(hash, digest, sizeof(digest), 0);
        BCryptDestroyHash(hash);
    }
    BCryptCloseAlgorithmProvider(alg, 0);
    if (status != 0)
        return false;
    const wchar_t *digits = L"0123456789abcdef";
    for (unsigned i = 0; i < 32; i++)
        if (expected[2 * i] != digits[digest[i] >> 4] ||
            expected[2 * i + 1] != digits[digest[i] & 15])
            return false;
    return true;
}

// Bind the advertised runtime PID to the OS process tree as well as the pipe.
static bool launchedBy(DWORD runtime) {
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE)
        return false;
    PROCESSENTRY32W entry{};
    entry.dwSize = sizeof(entry);
    bool matched = false;
    for (BOOL ok = Process32FirstW(snapshot, &entry); ok;
         ok = Process32NextW(snapshot, &entry)) {
        if (entry.th32ProcessID == GetCurrentProcessId()) {
            matched = entry.th32ParentProcessID == runtime;
            break;
        }
    }
    CloseHandle(snapshot);
    return matched;
}

static bool runtimePeer(HANDLE pipe, DWORD pid) {
    ULONG peer = 0;
    DWORD session = 0, ours = 0;
    if (!launchedBy(pid) || !GetNamedPipeServerProcessId(pipe, &peer) ||
        peer != pid || !ProcessIdToSessionId(pid, &session) ||
        !ProcessIdToSessionId(GetCurrentProcessId(), &ours) || session != ours)
        return false;
    HANDLE process = OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid);
    if (!process)
        return false;
    wchar_t path[MAX_PATH * 4];
    DWORD len = ARRAYSIZE(path);
    bool ok = WaitForSingleObject(process, 0) == WAIT_TIMEOUT &&
              QueryFullProcessImageNameW(process, 0, path, &len);
    if (ok) {
        auto base = wcsrchr(path, L'\\');
        ok = base && (!_wcsicmp(base + 1, L"python.exe") ||
                      !_wcsicmp(base + 1, L"Marvin.exe"));
    }
    CloseHandle(process);
    return ok;
}

static char apply(const Ticket &t, const wchar_t *expected) {
    if (memcmp(t.magic, "MR13", 4) || !hashMatches(t, expected) || t.slot > 1 ||
        t.before > 2 || t.after > 2 || t.before == t.after)
        return 'D';
    uint64_t now = uint64_t(time(nullptr));
    if (t.expires <= now || t.expires > now + 300)
        return 'E';
    HKEY key{};
    if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"SOFTWARE", 0,
                      KEY_WOW64_64KEY | KEY_QUERY_VALUE | KEY_SET_VALUE,
                      &key) != ERROR_SUCCESS)
        return 'D';
    const wchar_t *name = t.slot ? L"MarvinR13ProbeB" : L"MarvinR13ProbeA";
    DWORD kind = 0, value = 0, size = sizeof(value);
    LSTATUS status =
        RegQueryValueExW(key, name, nullptr, &kind, (BYTE *)&value, &size);
    bool matches = t.before == 2
                       ? status == ERROR_FILE_NOT_FOUND
                       : status == ERROR_SUCCESS && kind == REG_DWORD &&
                             size == sizeof(value) && value == t.before;
    char result = 'S';
    if (matches) {
        value = t.after;
        status = t.after == 2 ? RegDeleteValueW(key, name)
                              : RegSetValueExW(key, name, 0, REG_DWORD,
                                               (BYTE *)&value, sizeof(value));
        result = status == ERROR_SUCCESS ? 'K' : '?';
    }
    RegCloseKey(key);
    return result;
}

int wmain(int argc, wchar_t **argv) {
    const wchar_t *prefix = L"marvin-helper-";
    if (argc != 4 || wcsncmp(argv[1], prefix, wcslen(prefix)) ||
        !hex(argv[1] + wcslen(prefix), 32) || !hex(argv[3], 64) ||
        wcslen(argv[2]) > 10 || !*argv[2] ||
        wcsspn(argv[2], L"0123456789") != wcslen(argv[2]))
        return 2;
    HANDLE tok = nullptr;
    TOKEN_ELEVATION elevation{};
    DWORD size = 0;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &tok))
        return 3;
    BOOL ok = GetTokenInformation(tok, TokenElevation, &elevation,
                                  sizeof(elevation), &size);
    CloseHandle(tok);
    if (!ok || !elevation.TokenIsElevated)
        return 3;
    std::wstring path = std::wstring(L"\\\\.\\pipe\\") + argv[1];
    // An unprivileged server must never impersonate the elevated client.
    HANDLE pipe = CreateFileW(
        path.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING,
        SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, nullptr);
    if (pipe == INVALID_HANDLE_VALUE)
        return 4;
    char ack = 'D';
    Ticket ticket{};
    if (runtimePeer(pipe, wcstoul(argv[2], nullptr, 10))) {
        ULONGLONG deadline = GetTickCount64() + 8000;
        DWORD count = 0;
        while (GetTickCount64() < deadline &&
               PeekNamedPipe(pipe, nullptr, 0, nullptr, &count, nullptr)) {
            if (count >= sizeof(ticket)) {
                if (count == sizeof(ticket) &&
                    ReadFile(pipe, &ticket, sizeof(ticket), &count, nullptr) &&
                    count == sizeof(ticket))
                    ack = apply(ticket, argv[3]);
                break;
            }
            Sleep(10);
        }
    }
    DWORD sent = 0;
    WriteFile(pipe, &ack, 1, &sent, nullptr);
    CloseHandle(pipe);
    return ack == 'K' ? 0 : 5;
}
