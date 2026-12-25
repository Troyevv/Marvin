#include "directory.h"
#include <algorithm>
#include <aclapi.h>
#include <deque>
#include <array>
#include <chrono>
#include <cstddef>
#include <cwchar>
#include <limits>
#include <optional>

namespace marvin_scan {
namespace {
struct Measure {
    U64& total;
    Clock::time_point start = Clock::now();
    ~Measure() { total += static_cast<U64>(std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count()); }
};
constexpr DWORD pin_flags = FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS;
constexpr DWORD shares = FILE_SHARE_READ | FILE_SHARE_WRITE;
constexpr DWORD list_access = FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY;
bool equal_ci(const std::wstring& a, const std::wstring& b) {
    return a.size() == b.size() && CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_EQUAL;
}
bool dos_drive(const std::wstring& path) {
    return path.size() >= 3 && ((path[0] >= L'A' && path[0] <= L'Z') || (path[0] >= L'a' && path[0] <= L'z')) &&
           path[1] == L':' && path[2] == L'\\';
}
bool allowed_name(const std::wstring& s, bool metadata_read) {
    if (s.empty() || s.size() > 255 || (!metadata_read && s.front() == L'.') ||
        s == L"." || s == L".." || s.back() == L'.' || s.back() == L' ') return false;
    for (size_t i = 0; i < s.size(); ++i) {
        wchar_t c = s[i];
        if (c < 32 || wcschr(L"<>:\"/\\|?*", c) || (c >= 0xdc00 && c <= 0xdfff)) return false;
        if (c >= 0xd800 && c <= 0xdbff && (++i == s.size() || s[i] < 0xdc00 || s[i] > 0xdfff)) return false;
    }
    if (!metadata_read)
        for (auto policy : {L"$Recycle.Bin", L"System Volume Information", L"Startup", L"WinSxS"})
            if (equal_ci(s, policy)) return false;
    const auto length = s.find(L'.');
    const auto units = length == std::wstring::npos ? s.size() : length;
    if (units < 3 || units > 7 || units == 5) return true;
    auto base = s.substr(0, units);
    for (auto dev : {L"CON", L"PRN", L"AUX", L"NUL", L"CONIN$", L"CONOUT$", L"CLOCK$"})
        if (equal_ci(base, dev)) return false;
    if (base.size() == 4 && (equal_ci(base.substr(0, 3), L"COM") || equal_ci(base.substr(0, 3), L"LPT"))) {
        const auto c = base.back();
        if ((c >= L'0' && c <= L'9') || c == 0xb9 || c == 0xb2 || c == 0xb3) return false;
    }
    return true;
}
bool denied(const Grant& grant, const std::wstring& path) {
    return std::any_of(grant.deny.begin(), grant.deny.end(), [&](const auto& p){ return equal_ci(p, path); });
}
std::wstring join(const std::wstring& dir, const std::wstring& name) {
    std::wstring result;
    result.reserve(dir.size() + 1 + name.size());
    result.append(dir);
    if (dir.back() != L'\\') result.push_back(L'\\');
    result.append(name);
    return result;
}
std::wstring physical(const Grant& g, const std::wstring& dos) {
    std::wstring result;
    result.reserve(g.guid.size() + dos.size() - 3);
    result.append(g.guid).append(dos, 3);
    return result;
}
bool marker(const std::wstring& dir, const wchar_t* name) {
    if (GetFileAttributesW(join(dir, name).c_str()) != INVALID_FILE_ATTRIBUTES) return true;
    DWORD code = GetLastError();
    return code != ERROR_FILE_NOT_FOUND && code != ERROR_PATH_NOT_FOUND;
}
bool profile(const std::wstring& dir) {
    return marker(dir, L"core.sqlite") && (marker(dir, L"settings.json") || marker(dir, L"instance.json") || marker(dir, L"system.sqlite"));
}
bool normalized(HANDLE handle, const std::wstring& dos) {
    std::wstring value(dos.size() + 8, L'\0');
    DWORD count = GetFinalPathNameByHandleW(handle, value.data(), static_cast<DWORD>(value.size()), FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!count || count >= value.size()) return false;
    value.resize(count);
    return value.size() == dos.size() + 4 && value.compare(0, 4, L"\\\\?\\") == 0 &&
           value.substr(5) == dos.substr(1) && equal_ci(value.substr(4, 1), dos.substr(0, 1));
}
Opened open_entry(const Grant& grant, const std::wstring& dos, Id expected, bool directory, bool descriptor = false,
                  bool* private_leaf = nullptr) {
    if (denied(grant, dos) || dos.size() > 32000) throw Error{ERROR_ACCESS_DENIED};
    const auto path = physical(grant, dos);
    Handle h(CreateFileW(path.c_str(), (directory ? list_access : FILE_READ_ATTRIBUTES) | (descriptor ? READ_CONTROL : 0), shares, nullptr, OPEN_EXISTING, pin_flags, nullptr));
    if (!h) throw Error{GetLastError()};
    BY_HANDLE_FILE_INFORMATION attr{};
    FILE_ID_INFO info{};
    checked(GetFileInformationByHandle(h.get(), &attr) != FALSE);
    checked(GetFileInformationByHandleEx(h.get(), FileIdInfo, &info, sizeof(info)) != FALSE);
    Id id{};
    std::memcpy(&id, info.FileId.Identifier, 16);
    if (info.VolumeSerialNumber != grant.volume || id == Id{} || (!(expected == Id{}) && !(expected == id)) ||
        !normalized(h.get(), dos) || GetFileType(h.get()) != FILE_TYPE_DISK ||
        (attr.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) || bool(attr.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != directory)
        throw Error{ERROR_FILE_INVALID};
    if (directory && !grant.exclusions_only && profile(path)) {
        if (!private_leaf) throw Error{ERROR_ACCESS_DISABLED_BY_POLICY};
        *private_leaf = true;
    }
    return {std::move(h), id, attr};
}
struct Part { size_t end; Id id; };
class Chain {
    const Grant& g;
    const U64 job;
    const bool historical;
    std::vector<Part> parts;
public:
    std::wstring path;
    Chain(const Grant& grant, const Task& task, const std::vector<Id>* expected = nullptr)
        : g(grant), job(task.job), historical(expected != nullptr),
        path(task.relative == L"." ? grant.root : join(grant.root, task.relative)) {
        if (path.size() > 32000 || !dos_drive(path)) throw Error{ERROR_INVALID_NAME};
        size_t end = 3;
        for (;;) {
            parts.push_back({end, end == g.root.size() ? g.root_id : Id{}});
            if (end == path.size()) break;
            size_t start = end == 3 ? end : end + 1;
            end = path.find(L'\\', start);
            if (end == std::wstring::npos) end = path.size();
            if (!allowed_name(path.substr(start, end - start), g.metadata_read) || parts.size() >= 256) throw Error{ERROR_ACCESS_DENIED};
        }
        if (!(parts.back().id == Id{}) && !(parts.back().id == task.id)) throw Error{ERROR_FILE_INVALID};
        parts.back().id = task.id;
        if (expected) {
            if (expected->empty() || expected->size() > parts.size() ||
                parts[parts.size() - expected->size()].end != g.root.size() ||
                !(expected->back() == g.root_id) || !(expected->front() == task.id))
                throw Error{ERROR_INVALID_DATA};
            for (size_t i = 0; i < expected->size(); ++i) {
                if ((*expected)[i] == Id{}) throw Error{ERROR_INVALID_DATA};
                parts[parts.size() - 1 - i].id = (*expected)[i];
            }
        }
    }
    std::vector<std::shared_ptr<Opened>> pin(Ancestors* cache, Work& work, const Check& check = {},
                                             bool descriptor = false, bool* private_leaf = nullptr) {
        std::vector<std::shared_ptr<Opened>> result;
        result.reserve(parts.size());
        if (cache) {
            Measure measure{work.cache};
            const auto now = Clock::now();
            if (!cache->tickets || now >= cache->expires || (cache->last_job != job && cache->tickets >= (historical ? 64u : 8u))) {
                if (historical) cache->verify_and_release(g);
                cache->clear();
                cache->expires = now + std::chrono::milliseconds(250);
            } else {
                // A worker serves one immutable grant and one original token.
                // Keep only whole, identically spelled shared ancestors. A new
                // branch releases the old suffix without extending its lease.
                size_t common = 0;
                while (common < cache->prefix.size() && common + 1 < parts.size()) {
                    const auto& previous = cache->prefix[common].name;
                    if (previous.size() != parts[common].end || path.compare(0, previous.size(), previous) != 0) break;
                    ++common;
                }
                if (historical) cache->verify_and_release(g, common);
                else cache->prefix.resize(common);
            }
            if (!cache->tickets || cache->last_job != job) {
                ++cache->tickets;
                cache->last_job = job;
            }
        }
        for (size_t i = 0; i < parts.size(); ++i) {
            if (check) check();
            auto& part = parts[i];
            auto name = path.substr(0, part.end);
            bool reusable = cache && i + 1 < parts.size() && i < 32;
            std::shared_ptr<Opened> held;
            if (reusable) {
                Measure measure{work.cache};
                if (i < cache->prefix.size()) {
                    held = cache->prefix[i].pin;
                    if (!(part.id == Id{}) && !(held->id == part.id)) throw Error{ERROR_FILE_INVALID};
                    ++work.hits;
                } else {
                    ++work.misses;
                }
            }
            if (!held) {
                Measure measure{cache ? work.pin : work.acl};
                try {
                    held = std::make_shared<Opened>(open_entry(g, name, part.id, true, descriptor,
                        i + 1 == parts.size() ? private_leaf : nullptr));
                } catch (Error& error) {
                    if (historical && part.end <= g.root.size()) error.scope_lost = true;
                    throw;
                }
                if (reusable) cache->prefix.push_back({name, held});
            }
            part.id = held->id;
            result.push_back(std::move(held));
        }
        return result;
    }
};
struct Name {
    std::wstring value;
    Id id;
    bool directory;
    std::int64_t size, allocated, modified, created;
};
struct Row { const Name* name; std::int64_t logical, allocated, modified, created; unsigned flags; };
std::optional<std::int64_t> unix_ns(std::int64_t t) {
    constexpr std::int64_t epoch = 116444736000000000LL;
    if (t < epoch + INT64_MIN / 100 || t > epoch + INT64_MAX / 100) return {};
    return (t - epoch) * 100;
}
std::int64_t ticks(FILETIME t) {
    return static_cast<std::int64_t>((U64(t.dwHighDateTime) << 32) | t.dwLowDateTime);
}
Row facts(const Name& n, const Opened& e, Work& work) {
    const auto& h = e.info;
    auto modified = unix_ns(ticks(h.ftLastWriteTime)), created = unix_ns(ticks(h.ftCreationTime));
    Row r{&n, 0, -1, modified.value_or(0), created.value_or(0), unsigned(n.directory) | (modified ? 2u : 0) | (created ? 4u : 0)};
    if (n.directory) return r;
    U64 held_size = (U64(h.nFileSizeHigh) << 32) | h.nFileSizeLow;
    bool special = (h.dwFileAttributes & (FILE_ATTRIBUTE_SPARSE_FILE | FILE_ATTRIBUTE_COMPRESSED)) != 0;
    if (!special && h.nNumberOfLinks == 1 && n.size >= 0 && n.allocated >= 0 &&
        held_size == static_cast<U64>(n.size) && n.modified == ticks(h.ftLastWriteTime) && n.created == ticks(h.ftCreationTime)) {
        r.logical = n.size; r.allocated = n.allocated; ++work.page_facts;
        return r;
    }
    Measure elapsed{work.size};
    ++work.live_size_reads;
    FILE_STANDARD_INFO s{};
    checked(GetFileInformationByHandleEx(e.handle.get(), FileStandardInfo, &s, sizeof(s)) != FALSE);
    if (s.DeletePending || s.Directory || s.EndOfFile.QuadPart < 0) throw Error{ERROR_FILE_INVALID};
    r.logical = s.EndOfFile.QuadPart;
    if (special) {
        FILE_COMPRESSION_INFO compressed{};
        // Query the verified object, never a path that may now name a different
        // file or a reparse target. Unsupported provider data remains unknown.
        if (GetFileInformationByHandleEx(e.handle.get(), FileCompressionInfo, &compressed, sizeof(compressed)) &&
            compressed.CompressedFileSize.QuadPart >= 0) r.allocated = compressed.CompressedFileSize.QuadPart;
    } else if (s.AllocationSize.QuadPart >= 0) r.allocated = s.AllocationSize.QuadPart;
    return r;
}
void encode(Bytes& bytes, const Row& r) {
    append(bytes, static_cast<std::uint16_t>(r.name->value.size()));
    append(bytes, static_cast<std::uint16_t>(r.flags));
    append(bytes, r.name->id.lo); append(bytes, r.name->id.hi);
    append(bytes, r.logical); append(bytes, r.allocated); append(bytes, r.modified); append(bytes, r.created);
    const auto* start = reinterpret_cast<const unsigned char*>(r.name->value.data());
    bytes.insert(bytes.end(), start, start + r.name->value.size() * sizeof(wchar_t));
}
std::vector<Name> names(const Grant& g, const std::wstring& parent, const unsigned char* raw, size_t size, Coverage* coverage, unsigned* markers = nullptr) {
    std::vector<Name> result;
    const auto parent_units = parent.size() + (parent.back() != L'\\');
    const auto denied_child = [&](const std::wstring& name) {
        for (const auto& path : g.deny) {
            if (path.size() == parent_units + name.size() && equal_ci(path, join(parent, name))) return true;
        }
        return false;
    };
    constexpr size_t prefix = offsetof(FILE_ID_EXTD_DIR_INFO, FileName);
    static_assert(prefix == 88);
    for (size_t at = 0;;) {
        if (size - at < prefix || reinterpret_cast<std::uintptr_t>(raw + at) % 8) throw Error{ERROR_INVALID_DATA};
        const auto* row = reinterpret_cast<const FILE_ID_EXTD_DIR_INFO*>(raw + at);
        DWORD length = row->FileNameLength, next = row->NextEntryOffset;
        if (!length || length > 510 || length % 2 || length > size - at - prefix ||
            (next && (next % 8 || next < prefix + length || next > size - at - prefix))) throw Error{ERROR_INVALID_DATA};
        std::wstring name(row->FileName, length / sizeof(wchar_t));
        if (markers) {
            if (name.size() == 11 && equal_ci(name, L"core.sqlite")) *markers |= 1;
            if (name.size() == 13 && (equal_ci(name, L"settings.json") || equal_ci(name, L"instance.json")
                || equal_ci(name, L"system.sqlite"))) *markers |= 2;
        }
        bool dir = (row->FileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0;
        if (name == L"." || name == L"..") {
            // Kernel navigation entries are not excluded user objects.
        } else if (row->FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) {
            if (coverage) ++coverage->reparse;
        } else if (!allowed_name(name, g.metadata_read) ||
                   denied_child(name)) {
            if (coverage) ++coverage->policy;
        } else {
            Id id{};
            std::memcpy(&id, row->FileId.Identifier, 16);
            if (id == Id{}) throw Error{ERROR_FILE_INVALID};
            result.push_back({std::move(name), id, dir, row->EndOfFile.QuadPart, row->AllocationSize.QuadPart,
                              row->LastWriteTime.QuadPart, row->CreationTime.QuadPart});
        }
        if (!next) return result;
        at += next;
    }
}
}

void validate(Grant& g) {
    if (!dos_drive(g.root) || g.root.size() > 32000 || g.root_id == Id{} || !g.volume) throw Error{ERROR_INVALID_PARAMETER};
    const auto anchor = g.root.substr(0, 3);
    const auto drive = GetDriveTypeW(anchor.c_str());
    if (drive != DRIVE_FIXED && (!g.metadata_read || (drive != DRIVE_REMOVABLE && drive != DRIVE_RAMDISK)))
        throw Error{ERROR_NOT_SUPPORTED};
    wchar_t guid[MAX_PATH]{};
    checked(GetVolumeNameForVolumeMountPointW(anchor.c_str(), guid, MAX_PATH) != FALSE);
    if (!g.guid.empty() && !equal_ci(g.guid, guid)) throw Error{ERROR_FILE_INVALID};
    g.guid = guid;
    if (g.guid.compare(0, 11, L"\\\\?\\Volume{") || g.guid.size() != 49 || g.guid.substr(47) != L"}\\") throw Error{ERROR_NOT_SUPPORTED};
    Chain root(g, Task{0, L".", g.root_id});
    Work work{};
    auto pins = root.pin(nullptr, work);
    if (!g.metadata_read) {
        wchar_t fs[32]{};
        checked(GetVolumeInformationByHandleW(pins.back()->handle.get(), nullptr, 0, nullptr, nullptr, nullptr, fs, 32) != FALSE);
        if (!equal_ci(fs, L"NTFS")) throw Error{ERROR_NOT_SUPPORTED};
    }
    // Snapshot support follows the ordinary provider's real FileIdInfo and
    // FileIdExtdDirectoryInfo capabilities, never its filesystem label. Their
    // errors remain explicit; an unsupported identity gets no fabricated ID.
}

void Ancestors::verify_and_release(const Grant& g, size_t keep) {
    // Reopen retiring ancestors while the original no-delete pins are held.
    // A failed final gate invalidates the entire unpublished batch.
    try {
        for (size_t i = prefix.size(); i > keep; --i) {
            const auto& item = prefix[i - 1];
            open_entry(g, item.name, item.pin->id, true);
        }
    } catch (const Error& e) { throw Error{e.code, true}; }
    prefix.resize(keep);
}

void enumerate_blocks(const Grant& g, const Task& task, const std::vector<Id>& expected,
                      const Check& check, const EntriesOutput& output, Ancestors* cache,
                      const std::function<void(Id)>& exclude) {
    const bool volume = (exclude && g.root.size() == 3 && task.relative != L".") || g.exclusions_only;
    DirectoryBatch batch;
    std::optional<Chain> chain;
    std::vector<std::shared_ptr<Opened>> pins;
    std::optional<Handle> leaf;
    bool private_leaf = false;
    const auto path = task.relative == L"." ? g.root : join(g.root, task.relative);
    if (volume) {
        // Only queued names from this volume can enter here. Bind the listing
        // to the exact directory ID seen in the parent, under the caller token.
        Measure timer{batch.work.pin};
        if (path.size() > 32000 || std::count(path.begin(), path.end(), L'\\') > 255 || denied(g, path))
            throw Error{ERROR_ACCESS_DENIED};
        leaf.emplace(CreateFileW(physical(g, path).c_str(), list_access, shares, nullptr, OPEN_EXISTING, pin_flags, nullptr));
        if (!*leaf) throw Error{GetLastError()};
        FILE_ID_INFO info{};
        FILE_ATTRIBUTE_TAG_INFO attr{};
        checked(GetFileInformationByHandleEx(leaf->get(), FileIdInfo, &info, sizeof(info)) != FALSE);
        checked(GetFileInformationByHandleEx(leaf->get(), FileAttributeTagInfo, &attr, sizeof(attr)) != FALSE);
        if (info.VolumeSerialNumber != g.volume || std::memcmp(info.FileId.Identifier, &task.id, 16) ||
            (attr.FileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) != FILE_ATTRIBUTE_DIRECTORY)
            throw Error{ERROR_FILE_INVALID};
    } else {
        chain.emplace(g, task, &expected);
        pins = chain->pin(cache, batch.work, check, false,
                          exclude && task.relative != L"." ? &private_leaf : nullptr);
    }
    const auto exclude_profile = [&] {
        Grant policy{path, g.guid, g.volume, task.id, {path}, true};
        try {
            private_files(policy, check, exclude);
        } catch (const Error& e) { throw Error{e.code, true}; }
        throw Error{ERROR_ACCESS_DISABLED_BY_POLICY, false, true};
    };
    if (private_leaf) exclude_profile();
    unsigned markers = 0;
    const auto handle = volume ? leaf->get() : pins.back()->handle.get();
    DWORD capacity = volume ? 4096 : 65536;
    batch.work.pin += batch.work.acl;
    batch.work.acl = 0;
    alignas(FILE_ID_EXTD_DIR_INFO) std::array<unsigned char, 64 * 1024> raw;
    auto mode = FileIdExtdDirectoryRestartInfo;
    Coverage coverage{};
    for (;;) {
        check();
        {
            Measure timer{batch.work.page};
            // ByHandleEx supplies no byte count. Never parse stale tail data.
            std::fill_n(raw.data(), capacity, 0);
            if (!GetFileInformationByHandleEx(handle, mode, raw.data(), capacity)) {
                const auto code = GetLastError();
                if (code == ERROR_NO_MORE_FILES || code == ERROR_HANDLE_EOF) break;
                throw Error{code};
            }
            mode = FileIdExtdDirectoryInfo;
            check();
            auto rows = names(g, path, raw.data(), capacity, &coverage, volume && !g.exclusions_only ? &markers : nullptr);
            if (markers == 3) exclude_profile();
            if (volume && !batch.entries.empty()) {
                output(std::move(batch));
                batch = {};
            }
            if (rows.size() > 16) capacity = DWORD(raw.size());
            batch.entries.reserve(rows.size());
            for (auto& row : rows) {
                if (path.size() + (path.back() != L'\\') + row.value.size() > 32000) {
                    ++coverage.policy;
                    continue;
                }
                if (!row.directory && (row.size < 0 || row.allocated < 0)) throw Error{ERROR_INVALID_DATA};
                const auto modified = unix_ns(row.modified), created = unix_ns(row.created);
                const unsigned flags = unsigned(row.directory) | (modified ? 2u : 0u) | (created ? 4u : 0u);
                // FILE_ID_EXTD_DIR_INFO does not attest link count. Zero
                // means unknown and must never qualify a cleanup candidate.
                batch.entries.push_back({std::move(row.value), row.id, row.directory ? 0 : row.size,
                    row.directory ? -1 : row.allocated, modified.value_or(0), created.value_or(0), flags, 0});
                if (!row.directory) ++batch.work.page_facts;
            }
        }
        check();
        if (!volume) {
            output(std::move(batch));
            batch = {};
        }
    }
    check();
    if (!volume) pins = chain->pin(cache, batch.work, check);
    else leaf.reset();
    check();
    batch.done = true;
    batch.coverage = coverage;
    output(std::move(batch));
}

// FILE_READ_ATTRIBUTES may be satisfied by directory traversal even when
// the object's DACL denies it. Check the descriptor of the very same handle.
static bool explicit_denial(PSECURITY_DESCRIPTOR sd, HANDLE token, DWORD desired, GENERIC_MAPPING& mapping) {
    // Windows may grant READ_CONTROL implicitly to the owner, even when
    // a deny ACE names this user. Disclosure also respects that explicit veto.
    BOOL present = FALSE, defaulted = FALSE;
    PACL acl = nullptr;
    if (!GetSecurityDescriptorDacl(sd, &present, &acl, &defaulted)) return true;
    if (!present || !acl) return false;
    for (DWORD i = 0; i < acl->AceCount; ++i) {
        void* raw = nullptr;
        if (!GetAce(acl, i, &raw)) return true;
        const auto* header = static_cast<ACE_HEADER*>(raw);
        if (header->AceFlags & INHERIT_ONLY_ACE) continue;
        if (header->AceType != ACCESS_DENIED_ACE_TYPE) continue;
        auto* ace = static_cast<ACCESS_DENIED_ACE*>(raw);
        DWORD mask = ace->Mask;
        MapGenericMask(&mask, &mapping);
        if (!(mask & desired)) continue;
        alignas(TOKEN_USER) unsigned char user[sizeof(TOKEN_USER) + SECURITY_MAX_SID_SIZE]{};
        DWORD bytes = 0;
        BOOL member = FALSE;
        if (!GetTokenInformation(token, TokenUser, user, sizeof(user), &bytes) ||
            EqualSid(reinterpret_cast<TOKEN_USER*>(user)->User.Sid, &ace->SidStart) ||
            !CheckTokenMembership(token, &ace->SidStart, &member) || member) return true;
    }
    return false;
}

static void access_allowed(HANDLE object, HANDLE token, DWORD desired) {
    PSECURITY_DESCRIPTOR sd = nullptr;
    const DWORD error = GetSecurityInfo(object, SE_FILE_OBJECT,
        OWNER_SECURITY_INFORMATION | GROUP_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
        nullptr, nullptr, nullptr, nullptr, &sd);
    if (error != ERROR_SUCCESS) throw Error{error};
    GENERIC_MAPPING mapping{FILE_GENERIC_READ, FILE_GENERIC_WRITE, FILE_GENERIC_EXECUTE, FILE_ALL_ACCESS};
    alignas(PRIVILEGE_SET) unsigned char privileges[1024]{};
    DWORD bytes = sizeof(privileges), granted = 0;
    BOOL allowed = FALSE;
    const BOOL ok = AccessCheck(sd, token, desired, &mapping,
        reinterpret_cast<PRIVILEGE_SET*>(privileges), &bytes, &granted, &allowed);
    const bool denied = !ok || !allowed || (granted & desired) != desired ||
                        explicit_denial(sd, token, desired, mapping);
    LocalFree(sd);
    if (denied) throw Error{ERROR_ACCESS_DENIED};
}

void verify_observation(const Grant& g, const Task& parent, const std::vector<Id>& expected,
                        const std::wstring& leaf, Id identity, bool single_only) {
    HANDLE value = nullptr;
    checked(OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &value) != FALSE);
    Handle token(value);
    Work work{};
    Chain chain(g, parent, &expected);
    auto pins = chain.pin(nullptr, work, {}, true);
    for (const auto& pin : pins) access_allowed(pin->handle.get(), token.get(), list_access | READ_CONTROL);
    if (!leaf.empty()) {
        auto file = open_entry(g, join(chain.path, leaf), identity, false, true);
        if (single_only && file.info.nNumberOfLinks != 1) throw Error{ERROR_ACCESS_DENIED};
        access_allowed(file.handle.get(), token.get(), FILE_READ_ATTRIBUTES | READ_CONTROL);
    }
}

// One sealed Store page only. Hold the full, identity-checked chain throughout
// the batch, then reopen it and recheck all ancestor DACLs before publication.
// No handle or positive access decision survives the call.
void verify_siblings(const Grant& g, const Task& parent, const std::vector<Id>& expected,
                     const std::vector<Sibling>& entries, unsigned* errors, bool single_only) {
    HANDLE value = nullptr;
    checked(OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &value) != FALSE);
    Handle token(value);
    Work work{};
    Chain chain(g, parent, &expected);
    auto pin = [&]() {
        auto held = chain.pin(nullptr, work, {}, true);
        for (const auto& dir : held) access_allowed(dir->handle.get(), token.get(), list_access | READ_CONTROL);
        return held;
    };
    auto held = pin();
    for (size_t i = 0; i < entries.size(); ++i) {
        const auto& row = entries[i];
        try {
            auto child = open_entry(g, join(chain.path, row.name), row.id, row.directory, true);
            if (single_only && !row.directory && child.info.nNumberOfLinks != 1) throw Error{ERROR_ACCESS_DENIED};
            access_allowed(child.handle.get(), token.get(),
                           (row.directory ? list_access : FILE_READ_ATTRIBUTES) | READ_CONTROL);
            errors[i] = ERROR_SUCCESS;
        } catch (const Error& e) {
            if (e.code == ERROR_ACCESS_DISABLED_BY_POLICY || !e.code) throw;
            errors[i] = e.code;
        }
    }
    pin();
}

bool single_link(const Grant& g, const std::wstring& path, Id identity) {
    try { return open_entry(g, path, identity, false).info.nNumberOfLinks == 1; }
    catch (const Error&) { return false; }
}

bool unaliased_entry(const Grant& g, const std::wstring& path, Id identity) {
    // Called while the directory chain is pinned. Older systems keep the
    // handle-based check. Cleanup always uses the stronger open in single_link.
#if defined(NTDDI_WIN11_ZN) && NTDDI_VERSION >= NTDDI_WIN11_ZN
    static auto by_name = reinterpret_cast<decltype(&GetFileInformationByName)>(
        GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "GetFileInformationByName"));
    FILE_STAT_BASIC_INFORMATION info{};
    if (by_name && by_name(physical(g, path).c_str(), FileStatBasicByNameInfo, &info, sizeof(info))) {
        Id actual{};
        std::memcpy(&actual, info.FileId128.Identifier, sizeof(actual));
        return info.NumberOfLinks == 1 && actual == identity &&
               static_cast<U64>(info.VolumeSerialNumber.QuadPart) == g.volume &&
               !(info.FileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT));
    }
#endif
    return single_link(g, path, identity);
}

void private_files(const Grant& grant, const Check& check, const std::function<void(Id)>& deny, bool* incomplete) {
    // Use the same block parser and ordinary token. No contents, file opens,
    // names in the result or second tree. Only a caller that excludes all
    // unproven hard links can accept an inaccessible nested directory.
    Grant policy = grant;
    policy.deny.clear();
    policy.exclusions_only = true;
    struct Branch { std::wstring path; Id id; };
    std::deque<Branch> todo;
    size_t charged = 0;
    auto push = [&](std::wstring path, Id id) {
        charged += sizeof(Branch) + 64 + path.capacity() * sizeof(wchar_t);
        if (charged > 2 * 1024 * 1024) throw std::bad_alloc{};
        todo.push_back({std::move(path), id});
    };
    U64 job = 0;
    for (const auto& path : grant.deny) {
        check();
        if (!dos_drive(path) || !equal_ci(path.substr(0, 3), grant.root.substr(0, 3)))
            throw Error{ERROR_INVALID_DATA};
        auto root = open_entry(policy, path, {}, true);
        push(path, root.id);
        while (!todo.empty()) {
            check();
            auto branch = std::move(todo.back());
            todo.pop_back();
            charged -= sizeof(Branch) + 64 + branch.path.capacity() * sizeof(wchar_t);
            policy.root = std::move(branch.path);
            policy.root_id = branch.id;
            try {
                enumerate_blocks(policy, Task{++job, L".", branch.id}, {branch.id}, check, [&](DirectoryBatch&& batch) {
                    if (batch.coverage.policy) throw Error{ERROR_INVALID_DATA};
                    for (const auto& entry : batch.entries) {
                        if (entry.flags & 1) push(join(policy.root, entry.name), entry.id);
                        else deny(entry.id);
                    }
                });
            } catch (const Error& e) {
                if (!incomplete || policy.root == path || e.code != ERROR_ACCESS_DENIED) throw;
                *incomplete = true;
            }
        }
    }
}

static void enumerate_impl(const Grant& g, const Task& task, Ancestors& cache, const Check& check,
                           const Reserve& reserve, const Output* output, const EntriesOutput* entries_output) {
    Chain chain(g, task);
    Work work{};
    auto started = Clock::now();
    auto initial = chain.pin(&cache, work);
    auto directory = std::move(initial.back());
    alignas(FILE_ID_EXTD_DIR_INFO) std::array<unsigned char, 64 * 1024> raw{};
    auto mode = FileIdExtdDirectoryRestartInfo;
    unsigned skips = 0;
    Coverage coverage{};
    auto read = [&]() -> std::optional<std::vector<Name>> {
        Measure elapsed{work.page};
        check();
        if (!GetFileInformationByHandleEx(directory->handle.get(), mode, raw.data(), static_cast<DWORD>(raw.size()))) {
            DWORD code = GetLastError();
            if (code == ERROR_NO_MORE_FILES || code == ERROR_HANDLE_EOF) return std::nullopt;
            throw Error{code};
        }
        mode = FileIdExtdDirectoryInfo;
        return names(g, chain.path, raw.data(), raw.size(), entries_output ? &coverage : nullptr);
    };
    auto current = read();
    for (;;) {
        auto next = current ? read() : std::nullopt;
        const size_t count = current ? current->size() : 0;
        for (size_t first = 0; first < count || (first == 0 && !count && !next); first += max_rows) {
            { Measure pause{work.backpressure}; reserve([&] { initial.clear(); cache.clear(); }); }
            if (initial.empty()) initial = chain.pin(&cache, work);
            cache.expire();
            const size_t end = (std::min)(first + max_rows, count);
            const bool done = !next && end == count;
            Page page{task.job, 0, 0, 0, 0, done, {}};
            DirectoryBatch batch;
            if (entries_output) {
                batch.job = task.job; batch.done = done;
                batch.entries.reserve(end - first);
            }
            std::vector<Handle> leaves;
            // The cursor's physical directory is pinned. Raw directory metadata
            // is private until its leaves and their whole ancestry pass this batch gate.
            for (size_t i = first; i < end; ++i) {
                check();
                const auto& n = (*current)[i];
                try {
                    auto leaf = [&] {
                        Measure elapsed{work.acl};
                        return open_entry(g, join(chain.path, n.value), n.id, n.directory);
                    }();
                    auto row = facts(n, leaf, work);
                    if (entries_output) {
                        batch.entries.push_back({n.value, n.id, row.logical, row.allocated,
                            row.modified, row.created, row.flags, leaf.info.nNumberOfLinks});
                    } else encode(page.data, row);
                    leaves.emplace_back(std::move(leaf.handle));
                    ++page.rows;
                } catch (const Error& e) {
                    if (e.code == ERROR_ACCESS_DISABLED_BY_POLICY) { ++coverage.policy; continue; }
                    // The page names are an observation, not an atomic snapshot.
                    // A leaf that vanished, was replaced, or is pending deletion
                    // has no verified record. Keep its independently checked
                    // siblings and report partial coverage at a genuine EOF.
                    switch (e.code) {
                    case ERROR_FILE_NOT_FOUND:
                    case ERROR_PATH_NOT_FOUND:
                    case ERROR_DELETE_PENDING:
                    case ERROR_FILE_INVALID:
                        ++coverage.changed;
                        ++skips;
                        break;
                    case ERROR_ACCESS_DENIED:
                    case ERROR_SHARING_VIOLATION:
                        if (n.directory) ++coverage.denied_directories; else ++coverage.denied_files;
                        ++skips;
                        break;
                    default:
                        throw;
                    }
                }
            }
            // Fresh identity/LIST/marker/normalized checks, even on a cache hit.
            // Only one such chain per delivered sibling batch, including its EOF.
            auto final_ancestors = chain.pin(nullptr, work);
            check();
            page.work = work;
            auto span = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - started).count();
            page.elapsed_ns = static_cast<U64>(span) - work.backpressure;
            page.skipped = done ? skips : 0;
            if (entries_output) {
                batch.work = page.work; batch.elapsed_ns = page.elapsed_ns;
                if (done) batch.coverage = coverage;
                (*entries_output)(std::move(batch));
            } else (*output)(std::move(page));
            if (done) return;
            initial.clear();
            started = Clock::now(); work = {};
        }
        current = std::move(next);
    }
}
void enumerate(const Grant& g, const Task& task, Ancestors& cache, const Check& check,
               const Reserve& reserve, const Output& output) {
    enumerate_impl(g, task, cache, check, reserve, &output, nullptr);
}
void enumerate_entries(const Grant& g, const Task& task, Ancestors& cache, const Check& check,
                       const Reserve& reserve, const EntriesOutput& output) {
    enumerate_impl(g, task, cache, check, reserve, nullptr, &output);
}
}
