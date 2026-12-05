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
struct Error { DWORD code; };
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
struct Grant { std::wstring root, guid; U64 volume; Id root_id; std::vector<std::wstring> deny; };
struct Task { U64 job; std::wstring relative; Id id; };
using Clock = std::chrono::steady_clock;
struct Work {
    U64 pin{}, page{}, size{}, acl{}, cache{}, backpressure{};
    U64 hits{}, misses{}, page_facts{}, live_size_reads{};
};
struct Opened { Handle handle; Id id; BY_HANDLE_FILE_INFORMATION info; };
struct Cached { std::wstring name; std::shared_ptr<Opened> pin; };
struct Ancestors {
    std::wstring sibling_parent;
    std::vector<Cached> prefix;
    Clock::time_point expires{};
    unsigned tickets{};
    void clear() { prefix.clear(); sibling_parent.clear(); tickets = 0; }
    void expire() { if (!prefix.empty() && Clock::now() >= expires) clear(); }
};
struct Page { U64 job, elapsed_ns; unsigned error, skipped, rows; bool done; Bytes data; Work work{}; };
constexpr unsigned max_page = 128 * 1024, max_rows = 128;
using Reserve = std::function<void(const std::function<void()>&)>;
using Output = std::function<void(Page&&)>;
using Check = std::function<void()>;
template<class T> void append(Bytes& data, T value) {
    auto start = data.size();
    data.resize(start + sizeof(value));
    std::memcpy(data.data() + start, &value, sizeof(value));
}
void validate(Grant& grant);
void enumerate(const Grant&, const Task&, Ancestors&, const Check&, const Reserve&, const Output&);
}
