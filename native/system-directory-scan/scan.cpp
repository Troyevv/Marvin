#include "scan.h"
#include "directory.h"
#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <deque>
#include <memory>
#include <mutex>
#include <unordered_set>

namespace marvin_scan {
namespace {
class Impersonate {
public:
    explicit Impersonate(HANDLE token) { checked(ImpersonateLoggedOnUser(token) != FALSE); }
    ~Impersonate() { if (!RevertToSelf()) TerminateProcess(GetCurrentProcess(), ERROR_ACCESS_DENIED); }
};
Handle restricted_token(bool protected_blocks) {
    HANDLE value{};
    if (OpenThreadToken(GetCurrentThread(), TOKEN_QUERY, TRUE, &value)) {
        Handle unexpected(value);
        throw Error{ERROR_ACCESS_DENIED};
    }
    if (GetLastError() != ERROR_NO_TOKEN) throw Error{ERROR_ACCESS_DENIED};
    checked(OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY | TOKEN_DUPLICATE, &value) != FALSE);
    Handle process(value);
    TOKEN_ELEVATION elevated{};
    DWORD bytes{};
    checked(GetTokenInformation(process.get(), TokenElevation, &elevated, sizeof(elevated), &bytes) != FALSE);
    alignas(void*) unsigned char data[sizeof(TOKEN_MANDATORY_LABEL) + SECURITY_MAX_SID_SIZE]{};
    checked(GetTokenInformation(process.get(), TokenIntegrityLevel, data, sizeof(data), &bytes) != FALSE);
    auto sid = reinterpret_cast<const TOKEN_MANDATORY_LABEL*>(data)->Label.Sid;
    if (!IsValidSid(sid) || !*GetSidSubAuthorityCount(sid)) throw Error{ERROR_ACCESS_DENIED};
    const DWORD level = *GetSidSubAuthority(sid, *GetSidSubAuthorityCount(sid) - 1);
    if (elevated.TokenIsElevated || level >= SECURITY_MANDATORY_HIGH_RID) {
        if (!protected_blocks || !elevated.TokenIsElevated || level != SECURITY_MANDATORY_HIGH_RID)
            throw Error{ERROR_ACCESS_DENIED};
        BYTE admins[SECURITY_MAX_SID_SIZE]{};
        DWORD size = sizeof(admins);
        BOOL member = FALSE;
        checked(CreateWellKnownSid(WinBuiltinAdministratorsSid, nullptr, admins, &size) != FALSE);
        checked(CheckTokenMembership(nullptr, admins, &member) != FALSE);
        if (!member) throw Error{ERROR_ACCESS_DENIED};
    }
    // Keep enabled group membership, never enable backup/restore privileges.
    checked(CreateRestrictedToken(process.get(), DISABLE_MAX_PRIVILEGE, 0, nullptr, 0, nullptr, 0, nullptr, &value) != FALSE);
    return Handle(value);
}
std::wstring bounded(const wchar_t* s, bool allow_empty = false) {
    if (!s) throw Error{ERROR_INVALID_PARAMETER};
    size_t n = 0;
    while (n <= 32000 && s[n]) ++n;
    if ((!allow_empty && !n) || n > 32000) throw Error{ERROR_INVALID_PARAMETER};
    return {s, n};
}
class Pool {
    Grant grant;
    Handle token;
    std::mutex mutex;
    std::condition_variable changed;
    std::vector<Handle> threads;
    std::deque<Task> jobs;
    std::deque<Page> pages;
    std::unordered_set<U64> active;
    unsigned limit, reserved = 0;
    std::atomic<bool> stopped{false};
    std::atomic<DWORD> fatal{0};

    void check() const { if (stopped.load()) throw Error{ERROR_CANCELLED}; }
    void reserve(bool& own, const std::function<void()>& on_wait) {
        if (own) return;
        std::unique_lock lock(mutex);
        if (pages.size() + reserved >= limit) {
            lock.unlock(); on_wait(); lock.lock();
            changed.wait(lock, [&] { return stopped.load() || pages.size() + reserved < limit; });
        }
        check(); ++reserved; own = true;
    }
    void output(Page&& page, bool& own) {
        std::lock_guard lock(mutex);
        check();
        if (!own || !reserved || page.data.size() + 112 > max_page) throw Error{ERROR_INVALID_DATA};
        pages.push_back(std::move(page));
        own = false; --reserved;
        changed.notify_all();
    }
    void worker() {
        Impersonate user(token.get());
        // Thread-only CPU/I/O scheduling; never change process or desktop priorities.
        SetThreadPriority(GetCurrentThread(), THREAD_MODE_BACKGROUND_BEGIN);
        Ancestors cache;
        for (;;) {
            Task task{};
            {
                std::unique_lock lock(mutex);
                if (jobs.empty() && !cache.prefix.empty()) {
                    // Allow one brief hand-off from the SQLite scheduler. Do not
                    // pin user directories indefinitely when no work is queued.
                    auto until = (std::min)(cache.expires, Clock::now() + std::chrono::milliseconds(20));
                    changed.wait_until(lock, until, [&] { return stopped.load() || !jobs.empty(); });
                    if (jobs.empty()) { lock.unlock(); cache.clear(); lock.lock(); }
                }
                changed.wait(lock, [&] { return stopped.load() || !jobs.empty(); });
                if (stopped.load()) return;
                task = std::move(jobs.front()); jobs.pop_front();
            }
            bool own = false;
            auto get_space = [&](const std::function<void()>& on_wait) { reserve(own, on_wait); };
            auto send = [&](Page&& p) { output(std::move(p), own); };
            try {
                enumerate(grant, task, cache, [&] { check(); }, get_space, send);
            } catch (const Error& e) {
                if (stopped.load()) return;
                cache.clear();
                get_space([] {});
                send({task.job, 0, e.code, 0, 0, true, {}});
            }
        }
    }
    static DWORD WINAPI entry(void* opaque) noexcept {
        Pool& pool = *static_cast<Pool*>(opaque);
        try { pool.worker(); }
        catch (const Error& e) { if (!pool.stopped.load()) pool.fatal.store(e.code); }
        catch (...) { pool.fatal.store(ERROR_NOT_ENOUGH_MEMORY); }
        if (pool.fatal.load()) pool.cancel();
        return 0;
    }
public:
    Pool(Grant&& g, Handle&& user, unsigned workers) : grant(std::move(g)), token(std::move(user)), limit(workers*4) {
        { Impersonate as(token.get()); validate(grant); }
        threads.reserve(workers);
        try {
            for (unsigned i = 0; i < workers; ++i) {
                Handle thread(CreateThread(nullptr, 0, entry, this, CREATE_SUSPENDED, nullptr));
                if (!thread) throw Error{GetLastError()};
                threads.push_back(std::move(thread));
            }
        } catch (...) {
            stopped.store(true);
            for (auto& t : threads) ResumeThread(t.get());
            for (auto& t : threads) WaitForSingleObject(t.get(), INFINITE);
            throw;
        }
        for (auto& t : threads) ResumeThread(t.get());
    }
    ~Pool() { cancel(); for (auto& t : threads) WaitForSingleObject(t.get(), INFINITE); }
    void cancel() {
        { std::lock_guard lock(mutex); stopped.store(true); jobs.clear(); pages.clear(); }
        changed.notify_all();
        for (auto& t : threads) CancelSynchronousIo(t.get());
    }
    DWORD submit(Task&& task) {
        std::lock_guard lock(mutex);
        if (fatal.load()) return fatal.load();
        check();
        if (!task.job || task.id == Id{} || active.count(task.job)) return ERROR_INVALID_PARAMETER;
        if (active.size() >= limit) return ERROR_RETRY;
        const auto job = task.job;
        active.insert(job);
        try { jobs.push_back(std::move(task)); } catch (...) { active.erase(job); throw; }
        changed.notify_all(); return ERROR_SUCCESS;
    }
    DWORD poll(void* dst, unsigned capacity, unsigned wait_ms, unsigned& size) {
        std::unique_lock lock(mutex);
        size = 0;
        if (!changed.wait_for(lock, std::chrono::milliseconds(wait_ms), [&]{ return stopped.load() || !pages.empty(); })) return WAIT_TIMEOUT;
        if (fatal.load()) return fatal.load();
        check();
        const auto& p = pages.front();
        size = static_cast<unsigned>(112 + p.data.size());
        if (capacity < size) return ERROR_INSUFFICIENT_BUFFER;
        auto* output = static_cast<unsigned char*>(dst);
        const unsigned flags = p.done ? 1u : 0u;
        auto copy = [&](auto value) { std::memcpy(output, &value, sizeof(value)); output += sizeof(value); };
        copy(p.job); copy(p.elapsed_ns); copy(p.error); copy(p.skipped); copy(p.rows); copy(flags);
        copy(p.work.pin); copy(p.work.page); copy(p.work.size); copy(p.work.acl); copy(p.work.cache);
        copy(p.work.backpressure); copy(p.work.hits); copy(p.work.misses); copy(p.work.page_facts); copy(p.work.live_size_reads);
        if (!p.data.empty()) std::memcpy(output, p.data.data(), p.data.size());
        if (p.done) active.erase(p.job);
        pages.pop_front(); changed.notify_all(); return ERROR_SUCCESS;
    }
};
template<class F> DWORD guard(F f) noexcept {
    try { return f(); } catch (const Error& error) { return error.code; }
    catch (const std::bad_alloc&) { return ERROR_NOT_ENOUGH_MEMORY; }
    catch (...) { return ERROR_GEN_FAILURE; }
}
}
Handle restricted_snapshot_token(bool protected_blocks) { return restricted_token(protected_blocks); }
}
using namespace marvin_scan;
extern "C" unsigned marvin_scan_abi() noexcept { return 1; }
extern "C" DWORD marvin_scan_open(const wchar_t* root, const wchar_t* guid, U64 volume, U64 lo, U64 hi,
    const wchar_t* const* deny, unsigned count, unsigned workers, void** out) noexcept {
    return guard([&]() -> DWORD {
        if (!out || !workers || workers > 8 || count > 256 || (count && !deny)) return ERROR_INVALID_PARAMETER;
        *out = nullptr;
        Handle user = restricted_token(false);
        Grant grant{bounded(root), bounded(guid, true), volume, {lo, hi}, {}};
        for (unsigned i = 0; i < count; ++i) grant.deny.push_back(bounded(deny[i]));
        auto pool = std::make_unique<Pool>(std::move(grant), std::move(user), workers);
        *out = pool.release(); return ERROR_SUCCESS;
    });
}
extern "C" DWORD marvin_scan_submit(void* h, U64 job, const wchar_t* path, U64 lo, U64 hi) noexcept {
    return guard([&]() -> DWORD { return h ? static_cast<Pool*>(h)->submit({job, bounded(path), {lo, hi}}) : ERROR_INVALID_PARAMETER; });
}
extern "C" DWORD marvin_scan_poll(void* h, void* dst, unsigned capacity, unsigned timeout, unsigned* len) noexcept {
    return guard([&]() -> DWORD {
        if (!h || !dst || !len || timeout > 60000) return ERROR_INVALID_PARAMETER;
        return static_cast<Pool*>(h)->poll(dst, capacity, timeout, *len);
    });
}
extern "C" void marvin_scan_cancel(void* h) noexcept { if (h) static_cast<Pool*>(h)->cancel(); }
extern "C" void marvin_scan_close(void* h) noexcept { delete static_cast<Pool*>(h); }
