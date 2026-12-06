#include "../directory.h"
#include <algorithm>
#include <filesystem>
#include <iostream>
#include <stdexcept>

namespace fs = std::filesystem;
using namespace marvin_scan;

namespace {
void expect(bool yes, const char* reason) { if (!yes) throw std::runtime_error(reason); }
struct Fixture {
    fs::path folder;
    Fixture() {
        wchar_t unique[MAX_PATH]{};
        checked(GetTempFileNameW(fs::temp_directory_path().c_str(), L"m95", 0, unique) != 0);
        folder = unique;
        checked(DeleteFileW(unique) != FALSE);
        checked(CreateDirectoryW(unique, nullptr) != FALSE);
    }
    ~Fixture() {
        // The test owns only these three names. Avoid walking any other tree.
        for (auto name : {L"a.txt", L"b.txt", L"c.txt"}) {
            auto child = folder / name;
            DeleteFileW(child.c_str());
            RemoveDirectoryW(child.c_str());
        }
        RemoveDirectoryW(folder.c_str());
    }
};
Grant identity(const fs::path& folder) {
    Handle h(CreateFileW(folder.c_str(), FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY,
                         FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                         FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, nullptr));
    expect(bool(h), "fixture directory did not open");
    FILE_ID_INFO info{};
    checked(GetFileInformationByHandleEx(h.get(), FileIdInfo, &info, sizeof(info)) != FALSE);
    Id id{};
    std::memcpy(&id, info.FileId.Identifier, sizeof(id));
    // Runner TEMP may contain an 8.3 alias. Construct the test grant using
    // the same normalized DOS spelling a real local folder grant would use.
    std::wstring name(32768, L'\0');
    auto count = GetFinalPathNameByHandleW(h.get(), name.data(), static_cast<DWORD>(name.size()),
                                           FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    expect(count > 4 && count < name.size() && name.compare(0, 4, L"\\\\?\\") == 0, "invalid fixture grant");
    Grant g{name.substr(4, count - 4), {}, info.VolumeSerialNumber, id, {}};
    validate(g);
    return g;
}
struct Observation { std::vector<std::wstring> names; unsigned skipped{}; bool done{}; };
Observation inspect(const Grant& g, const std::function<void()>& after_listing) {
    Observation result;
    Ancestors cache;
    bool changed = false;
    enumerate(g, {17, L".", g.root_id}, cache, []{}, [&](const auto&) {
        if (!changed) { changed = true; after_listing(); }
    }, [&](Page&& p) {
        expect(!result.done && p.job == 17 && p.error == 0, "unexpected directory-wide error");
        size_t pos = 0;
        for (unsigned i = 0; i < p.rows; ++i) {
            constexpr size_t prefix = 52;
            expect(p.data.size() - pos >= prefix, "truncated row");
            std::uint16_t units{};
            std::memcpy(&units, p.data.data() + pos, sizeof(units));
            pos += prefix;
            expect(units && 2u * units <= p.data.size() - pos, "truncated name");
            std::wstring name(units, L'\0');
            std::memcpy(name.data(), p.data.data() + pos, 2u * units);
            pos += 2u * units;
            result.names.push_back(std::move(name));
        }
        expect(pos == p.data.size(), "extra row bytes");
        result.skipped += p.skipped;
        result.done = p.done;
    });
    expect(changed && result.done, "directory EOF missing");
    std::sort(result.names.begin(), result.names.end());
    return result;
}
void scenario(bool replacement) {
    Fixture test;
    for (auto name : {L"a.txt", L"b.txt", L"c.txt"}) {
        Handle f(CreateFileW((test.folder / name).c_str(), GENERIC_WRITE, FILE_SHARE_READ,
                             nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
        expect(bool(f), "fixture file did not open");
    }
    const auto g = identity(test.folder);
    const auto changing = test.folder / L"b.txt";
    // This is the real reader's queue-capacity boundary. It has already read
    // the kernel directory page, but has not opened any of these children.
    auto partial = inspect(g, [&] {
        checked(DeleteFileW(changing.c_str()) != FALSE);
        if (replacement) checked(CreateDirectoryW(changing.c_str(), nullptr) != FALSE);
    });
    const std::vector<std::wstring> siblings{L"a.txt", L"c.txt"};
    expect(partial.skipped == 1 && partial.names == siblings, "churn discarded a sibling or published a stale name");
    const auto retry = inspect(g, [] {});
    const std::vector<std::wstring> revised{L"a.txt", L"b.txt", L"c.txt"};
    expect(retry.skipped == 0 && retry.names == (replacement ? revised : siblings), "coverage did not recover");
}
}
int main() {
    try {
        // Building a wheel on another filesystem remains supported. The native
        // path and this test specifically target fixed NTFS.
        const auto temp = fs::temp_directory_path();
        wchar_t mount[MAX_PATH]{}, filesystem[32]{};
        checked(GetVolumePathNameW(temp.c_str(), mount, MAX_PATH) != FALSE);
        checked(GetVolumeInformationW(mount, nullptr, 0, nullptr, nullptr, nullptr, filesystem, 32) != FALSE);
        if (GetDriveTypeW(mount) != DRIVE_FIXED || lstrcmpiW(filesystem, L"NTFS") != 0) {
            wchar_t hosted[8]{};
            GetEnvironmentVariableW(L"GITHUB_ACTIONS", hosted, 8);
            expect(lstrcmpiW(hosted, L"true") != 0, "Windows acceptance requires a fixed NTFS temporary directory");
            return 77;
        }
        scenario(false); scenario(true); return 0;
    }
    catch (const Error& e) { std::cerr << "Win32 error " << e.code << '\n'; }
    catch (const std::exception& e) { std::cerr << e.what() << '\n'; }
    return 1;
}
