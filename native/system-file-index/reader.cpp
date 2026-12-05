#include "reader.h"
#include "layout_page.h"
#include "small_listing.h"
#include "verified_publication.h"
#include <winioctl.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <cstddef>
#include <cwchar>
#include <exception>
#include <limits>
#include <numeric>
#include <stdexcept>
#include <system_error>
#include <unordered_map>

namespace marvin_index {
namespace {
using Clock = std::chrono::steady_clock;
using Time = Clock::time_point;
using Number = std::uint64_t;
constexpr std::size_t max_names = 3000000;
constexpr std::size_t max_name_units = 70000000; // separate cap on private UTF-16 storage
constexpr std::size_t max_depth = 256;
constexpr std::size_t max_layout_page = 16 * 1024 * 1024;
constexpr DWORD directory_access = FILE_READ_ATTRIBUTES | FILE_LIST_DIRECTORY;
constexpr DWORD sharing = FILE_SHARE_READ | FILE_SHARE_WRITE;
constexpr DWORD safe_open = FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS;

static_assert(sizeof(wchar_t) == sizeof(char16_t));
static_assert(sizeof(FILE_LAYOUT_ENTRY) == 40 && offsetof(FILE_LAYOUT_ENTRY, FirstNameOffset) == 24);
static_assert(offsetof(FILE_LAYOUT_NAME_ENTRY, FileName) == 24);
static_assert(offsetof(STREAM_LAYOUT_ENTRY, EndOfFile) == 24 && offsetof(STREAM_LAYOUT_ENTRY, StreamIdentifier) == 48);
static_assert(offsetof(FILE_ID_EXTD_DIR_INFO, FileId) == 72 && offsetof(FILE_ID_EXTD_DIR_INFO, FileName) == 88);

[[noreturn]] void fail(DWORD code) {
    throw std::system_error(static_cast<int>(code), std::system_category());
}
void check(bool ok) { if (!ok) fail(GetLastError()); }
Number elapsed_ms(Time t) {
    return static_cast<Number>(std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now() - t).count());
}

class Handle {
public:
    explicit Handle(HANDLE value = INVALID_HANDLE_VALUE) noexcept : h(value) {}
    ~Handle() { if (*this) CloseHandle(h); }
    Handle(Handle&& other) noexcept : h(other.h) { other.h = INVALID_HANDLE_VALUE; }
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
    explicit operator bool() const noexcept { return h != nullptr && h != INVALID_HANDLE_VALUE; }
    HANDLE get() const noexcept { return h; }
private:
    HANDLE h;
};

class AsCaller {
public:
    explicit AsCaller(HANDLE token) { check(ImpersonateLoggedOnUser(token) != FALSE); }
    ~AsCaller() {
        if (!RevertToSelf()) {
            TerminateProcess(GetCurrentProcess(), ERROR_ACCESS_DENIED);
            std::terminate();
        }
    }
    AsCaller(const AsCaller&) = delete;
    AsCaller& operator=(const AsCaller&) = delete;
};

bool same_text(const std::wstring& a, const std::wstring& b) {
    return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_EQUAL;
}
bool forbidden_component(const std::wstring& value) {
    if (value.empty() || value.size() > 255 || value.front() == L'.' ||
        value.back() == L'.' || value.back() == L' ') return true;
    for (wchar_t c : value)
        if (c < 32 || wcschr(L"<>:\"/\\|?*", c)) return true;
    for (auto reserved : {L"$Recycle.Bin", L"System Volume Information", L"Startup", L"WinSxS"})
        if (same_text(value, reserved)) return true;
    std::wstring base = value.substr(0, value.find(L'.'));
    for (auto device : {L"CON", L"CONIN$", L"CONOUT$", L"PRN", L"AUX", L"NUL", L"CLOCK$"})
        if (same_text(base, device)) return true;
    if (base.size() == 4 && (same_text(base.substr(0, 3), L"COM") || same_text(base.substr(0, 3), L"LPT"))) {
        wchar_t last = base.back();
        if ((last >= L'0' && last <= L'9') || last == 0xb9 || last == 0xb2 || last == 0xb3) return true;
    }
    return false;
}

std::wstring normalized(HANDLE handle, DWORD flags) {
    std::wstring text(512, L'\0');
    for (;;) {
        DWORD count = GetFinalPathNameByHandleW(handle, text.data(), static_cast<DWORD>(text.size()), flags);
        if (!count || count > 32768) return {};
        if (count < text.size()) { text.resize(count); return text; }
        text.resize(count + 1);
    }
}

bool identity_of(HANDLE h, Number volume, Number file, bool directory, DWORD& attrs) {
    FILE_ATTRIBUTE_TAG_INFO info{};
    FILE_ID_INFO id{};
    if (!GetFileInformationByHandleEx(h, FileAttributeTagInfo, &info, sizeof(info)) ||
        !GetFileInformationByHandleEx(h, FileIdInfo, &id, sizeof(id))) return false;
    attrs = info.FileAttributes;
    if ((attrs & FILE_ATTRIBUTE_REPARSE_POINT) || bool(attrs & FILE_ATTRIBUTE_DIRECTORY) != directory) return false;
    Number low = 0, high = 0;
    std::memcpy(&low, id.FileId.Identifier, 8);
    std::memcpy(&high, id.FileId.Identifier + 8, 8);
    return high == 0 && low == file && id.VolumeSerialNumber == volume && GetFileType(h) == FILE_TYPE_DISK;
}

bool contains_marker(const std::wstring& dir, const wchar_t* marker) {
    const std::wstring path = dir + (dir.back() == L'\\' ? L"" : L"\\") + marker;
    auto attributes = GetFileAttributesW(path.c_str());
    if (attributes != INVALID_FILE_ATTRIBUTES) return true;
    auto error = GetLastError();
    return error != ERROR_FILE_NOT_FOUND && error != ERROR_PATH_NOT_FOUND;
}

bool private_profile(const std::wstring& path) {
    return contains_marker(path, L"core.sqlite") &&
           (contains_marker(path, L"settings.json") || contains_marker(path, L"system.sqlite") ||
            contains_marker(path, L"instance.json"));
}

bool denied_directory(const std::wstring& dos, const std::vector<std::wstring>& deny) {
    // Each component is checked separately, with Windows ordinal case comparison.
    return std::any_of(deny.begin(), deny.end(), [&](const auto& p) { return same_text(dos, p); });
}

struct Alias {
    Number id, parent, size_hint;
    bool directory;
    std::wstring name;
};
class Candidates {
public:
    bool add(layout::File&& f, Number root_id) {
        if ((f.attributes & FILE_ATTRIBUTE_REPARSE_POINT) || f.id == root_id || !f.id) return true;
        const bool is_directory = (f.attributes & FILE_ATTRIBUTE_DIRECTORY) != 0;
        for (const auto& alias : f.names) {
            std::wstring name(alias.name.begin(), alias.name.end());
            if (forbidden_component(name) || !alias.parent || alias.parent == f.id ||
                (alias.parent == root_id && name.front() == L'$')) continue;
            if (all.size() >= max_names || name.size() > max_name_units - used_units) return false;
            if (is_directory) {
                auto [it, added] = directories.emplace(f.id, all.size());
                // Directory aliases cannot be guessed. Ambiguous links are not traversed.
                if (!added) { it->second = unknown; continue; }
            }
            used_units += name.size();
            all.push_back({f.id, alias.parent, f.size_hint, is_directory, std::move(name)});
        }
        return true;
    }
    const Alias* dir(Number id) const {
        auto it = directories.find(id);
        return it == directories.end() || it->second == unknown ? nullptr : &all[it->second];
    }
    std::vector<Alias> all;
private:
    static constexpr std::size_t unknown = std::numeric_limits<std::size_t>::max();
    std::unordered_map<Number, std::size_t> directories;
    std::size_t used_units = 0;
};

std::wstring approved_volume(const std::wstring& dos_root, RootIdentity expected,
                             const std::vector<std::wstring>& deny) {
    const std::wstring root = L"\\\\?\\" + dos_root;
    if (GetDriveTypeW(dos_root.c_str()) != DRIVE_FIXED || denied_directory(dos_root, deny)) fail(ERROR_ACCESS_DENIED);
    Handle h(CreateFileW(root.c_str(), directory_access, sharing, nullptr, OPEN_EXISTING, safe_open, nullptr));
    if (!h) fail(GetLastError());
    DWORD attributes{};
    if (!identity_of(h.get(), expected.volume, expected.file, true, attributes) ||
        normalized(h.get(), VOLUME_NAME_DOS) != root || private_profile(root)) fail(ERROR_ACCESS_DENIED);
    wchar_t fs[32]{};
    check(GetVolumeInformationByHandleW(h.get(), nullptr, 0, nullptr, nullptr, nullptr, fs, 32) != FALSE);
    if (wcscmp(fs, L"NTFS") != 0) fail(ERROR_NOT_SUPPORTED);
    auto guid = normalized(h.get(), VOLUME_NAME_GUID);
    // Accept only a kernel-returned local volume GUID root. A SUBST folder or
    // device namespace alias must not turn its scope into access to the full volume.
    const std::wstring prefix = L"\\\\?\\Volume{";
    if (guid.size() != prefix.size() + 38 || guid.compare(0, prefix.size(), prefix) ||
        guid.substr(guid.size() - 2) != L"}\\") fail(ERROR_NOT_SUPPORTED);
    for (std::size_t i = 0; i < 36; ++i) {
        wchar_t c = guid[prefix.size() + i];
        const bool dash = i == 8 || i == 13 || i == 18 || i == 23;
        if (dash ? c != L'-' : !((c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'f') ||
                                   (c >= L'A' && c <= L'F'))) fail(ERROR_NOT_SUPPORTED);
    }
    guid.pop_back();
    return guid;
}

DWORD layout_page(HANDLE volume, QUERY_FILE_LAYOUT_INPUT& in, std::vector<unsigned char>& buffer,
                  DWORD& bytes, Time limit, const std::function<bool()>& cancelled) {
    Handle done(CreateEventW(nullptr, TRUE, FALSE, nullptr));
    if (!done) fail(GetLastError());
    OVERLAPPED op{};
    op.hEvent = done.get();
    if (DeviceIoControl(volume, FSCTL_QUERY_FILE_LAYOUT, &in, sizeof(in), buffer.data(),
                        static_cast<DWORD>(buffer.size()), &bytes, &op)) return ERROR_SUCCESS;
    DWORD result = GetLastError();
    if (result != ERROR_IO_PENDING) return result;
    for (;;) {
        DWORD wait = WaitForSingleObject(done.get(), 100);
        if (wait == WAIT_OBJECT_0)
            return GetOverlappedResult(volume, &op, &bytes, FALSE) ? ERROR_SUCCESS : GetLastError();
        if (wait != WAIT_TIMEOUT || Clock::now() >= limit || cancelled()) {
            CancelIoEx(volume, &op);
            // Keep the OVERLAPPED and its buffer alive until the kernel releases them.
            GetOverlappedResult(volume, &op, &bytes, TRUE);
            return ERROR_CANCELLED;
        }
    }
}

bool collect(const std::wstring& device, Number root, Candidates& candidates, Time limit,
             const std::function<bool()>& cancelled) {
    Handle volume(CreateFileW(device.c_str(), GENERIC_READ, sharing | FILE_SHARE_DELETE, nullptr,
                              OPEN_EXISTING, FILE_FLAG_OVERLAPPED, nullptr));
    if (!volume) fail(GetLastError());
    QUERY_FILE_LAYOUT_INPUT in{};
    in.FilterType = QUERY_FILE_LAYOUT_FILTER_TYPE_NONE;
    in.Flags = QUERY_FILE_LAYOUT_RESTART | QUERY_FILE_LAYOUT_INCLUDE_NAMES |
               QUERY_FILE_LAYOUT_INCLUDE_STREAMS | QUERY_FILE_LAYOUT_INCLUDE_STREAMS_WITH_NO_CLUSTERS_ALLOCATED;
    std::vector<unsigned char> buffer(1024 * 1024);
    for (;;) {
        if (cancelled()) fail(ERROR_CANCELLED);
        if (Clock::now() >= limit) return false;
        DWORD bytes = 0;
        DWORD result = layout_page(volume.get(), in, buffer, bytes, limit, cancelled);
        if (result == ERROR_HANDLE_EOF) return true;
        if (result == ERROR_INSUFFICIENT_BUFFER && buffer.size() < max_layout_page) {
            buffer.resize(buffer.size() * 2);
            continue;
        }
        if (result != ERROR_SUCCESS) fail(result);
        if (bytes > buffer.size()) fail(ERROR_INVALID_DATA);
        bool space = true;
        layout::parse({buffer.data(), bytes}, [&](layout::File&& f) {
            if (space) space = candidates.add(std::move(f), root);
        });
        if (!space) return false;
        in.Flags &= ~QUERY_FILE_LAYOUT_RESTART;
    }
}

class DirectoryChain {
public:
    explicit DirectoryChain(const std::wstring& guid) : volume_guid(guid) {}
    std::wstring physical_path(const std::wstring& dos_name) const {
        return volume_guid + dos_name.substr(2);
    }
    std::pair<Number, std::int64_t> journal_cut() const {
        // Same unprivileged FSCTL and root as ntfs_journal.bounds(). Return
        // only the journal identity and starting boundary, never USN names.
        alignas(8) std::array<unsigned char, 128> data{};
        DWORD bytes{};
        if (!DeviceIoControl(pins.front().handle.get(), FSCTL_QUERY_USN_JOURNAL, nullptr, 0,
                             data.data(), static_cast<DWORD>(data.size()), &bytes, nullptr) || bytes < 32) return {};
        layout::Bytes value{data.data(), bytes};
        auto journal = value.read<Number>(0);
        auto cut = value.read<std::int64_t>(16);
        if (!journal || cut <= 0) return {};
        return {journal, cut};
    }
    Handle checked_entry(const std::wstring& name, Number volume, Number file, bool directory,
                         const std::vector<std::wstring>& deny, DWORD share, DWORD& attrs) const {
        if (denied_directory(name, deny)) return Handle();
        const auto path = physical_path(name);
        Handle h(CreateFileW(path.c_str(), directory ? directory_access : FILE_READ_ATTRIBUTES,
                             share, nullptr, OPEN_EXISTING, safe_open, nullptr));
        if (!h || !identity_of(h.get(), volume, file, directory, attrs) ||
            normalized(h.get(), VOLUME_NAME_DOS) != L"\\\\?\\" + name ||
            (directory && private_profile(path))) return Handle();
        return h;
    }
    bool recheck_frame(Number volume, Number file, const std::wstring& target, bool directory,
                       const std::vector<std::wstring>& deny, std::vector<Handle>& keep) const {
        DWORD attrs{};
        for (const auto& p : pins) {
            auto h = checked_entry(dos.substr(0, p.length), volume, p.file, true, deny, sharing, attrs);
            if (!h) return false;
            keep.push_back(std::move(h));
        }
        auto h = checked_entry(target, volume, file, directory, deny, sharing, attrs);
        if (!h) return false;
        keep.push_back(std::move(h));
        return true;
    }
    bool open(const Candidates& candidates, Number parent, RootIdentity root,
              const std::wstring& root_name, const std::vector<std::wstring>& deny) {
        std::vector<const Alias*> ancestors;
        while (parent != root.file) {
            const auto* node = candidates.dir(parent);
            if (!node || ancestors.size() == max_depth) return false;
            ancestors.push_back(node);
            parent = node->parent;
        }
        dos = root_name;
        if (!pin(root.volume, root.file, deny)) return false;
        for (auto i = ancestors.rbegin(); i != ancestors.rend(); ++i) {
            if (dos.back() != L'\\') dos += L'\\';
            dos += (*i)->name;
            if (dos.size() > 32000 || !pin(root.volume, (*i)->id, deny)) return false;
        }
        return true;
    }
    std::wstring dos;
private:
    const std::wstring& volume_guid;
    struct Pin { Handle handle; std::size_t length; Number file; };
    std::vector<Pin> pins;
    bool pin(Number volume, Number file, const std::vector<std::wstring>& deny) {
        DWORD attrs{};
        auto h = checked_entry(dos, volume, file, true, deny, sharing, attrs);
        if (!h) return false;
        pins.push_back({std::move(h), dos.size(), file});
        return true;
    }
};

bool list_small(HANDLE dir, std::vector<listing::Observed>& rows, std::size_t wire_bytes,
                const std::function<bool()>& cancelled, Time deadline) {
    alignas(8) std::array<unsigned char, 16 * 1024> buffer{};
    auto mode = FileIdExtdDirectoryRestartInfo;
    for (unsigned pages = 0; pages < 67; ++pages) {
        if (cancelled()) fail(ERROR_CANCELLED);
        if (Clock::now() >= deadline) return false;
        if (!GetFileInformationByHandleEx(dir, mode, buffer.data(), static_cast<DWORD>(buffer.size()))) {
            auto error = GetLastError();
            return error == ERROR_NO_MORE_FILES || error == ERROR_HANDLE_EOF;
        }
        mode = FileIdExtdDirectoryInfo;
        if (!listing::append_page({buffer.data(), buffer.size()}, rows, wire_bytes)) return false;
    }
    return false;
}

bool verify_listing(const DirectoryChain& chain, const std::wstring& dos, HANDLE directory, RootIdentity root,
                    const std::vector<std::wstring>& deny, const std::function<bool()>& cancelled, Time deadline,
                    Entry& result, std::vector<Handle>& pins, Clock::duration& size_time) {
    const auto path = chain.physical_path(dos);
    // Capture a lower bound BEFORE listing. The normal worker owns journal
    // continuity, ticket serials, and catch-up of changes after this fence.
    const auto cut = chain.journal_cut();
    FILE_BASIC_INFO before{}, after{};
    if (!GetFileInformationByHandleEx(directory, FileBasicInfo, &before, sizeof(before))) return false;
    std::vector<listing::Observed> rows;
    if (!list_small(directory, rows, 64 + result.path.size() * 2, cancelled, deadline) || rows.empty())
        return false;
    std::vector<ListingFile> files;
    for (const auto& r : rows) {
        if (cancelled()) fail(ERROR_CANCELLED);
        if (Clock::now() >= deadline) return false;
        std::wstring name(r.name.begin(), r.name.end());
        if (forbidden_component(name)) return false;
        if (std::any_of(files.begin(), files.end(), [&](const ListingFile& f) {
            return f.file_id == r.id || same_text(f.name, name);
        })) return false;
        const auto child = dos + L"\\" + name;
        if (child.size() > 32000 || denied_directory(child, deny)) return false;
        // Refuse a file already open for writing or deletion. Keep every leaf
        // until the single complete-directory frame has been sent.
        DWORD attrs{};
        auto h = chain.checked_entry(child, root.volume, r.id, false, deny, FILE_SHARE_READ, attrs);
        FILE_STANDARD_INFO standard{};
        FILE_BASIC_INFO basic{};
        if (!h || (attrs & ~listing::ordinary_attributes)) return false;
        auto started = Clock::now();
        bool known = GetFileInformationByHandleEx(h.get(), FileStandardInfo, &standard, sizeof(standard)) &&
                     GetFileInformationByHandleEx(h.get(), FileBasicInfo, &basic, sizeof(basic));
        size_time += Clock::now() - started;
        if (!known || !basic.FileAttributes || (basic.FileAttributes & ~listing::ordinary_attributes) ||
            standard.Directory || standard.DeletePending || standard.NumberOfLinks != 1 ||
            standard.EndOfFile.QuadPart != r.logical || standard.AllocationSize.QuadPart != r.allocated ||
            basic.LastWriteTime.QuadPart != r.modified || basic.CreationTime.QuadPart != r.created) return false;
        files.push_back({std::move(name), r.id, static_cast<Number>(r.logical), static_cast<Number>(r.allocated),
                         *listing::unix_ns(r.modified), *listing::unix_ns(r.created)});
        pins.push_back(std::move(h));
    }
    if (private_profile(path) || !GetFileInformationByHandleEx(directory, FileBasicInfo, &after, sizeof(after)) ||
        before.ChangeTime.QuadPart != after.ChangeTime.QuadPart ||
        before.LastWriteTime.QuadPart != after.LastWriteTime.QuadPart) return false;
    result.children = std::move(files);
    result.journal_id = cut.first;
    result.journal_cut = cut.second;
    return true;
}

bool empty_directory(HANDLE directory) {
    alignas(FILE_ID_BOTH_DIR_INFO) std::array<unsigned char, 4096> bytes{};
    auto command = FileIdBothDirectoryRestartInfo;
    for (int attempt = 0; attempt < 3; ++attempt) {
        if (!GetFileInformationByHandleEx(directory, command, bytes.data(), static_cast<DWORD>(bytes.size()))) {
            DWORD error = GetLastError();
            return error == ERROR_NO_MORE_FILES || error == ERROR_HANDLE_EOF;
        }
        command = FileIdBothDirectoryInfo;
        std::size_t pos = 0;
        constexpr std::size_t prefix = offsetof(FILE_ID_BOTH_DIR_INFO, FileName);
        for (;;) {
            if (pos > bytes.size() - prefix) return false;
            const auto* row = reinterpret_cast<const FILE_ID_BOTH_DIR_INFO*>(bytes.data() + pos);
            DWORD length = row->FileNameLength;
            if (!length || length % sizeof(wchar_t) || length > bytes.size() - pos - prefix) return false;
            bool dot = length == 2 && row->FileName[0] == L'.';
            bool dot_dot = length == 4 && row->FileName[0] == L'.' && row->FileName[1] == L'.';
            if (!dot && !dot_dot) return false;
            DWORD next = row->NextEntryOffset;
            if (!next) break;
            if (next % 8 || next < prefix + length || next > bytes.size() - pos) return false;
            pos += next;
        }
    }
    return false;
}

std::optional<Number> allocated_size(const std::wstring& path, DWORD attrs, const FILE_STANDARD_INFO& info) {
    if (!(attrs & (FILE_ATTRIBUTE_SPARSE_FILE | FILE_ATTRIBUTE_COMPRESSED))) {
        if (info.AllocationSize.QuadPart < 0) return std::nullopt;
        return static_cast<Number>(info.AllocationSize.QuadPart);
    }
    // All ancestors and the leaf are pinned without FILE_SHARE_DELETE.
    DWORD high{};
    SetLastError(ERROR_SUCCESS);
    DWORD low = GetCompressedFileSizeW(path.c_str(), &high);
    if (low == INVALID_FILE_SIZE && GetLastError() != ERROR_SUCCESS) return std::nullopt;
    return (static_cast<Number>(high) << 32) | low;
}

bool verify_leaf(const DirectoryChain& chain, const Alias& alias, RootIdentity root,
                 const std::vector<std::wstring>& deny, std::size_t child_hint,
                 const std::function<bool()>& cancelled, Time deadline,
                 const std::function<bool(const Entry&)>& emit, Clock::duration& size_time) {
    const std::wstring dos = chain.dos + (chain.dos.back() == L'\\' ? L"" : L"\\") + alias.name;
    if (dos.size() > 32000) return true;
    const std::wstring path = chain.physical_path(dos);
    DWORD attrs{};
    auto h = chain.checked_entry(dos, root.volume, alias.id, alias.directory, deny, sharing, attrs);
    if (!h) return true;
    Entry row{dos.substr(3), alias.id, 0, std::nullopt, alias.directory};
    std::vector<Handle> pins;
    if (alias.directory) {
        if (!child_hint) {
            // Bind the actual, unfiltered listing to its starting journal tail.
            const auto cut = chain.journal_cut();
            if (empty_directory(h.get())) {
                row.empty = true;
                row.journal_id = cut.first;
                row.journal_cut = cut.second;
            }
        } else if (child_hint <= listing::maximum_files) {
            verify_listing(chain, dos, h.get(), root, deny, cancelled, deadline, row, pins, size_time);
        }
    } else {
        auto t = Clock::now();
        FILE_STANDARD_INFO info{};
        bool known = GetFileInformationByHandleEx(h.get(), FileStandardInfo, &info, sizeof(info)) &&
                     !info.DeletePending && info.EndOfFile.QuadPart >= 0;
        if (known) {
            row.logical = static_cast<Number>(info.EndOfFile.QuadPart);
            row.allocated = allocated_size(path, attrs, info);
        }
        size_time += Clock::now() - t;
        if (!known) return true;
    }
    // An existing handle survives DACL changes. Reopen each child of this ONE
    // bounded frame under the original token; if any child is no longer
    // eligible, publish only the directory via its own fresh authorization.
    auto check_child = [&](const ListingFile& child) {
        if (cancelled()) fail(ERROR_CANCELLED);
        if (Clock::now() >= deadline) return false;
        auto leaf = chain.checked_entry(dos + L"\\" + child.name, root.volume, child.file_id,
                                        false, deny, FILE_SHARE_READ, attrs);
        if (!leaf || (attrs & ~listing::ordinary_attributes)) return false;
        pins.push_back(std::move(leaf));
        return true;
    };
    // Fresh LIST/marker checks for *every* transfer (also F and ordinary G).
    // Previously acquired directory handles pin identity but cannot establish
    // current ACLs. Keep the freshly opened chain until the single write ends.
    auto check_frame = [&] {
        if (cancelled()) fail(ERROR_CANCELLED);
        if (Clock::now() >= deadline || !chain.recheck_frame(root.volume, alias.id, dos, alias.directory, deny, pins))
            return false;
        if (cancelled()) fail(ERROR_CANCELLED);
        return Clock::now() < deadline;
    };
    return publish_current(row, check_child, check_frame, emit);
}
} // namespace

ReaderStats enumerate_layout(wchar_t drive_letter, RootIdentity approved_root, HANDLE original_token,
                             const std::vector<std::wstring>& denied_absolute,
                             const std::function<bool()>& cancelled,
                             const std::function<bool(const Entry&)>& emit) {
    if (drive_letter < L'A' || drive_letter > L'Z' || !approved_root.volume || !approved_root.file ||
        !original_token || denied_absolute.size() > 256 || !cancelled || !emit) fail(ERROR_INVALID_PARAMETER);
    TOKEN_ELEVATION elevation{};
    DWORD received = 0;
    check(GetTokenInformation(original_token, TokenElevation, &elevation, sizeof(elevation), &received) != FALSE);
    if (elevation.TokenIsElevated) fail(ERROR_ACCESS_DENIED);
    const std::wstring root = std::wstring(1, drive_letter) + L":\\";
    std::wstring device;
    {
        AsCaller as(original_token);
        device = approved_volume(root, approved_root, denied_absolute);
    }
    const auto select_started = Clock::now();
    const auto deadline = select_started + std::chrono::minutes(5);
    Candidates candidates;
    ReaderStats stats;
    bool all_selected = collect(device, approved_root.file, candidates, deadline, cancelled);
    // The privileged volume handle is now closed. No subsequent path or ID from this
    // private candidate set can be published without a fresh original-user open.
    AsCaller as(original_token);
    if (!same_text(device, approved_volume(root, approved_root, denied_absolute))) fail(ERROR_ACCESS_DENIED);
    std::vector<std::size_t> order(candidates.all.size());
    std::iota(order.begin(), order.end(), std::size_t{0});
    auto rank = [&](std::size_t left, std::size_t right) {
        const auto& a = candidates.all[left];
        const auto& b = candidates.all[right];
        if (a.size_hint != b.size_hint) return a.size_hint < b.size_hint;
        return a.directory && !b.directory;
    };
    std::make_heap(order.begin(), order.end(), rank);
    // MFT-derived emptiness is never trusted; it is only a probe candidate.
    std::unordered_map<Number, unsigned> child_hints;
    for (const auto& a : candidates.all) {
        auto& count = child_hints[a.parent];
        if (a.directory) count = listing::maximum_files + 1;
        else if (count <= listing::maximum_files) ++count;
    }
    stats.select_ms = elapsed_ms(select_started);
    auto verify_started = Clock::now();
    Clock::duration size_time{};
    std::size_t published_files = 0;
    auto publish = [&](const Entry& row) {
        if (!emit(row)) return false;
        if (!row.directory) ++published_files;
        return true;
    };
    auto check_one = [&](const DirectoryChain& chain, const Alias& a) {
        if (cancelled()) fail(ERROR_CANCELLED);
        auto hint = child_hints.find(a.id);
        auto children = hint != child_hints.end() ? hint->second : 0;
        if (!verify_leaf(chain, a, approved_root, denied_absolute, children, cancelled, deadline, publish, size_time))
            fail(ERROR_CANCELLED);
    };
    // Large protected files must not consume all 32 preview positions. Cap failed
    // probes to leave time for groups whose total is spread across small files.
    std::size_t attempted = 0;
    while (!order.empty() && published_files < 32 && attempted < 1024 && Clock::now() < deadline) {
        if (cancelled()) fail(ERROR_CANCELLED);
        std::pop_heap(order.begin(), order.end(), rank);
        const auto& a = candidates.all[order.back()];
        order.pop_back();
        ++attempted;
        DirectoryChain chain(device);
        if (chain.open(candidates, a.parent, approved_root, root, denied_absolute)) check_one(chain, a);
    }
    auto group = [&](std::size_t l, std::size_t r) {
        const auto& a = candidates.all[l];
        const auto& b = candidates.all[r];
        if (a.parent != b.parent) return a.parent < b.parent;
        return a.name < b.name;
    };
    std::sort(order.begin(), order.end(), group);
    std::size_t at = 0;
    while (at < order.size() && Clock::now() < deadline) {
        if (cancelled()) fail(ERROR_CANCELLED);
        const Number parent = candidates.all[order[at]].parent;
        DirectoryChain chain(device);
        bool visible = chain.open(candidates, parent, approved_root, root, denied_absolute);
        // Retain shared protections only within a bounded publication group.
        std::size_t end = std::min(at + 16, order.size());
        while (at < end && candidates.all[order[at]].parent == parent && Clock::now() < deadline) {
            if (visible) check_one(chain, candidates.all[order[at]]);
            ++at;
        }
    }
    auto verification = Clock::now() - verify_started;
    stats.size_ms = static_cast<Number>(std::chrono::duration_cast<std::chrono::milliseconds>(size_time).count());
    stats.verify_ms = static_cast<Number>(
        std::chrono::duration_cast<std::chrono::milliseconds>(verification - size_time).count());
    stats.exhausted = all_selected && at == order.size() && Clock::now() < deadline;
    return stats;
}
} // namespace marvin_index
