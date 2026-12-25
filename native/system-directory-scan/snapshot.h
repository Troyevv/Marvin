#pragma once
#include <cstdint>

#if defined(_WIN32)
#define MARVIN_SNAPSHOT_EXPORT __declspec(dllexport)
#else
#define MARVIN_SNAPSHOT_EXPORT
#endif

// Internal, process-local ordinary-token snapshot ABI. Records are observations,
// never permission to disclose cached names or perform a filesystem mutation.
// The service must bind each read to the current local grant/security epoch.
// All integers use the host's little-endian 64-bit Windows representation.
constexpr std::uint32_t MARVIN_SNAPSHOT_ABI = 2;
constexpr std::uint64_t MARVIN_SNAPSHOT_UNKNOWN = UINT64_MAX;
constexpr std::uint32_t MARVIN_SNAPSHOT_CATEGORIES = 8;
enum MarvinSnapshotState : std::uint32_t {
    MARVIN_SNAPSHOT_RUNNING = 1, MARVIN_SNAPSHOT_PAUSED = 2,
    MARVIN_SNAPSHOT_COMPLETED = 3, MARVIN_SNAPSHOT_CANCELLED = 4,
    MARVIN_SNAPSHOT_RESOURCE_LIMIT = 5, MARVIN_SNAPSHOT_FAILED = 6,
};
enum MarvinSnapshotQuery : std::uint32_t {
    MARVIN_SNAPSHOT_CHILDREN = 0, MARVIN_SNAPSHOT_FILES = 1,
    MARVIN_SNAPSHOT_DIRECTORIES = 2, MARVIN_SNAPSHOT_NODE = 3,
};
enum MarvinSnapshotFilter : std::uint32_t { MARVIN_SNAPSHOT_CANDIDATES_ONLY = 1, MARVIN_SNAPSHOT_FOLDERS_ONLY = 2 };
enum MarvinSnapshotControl : std::uint32_t {
    MARVIN_SNAPSHOT_CANCEL = 1, MARVIN_SNAPSHOT_PAUSE = 2,
    MARVIN_SNAPSHOT_RESUME = 3, MARVIN_SNAPSHOT_FOREGROUND = 4,
    MARVIN_SNAPSHOT_BACKGROUND = 5,
};
enum MarvinSnapshotFlags : std::uint32_t {
    MARVIN_SNAPSHOT_DIRECTORY = 1, MARVIN_SNAPSHOT_MODIFIED_KNOWN = 2,
    MARVIN_SNAPSHOT_CREATED_KNOWN = 4, MARVIN_SNAPSHOT_COMPLETE = 8,
    MARVIN_SNAPSHOT_PARTIAL = 16, MARVIN_SNAPSHOT_TEMP_CANDIDATE = 32,
};
// Categories: other=0, documents=1, images=2, video=3, audio=4,
// archives=5, applications=6, temporary=7. No content is read.
struct MarvinSnapshotStatus {
    std::uint32_t size, abi, state, error;
    std::uint64_t revision, elapsed_ns, active_ns, first_data_ns, traversal_ns;
    // Entries exclude the root. Directories include it. Counts refer to distinct
    // namespace entries, not enumeration attempts or identities of hard links.
    std::uint64_t entries, files, directories, directories_done, directories_pending;
    std::uint64_t logical_bytes, allocated_unique_bytes, allocated_unknown_files, hardlink_names;
    std::uint64_t inaccessible_directories, inaccessible_files, policy_excluded, reparse_excluded;
    std::uint64_t changed_entries, io_errors;
    // Accounted native data allocations plus the declared per-worker reserve;
    // independent of host process RSS, which the acceptance harness measures.
    std::uint64_t memory_bytes, memory_peak_bytes, memory_limit_bytes, worker_reserve_bytes;
    std::uint64_t queue_depth, active_workers;
    std::uint32_t mode, worker_limit; // mode: background=0, foreground/requested=1
    std::uint64_t reader_pin_ns, reader_page_ns, reader_size_ns, reader_acl_ns;
    std::uint64_t reader_cache_ns, reader_backpressure_ns;
    std::uint64_t cache_hits, cache_misses, page_facts, live_size_reads;
    std::uint64_t category_bytes[MARVIN_SNAPSHOT_CATEGORIES];
    std::uint64_t category_files[MARVIN_SNAPSHOT_CATEGORIES];
    std::uint64_t bookkeeping_ns, scan_lock_wait_ns, query_ns, query_lock_wait_ns;
    // Monotonically withheld known namespace entries. They remain charged to
    // this session's budget, but are absent from rows and visible aggregates.
    std::uint64_t visibility_excluded;
};
struct MarvinSnapshotPage {
    std::uint32_t size, abi, count, more;
    std::uint64_t revision, total_matches, next_offset;
};
// A page is MarvinSnapshotPage, then count repetitions of this header and
// path_units UTF-16 code units (no terminator). No alignment padding is inserted
// between records. Paths are relative to the authorized root; root node ID is 0,
// its path is ".", and its absent parent_id is UINT64_MAX.
// Ordering: logical bytes descending, then stable node ID ascending. Offset is
// valid only for that revision. expected_revision=0 selects the current version;
// any other mismatched version returns ERROR_RETRY (1237), without a page.
struct MarvinSnapshotRow {
    std::uint64_t node_id, parent_id, file_id_low, file_id_high;
    std::uint64_t logical_bytes, allocated_bytes, file_count, directory_count;
    std::int64_t modified_ns, created_ns;
    std::uint32_t flags, category, path_units, error;
};
struct MarvinSnapshotSummary {
    std::uint32_t size, abi;
    std::uint64_t revision, node_id, logical_bytes, allocated_bytes, file_count, directory_count;
    std::uint32_t flags, error;
    std::uint64_t category_bytes[MARVIN_SNAPSHOT_CATEGORIES];
    std::uint64_t category_files[MARVIN_SNAPSHOT_CATEGORIES];
};
// Summary allocated_bytes has the same per-entry/unknown semantics as a row;
// physical deduplication across the full visible snapshot remains in status.
// Row allocated bytes are per namespace entry (and sum per-entry sizes for
// directories), unlike status.allocated_unique_bytes. UINT64_MAX means unknown.
// Directory counts include the directory itself. COMPLETE requires EOF for the
// whole subtree; PARTIAL records an encountered error or deliberate exclusion.
// The NTFS product mode (open mode bit 8) refuses all tree reads until
// COMPLETED. RESOURCE_LIMIT and CANCELLED retain no queryable partial tree.
// The low bit still selects requested vs. background scheduling.
// A memory cap must be at least 8 MiB; each worker reserves 1 MiB for bounded
// reader buffers, paths, transient handles/records and its committed stack.
extern "C" {
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_abi() noexcept;
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_open(
    const wchar_t* root, const wchar_t* guid, std::uint64_t volume,
    std::uint64_t id_low, std::uint64_t id_high, const wchar_t* const* deny,
    std::uint32_t deny_count, std::uint32_t workers, std::uint64_t memory_limit_bytes,
    std::uint32_t mode, void** out) noexcept;
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_status(
    void* handle, MarvinSnapshotStatus* status, std::uint32_t size) noexcept;
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_query(
    void* handle, std::uint32_t kind, std::uint64_t parent_node_id,
    std::uint64_t expected_revision, std::uint64_t offset, std::uint32_t limit,
    void* destination, std::uint32_t capacity, std::uint32_t* length) noexcept;
// name_contains is a bounded (<=255 UTF-16 units) basename substring, compared
// case-insensitively with Windows ordinal rules; nullptr or empty means any.
// min_bytes applies to logical size; flags may select cleanup candidates or folders.
// total_matches/offset refer to the filtered, scoped result. NODE returns the
// named node (parent_node_id) itself, including the root, and accepts no filters.
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_query_filtered(
    void* handle, std::uint32_t kind, std::uint64_t parent_node_id,
    std::uint64_t expected_revision, std::uint64_t offset, std::uint32_t limit,
    const wchar_t* name_contains, std::uint64_t min_bytes, std::uint32_t flags,
    void* destination, std::uint32_t capacity, std::uint32_t* length) noexcept;
// Atomic bounded page plus the selected node's unfiltered summary, under the
// same snapshot lock/revision. summary may be nullptr only with summary_size=0;
// otherwise its exact struct size is required. It is written only on success.
// The filters affect rows, never the subtree's counts/category/size summary.
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_view(
    void* handle, std::uint32_t kind, std::uint64_t parent_node_id,
    std::uint64_t expected_revision, std::uint64_t offset, std::uint32_t limit,
    const wchar_t* name_contains, std::uint64_t min_bytes, std::uint32_t flags,
    void* destination, std::uint32_t capacity, std::uint32_t* length,
    MarvinSnapshotSummary* summary, std::uint32_t summary_size) noexcept;
// Exact spelling, backslash-separated relative path; "." addresses the root.
// No normalization, case folding, traversal or filesystem lookup is performed.
// Unknown/withheld nodes return ERROR_FILE_NOT_FOUND (2). All reads accept zero
// expected_revision for latest and return ERROR_RETRY (1237) on a mismatch.
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_resolve(
    void* handle, const wchar_t* relative, std::uint64_t expected_revision,
    std::uint64_t* node_id, std::uint64_t* revision) noexcept;
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_summary(
    void* handle, std::uint64_t node_id, std::uint64_t expected_revision,
    MarvinSnapshotSummary* summary, std::uint32_t size) noexcept;
// Monotonic visibility revocation. Excludes a known node and its whole known
// subtree, including rank/category/ancestor contributions and physical totals.
// Does no filesystem I/O, discovery or authorization. An in-flight traversal
// cannot republish descendants. Withholding root leaves no queryable records.
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_hide(
    void* handle, std::uint64_t node_id, std::uint64_t expected_revision) noexcept;
// Current ordinary-token authorization of one historical node, no content read.
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_verify(void* handle, std::uint64_t node_id) noexcept;
// Authorize a bounded set of direct children of the same sealed parent.
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_verify_siblings(
    void* handle, std::uint64_t parent, const std::uint64_t* nodes,
    std::uint32_t count, std::uint32_t* errors) noexcept;
// Recheck only a configured private root against the sealed identity table.
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_verify_private(void* handle, std::uint32_t root) noexcept;
MARVIN_SNAPSHOT_EXPORT std::uint32_t marvin_snapshot_control(void* handle, std::uint32_t command) noexcept;
MARVIN_SNAPSHOT_EXPORT void marvin_snapshot_close(void* handle) noexcept;
}
