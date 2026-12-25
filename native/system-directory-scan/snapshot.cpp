#include "snapshot.h"
#include "snapshot_store.h"
#include "directory.h"
#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <mutex>
#include <optional>

namespace marvin_snapshot {
namespace {
using namespace marvin_scan;
constexpr U64 mib = 1024 * 1024;
U64 elapsed(Clock::time_point start) {
    return U64(std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count());
}
class User {
public:
    explicit User(HANDLE token) { checked(ImpersonateLoggedOnUser(token) != FALSE); }
    ~User() { if (!RevertToSelf()) TerminateProcess(GetCurrentProcess(), ERROR_ACCESS_DENIED); }
};
std::wstring bounded(const wchar_t* value, bool empty = false) {
    if (!value) throw Error{ERROR_INVALID_PARAMETER};
    std::size_t size = 0; while (size <= 32000 && value[size]) ++size;
    if ((!size && !empty) || size > 32000) throw Error{ERROR_INVALID_PARAMETER};
    return {value, size};
}
U64 working_reserve(const Grant& grant, unsigned workers) {
    U64 bytes = workers * mib + 4096 + 2 * (grant.root.capacity() + grant.guid.capacity());
    for (const auto& path : grant.deny) bytes += 2 * path.capacity() + sizeof(std::wstring) + 64;
    return bytes;
}
bool equal_ci(const std::wstring& left, const std::wstring& right) {
    return CompareStringOrdinal(left.c_str(), -1, right.c_str(), -1, TRUE) == CSTR_EQUAL;
}
std::wstring temp_directory() {
    wchar_t path[32768]{}; DWORD size = GetTempPathW(32768, path);
    if (!size || size >= 32768) return {};
    std::wstring result(path, size);
    while (result.size() > 3 && result.back() == L'\\') result.pop_back();
    return result;
}
std::wstring dump_directory() {
    wchar_t path[32768]{}; DWORD size = GetEnvironmentVariableW(L"LOCALAPPDATA", path, 32768);
    if (!size || size >= 32768 - 12) return {};
    return std::wstring(path, size) + L"\\CrashDumps";
}
bool suffix(std::u16string_view name, std::u16string_view expected) {
    if (name.size() < expected.size()) return false;
    name.remove_prefix(name.size() - expected.size());
    for (std::size_t i = 0; i < name.size(); ++i) {
        auto ch = name[i]; if (ch >= u'A' && ch <= u'Z') ch = char16_t(ch + 32);
        if (ch != expected[i]) return false;
    }
    return true;
}
std::int64_t cleanup_cutoff() {
    FILETIME stamp{}; GetSystemTimeAsFileTime(&stamp);
    U64 ticks = (U64(stamp.dwHighDateTime) << 32) | stamp.dwLowDateTime;
    constexpr U64 epoch = 116444736000000000ULL, age = 7ULL * 86400 * 1000000000;
    if (ticks < epoch || ticks - epoch > U64(INT64_MAX) / 100) return INT64_MIN;
    return std::int64_t((ticks - epoch) * 100) - std::int64_t(age);
}
class Session {
    Grant grant_;
    Handle token_;
    mutable std::mutex mutex_;
    std::condition_variable changed_;
    const Reader reader_;
    Store store_;
    const bool protected_blocks_;
    std::pmr::vector<Id> private_ids_;
    std::pmr::vector<Id> discovered_ids_;
    bool single_links_only_{};
    static bool less_id(Id a, Id b) { return a.hi == b.hi ? a.lo < b.lo : a.hi < b.hi; }
    std::vector<Handle> threads_;
    std::atomic<bool> stop_{false}, pause_{false};
    std::atomic<unsigned> mode_;
    unsigned workers_, active_{};
    unsigned state_{MARVIN_SNAPSHOT_RUNNING}, terminal_request_{MARVIN_SNAPSHOT_CANCELLED}, error_{};
    Clock::time_point started_{Clock::now()};
    U64 ended_{}, pause_started_{}, paused_ns_{}, first_data_{MARVIN_SNAPSHOT_UNKNOWN};
    U64 traversal_{MARVIN_SNAPSHOT_UNKNOWN};
    U64 bookkeeping_ns_{}, scan_lock_wait_ns_{}, query_ns_{}, query_lock_wait_ns_{};
    Work work_{};
    std::wstring temp_{temp_directory()}, dumps_{dump_directory()};
    std::int64_t cleanup_before_{cleanup_cutoff()};

    bool terminal() const { return state_ >= MARVIN_SNAPSHOT_COMPLETED; }
    void settle() {
        if (active_) return;
        if (stop_) {
            if (!terminal()) { state_ = terminal_request_; ended_ = elapsed(started_); }
        } else if (pause_) {
            if (state_ != MARVIN_SNAPSHOT_PAUSED) {
                state_ = MARVIN_SNAPSHOT_PAUSED; pause_started_ = elapsed(started_);
            }
        } else if (!store_.queue_depth()) {
            // An alias outside a discovered profile can precede or follow it
            // in the worker queue. Remove every name before sealing the tree.
            for (auto id : discovered_ids_) {
                for (;;) {
                    auto row = store_.find_identity({id.lo, id.hi});
                    if (row == none || !store_.visible(row)) break;
                    if (store_.hide(row, 0)) {
                        stop_with(MARVIN_SNAPSHOT_FAILED, ERROR_INVALID_DATA);
                        return;
                    }
                }
            }
            try { store_.seal(); }
            catch (const std::bad_alloc&) { stop_with(MARVIN_SNAPSHOT_RESOURCE_LIMIT, ERROR_NOT_ENOUGH_MEMORY); return; }
            state_ = MARVIN_SNAPSHOT_COMPLETED; ended_ = traversal_ = elapsed(started_); stop_ = true;
        }
        changed_.notify_all();
    }
    void stop_with(unsigned state, unsigned error) {
        if (terminal()) return;
        terminal_request_ = state; error_ = error; stop_ = true;
        settle(); changed_.notify_all();
    }
    void add_work(const Work& w) {
        work_.pin += w.pin; work_.page += w.page; work_.size += w.size; work_.acl += w.acl;
        work_.cache += w.cache; work_.backpressure += w.backpressure;
        work_.hits += w.hits; work_.misses += w.misses; work_.page_facts += w.page_facts; work_.live_size_reads += w.live_size_reads;
    }
    void priority(bool& background) {
        bool desired = mode_.load() == 0;
        if (desired == background) return;
        checked(SetThreadPriority(GetCurrentThread(), desired ? THREAD_MODE_BACKGROUND_BEGIN : THREAD_MODE_BACKGROUND_END) != FALSE);
        background = desired;
    }
    void observe(Index directory, const std::wstring& relative, DirectoryBatch&& batch, Pending* pending, U64& excluded,
                 std::unique_lock<std::mutex>& queue) {
        const auto waiting = Clock::now();
        std::unique_lock lock(mutex_);
        scan_lock_wait_ns_ += elapsed(waiting);
        if (stop_) throw Error{ERROR_CANCELLED};
        auto begin = Clock::now();
        if (!store_.visible(directory)) {
            add_work(batch.work); bookkeeping_ns_ += elapsed(begin);
            throw Error{ERROR_ACCESS_DENIED}; // A revoked branch may never reappear.
        }
        Delta delta;
        try {
            const auto length = grant_.root.size() + (relative == L"." ? 0 : relative.size() + (grant_.root.back() != L'\\'));
            const std::wstring absolute = (length != temp_.size() && length != dumps_.size()) ? L"" :
                relative == L"." ? grant_.root : grant_.root +
                (grant_.root.back() == L'\\' ? L"" : L"\\") + relative;
            const bool user_temp = !temp_.empty() && equal_ci(absolute, temp_);
            const bool crash = !dumps_.empty() && equal_ci(absolute, dumps_);
            const bool direct = reader_ == Reader::volume && batch.done && pending->empty() && !user_temp && !crash;
            for (const auto& source : batch.entries) {
                char16_t name[255];
                for (std::size_t i = 0; i < source.name.size(); ++i) name[i] = char16_t(source.name[i]);
                std::u16string_view view(name, source.name.size());
                Entry e{view, {source.id.lo, source.id.hi}, source.logical, source.allocated,
                        source.modified, source.created, source.flags, category(view)};
                if (!(e.flags & MARVIN_SNAPSHOT_DIRECTORY) && (e.flags & MARVIN_SNAPSHOT_MODIFIED_KNOWN) &&
                    source.links == 1 && e.modified <= cleanup_before_ &&
                    ((user_temp && suffix(view, u".tmp")) || (crash && suffix(view, u".dmp")))) {
                    e.category = 7; e.flags |= MARVIN_SNAPSHOT_TEMP_CANDIDATE;
                }
                if (pending && !direct) store_.stage(*pending, e);
                else store_.add(directory, e, delta);
            }
            // Directory EOF has been verified. Reopen candidates by exact ID.
            // Eligibility for destructive cleanup needs live link count. Only
            // old provider-specific names enter this separate check.
            if (protected_blocks_ && batch.done && (user_temp || crash)) {
                lock.unlock();
                try {
                    for (auto& block : *pending) for (Index i = 0; i < block.count; ++i) {
                        if (stop_) throw Error{ERROR_CANCELLED};
                        auto& row = block.rows[i];
                        if ((row.flags & MARVIN_SNAPSHOT_DIRECTORY) || !(row.flags & MARVIN_SNAPSHOT_MODIFIED_KNOWN)
                            || row.modified > cleanup_before_ || !((user_temp && suffix(row.name, u".tmp"))
                            || (crash && suffix(row.name, u".dmp")))) continue;
                        std::wstring path = absolute + L"\\";
                        for (auto ch : row.name) path.push_back(wchar_t(ch));
                        if (single_link(grant_, path, {row.identity.low, row.identity.high})) {
                            row.category = 7;
                            row.flags |= MARVIN_SNAPSHOT_TEMP_CANDIDATE;
                        }
                    }
                } catch (...) { lock.lock(); throw; }
                lock.lock();
                if (stop_) throw Error{ERROR_CANCELLED};
            }
        } catch (...) {
            store_.apply(directory, delta); add_work(batch.work); bookkeeping_ns_ += elapsed(begin);
            throw;
        }
        store_.apply(directory, delta); add_work(batch.work);
        // Only a verified EOF can make the staged siblings discoverable.
        // Release the lock between blocks so cancellation and queries progress.
        while (pending && batch.done && !pending->empty()) {
            store_.commit_block(directory, *pending);
            bookkeeping_ns_ += elapsed(begin);
            changed_.notify_all();
            lock.unlock();
            auto wait = Clock::now();
            lock.lock();
            scan_lock_wait_ns_ += elapsed(wait);
            begin = Clock::now();
            if (stop_) throw Error{ERROR_CANCELLED};
            if (!store_.visible(directory)) throw Error{ERROR_ACCESS_DENIED};
        }
        if (first_data_ == MARVIN_SNAPSHOT_UNKNOWN && store_.files()) first_data_ = elapsed(started_);
        if (batch.done) {
            const auto& c = batch.coverage;
            store_.finish(directory, {c.policy + excluded, c.reparse, c.denied_files, c.denied_directories, c.changed, c.errors});
        }
        bookkeeping_ns_ += elapsed(begin);
        if (active_ < workers_ && store_.queue_depth()) changed_.notify_all();
        // Keep the queue lock through the next claim on the volume fast path.
        // The completed leaf handle has already been released before output.
        if (reader_ == Reader::volume && directory && batch.done) queue = std::move(lock);
    }
    void worker() {
        User user(token_.get());
        bool background = false;
        Ancestors ancestors;
        std::unique_lock lock(mutex_);
        for (;;) {
            Index directory;
            std::wstring relative;
            Id identity;
            std::vector<Id> expected;
            std::optional<Pending> pending;
            {
                if (pause_ || !store_.queue_depth()) ancestors.clear();
                changed_.wait(lock, [&] { return stop_ || (!pause_ && store_.queue_depth()); });
                if (stop_) return;
                directory = store_.claim();
                if (directory == none) continue;
                // A claimed directory is active before transient path construction,
                // so another worker cannot declare completion during this window.
                ++active_;
                try {
                    const auto& n = store_.node(directory); identity = {n.identity.low, n.identity.high};
                    if (historical(reader_)) {
                        if (reader_ != Reader::volume || !directory) {
                            for (auto at = directory; at != none; at = store_.node(at).parent) {
                                const auto id = store_.node(at).identity;
                                expected.push_back({id.low, id.high});
                            }
                        }
                        pending.emplace(store_.pending());
                    }
                    const auto name = store_.relative(directory);
                    relative.reserve(name.size()); for (auto ch : name) relative.push_back(wchar_t(ch));
                } catch (...) {
                    pending.reset();
                    --active_; stop_with(MARVIN_SNAPSHOT_RESOURCE_LIMIT, ERROR_NOT_ENOUGH_MEMORY); throw;
                }
            }
            lock.unlock();
            unsigned failure = 0;
            bool scope_lost = false, profile_excluded = false;
            try {
                priority(background);
                auto check = [&] {
                    if (stop_) throw Error{ERROR_CANCELLED};
                    if (pause_) throw Error{ERROR_RETRY};
                    priority(background);
                };
                auto reserve = [&](const std::function<void()>&) { check(); };
                if (!directory && protected_blocks_) {
                    // Only the root worker is active before the first commit.
                    private_ids_.clear();
                    private_files(grant_, check, [&](Id id) {
                        if (private_ids_.size() == private_ids_.capacity()) {
                            std::lock_guard lock(mutex_); // Budget is shared with status().
                            private_ids_.reserve(private_ids_.empty() ? 256 : 2 * private_ids_.size());
                        }
                        private_ids_.push_back(id);
                    }, &single_links_only_);
                    std::sort(private_ids_.begin(), private_ids_.end(), less_id);
                }
                U64 excluded = 0;
                Task task{U64(directory) + 1, relative, identity};
                auto publish = [&](DirectoryBatch&& batch) {
                    if (!private_ids_.empty()) {
                        auto& rows = batch.entries;
                        auto end = std::remove_if(rows.begin(), rows.end(), [&](const DirectoryEntry& entry) {
                            return std::binary_search(private_ids_.begin(), private_ids_.end(), entry.id, less_id);
                        });
                        excluded += rows.end() - end;
                        rows.erase(end, rows.end());
                    }
                    if (single_links_only_ && reader_ != Reader::volume && !batch.entries.empty()) {
                        const auto parent = directory ? grant_.root +
                            (grant_.root.back() == L'\\' ? L"" : L"\\") + relative : grant_.root;
                        auto& rows = batch.entries;
                        auto end = std::remove_if(rows.begin(), rows.end(), [&](const DirectoryEntry& entry) {
                            if (entry.flags & MARVIN_SNAPSHOT_DIRECTORY) return false;
                            check();
                            return !unaliased_entry(grant_, parent + (parent.back() == L'\\' ? L"" : L"\\") + entry.name, entry.id);
                        });
                        excluded += rows.end() - end;
                        rows.erase(end, rows.end());
                    }
                    observe(directory, relative, std::move(batch), pending ? &*pending : nullptr, excluded, lock);
                };
                if (protected_blocks_) {
                    enumerate_blocks(grant_, task, expected, check, publish, &ancestors, [&](Id id) {
                        std::lock_guard guard(mutex_);
                        discovered_ids_.push_back(id);
                    });
                } else if (pending) enumerate_blocks(grant_, task, expected, check, publish);
                else enumerate_entries(grant_, task, ancestors, check, reserve, publish);
            } catch (const MemoryLimit&) {
                failure = ERROR_NOT_ENOUGH_MEMORY;
            } catch (const std::bad_alloc&) {
                failure = ERROR_NOT_ENOUGH_MEMORY;
            } catch (const StoreError& e) {
                failure = e.code;
            } catch (const Error& e) {
                failure = e.code;
                scope_lost = e.scope_lost;
                profile_excluded = e.profile_excluded;
            } catch (...) {
                failure = ERROR_GEN_FAILURE;
            }
            if (!protected_blocks_ && (failure || pause_ || stop_)) ancestors.clear();
            {
                if (!lock.owns_lock()) {
                    const auto waiting = Clock::now();
                    lock.lock(); scan_lock_wait_ns_ += elapsed(waiting);
                }
                // Keep our active slot until the last batch gate. Hold the
                // queue lock from settle to the next claim to avoid a lost
                // lease if another worker takes the last queued directory.
                if (protected_blocks_ && !stop_ && !ancestors.prefix.empty() &&
                    (pause_ || !store_.queue_depth() || failure)) {
                    lock.unlock();
                    try { ancestors.verify_and_release(grant_); }
                    catch (const Error& e) {
                        // Never requeue only the last leaf when verification
                        // of an already staged prefix was interrupted.
                        failure = (e.code == ERROR_OPERATION_ABORTED || e.code == ERROR_RETRY)
                            ? ERROR_FILE_INVALID : e.code;
                        scope_lost = true;
                    }
                    catch (...) { failure = ERROR_NOT_ENOUGH_MEMORY; scope_lost = true; }
                    ancestors.clear();
                    lock.lock();
                }
                const auto begin = Clock::now();
                // A pause can arrive after the unlocked cleanup above. Release
                // the last ancestor lease before active_ reaches zero and the
                // externally observable PAUSED acknowledgement is published.
                if (pause_ || stop_) ancestors.clear();
                pending.reset(); // Release unfinished prefixes under the Budget lock.
                --active_;
                if (!stop_ && scope_lost && failure != ERROR_RETRY && failure != ERROR_OPERATION_ABORTED)
                    stop_with(MARVIN_SNAPSHOT_FAILED, failure);
                else if (!stop_ && (failure == ERROR_RETRY || failure == ERROR_OPERATION_ABORTED ||
                               (failure == ERROR_CANCELLED && pause_))) store_.requeue(directory);
                else if (!stop_ && failure == ERROR_NOT_ENOUGH_MEMORY) stop_with(MARVIN_SNAPSHOT_RESOURCE_LIMIT, failure);
                else if (!stop_ && failure && store_.visible(directory)) {
                    marvin_snapshot::Coverage coverage;
                    switch (failure) {
                    case ERROR_ACCESS_DENIED:
                    case ERROR_SHARING_VIOLATION: ++coverage.denied_directories; break;
                    case ERROR_ACCESS_DISABLED_BY_POLICY: ++coverage.policy; break;
                    case ERROR_FILE_NOT_FOUND:
                    case ERROR_PATH_NOT_FOUND:
                    case ERROR_DELETE_PENDING:
                    case ERROR_FILE_INVALID: ++coverage.changed; break;
                    default: ++coverage.errors; break;
                    }
                    store_.finish(directory, coverage, failure);
                    if (!directory || (protected_blocks_ && failure == ERROR_ACCESS_DISABLED_BY_POLICY && !profile_excluded)
                        || failure == ERROR_INVALID_DATA || failure == ERROR_ARITHMETIC_OVERFLOW)
                        stop_with(MARVIN_SNAPSHOT_FAILED, failure);
                    else if (historical(reader_))
                        store_.hide(directory, 0); // No unverified directory in the final ranks.
                }
                bookkeeping_ns_ += elapsed(begin);
                settle();
            }
            if (pause_ || stop_) ancestors.clear();
        }
    }
    static DWORD WINAPI entry(void* value) noexcept {
        auto& self = *static_cast<Session*>(value);
        try { self.worker(); }
        catch (const Error& e) { std::lock_guard lock(self.mutex_); self.stop_with(MARVIN_SNAPSHOT_FAILED, e.code); }
        catch (...) { std::lock_guard lock(self.mutex_); self.stop_with(MARVIN_SNAPSHOT_RESOURCE_LIMIT, ERROR_NOT_ENOUGH_MEMORY); }
        return 0;
    }
public:
    Session(Grant&& grant, Handle&& token, unsigned workers, U64 limit, unsigned mode, Reader reader, bool protected_blocks)
        : grant_(std::move(grant)), token_(std::move(token)), reader_(reader),
          store_({grant_.root_id.lo, grant_.root_id.hi}, limit, working_reserve(grant_, workers) + (protected_blocks ? 3 * mib : 0), reader),
          protected_blocks_(protected_blocks), private_ids_(store_.pending().get_allocator().resource()),
          discovered_ids_(store_.pending().get_allocator().resource()),
          mode_(mode), workers_(workers) {
        { User user(token_.get()); validate(grant_); }
        threads_.reserve(workers);
        try {
            for (unsigned i = 0; i < workers; ++i) {
                Handle thread(CreateThread(nullptr, 256 * 1024, entry, this, CREATE_SUSPENDED | STACK_SIZE_PARAM_IS_A_RESERVATION, nullptr));
                if (!thread) throw Error{GetLastError()};
                threads_.push_back(std::move(thread));
            }
        } catch (...) {
            stop_ = true;
            for (auto& thread : threads_) ResumeThread(thread.get());
            changed_.notify_all();
            for (auto& thread : threads_) WaitForSingleObject(thread.get(), INFINITE);
            throw;
        }
        for (auto& thread : threads_) ResumeThread(thread.get());
    }
    ~Session() {
        control(MARVIN_SNAPSHOT_CANCEL);
        for (auto& thread : threads_) WaitForSingleObject(thread.get(), INFINITE);
    }
    unsigned control(unsigned command) {
        if (command < 1 || command > 5) return ERROR_INVALID_PARAMETER;
        bool cancel_io = false;
        {
            std::lock_guard lock(mutex_);
            if (terminal()) {
                if (historical(reader_) && command == MARVIN_SNAPSHOT_CANCEL && state_ == MARVIN_SNAPSHOT_COMPLETED)
                    state_ = MARVIN_SNAPSHOT_CANCELLED;
                return ERROR_SUCCESS;
            }
            switch (command) {
            case MARVIN_SNAPSHOT_CANCEL:
                stop_with(MARVIN_SNAPSHOT_CANCELLED, 0); cancel_io = true; break;
            case MARVIN_SNAPSHOT_PAUSE:
                pause_ = true; settle(); cancel_io = true; break;
            case MARVIN_SNAPSHOT_RESUME:
                if (stop_) return ERROR_INVALID_STATE;
                if (pause_started_) { paused_ns_ += elapsed(started_) - pause_started_; pause_started_ = 0; }
                pause_ = false; state_ = MARVIN_SNAPSHOT_RUNNING; settle(); break;
            case MARVIN_SNAPSHOT_FOREGROUND: mode_ = 1; break;
            case MARVIN_SNAPSHOT_BACKGROUND: mode_ = 0; break;
            }
            changed_.notify_all();
        }
        if (cancel_io) for (auto& thread : threads_) CancelSynchronousIo(thread.get());
        return ERROR_SUCCESS;
    }
    unsigned status(MarvinSnapshotStatus* result, unsigned size) {
        if (!result || size != sizeof(*result)) return ERROR_INVALID_PARAMETER;
        std::lock_guard lock(mutex_);
        store_.fill(*result, readable());
        const U64 end = ended_ ? ended_ : elapsed(started_);
        result->state = state_; result->error = error_; result->elapsed_ns = end;
        result->active_ns = end - paused_ns_ - (pause_started_ ? end - pause_started_ : 0);
        result->first_data_ns = first_data_; result->traversal_ns = traversal_;
        result->active_workers = active_; result->mode = mode_; result->worker_limit = workers_;
        result->reader_pin_ns = work_.pin; result->reader_page_ns = work_.page;
        result->reader_size_ns = work_.size; result->reader_acl_ns = work_.acl;
        result->reader_cache_ns = work_.cache; result->reader_backpressure_ns = work_.backpressure;
        result->cache_hits = work_.hits; result->cache_misses = work_.misses;
        result->page_facts = work_.page_facts; result->live_size_reads = work_.live_size_reads;
        result->bookkeeping_ns = bookkeeping_ns_; result->scan_lock_wait_ns = scan_lock_wait_ns_;
        result->query_ns = query_ns_; result->query_lock_wait_ns = query_lock_wait_ns_;
        return ERROR_SUCCESS;
    }
    bool readable() const {
        if (protected_blocks_) return state_ == MARVIN_SNAPSHOT_COMPLETED;
        return !historical(reader_) || state_ == MARVIN_SNAPSHOT_COMPLETED ||
               (!stop_ && (state_ == MARVIN_SNAPSHOT_RUNNING || state_ == MARVIN_SNAPSHOT_PAUSED));
    }
    unsigned query(unsigned kind, U64 parent, U64 revision, U64 offset, unsigned limit,
                   void* buffer, unsigned capacity, unsigned* length, const Filter& filter = {}) {
        return view(kind, parent, revision, offset, limit, buffer, capacity, length, nullptr, 0, filter);
    }
    unsigned view(unsigned kind, U64 parent, U64 revision, U64 offset, unsigned limit,
                  void* buffer, unsigned capacity, unsigned* length,
                  MarvinSnapshotSummary* summary, unsigned size, const Filter& filter = {}) {
        const auto waiting = Clock::now();
        std::unique_lock lock(mutex_); query_lock_wait_ns_ += elapsed(waiting);
        if (!readable()) return ERROR_CANCELLED;
        const auto began = Clock::now();
        auto result = store_.view(kind, parent, revision, offset, limit, buffer, capacity, length, summary, size, filter);
        query_ns_ += elapsed(began); return result;
    }
    unsigned resolve(std::u16string_view path, U64 expected, U64* id, U64* revision) {
        std::lock_guard lock(mutex_);
        if (!readable()) return ERROR_CANCELLED;
        return store_.resolve(path, expected, id, revision);
    }
    unsigned summary(U64 id, U64 expected, MarvinSnapshotSummary* result, unsigned size) {
        std::lock_guard lock(mutex_);
        if (!readable()) return ERROR_CANCELLED;
        return store_.summary(id, expected, result, size);
    }
    unsigned verify_private(unsigned root) {
        if (!protected_blocks_ || root >= grant_.deny.size()) return ERROR_INVALID_PARAMETER;
        auto ready = [this] {
            std::lock_guard lock(mutex_);
            if (state_ != MARVIN_SNAPSHOT_COMPLETED) throw Error{ERROR_CANCELLED};
        };
        ready();
        User user(token_.get());
        Grant policy{grant_.root, grant_.guid, grant_.volume, grant_.root_id, {grant_.deny[root]}, true};
        // READY seals this tree. No new rows, hide or second identity index.
        // The guard serializes checks, rearms before I/O and validates the
        // root binding and absence of further changes after the last block.
        bool incomplete = false;
        private_files(policy, ready, [this](Id id) {
            if (store_.find_identity({id.lo, id.hi}) != none)
                throw Error{ERROR_ACCESS_DISABLED_BY_POLICY};
        }, single_links_only_ ? &incomplete : nullptr);
        ready();
        return ERROR_SUCCESS;
    }
    unsigned verify(U64 value) {
        if (!protected_blocks_ || value >= none) return ERROR_INVALID_PARAMETER;
        std::vector<Id> expected;
        Task parent{};
        std::wstring leaf;
        Id identity{};
        {
            std::lock_guard lock(mutex_);
            if (!readable() || state_ != MARVIN_SNAPSHOT_COMPLETED) return ERROR_CANCELLED;
            Index at = Index(value);
            if (!store_.visible(at)) return ERROR_FILE_NOT_FOUND;
            const auto& row = store_.node(at);
            identity = {row.identity.low, row.identity.high};
            if (!(row.flags & MARVIN_SNAPSHOT_DIRECTORY)) {
                auto path = store_.relative(at);
                for (auto ch : path.substr(path.size() - row.name_length)) leaf.push_back(wchar_t(ch));
                at = row.parent;
            }
            for (auto ch : store_.relative(at)) parent.relative.push_back(wchar_t(ch));
            for (; at != none; at = store_.node(at).parent) {
                const auto id = store_.node(at).identity;
                expected.push_back({id.low, id.high});
            }
            parent.id = expected.front();
        }
        User user(token_.get());
        verify_observation(grant_, parent, expected, leaf, identity, single_links_only_);
        std::lock_guard lock(mutex_);
        return readable() ? ERROR_SUCCESS : ERROR_CANCELLED;
    }
    unsigned siblings(U64 parent_id, const U64* nodes, unsigned count, unsigned* errors) {
        if (!protected_blocks_ || parent_id >= none || !nodes || !errors || !count || count > 256)
            return ERROR_INVALID_PARAMETER;
        Task parent{};
        std::vector<Id> expected;
        std::vector<Sibling> entries;
        {
            std::lock_guard lock(mutex_);
            if (!readable() || state_ != MARVIN_SNAPSHOT_COMPLETED) return ERROR_CANCELLED;
            const auto directory = Index(parent_id);
            if (!store_.visible(directory) || !(store_.node(directory).flags & MARVIN_SNAPSHOT_DIRECTORY))
                return ERROR_FILE_NOT_FOUND;
            for (auto ch : store_.relative(directory)) parent.relative.push_back(wchar_t(ch));
            for (auto at = directory; at != none; at = store_.node(at).parent) {
                const auto id = store_.node(at).identity;
                expected.push_back({id.low, id.high});
            }
            parent.id = expected.front();
            for (unsigned i = 0; i < count; ++i) {
                if (nodes[i] >= none || !store_.visible(Index(nodes[i]))) return ERROR_FILE_NOT_FOUND;
                const auto& row = store_.node(Index(nodes[i]));
                if (row.parent != directory) return ERROR_INVALID_PARAMETER;
                const auto path = store_.relative(Index(nodes[i]));
                std::wstring name;
                for (auto ch : path.substr(path.size() - row.name_length)) name.push_back(wchar_t(ch));
                entries.push_back({std::move(name), {row.identity.low, row.identity.high},
                                   bool(row.flags & MARVIN_SNAPSHOT_DIRECTORY)});
            }
        }
        User user(token_.get());
        verify_siblings(grant_, parent, expected, entries, errors, single_links_only_);
        std::lock_guard lock(mutex_);
        return readable() ? ERROR_SUCCESS : ERROR_CANCELLED;
    }
    unsigned hide(U64 id, U64 expected) {
        std::lock_guard lock(mutex_);
        if (historical(reader_)) return ERROR_NOT_SUPPORTED;
        const auto code = store_.hide(id, expected);
        if (!code) { settle(); changed_.notify_all(); }
        return code;
    }
};
template<class F> unsigned guarded(F call) noexcept {
    try { return call(); }
    catch (const Error& e) { return e.code; }
    catch (const StoreError& e) { return e.code; }
    catch (const std::bad_alloc&) { return ERROR_NOT_ENOUGH_MEMORY; }
    catch (...) { return ERROR_GEN_FAILURE; }
}
}
}
using namespace marvin_snapshot;
extern "C" std::uint32_t marvin_snapshot_abi() noexcept { return MARVIN_SNAPSHOT_ABI; }
extern "C" std::uint32_t marvin_snapshot_open(const wchar_t* root, const wchar_t* guid, U64 volume, U64 low, U64 high,
    const wchar_t* const* deny, std::uint32_t count, std::uint32_t workers, U64 limit, std::uint32_t mode, void** out) noexcept {
    return guarded([&]() -> unsigned {
        if (!out) return ERROR_INVALID_PARAMETER;
        *out = nullptr;
        bool protected_blocks = false;
#ifdef MARVIN_SNAPSHOT_PROBE
        // Test ABI only. Vary queue discipline with the same block reader.
        if ((mode & 6) == 6) return ERROR_INVALID_PARAMETER;
        const Reader reader = (mode & 4) ? Reader::blocks_fifo : (mode & 2) ? Reader::blocks : Reader::lifo;
        mode &= ~6u;
#else
        protected_blocks = (mode & 8u) != 0;
        mode &= ~8u;
        const Reader reader = protected_blocks ? (bounded(root).size() == 3 ? Reader::volume : Reader::blocks_fifo) : Reader::current;
#endif
        if (!workers || workers > 16 || count > 256 || (count && !deny) || mode > 1 || limit < 8 * mib || limit > (1ULL << 40))
            return ERROR_INVALID_PARAMETER;
        auto token = marvin_scan::restricted_snapshot_token(protected_blocks);
        marvin_scan::Grant grant{bounded(root), bounded(guid, true), volume, {low, high}, {}};
        grant.metadata_read = true;
        for (unsigned i = 0; i < count; ++i) grant.deny.push_back(bounded(deny[i]));
        auto session = std::make_unique<Session>(std::move(grant), std::move(token), workers, limit, mode, reader, protected_blocks);
        *out = session.release(); return ERROR_SUCCESS;
    });
}
extern "C" std::uint32_t marvin_snapshot_status(void* handle, MarvinSnapshotStatus* result, std::uint32_t size) noexcept {
    return guarded([&]() -> unsigned { return handle ? static_cast<Session*>(handle)->status(result, size) : ERROR_INVALID_PARAMETER; });
}
extern "C" std::uint32_t marvin_snapshot_query(void* handle, std::uint32_t kind, U64 parent, U64 revision, U64 offset,
    std::uint32_t limit, void* buffer, std::uint32_t capacity, std::uint32_t* length) noexcept {
    return guarded([&]() -> unsigned { return handle ? static_cast<Session*>(handle)->query(kind, parent, revision, offset, limit, buffer, capacity, length) : ERROR_INVALID_PARAMETER; });
}
extern "C" std::uint32_t marvin_snapshot_query_filtered(void* handle, std::uint32_t kind, U64 parent, U64 revision,
    U64 offset, std::uint32_t limit, const wchar_t* name, U64 minimum, std::uint32_t flags,
    void* buffer, std::uint32_t capacity, std::uint32_t* length) noexcept {
    return marvin_snapshot_view(handle, kind, parent, revision, offset, limit, name, minimum, flags,
                                buffer, capacity, length, nullptr, 0);
}
extern "C" std::uint32_t marvin_snapshot_view(void* handle, std::uint32_t kind, U64 parent, U64 revision,
    U64 offset, std::uint32_t limit, const wchar_t* name, U64 minimum, std::uint32_t flags,
    void* buffer, std::uint32_t capacity, std::uint32_t* length,
    MarvinSnapshotSummary* summary, std::uint32_t summary_size) noexcept {
    return guarded([&]() -> unsigned {
        if (!handle) return ERROR_INVALID_PARAMETER;
        char16_t text[255]; unsigned size = 0;
        if (name) while (name[size]) {
            if (size == 255) return ERROR_INVALID_PARAMETER;
            text[size] = char16_t(name[size]); ++size;
        }
        return static_cast<Session*>(handle)->view(kind, parent, revision, offset, limit, buffer, capacity, length,
                                                 summary, summary_size, {{text, size}, minimum, flags});
    });
}
extern "C" std::uint32_t marvin_snapshot_resolve(void* handle, const wchar_t* relative, U64 expected,
    U64* id, U64* revision) noexcept {
    return guarded([&]() -> unsigned {
        if (!handle) return ERROR_INVALID_PARAMETER;
        const auto path = bounded(relative);
        std::u16string text; text.reserve(path.size());
        for (auto ch : path) text.push_back(char16_t(ch));
        return static_cast<Session*>(handle)->resolve(text, expected, id, revision);
    });
}
extern "C" std::uint32_t marvin_snapshot_summary(void* handle, U64 id, U64 expected,
    MarvinSnapshotSummary* result, std::uint32_t size) noexcept {
    return guarded([&]() -> unsigned {
        return handle ? static_cast<Session*>(handle)->summary(id, expected, result, size) : ERROR_INVALID_PARAMETER;
    });
}
extern "C" std::uint32_t marvin_snapshot_hide(void* handle, U64 id, U64 expected) noexcept {
    return guarded([&]() -> unsigned {
        return handle ? static_cast<Session*>(handle)->hide(id, expected) : ERROR_INVALID_PARAMETER;
    });
}
extern "C" std::uint32_t marvin_snapshot_verify(void* handle, U64 node) noexcept {
    return guarded([&]() -> unsigned { return handle ? static_cast<Session*>(handle)->verify(node) : ERROR_INVALID_PARAMETER; });
}
extern "C" std::uint32_t marvin_snapshot_verify_siblings(void* handle, U64 parent,
    const U64* nodes, unsigned count, unsigned* errors) noexcept {
    return guarded([&]() -> unsigned {
        return handle ? static_cast<Session*>(handle)->siblings(parent, nodes, count, errors) : ERROR_INVALID_PARAMETER;
    });
}
extern "C" std::uint32_t marvin_snapshot_verify_private(void* handle, std::uint32_t root) noexcept {
    return guarded([&]() -> unsigned { return handle ? static_cast<Session*>(handle)->verify_private(root) : ERROR_INVALID_PARAMETER; });
}
extern "C" std::uint32_t marvin_snapshot_control(void* handle, std::uint32_t command) noexcept {
    return guarded([&]() -> unsigned { return handle ? static_cast<Session*>(handle)->control(command) : ERROR_INVALID_PARAMETER; });
}
extern "C" void marvin_snapshot_close(void* handle) noexcept { delete static_cast<Session*>(handle); }
