#pragma once
#include <windows.h>
#include <cstdint>
#include <cstring>
#include <chrono>
#include <memory>
#include <functional>
#include <string>
#include <vector>

namespace marvin_scan {
using U64 = std::uint64_t;
using Bytes = std::vector<unsigned char>;
struct Error { DWORD code; bool scope_lost{}, profile_excluded{}; };
inline void checked(bool ok) { if (!ok) throw Error{GetLastError()}; }
struct Id { U64 lo{}, hi{}; };
inline bool operator==(Id a, Id b) { return a.lo == b.lo && a.hi == b.hi; }
class Handle {
    HANDLE value = INVALID_HANDLE_VALUE;
public:
    explicit Handle(HANDLE h = INVALID_HANDLE_VALUE) : value(h) {}
    ~Handle() { if (*this) CloseHandle(value); }
    Handle(Handle&& h) noexcept : value(h.value) { h.value = INVALID_HANDLE_VALUE; }
    Handle(const Handle&) = delete;
    explicit operator bool() const { return value && value != INVALID_HANDLE_VALUE; }
    HANDLE get() const { return value; }
};
struct Grant {
    std::wstring root, guid; U64 volume; Id root_id; std::vector<std::wstring> deny;
    // The snapshot reads metadata. Legacy reader/mutation callers keep their
    // stricter name policy; private paths and profile markers apply to both.
    bool metadata_read{};
    bool exclusions_only{}; // Private traversal exports only IDs to the deny list.
};
struct Task { U64 job; std::wstring relative; Id id; };
using Clock = std::chrono::steady_clock;
struct Work {
    U64 pin{}, page{}, size{}, acl{}, cache{}, backpressure{};
    U64 hits{}, misses{}, page_facts{}, live_size_reads{};
};
struct Opened { Handle handle; Id id; BY_HANDLE_FILE_INFORMATION info; };
struct Cached { std::wstring name; std::shared_ptr<Opened> pin; };
struct Ancestors {
    std::vector<Cached> prefix;
    Clock::time_point expires{};
    unsigned tickets{};
    U64 last_job{};
    void clear() { prefix.clear(); tickets = 0; last_job = 0; }
    void expire() { if (!prefix.empty() && Clock::now() >= expires) clear(); }
    void verify_and_release(const Grant&, size_t keep = 0);
};
struct Page { U64 job, elapsed_ns; unsigned error, skipped, rows; bool done; Bytes data; Work work{}; };
struct DirectoryEntry {
    std::wstring name;
    Id id;
    std::int64_t logical{}, allocated{-1}, modified{}, created{};
    unsigned flags{}, links{};
};
struct Coverage {
    U64 policy{}, reparse{}, denied_files{}, denied_directories{}, changed{}, errors{};
};
struct DirectoryBatch {
    U64 job{}, elapsed_ns{};
    bool done{};
    std::vector<DirectoryEntry> entries;
    Work work{};
    Coverage coverage{}; // terminal cumulative directory exclusions, zero on other pages
};
constexpr unsigned max_page = 128 * 1024, max_rows = 128;
using Reserve = std::function<void(const std::function<void()>&)>;
using Output = std::function<void(Page&&)>;
using Check = std::function<void()>;
using EntriesOutput = std::function<void(DirectoryBatch&&)>;
template<class T> void append(Bytes& data, T value) {
    auto start = data.size();
    data.resize(start + sizeof(value));
    std::memcpy(data.data() + start, &value, sizeof(value));
}
void validate(Grant& grant);
// Shared ordinary-token boundary for both the legacy reader and RAM sessions.
Handle restricted_snapshot_token(bool protected_blocks);
void enumerate(const Grant&, const Task&, Ancestors&, const Check&, const Reserve&, const Output&);
// Expected identities run from the selected directory up to the
// grant root. Nonterminal batches must stay private until the final callback.
void enumerate_blocks(const Grant&, const Task&, const std::vector<Id>& expected,
                      const Check&, const EntriesOutput&, Ancestors* batch = nullptr,
                      const std::function<void(Id)>& exclude = {});
void private_files(const Grant&, const Check&, const std::function<void(Id)>&, bool* incomplete = nullptr);
struct Sibling { std::wstring name; Id id; bool directory; };
void verify_siblings(const Grant&, const Task&, const std::vector<Id>&,
                     const std::vector<Sibling>&, unsigned* errors, bool single_only = false);
void verify_observation(const Grant&, const Task& parent, const std::vector<Id>& expected,
                        const std::wstring& leaf, Id identity, bool single_only = false);
bool single_link(const Grant&, const std::wstring& path, Id identity);
bool unaliased_entry(const Grant&, const std::wstring& path, Id identity);
// Same production opens, ancestry, ACL and identity gate as enumerate(), without
// encoding records for a Python consumer. The callback runs while page pins live.
void enumerate_entries(const Grant&, const Task&, Ancestors&, const Check&, const Reserve&, const EntriesOutput&);
}
