#include "../directory.h"
#include <aclapi.h>
#include <filesystem>
#include <iostream>
#include <stdexcept>

namespace fs = std::filesystem;
using namespace marvin_scan;

namespace {
void expect(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
struct Fixture {
    fs::path path;
    Fixture() {
        wchar_t temp[MAX_PATH]{};
        checked(GetTempFileNameW(fs::temp_directory_path().c_str(), L"m95", 0, temp) != 0);
        path = temp;
        checked(DeleteFileW(temp) != FALSE);
        checked(CreateDirectoryW(temp, nullptr) != FALSE);
    }
    ~Fixture() {
        std::error_code error;
        fs::remove_all(path, error);
    }
};
Grant identify(const fs::path& path) {
    Handle directory(CreateFileW(path.c_str(), FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                 nullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS, nullptr));
    checked(bool(directory));
    FILE_ID_INFO info{};
    checked(GetFileInformationByHandleEx(directory.get(), FileIdInfo, &info, sizeof(info)) != FALSE);
    std::wstring name(32768, L'\0');
    auto n = GetFinalPathNameByHandleW(directory.get(), name.data(), static_cast<DWORD>(name.size()),
                                      FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    expect(n > 4 && n < name.size() && name.compare(0, 4, L"\\\\?\\") == 0, "invalid fixture path");
    Id id{};
    std::memcpy(&id, info.FileId.Identifier, sizeof(id));
    return {name.substr(4, n - 4), {}, info.VolumeSerialNumber, id, {}};
}
void create_leaf(const fs::path& target) {
    fs::create_directories(target);
    Handle file(CreateFileW((target / L"entry").c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr));
    checked(bool(file));
}
struct DeniedList {
    fs::path path;
    PACL original{}, denied{};
    PSECURITY_DESCRIPTOR descriptor{};
    bool applied{};
    explicit DeniedList(fs::path target) : path(std::move(target)) {}
    void apply() {
        auto get = GetNamedSecurityInfoW(path.c_str(), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                                         nullptr, nullptr, &original, nullptr, &descriptor);
        if (get != ERROR_SUCCESS) throw Error{get};
        BYTE world[SECURITY_MAX_SID_SIZE]{};
        DWORD bytes = sizeof(world);
        checked(CreateWellKnownSid(WinWorldSid, nullptr, world, &bytes) != FALSE);
        EXPLICIT_ACCESSW entry{};
        entry.grfAccessPermissions = FILE_LIST_DIRECTORY;
        entry.grfAccessMode = DENY_ACCESS;
        BuildTrusteeWithSidW(&entry.Trustee, world);
        auto merge = SetEntriesInAclW(1, &entry, original, &denied);
        if (merge != ERROR_SUCCESS) throw Error{merge};
        auto set = SetNamedSecurityInfoW(const_cast<wchar_t*>(path.c_str()), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                                         nullptr, nullptr, denied, nullptr);
        if (set != ERROR_SUCCESS) throw Error{set};
        applied = true;
    }
    ~DeniedList() {
        if (applied) SetNamedSecurityInfoW(const_cast<wchar_t*>(path.c_str()), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                                           nullptr, nullptr, original, nullptr);
        LocalFree(denied);
        LocalFree(descriptor);
    }
};
struct Observation { U64 hits{}; unsigned rows{}, pages{}, error{}; bool done{}; };
Observation scan(U64 job, const Grant& grant, const std::wstring& relative, Id id, Ancestors& cache,
                 const Check& before_output = [] {}) {
    Observation seen;
    try {
        enumerate(grant, {job, relative, id}, cache, [] {}, [&](const auto&) { before_output(); }, [&](Page&& page) {
            expect(!seen.done && page.job == job && page.error == 0, "unexpected directory page");
            seen.hits += page.work.hits;
            seen.rows += page.rows;
            ++seen.pages;
            seen.done = page.done;
        });
    } catch (const Error& e) { seen.error = e.code; }
    return seen;
}
void complete(const Observation& page) {
    expect(page.error == 0 && page.done && page.rows == 1, "missing verified fixture row");
}
void snapshot_parent() {
    Fixture test;
    const auto parent = test.path / L"parent";
    const auto child = parent / L"child";
    create_leaf(child);
    auto grant = identify(test.path);
    grant.metadata_read = true;
    validate(grant);
    const auto p = identify(parent), c = identify(child);
    Ancestors cache;
    U64 job = 0;
    auto read = [&](const std::wstring& path, Id id, const Check& before = [] {}) {
        Observation seen;
        try {
            enumerate_entries(grant, {++job, path, id}, cache, [] {}, [&](const auto&) { before(); },
                [&](DirectoryBatch&& batch) {
                    seen.rows += static_cast<unsigned>(batch.entries.size());
                    seen.hits += batch.work.hits;
                    ++seen.pages;
                    seen.done = batch.done;
                });
        } catch (const Error& e) { seen.error = e.code; }
        return seen;
    };

    bool reused = false;
    for (int attempt = 0; attempt < 4 && !reused; ++attempt) {
        cache.clear();
        complete(read(L"parent", p.root_id));
        if (!cache.tickets) continue; // A preemption can exhaust the lease.
        expect(!cache.prefix.empty() && cache.prefix.back().name == p.root, "snapshot lost the parent pin");
        std::weak_ptr<Opened> held = cache.prefix.back().pin;
        const auto deadline = cache.expires;
        const auto depth = cache.prefix.size();
        const auto next = read(L"parent\\child", c.root_id);
        complete(next);
        if (Clock::now() >= deadline) continue;
        expect(next.hits == depth && !held.expired(), "snapshot reopened the parent");
        expect(cache.tickets == 2 && cache.expires == deadline, "reuse renewed the lease");
        reused = true;
    }
    expect(reused, "no snapshot pair finished within one lease");

    // Expiry and the ticket bound must each drop the shared ancestor.
    for (bool expire : {false, true}) {
        cache.clear();
        complete(read(L"parent", p.root_id));
        expect(!cache.prefix.empty(), "missing prefix");
        std::weak_ptr<Opened> held = cache.prefix.back().pin;
        if (expire) cache.expires = Clock::now();
        else cache.tickets = 8;
        const auto next = read(L"parent\\child", c.root_id);
        complete(next);
        expect(held.expired() && !next.hits && cache.tickets == 1, "stale parent survived its lease");
    }

    fs::path deep;
    for (int i = 0; i < 35; ++i) deep /= L"d";
    create_leaf(test.path / deep);
    complete(read(deep.wstring(), identify(test.path / deep).root_id));
    expect(cache.prefix.size() <= 32, "snapshot exceeded the ancestor cap");

    // The requested directory itself must always be opened against its task ID.
    complete(read(L"parent\\child", c.root_id));
    const auto stale = read(L"parent\\child", p.root_id);
    expect(stale.error == ERROR_FILE_INVALID && !stale.pages, "cached target bypassed identity");
    cache.clear();
    complete(read(L"parent", p.root_id));
    DeniedList deny(parent);
    const auto withheld = read(L"parent\\child", c.root_id, [&] { deny.apply(); });
    expect(deny.applied && withheld.error == ERROR_ACCESS_DENIED && !withheld.pages,
           "retained parent bypassed final LIST check");
}
void scenario() {
    Fixture test;
    const auto shared = test.path / L"common";
    const auto first = shared / L"alpha" / L"one";
    const auto second = shared / L"bravo" / L"two";
    const auto third = shared / L"bravo" / L"three";
    create_leaf(first); create_leaf(second); create_leaf(third);
    auto grant = identify(test.path);
    validate(grant);
    const auto common_name = identify(shared).root;
    const auto old_id = identify(first).root_id;
    const auto two_id = identify(second).root_id;
    const auto three_id = identify(third).root_id;
    Ancestors cache;
    U64 job = 0;
    bool checked_cache = false;
    for (int attempt = 0; attempt < 4 && !checked_cache; ++attempt) {
        cache.clear();
        std::weak_ptr<Opened> common_pin;
        complete(scan(++job, grant, L"common\\alpha\\one", old_id, cache));
        for (const auto& entry : cache.prefix)
            if (entry.name == common_name) common_pin = entry.pin;
        const auto deadline = cache.expires;
        const auto cousin = scan(++job, grant, L"common\\bravo\\two", two_id, cache);
        complete(cousin);
        // A preempted runner can legitimately expire the lease. Exercise the
        // next pair without pausing the real clock or extending the cache TTL.
        if (Clock::now() >= deadline) continue;
        expect(cousin.hits && !common_pin.expired(), "cousins failed to retain the shared ancestor handle");
        expect(cache.expires == deadline, "a cousin extended the cached ancestor deadline");
        checked_cache = true;
    }
    expect(checked_cache, "no pair of fixture tickets completed within the configured lease");

    // A cousin must release the divergent tail, even while common ancestors are held.
    checked(MoveFileExW((shared / L"alpha").c_str(), (shared / L"old-alpha").c_str(), 0) != FALSE);
    create_leaf(first);
    const auto stale = scan(++job, grant, L"common\\alpha\\one", old_id, cache);
    expect(stale.error == ERROR_FILE_INVALID && stale.pages == 0, "a replaced target satisfied its old ticket");
    complete(scan(++job, grant, L"common\\alpha\\one", identify(first).root_id, cache));
    complete(scan(++job, grant, L"common\\bravo\\two", two_id, cache));
    DeniedList deny(shared);
    const auto withheld = scan(++job, grant, L"common\\bravo\\three", three_id, cache, [&] { deny.apply(); });
    expect(deny.applied && withheld.error == ERROR_ACCESS_DENIED && withheld.pages == 0,
           "a previously retained ancestor allowed publication after losing LIST access");
}
}
int main() {
    try {
        wchar_t mount[MAX_PATH]{}, type[32]{}, hosted[8]{};
        checked(GetVolumePathNameW(fs::temp_directory_path().c_str(), mount, MAX_PATH) != FALSE);
        checked(GetVolumeInformationW(mount, nullptr, 0, nullptr, nullptr, nullptr, type, 32) != FALSE);
        if (GetDriveTypeW(mount) != DRIVE_FIXED || lstrcmpiW(type, L"NTFS") != 0) {
            GetEnvironmentVariableW(L"GITHUB_ACTIONS", hosted, 8);
            expect(lstrcmpiW(hosted, L"true") != 0, "Windows acceptance requires a fixed NTFS temporary directory");
            return 77;
        }
        scenario();
        snapshot_parent();
        return 0;
    } catch (const Error& e) { std::cerr << "Win32 error " << e.code << '\n'; }
      catch (const std::exception& e) { std::cerr << e.what() << '\n'; }
    return 1;
}
