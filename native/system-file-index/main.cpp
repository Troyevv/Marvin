// One foreground, metadata-only request. The elevated token is used to query the
// NTFS layout; permission to release each result belongs to the pipe client.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <sddl.h>
#include <shlobj.h>
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <limits>
#include <memory>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

#include "reader.h"

namespace {
using Bytes = std::vector<unsigned char>;
constexpr DWORD request_limit = 256 * 1024;
constexpr ULONGLONG max_session_ms = 15 * 60 * 1000;
static_assert(sizeof(wchar_t) == 2, "Windows UTF-16 wire format is required");

[[noreturn]] void fail(DWORD code) {
    throw std::system_error(static_cast<int>(code ? code : ERROR_GEN_FAILURE), std::system_category());
}
void require(BOOL result) {
    if (!result) fail(GetLastError());
}

class Handle {
    HANDLE value_;
public:
    explicit Handle(HANDLE handle = nullptr) : value_(handle) {}
    ~Handle() { if (value_ && value_ != INVALID_HANDLE_VALUE) CloseHandle(value_); }
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
    Handle(Handle&& h) noexcept : value_(h.value_) { h.value_ = nullptr; }
    HANDLE get() const { return value_; }
};

struct LocalFreeDeleter { void operator()(void* p) const { LocalFree(p); } };
struct ComFreeDeleter { void operator()(void* p) const { CoTaskMemFree(p); } };

Handle process_token(HANDLE process) {
    HANDLE token{};
    require(OpenProcessToken(process, TOKEN_QUERY, &token));
    return Handle(token);
}
Bytes token_information(HANDLE token, TOKEN_INFORMATION_CLASS type) {
    DWORD size{};
    if (GetTokenInformation(token, type, nullptr, 0, &size) ||
        GetLastError() != ERROR_INSUFFICIENT_BUFFER || !size || size > (1u << 20)) {
        fail(ERROR_INVALID_DATA);
    }
    Bytes data(size);
    require(GetTokenInformation(token, type, data.data(), size, &size));
    return data;
}
template<class T>
T token_value(HANDLE token, TOKEN_INFORMATION_CLASS type) {
    T value{};
    DWORD size{};
    require(GetTokenInformation(token, type, &value, sizeof(value), &size));
    if (size != sizeof(value)) fail(ERROR_INVALID_DATA);
    return value;
}
bool elevated(HANDLE token) {
    return token_value<TOKEN_ELEVATION>(token, TokenElevation).TokenIsElevated != 0;
}
DWORD ordinary_integrity(HANDLE token) {
    if (elevated(token)) fail(ERROR_ACCESS_DENIED);
    const auto data = token_information(token, TokenIntegrityLevel);
    auto sid = reinterpret_cast<const TOKEN_MANDATORY_LABEL*>(data.data())->Label.Sid;
    if (!IsValidSid(sid)) fail(ERROR_INVALID_SID);
    const auto count = *GetSidSubAuthorityCount(sid);
    if (!count) fail(ERROR_INVALID_SID);
    const auto integrity = *GetSidSubAuthority(sid, count - 1);
    if (integrity >= SECURITY_MANDATORY_HIGH_RID) fail(ERROR_ACCESS_DENIED);
    return integrity;
}
PSID user_sid(const Bytes& data) {
    return reinterpret_cast<const TOKEN_USER*>(data.data())->User.Sid;
}
std::wstring known_folder(REFKNOWNFOLDERID id, HANDLE token = nullptr) {
    PWSTR raw{};
    const HRESULT hr = SHGetKnownFolderPath(id, KF_FLAG_DONT_VERIFY, token, &raw);
    std::unique_ptr<wchar_t, ComFreeDeleter> path(raw);
    if (FAILED(hr) || !path || !*path) fail(ERROR_PATH_NOT_FOUND);
    return path.get();
}
bool equal_ci(const std::wstring& a, const std::wstring& b) {
    return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_EQUAL;
}
std::wstring image_path() {
    std::vector<wchar_t> path(32768);
    DWORD n = GetModuleFileNameW(nullptr, path.data(), static_cast<DWORD>(path.size()));
    if (!n || n == path.size()) fail(ERROR_BAD_PATHNAME);
    return {path.data(), n};
}
bool valid_nonce(std::wstring_view nonce) {
    return nonce.size() == 32 && std::all_of(nonce.begin(), nonce.end(), [](wchar_t c) {
        return (c >= L'0' && c <= L'9') || (c >= L'a' && c <= L'f');
    });
}
DWORD parse_pid(std::wstring_view value) {
    if (value.empty() || value.size() > 10) fail(ERROR_INVALID_PARAMETER);
    uint64_t result = 0;
    for (wchar_t c : value) {
        if (c < L'0' || c > L'9') fail(ERROR_INVALID_PARAMETER);
        result = result * 10 + c - L'0';
    }
    if (result == 0 || result > MAXDWORD) fail(ERROR_INVALID_PARAMETER);
    return static_cast<DWORD>(result);
}

class Impersonation {
public:
    explicit Impersonation(HANDLE source, bool named_pipe) {
        require(named_pipe ? ImpersonateNamedPipeClient(source) : ImpersonateLoggedOnUser(source));
    }
    ~Impersonation() {
        if (!RevertToSelf()) {
            TerminateProcess(GetCurrentProcess(), ERROR_CANNOT_IMPERSONATE);
            std::terminate();
        }
    }
    Impersonation(const Impersonation&) = delete;
};
void require_peer(HANDLE pipe, HANDLE expected_process, DWORD expected_pid) {
    ULONG connected{};
    require(GetNamedPipeClientProcessId(pipe, &connected));
    if (connected != expected_pid || WaitForSingleObject(expected_process, 0) != WAIT_TIMEOUT)
        fail(ERROR_ACCESS_DENIED);
}
Handle original_token(HANDLE pipe, HANDLE expected_process, DWORD expected_pid, DWORD expected_session) {
    require_peer(pipe, expected_process, expected_pid);
    Impersonation caller(pipe, true);
    HANDLE borrowed{};
    require(OpenThreadToken(GetCurrentThread(), TOKEN_QUERY | TOKEN_DUPLICATE, TRUE, &borrowed));
    Handle source(borrowed);
    if (token_value<SECURITY_IMPERSONATION_LEVEL>(source.get(), TokenImpersonationLevel) < SecurityImpersonation)
        fail(ERROR_BAD_IMPERSONATION_LEVEL);
    // Query the original process as its own authenticated user. An alternate
    // UAC administrator need not be allowed to open that user's access token.
    const auto process_user = process_token(expected_process);
    if (ordinary_integrity(source.get()) != ordinary_integrity(process_user.get()) ||
        token_value<DWORD>(source.get(), TokenSessionId) != expected_session ||
        token_value<DWORD>(process_user.get(), TokenSessionId) != expected_session) fail(ERROR_ACCESS_DENIED);
    const auto user = token_information(source.get(), TokenUser);
    const auto process_identity = token_information(process_user.get(), TokenUser);
    const auto a = token_value<TOKEN_STATISTICS>(source.get(), TokenStatistics).AuthenticationId;
    const auto b = token_value<TOKEN_STATISTICS>(process_user.get(), TokenStatistics).AuthenticationId;
    if (!EqualSid(user_sid(user), user_sid(process_identity)) || a.LowPart != b.LowPart ||
        a.HighPart != b.HighPart) fail(ERROR_ACCESS_DENIED);
    HANDLE duplicate{};
    require(DuplicateTokenEx(source.get(), TOKEN_QUERY | TOKEN_IMPERSONATE | TOKEN_DUPLICATE,
                             nullptr, SecurityImpersonation, TokenImpersonation, &duplicate));
    return Handle(duplicate);
}

Handle create_pipe(const std::wstring& nonce) {
    // Bootstrap access permits only local authenticated client reads and writes.
    // FILE_GENERIC_WRITE would also grant FILE_CREATE_PIPE_INSTANCE. A peer
    // must match the held PID and original user token before any response.
    constexpr wchar_t acl[] = L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x12008b;;;AU)S:(ML;;NW;;;ME)";
    PSECURITY_DESCRIPTOR raw{};
    require(ConvertStringSecurityDescriptorToSecurityDescriptorW(acl, SDDL_REVISION_1,
                                                                  &raw, nullptr));
    std::unique_ptr<void, LocalFreeDeleter> descriptor(raw);
    SECURITY_ATTRIBUTES sa{sizeof(sa), descriptor.get(), FALSE};
    const std::wstring name = L"\\\\.\\pipe\\Marvin.FileIndex.v1." + nonce;
    HANDLE handle = CreateNamedPipeW(name.c_str(), PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE |
                                     FILE_FLAG_OVERLAPPED, PIPE_TYPE_BYTE | PIPE_READMODE_BYTE |
                                     PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS, 1, 128 * 1024,
                                     request_limit, 0, &sa);
    if (handle == INVALID_HANDLE_VALUE) fail(GetLastError());
    return Handle(handle);
}

// Each operation has a bounded wait. Once issued, its OVERLAPPED and buffer stay
// alive until Windows confirms cancellation or completion.
class Channel {
    HANDLE pipe_, process_;
    Handle event_;
    ULONGLONG deadline_;
    DWORD wait_for(OVERLAPPED& op, DWORD timeout) {
        const auto now = GetTickCount64();
        DWORD remaining = now < deadline_ ? static_cast<DWORD>(deadline_ - now) : 0;
        const HANDLE signals[] = {op.hEvent, process_};
        const DWORD result = WaitForMultipleObjects(2, signals, FALSE, std::min(timeout, remaining));
        DWORD size{};
        if (result == WAIT_OBJECT_0) {
            require(GetOverlappedResult(pipe_, &op, &size, FALSE));
            return size;
        }
        const DWORD error = result == WAIT_TIMEOUT ? ERROR_TIMEOUT : ERROR_OPERATION_ABORTED;
        CancelIoEx(pipe_, &op);
        GetOverlappedResult(pipe_, &op, &size, TRUE);
        fail(error);
    }
    static Handle make_event() {
        HANDLE h = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        if (!h) fail(GetLastError());
        return Handle(h);
    }
public:
    Channel(HANDLE pipe, HANDLE process)
        : pipe_(pipe), process_(process), event_(make_event()), deadline_(GetTickCount64() + max_session_ms) {}
    void connect() {
        OVERLAPPED op{};
        op.hEvent = event_.get();
        if (ConnectNamedPipe(pipe_, &op)) return;
        const auto error = GetLastError();
        if (error == ERROR_PIPE_CONNECTED) return;
        if (error != ERROR_IO_PENDING) fail(error);
        wait_for(op, 20000);
    }
    bool cancelled() const {
        DWORD extra{};
        return GetTickCount64() >= deadline_ || WaitForSingleObject(process_, 0) != WAIT_TIMEOUT ||
               !PeekNamedPipe(pipe_, nullptr, 0, nullptr, &extra, nullptr) || extra != 0;
    }
    void transfer(bool write, void* data, DWORD size, DWORD timeout = 10000) {
        auto cursor = static_cast<unsigned char*>(data);
        while (size) {
            OVERLAPPED op{};
            op.hEvent = event_.get();
            require(ResetEvent(event_.get()));
            DWORD done{};
            BOOL ok = write ? WriteFile(pipe_, cursor, size, &done, &op)
                            : ReadFile(pipe_, cursor, size, &done, &op);
            if (!ok) {
                const DWORD error = GetLastError();
                if (error != ERROR_IO_PENDING) fail(error);
                done = wait_for(op, timeout);
            }
            if (!done || done > size) fail(ERROR_BROKEN_PIPE);
            size -= done;
            cursor += done;
        }
    }
    Bytes request() {
        DWORD size{};
        transfer(false, &size, sizeof(size));
        if (size < 23 || size > request_limit) fail(ERROR_INVALID_DATA);
        Bytes request(size);
        transfer(false, request.data(), size);
        return request;
    }
    void send(Bytes& frames) {
        if (!frames.empty()) {
            transfer(true, frames.data(), static_cast<DWORD>(frames.size()));
            frames.clear();
        }
    }
    void await_close() {
        // Do not disconnect a pipe containing the last frame before the consumer
        // reads it. Unlike FlushFileBuffers this wait is bounded for a hung peer.
        unsigned char unused{};
        try { transfer(false, &unused, 1, 3000); }
        catch (const std::system_error&) {}
    }
};

template<class T>
T take(const Bytes& data, size_t& offset) {
    if (offset > data.size() || data.size() - offset < sizeof(T)) fail(ERROR_INVALID_DATA);
    T item{};
    memcpy(&item, data.data() + offset, sizeof(T));
    offset += sizeof(T);
    return item;
}
template<class T>
void append(Bytes& data, T item) {
    const auto bytes = reinterpret_cast<const unsigned char*>(&item);
    data.insert(data.end(), bytes, bytes + sizeof(item));
}
size_t begin_frame(Bytes& buf, char tag) {
    size_t offset = buf.size();
    append(buf, uint32_t{});
    buf.push_back(static_cast<unsigned char>(tag));
    return offset;
}
void finish_frame(Bytes& buf, size_t offset) {
    uint32_t size = static_cast<uint32_t>(buf.size() - offset - sizeof(uint32_t));
    memcpy(buf.data() + offset, &size, sizeof(size));
}
void append_name(Bytes& buf, const std::wstring& name) {
    append(buf, static_cast<uint16_t>(name.size()));
    const auto bytes = reinterpret_cast<const unsigned char*>(name.data());
    buf.insert(buf.end(), bytes, bytes + name.size() * sizeof(wchar_t));
}
void append_journal_cut(Bytes& buf, const marvin_index::Entry& entry) {
    if (entry.journal_cut < 0 || (entry.journal_id == 0) != (entry.journal_cut == 0))
        fail(ERROR_INVALID_DATA);
    append(buf, entry.journal_id);
    append(buf, entry.journal_cut);
}

// The reader supplies children only after an unfiltered live listing reaches EOF.
// Serialize that proof as one bounded frame. A partial group is never published.
void append_listing(Bytes& buf, size_t offset, const marvin_index::Entry& entry) {
    if (entry.children.empty()) return;
    if (!entry.directory || entry.empty || entry.children.size() > 64) fail(ERROR_INVALID_DATA);
    size_t body_size = buf.size() - offset - sizeof(uint32_t) + sizeof(uint64_t) +
                       sizeof(int64_t) + sizeof(uint16_t);
    for (const auto& child : entry.children) {
        if (!child.file_id || child.logical > INT64_MAX || child.allocated > INT64_MAX ||
            child.name.empty() || child.name.size() > 255 ||
            child.name.find_first_of(L"/\\") != std::wstring::npos) fail(ERROR_INVALID_DATA);
        body_size += sizeof(uint16_t) + child.name.size() * sizeof(wchar_t) + sizeof(uint8_t) +
                     3 * sizeof(uint64_t) + 2 * sizeof(int64_t);
    }
    if (body_size > 65536) return; // the normal user enumerates this directory instead
    buf[offset + sizeof(uint32_t)] = 'S';
    append_journal_cut(buf, entry);
    append(buf, static_cast<uint16_t>(entry.children.size()));
    for (const auto& child : entry.children) {
        append_name(buf, child.name);
        append(buf, uint8_t{0}); // ordinary file, all other flags reserved
        append(buf, child.file_id);
        append(buf, child.logical);
        append(buf, child.allocated);
        append(buf, child.modified_ns);
        append(buf, child.created_ns);
    }
}

struct Request {
    wchar_t drive{};
    marvin_index::RootIdentity root{};
    std::vector<std::wstring> deny;
};
Request decode(const Bytes& data) {
    if (data.size() < 23 || memcmp(data.data(), "MFI1", 4) != 0) fail(ERROR_INVALID_DATA);
    size_t off = 4;
    Request result{};
    result.drive = take<uint8_t>(data, off);
    if (result.drive < L'A' || result.drive > L'Z') fail(ERROR_INVALID_DRIVE);
    result.root = {take<uint64_t>(data, off), take<uint64_t>(data, off)};
    if (!result.root.volume || !result.root.file) fail(ERROR_INVALID_DATA);
    const uint16_t count = take<uint16_t>(data, off);
    if (count > 96) fail(ERROR_INVALID_DATA);
    for (unsigned i = 0; i < count; ++i) {
        size_t units = take<uint16_t>(data, off);
        if (units < 3 || units > 32767 || data.size() - off < units * 2) fail(ERROR_INVALID_DATA);
        std::wstring path(units, L'\0');
        memcpy(path.data(), data.data() + off, units * 2);
        off += units * 2;
        if (path.find(L'\0') != std::wstring::npos || path[1] != L':' || path[2] != L'\\' ||
            ((path[0] < L'A' || path[0] > L'Z') && (path[0] < L'a' || path[0] > L'z')))
            fail(ERROR_INVALID_DATA);
        const std::filesystem::path absolute(path);
        for (const auto& component : absolute.relative_path()) {
            const auto& name = component.native();
            if (!name.empty() && (name.back() == L'.' || name.back() == L' ' ||
                name.find_first_of(L"<>:\"|?*") != std::wstring::npos ||
                std::any_of(name.begin(), name.end(), [](wchar_t c) { return c < 32; })))
                fail(ERROR_INVALID_DATA);
        }
        if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path.data(), static_cast<int>(units),
                                 nullptr, 0, nullptr, nullptr)) fail(ERROR_INVALID_DATA);
        path = absolute.lexically_normal().make_preferred().native();
        if (path.size() > 3 && path.back() == L'\\') path.pop_back();
        result.deny.push_back(std::move(path));
    }
    if (off != data.size()) fail(ERROR_INVALID_DATA);
    return result;
}

Handle pin_path(const std::wstring& requested, bool directory, bool list = false) {
    HANDLE value = CreateFileW(requested.c_str(), FILE_READ_ATTRIBUTES | (list ? FILE_LIST_DIRECTORY : 0),
                               FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING,
                               FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    if (value == INVALID_HANDLE_VALUE) fail(GetLastError());
    Handle handle(value);
    FILE_ATTRIBUTE_TAG_INFO attributes{};
    require(GetFileInformationByHandleEx(value, FileAttributeTagInfo, &attributes, sizeof(attributes)));
    if ((attributes.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) ||
        bool(attributes.FileAttributes & FILE_ATTRIBUTE_DIRECTORY) != directory) fail(ERROR_ACCESS_DENIED);
    std::vector<wchar_t> final(32768);
    const auto n = GetFinalPathNameByHandleW(value, final.data(), static_cast<DWORD>(final.size()),
                                              FILE_NAME_NORMALIZED | VOLUME_NAME_DOS);
    if (!n || n >= final.size()) fail(ERROR_BAD_PATHNAME);
    auto path = std::wstring(final.data(), n);
    if (path.compare(0, 4, L"\\\\?\\") || !equal_ci(path.substr(4), requested) ||
        path.substr(6) != requested.substr(2)) fail(ERROR_BAD_PATHNAME);
    return handle;
}
std::vector<Handle> pin_installation(const std::wstring& image) {
    const std::filesystem::path expected = std::filesystem::path(known_folder(FOLDERID_ProgramFilesX64)) /
                                           L"MarvinFileIndex" / L"MarvinFileIndex.exe";
    if (!equal_ci(image, expected.wstring()) || !expected.has_root_directory()) fail(ERROR_BAD_PATHNAME);
    std::vector<Handle> pins;
    auto path = expected.root_path();
    pins.push_back(pin_path(path.wstring(), true));
    for (const auto& component : expected.relative_path()) {
        path /= component;
        pins.push_back(pin_path(path.wstring(), path != expected));
    }
    return pins;
}
Handle pin_drive(const Request& req, HANDLE original) {
    Impersonation caller(original, false);
    const std::wstring root{req.drive, L':', L'\\'};
    wchar_t fs[32]{};
    if (GetDriveTypeW(root.c_str()) != DRIVE_FIXED) fail(ERROR_NOT_SUPPORTED);
    require(GetVolumeInformationW(root.c_str(), nullptr, 0, nullptr, nullptr, nullptr, fs, 32));
    if (!equal_ci(fs, L"NTFS")) fail(ERROR_NOT_SUPPORTED);
    auto handle = pin_path(root, true, true);
    FILE_ID_INFO info{};
    require(GetFileInformationByHandleEx(handle.get(), FileIdInfo, &info, sizeof(info)));
    uint64_t low{}, high{};
    memcpy(&low, info.FileId.Identifier, 8);
    memcpy(&high, info.FileId.Identifier + 8, 8);
    if (high || low != req.root.file || info.VolumeSerialNumber != req.root.volume)
        fail(ERROR_INVALID_DATA);
    return handle;
}

void add_policy(Request& request, HANDLE original, const std::wstring& image) {
    for (const KNOWNFOLDERID* id : {&FOLDERID_Windows, &FOLDERID_ProgramFiles,
                                   &FOLDERID_ProgramFilesX86, &FOLDERID_ProgramData})
        request.deny.push_back(known_folder(*id));
    {
        Impersonation user(original, false);
        request.deny.push_back(known_folder(FOLDERID_LocalAppData, original) + L"\\Marvin");
    }
    request.deny.push_back(std::filesystem::path(image).parent_path().wstring());
}
void response_error(Channel& channel, DWORD error) {
    Bytes frames;
    size_t frame = begin_frame(frames, 'E');
    append(frames, static_cast<uint32_t>(error ? error : ERROR_GEN_FAILURE));
    finish_frame(frames, frame);
    channel.send(frames);
    channel.await_close();
}
int run(int argc, wchar_t** argv) {
    if (argc != 3 || !valid_nonce(argv[1])) fail(ERROR_INVALID_PARAMETER);
    const DWORD pid = parse_pid(argv[2]);
    const auto self = process_token(GetCurrentProcess());
    if (!elevated(self.get())) fail(ERROR_ELEVATION_REQUIRED);
    const auto image = image_path();
    const auto installation = pin_installation(image);
    Handle expected(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid));
    if (!expected.get()) fail(GetLastError());
    DWORD self_session{}, peer_session{};
    require(ProcessIdToSessionId(GetCurrentProcessId(), &self_session));
    require(ProcessIdToSessionId(pid, &peer_session));
    if (self_session != peer_session) fail(ERROR_ACCESS_DENIED);
    auto pipe = create_pipe(argv[1]);
    Channel channel(pipe.get(), expected.get());
    channel.connect();
    require_peer(pipe.get(), expected.get(), pid);
    // Only a successful read establishes the thread token for pipe impersonation.
    // No request-controlled operation other than a bounded byte read happens first.
    const Bytes wire = channel.request();
    const auto original = original_token(pipe.get(), expected.get(), pid, peer_session);
    try {
        auto request = decode(wire);
        add_policy(request, original.get(), image);
        const auto root_handle = pin_drive(request, original.get());
        Bytes frames;
        size_t off = begin_frame(frames, 'H');
        append(frames, uint32_t{1});
        finish_frame(frames, off);
        channel.send(frames);
        auto emit = [&](const marvin_index::Entry& entry) {
            if (!entry.file_id || entry.path.empty() || entry.path.size() > 32767 ||
                (entry.directory && (entry.logical || entry.allocated)) ||
                (entry.empty && !entry.directory) ||
                entry.logical > INT64_MAX || (entry.allocated && *entry.allocated > INT64_MAX))
                fail(ERROR_INVALID_DATA);
            auto mark = begin_frame(frames, entry.directory ? (entry.empty ? 'Z' : 'G') : 'F');
            append(frames, static_cast<uint64_t>(entry.file_id));
            append(frames, static_cast<uint64_t>(entry.logical));
            append(frames, entry.allocated ? static_cast<int64_t>(*entry.allocated) : int64_t{-1});
            append_name(frames, entry.path);
            if (entry.empty) append_journal_cut(frames, entry);
            append_listing(frames, mark, entry);
            finish_frame(frames, mark);
            // Complete the write while the reader still holds its checked handles.
            channel.send(frames);
            return true;
        };
        auto stats = marvin_index::enumerate_layout(request.drive, request.root, original.get(),
                request.deny, [&] { return channel.cancelled(); }, emit);
        if (channel.cancelled()) fail(ERROR_OPERATION_ABORTED);
        off = begin_frame(frames, 'D');
        append(frames, static_cast<uint64_t>(stats.select_ms));
        append(frames, static_cast<uint64_t>(stats.verify_ms));
        append(frames, static_cast<uint64_t>(stats.size_ms));
        append(frames, static_cast<uint8_t>(stats.exhausted ? 1 : 0));
        finish_frame(frames, off);
        channel.send(frames);
        channel.await_close();
        return 0;
    } catch (const std::system_error& e) {
        response_error(channel, static_cast<DWORD>(e.code().value()));
        throw;
    } catch (const std::bad_alloc&) {
        response_error(channel, ERROR_NOT_ENOUGH_MEMORY);
        throw;
    } catch (...) {
        response_error(channel, ERROR_INVALID_DATA);
        throw;
    }
}
} // namespace

int wmain(int argc, wchar_t** argv) {
    try {
        if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32)) return ERROR_BAD_ENVIRONMENT;
        return run(argc, argv);
    } catch (const std::system_error& error) {
        return error.code().value() != 0 ? error.code().value() : ERROR_GEN_FAILURE;
    } catch (...) {
        return ERROR_INVALID_DATA;
    }
}
