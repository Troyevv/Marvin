#pragma once
#include "snapshot.h"
#include <array>
#include <cstddef>
#include <cstring>
#include <limits>
#include <list>
#include <memory_resource>
#include <new>
#include <string>
#include <string_view>
#include <vector>

namespace marvin_snapshot {
using U64 = std::uint64_t;
using Index = std::uint32_t;
constexpr Index none = UINT32_MAX;
struct StoreError { std::uint32_t code; };
struct MemoryLimit : std::bad_alloc {};
class Budget final : public std::pmr::memory_resource {
    U64 current_, peak_, limit_, reserve_;
    void* do_allocate(std::size_t bytes, std::size_t alignment) override;
    void do_deallocate(void* p, std::size_t bytes, std::size_t alignment) override;
    bool do_is_equal(const std::pmr::memory_resource& other) const noexcept override { return this == &other; }
public:
    Budget(U64 limit, U64 reserve);
    U64 current() const { return current_; }
    U64 peak() const { return peak_; }
    U64 limit() const { return limit_; }
    U64 reserve() const { return reserve_; }
};
// Fixed blocks avoid copying a million-node store and a 2--3x vector-growth peak.
template<class T, std::size_t Block> class Blocks {
    std::pmr::memory_resource* resource_;
    std::pmr::vector<T*> blocks_;
    std::size_t size_{};
public:
    explicit Blocks(std::pmr::memory_resource* resource) : resource_(resource), blocks_(resource) {}
    ~Blocks() { for (auto p : blocks_) resource_->deallocate(p, sizeof(T) * Block, alignof(T)); }
    void ensure(std::size_t size) {
        while (size > blocks_.size() * Block) {
            auto p = static_cast<T*>(resource_->allocate(sizeof(T) * Block, alignof(T)));
            try { blocks_.push_back(p); } catch (...) { resource_->deallocate(p, sizeof(T) * Block, alignof(T)); throw; }
        }
    }
    std::size_t size() const { return size_; }
    T& operator[](std::size_t i) { return blocks_[i / Block][i % Block]; }
    const T& operator[](std::size_t i) const { return blocks_[i / Block][i % Block]; }
    void truncate(std::size_t size) noexcept { size_ = size; } // trivially destructible records
    void append(const T& value) { new (&(*this)[size_++]) T(value); }
};
struct Identity { U64 low{}, high{}; };
inline bool operator==(Identity a, Identity b) { return a.low == b.low && a.high == b.high; }
struct Rank { Index left{none}, right{none}, parent{none}, count{1}; };
// Only the representative records disagreement among currently visible names.
// Allocation disagreement dominates logical disagreement for the unique total.
enum class LinkConflict : unsigned char { none, logical, allocation };
struct Node {
    Identity identity;
    U64 name_offset{}, name_hash{}, logical{}, allocated{};
    std::int64_t modified{}, created{};
    U64 files{}, directories{};
    // category stores a category ID for files, an index into categories_ for
    // directories. next_pending stores the identity's visible-name count for
    // its representative file. This keeps directory-only costs off every file.
    Index parent{none}, name_length{}, flags{}, category{};
    Index children{none}, next_pending{none};
    union { Index open_children{}; Index next_alias; }; // directories / historical files
    Index unknown_allocations{};
    Index error{};
    bool enumeration_done{}, subtree_done{}, enqueued{};
    LinkConflict link_conflict{};
    Rank rank[2]; // sibling ranking and global file/directory ranking
};
struct Entry {
    std::u16string_view name;
    Identity identity;
    std::int64_t logical{}, allocated{-1}, modified{}, created{};
    Index flags{}, category{};
};
struct Categories { U64 bytes[MARVIN_SNAPSHOT_CATEGORIES]{}, files[MARVIN_SNAPSHOT_CATEGORIES]{}; };
struct Delta { U64 logical{}, allocated{}, files{}, directories{}, unknown{}; Categories categories; };
struct Coverage { U64 policy{}, reparse{}, denied_files{}, denied_directories{}, changed{}, errors{}; };
struct Filter { std::u16string_view name; U64 min_bytes{}; Index flags{}; };

enum class Reader { current, lifo, blocks, blocks_fifo, volume };
constexpr bool historical(Reader r) { return r == Reader::blocks || r == Reader::blocks_fifo || r == Reader::volume; }

// One unindexed directory per active cursor. Views point into the same
// non-moving list element. Only touch this list under the Store owner lock.
struct PendingBlock {
    Entry rows[128];
    char16_t names[4096];
    Index count{}, units{};
};
using Pending = std::pmr::list<PendingBlock>;

class Store {
    Reader reader_;
    bool defer_ranks_;
    Budget budget_;
    Blocks<Node, 2048> nodes_;
    Blocks<char16_t, 32768> names_;
    Blocks<Categories, 128> categories_;
    std::pmr::vector<Index> by_name_, by_identity_;
    std::size_t identities_{};
    Index files_rank_{none}, directories_rank_{none}, pending_head_{none}, pending_tail_{none};
    MarvinSnapshotStatus status_{};
    static U64 mix(U64 x);
    U64 identity_hash(Identity id) const;
    U64 name_hash(Index parent, std::u16string_view name) const;
    bool name_equal(Index node, Index parent, std::u16string_view name) const;
    void prepare_table(std::pmr::vector<Index>& table, std::size_t count, bool identity);
    Index find_name(Index parent, std::u16string_view name, U64 hash) const;
    std::size_t identity_slot(Identity identity) const;
    void index_name(Index node);
    void index_identity(Index node);
    bool insert(Index parent, const Entry& entry, Delta& delta, Index* deferred_changes);
    void account(Index id, Index same, Delta& delta) noexcept;
    void rollback_tail(std::size_t first) noexcept;
    void mark_partial(Index id) noexcept;
    void unlink_alias(Index id) noexcept;
    void reconcile_link(Index first, Index alias);
    bool before(Index a, Index b) const;
    Index rank_count(Index id, unsigned which) const;
    void rank_update(Index id, unsigned which);
    void rotate(Index& root, Index child, unsigned which);
    void rank_insert(Index& root, Index id, unsigned which);
    void rank_remove(Index& root, Index id, unsigned which);
    Index rank_select(Index root, U64 offset, unsigned which) const;
    Index rank_next(Index id, unsigned which) const;
    void enqueue(Index node);
    void complete_subtree(Index node);
    bool inside(Index node, Index ancestor) const;
    Index path_units(Index node) const;
    void copy_path(Index node, unsigned char* output, Index units) const;
    bool matches(Index node, const Filter& filter) const;
    void hide_tree(Index node);
public:
    Store(Identity root, U64 memory_limit, U64 reserve, Reader reader = Reader::current);
#ifdef MARVIN_STORE_FAULTS
    Index fail_rank_after{};
#endif
    void seal();
    Pending pending() { return Pending(&budget_); }
    void stage(Pending& pending, const Entry& entry);
    void commit_block(Index parent, Pending& pending);
    const Node& node(Index id) const;
    bool visible(Index id) const;
    // Read-only membership proof for private namespace changes after READY.
    Index find_identity(Identity identity) const;
    Index claim();
    void requeue(Index node);
    // Caller ingests one producer page and calls apply() once, including after
    // allocation failure, so accepted rows always have exact ancestor totals.
    bool add(Index parent, const Entry& entry, Delta& delta);
    void apply(Index parent, const Delta& delta);
    void finish(Index node, const Coverage& coverage = {}, Index error = 0);
    std::u16string relative(Index node) const;
    U64 queue_depth() const { return status_.queue_depth; }
    U64 directories_pending() const { return status_.directories - status_.directories_done; }
    U64 revision() const { return status_.revision; }
    U64 files() const { return status_.files; }
    void fill(MarvinSnapshotStatus& status, bool include_tree = true) const;
    std::uint32_t query(Index kind, U64 parent, U64 revision, U64 offset, Index limit,
                        void* destination, Index capacity, Index* length, const Filter& filter = {}) const;
    std::uint32_t view(Index kind, U64 parent, U64 revision, U64 offset, Index limit,
                       void* destination, Index capacity, Index* length,
                       MarvinSnapshotSummary* summary, Index summary_size, const Filter& filter = {}) const;
    std::uint32_t resolve(std::u16string_view relative, U64 expected, U64* id, U64* revision) const;
    std::uint32_t summary(U64 id, U64 expected, MarvinSnapshotSummary* result, Index size) const;
    std::uint32_t hide(U64 id, U64 expected);
};
Index category(std::u16string_view name);
}
