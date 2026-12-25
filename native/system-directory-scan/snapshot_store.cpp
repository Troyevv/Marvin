#include "snapshot_store.h"
#include <algorithm>
#include <cassert>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

namespace marvin_snapshot {
namespace {
constexpr U64 overhead = 32;
constexpr Index hidden = 1u << 31;
LinkConflict compare_sizes(const Node& a, const Node& b) noexcept {
    if (a.allocated != b.allocated || a.unknown_allocations != b.unknown_allocations)
        return LinkConflict::allocation;
    return a.logical == b.logical ? LinkConflict::none : LinkConflict::logical;
}
U64 add_checked(U64 a, U64 b) {
    if (b > UINT64_MAX - a) throw StoreError{534};
    return a + b;
}
}
Budget::Budget(U64 limit, U64 reserve) : current_(reserve), peak_(reserve), limit_(limit), reserve_(reserve) {
    if (reserve >= limit) throw MemoryLimit{};
}
void* Budget::do_allocate(std::size_t bytes, std::size_t alignment) {
    const U64 charge = add_checked(bytes, overhead + alignment);
    if (charge > limit_ - current_) throw MemoryLimit{};
    void* value = std::pmr::new_delete_resource()->allocate(bytes, alignment);
    current_ += charge; peak_ = (std::max)(peak_, current_);
    return value;
}
void Budget::do_deallocate(void* value, std::size_t bytes, std::size_t alignment) {
    std::pmr::new_delete_resource()->deallocate(value, bytes, alignment);
    current_ -= bytes + overhead + alignment;
}
U64 Store::mix(U64 value) {
    value += 0x9e3779b97f4a7c15ULL;
    value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
    value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
    return value ^ (value >> 31);
}
U64 Store::identity_hash(Identity id) const { return mix(id.low ^ mix(id.high)); }
U64 Store::name_hash(Index parent, std::u16string_view name) const {
    U64 value = mix(parent);
    for (auto ch : name) value = (value ^ ch) * 1099511628211ULL;
    return mix(value);
}
bool Store::name_equal(Index id, Index parent, std::u16string_view name) const {
    const auto& n = nodes_[id];
    if (n.parent != parent || n.name_length != name.size()) return false;
    for (std::size_t i = 0; i < name.size(); ++i) if (names_[n.name_offset + i] != name[i]) return false;
    return true;
}
void Store::prepare_table(std::pmr::vector<Index>& table, std::size_t count, bool identity) {
    if (count <= table.size() / 2) return;
    std::size_t capacity = table.empty() ? 16 : table.size() * 2;
    while (count > capacity / 2) capacity *= 2;
    std::pmr::vector<Index> next(capacity, none, &budget_);
    for (auto id : table) if (id != none) {
        U64 hash = identity ? identity_hash(nodes_[id].identity) : nodes_[id].name_hash;
        auto slot = static_cast<std::size_t>(hash) & (capacity - 1);
        while (next[slot] != none) slot = (slot + 1) & (capacity - 1);
        next[slot] = id;
    }
    table.swap(next);
}
Index Store::find_name(Index parent, std::u16string_view name, U64 hash) const {
    if (by_name_.empty()) return none;
    auto slot = static_cast<std::size_t>(hash) & (by_name_.size() - 1);
    while (by_name_[slot] != none) {
        auto id = by_name_[slot];
        if (nodes_[id].name_hash == hash && name_equal(id, parent, name)) return id;
        slot = (slot + 1) & (by_name_.size() - 1);
    }
    return none;
}
std::size_t Store::identity_slot(Identity identity) const {
    auto slot = static_cast<std::size_t>(identity_hash(identity)) & (by_identity_.size() - 1);
    while (by_identity_[slot] != none) {
        auto id = by_identity_[slot];
        if (nodes_[id].identity == identity) break;
        slot = (slot + 1) & (by_identity_.size() - 1);
    }
    return slot;
}
Index Store::find_identity(Identity identity) const {
    return by_identity_.empty() ? none : by_identity_[identity_slot(identity)];
}
void Store::index_name(Index id) {
    auto slot = static_cast<std::size_t>(nodes_[id].name_hash) & (by_name_.size() - 1);
    while (by_name_[slot] != none) slot = (slot + 1) & (by_name_.size() - 1);
    by_name_[slot] = id;
}
void Store::index_identity(Index id) {
    auto slot = static_cast<std::size_t>(identity_hash(nodes_[id].identity)) & (by_identity_.size() - 1);
    while (by_identity_[slot] != none) slot = (slot + 1) & (by_identity_.size() - 1);
    by_identity_[slot] = id; ++identities_;
}
bool Store::before(Index a, Index b) const {
    return nodes_[a].logical > nodes_[b].logical || (nodes_[a].logical == nodes_[b].logical && a < b);
}
Index Store::rank_count(Index id, unsigned which) const { return id == none ? 0 : nodes_[id].rank[which].count; }
void Store::rank_update(Index id, unsigned which) {
    auto& rank = nodes_[id].rank[which];
    rank.count = 1 + rank_count(rank.left, which) + rank_count(rank.right, which);
}
void Store::rotate(Index& root, Index child, unsigned which) {
    auto& c = nodes_[child].rank[which];
    const Index parent = c.parent;
    auto& p = nodes_[parent].rank[which];
    const Index grand = p.parent;
    if (p.left == child) {
        p.left = c.right;
        if (c.right != none) nodes_[c.right].rank[which].parent = parent;
        c.right = parent;
    } else {
        p.right = c.left;
        if (c.left != none) nodes_[c.left].rank[which].parent = parent;
        c.left = parent;
    }
    c.parent = grand; p.parent = child;
    if (grand == none) root = child;
    else if (nodes_[grand].rank[which].left == parent) nodes_[grand].rank[which].left = child;
    else nodes_[grand].rank[which].right = child;
    rank_update(parent, which); rank_update(child, which);
}
void Store::rank_insert(Index& root, Index id, unsigned which) {
    if (defer_ranks_) return;
    auto& rank = nodes_[id].rank[which]; rank = Rank{};
    Index parent = none, current = root;
    while (current != none) {
        parent = current;
        ++nodes_[current].rank[which].count;
        current = before(id, current) ? nodes_[current].rank[which].left : nodes_[current].rank[which].right;
    }
    rank.parent = parent;
    if (parent == none) root = id;
    else if (before(id, parent)) nodes_[parent].rank[which].left = id;
    else nodes_[parent].rank[which].right = id;
    while (rank.parent != none && mix(id) < mix(rank.parent)) rotate(root, id, which);
}
void Store::rank_remove(Index& root, Index id, unsigned which) {
    if (defer_ranks_) return;
    auto& rank = nodes_[id].rank[which];
    while (rank.left != none || rank.right != none) {
        Index child = rank.left == none ? rank.right : rank.right == none ? rank.left :
                      (mix(rank.left) < mix(rank.right) ? rank.left : rank.right);
        rotate(root, child, which);
    }
    Index parent = rank.parent;
    if (parent == none) root = none;
    else {
        auto& p = nodes_[parent].rank[which];
        if (p.left == id) p.left = none; else p.right = none;
        for (auto n = parent; n != none; n = nodes_[n].rank[which].parent) --nodes_[n].rank[which].count;
    }
    rank = Rank{};
}
Index Store::rank_select(Index root, U64 offset, unsigned which) const {
    while (root != none) {
        const auto& rank = nodes_[root].rank[which];
        U64 left = rank_count(rank.left, which);
        if (offset < left) root = rank.left;
        else if (offset == left) return root;
        else { offset -= left + 1; root = rank.right; }
    }
    return none;
}
Index Store::rank_next(Index id, unsigned which) const {
    const auto& rank = nodes_[id].rank[which];
    if (rank.right != none) return rank_select(rank.right, 0, which);
    Index parent = rank.parent;
    while (parent != none && nodes_[parent].rank[which].right == id) {
        id = parent; parent = nodes_[parent].rank[which].parent;
    }
    return parent;
}
Store::Store(Identity root, U64 limit, U64 reserve, Reader reader) : reader_(reader), defer_ranks_(reader == Reader::volume), budget_(limit, reserve), nodes_(&budget_),
    names_(&budget_), categories_(&budget_), by_name_(&budget_), by_identity_(&budget_) {
    nodes_.ensure(1);
    categories_.ensure(1); categories_.append({});
    Node node; node.identity = root; node.flags = MARVIN_SNAPSHOT_DIRECTORY; node.directories = 1;
    nodes_.append(node);
    status_.revision = 1; status_.directories = 1;
    enqueue(0);
}
// A volume snapshot is unreadable until completion. Rank final sizes once,
// after exclusions, instead of reordering every ancestor on every batch.
void Store::seal() {
    if (!defer_ranks_) return;
    defer_ranks_ = false;
    std::pmr::vector<Index> order(&budget_);
    order.reserve(nodes_.size());
    for (Index id = 1; id < nodes_.size(); ++id) {
        if (!visible(id)) continue;
        rank_insert(nodes_[nodes_[id].parent].children, id, 0);
        order.push_back(id);
    }
    const auto split = std::partition(order.begin(), order.end(), [&](Index id) {
        return !(nodes_[id].flags & MARVIN_SNAPSHOT_DIRECTORY);
    });
    auto less = [&](Index a, Index b) { return before(a, b); };
    std::sort(order.begin(), split, less);
    std::sort(split, order.end(), less);
    auto build = [&](auto& self, size_t start, size_t end, Index parent) -> Index {
        if (start == end) return none;
        const size_t mid = start + (end - start) / 2;
        const Index id = order[mid];
        nodes_[id].rank[1] = {self(self, start, mid, id), self(self, mid + 1, end, id), parent, Index(end - start)};
        return id;
    };
    files_rank_ = build(build, 0, split - order.begin(), none);
    directories_rank_ = build(build, split - order.begin(), order.size(), none);
}
const Node& Store::node(Index id) const {
    if (id >= nodes_.size()) throw StoreError{87};
    return nodes_[id];
}
bool Store::visible(Index id) const { return id < nodes_.size() && !(nodes_[id].flags & hidden); }
void Store::enqueue(Index id) {
    auto& node = nodes_[id];
    if (node.enqueued || node.enumeration_done || !visible(id)) return;
    node.enqueued = true;
    if (reader_ == Reader::lifo || reader_ == Reader::blocks) {
        node.next_pending = pending_head_;
        pending_head_ = id;
        ++status_.queue_depth;
        return;
    }
    node.next_pending = none;
    if (pending_tail_ == none) pending_head_ = id;
    else nodes_[pending_tail_].next_pending = id;
    pending_tail_ = id; ++status_.queue_depth;
}
Index Store::claim() {
    while (pending_head_ != none) {
        const Index id = pending_head_;
        auto& node = nodes_[id]; pending_head_ = node.next_pending;
        if (pending_head_ == none) pending_tail_ = none;
        if (node.enqueued) { node.enqueued = false; --status_.queue_depth; }
        node.next_pending = none;
        if (visible(id)) return id;
    }
    return none;
}
void Store::requeue(Index id) { enqueue(id); }
void Store::stage(Pending& pending, const Entry& entry) {
    if (entry.name.empty() || entry.name.size() > 255) throw StoreError{13};
    if (pending.empty() || pending.back().count == std::size(pending.back().rows) ||
        entry.name.size() > std::size(pending.back().names) - pending.back().units)
        pending.emplace_back();
    auto& block = pending.back();
    auto* text = block.names + block.units;
    std::copy(entry.name.begin(), entry.name.end(), text);
    auto& row = block.rows[block.count++];
    row = entry;
    row.name = {text, entry.name.size()};
    block.units += Index(entry.name.size());
}
void Store::rollback_tail(std::size_t first) noexcept {
    // The name table cannot grow during staging. Reverse insertion order
    // therefore leaves no holes in any surviving linear-probe chain.
    while (nodes_.size() > first) {
        const Index id = Index(nodes_.size() - 1);
        auto& n = nodes_[id];
        const bool directory = (n.flags & MARVIN_SNAPSHOT_DIRECTORY) != 0;
        auto& global = directory ? directories_rank_ : files_rank_;
        if (global == id || n.rank[1].parent != none) rank_remove(global, id, 1);
        rank_remove(nodes_[n.parent].children, id, 0);
        auto slot = std::size_t(n.name_hash) & (by_name_.size() - 1);
        while (by_name_[slot] != id) slot = (slot + 1) & (by_name_.size() - 1);
        by_name_[slot] = none;
        names_.truncate(n.name_offset);
        if (directory) categories_.truncate(n.category);
        nodes_.truncate(id);
    }
}
void Store::commit_block(Index parent, Pending& pending) {
    if (pending.empty() || !visible(parent)) throw StoreError{13};
    const auto& block = pending.front();
    if (!block.count || block.count > std::size(block.rows)) throw StoreError{13};
    const auto first = nodes_.size();
    prepare_table(by_name_, first - 1 + block.count, false);
    Delta delta;
    Index changes = 0;
    try {
        // Only the tail, name slots and ranks change under the owner lock.
        // No alias, ancestor, queue or status write until every row fits.
        Index files = 0;
        for (Index i = 0; i < block.count; ++i) {
            const auto& e = block.rows[i];
            if (insert(parent, e, delta, &changes) && !(e.flags & MARVIN_SNAPSHOT_DIRECTORY)) ++files;
        }
        prepare_table(by_identity_, identities_ + files, true);
    } catch (...) {
        rollback_tail(first);
        throw;
    }
    if (changes) {
        status_.changed_entries += changes;
        mark_partial(parent);
        ++status_.revision;
    }
    // No allocation below. insert checked both root sums against the whole
    // delta, which also bounds every descendant, category and unique sum.
    for (auto i = first; i < nodes_.size(); ++i) {
        const auto& n = nodes_[i];
        account(Index(i), n.flags & MARVIN_SNAPSHOT_DIRECTORY ? none : find_identity(n.identity), delta);
    }
    apply(parent, delta);
    pending.pop_front();
}
bool Store::add(Index parent, const Entry& e, Delta& delta) {
    return insert(parent, e, delta, nullptr);
}
bool Store::insert(Index parent, const Entry& e, Delta& delta, Index* deferred_changes) {
    if (e.name.empty() || e.name.size() > 255 || e.logical < 0 || e.allocated < -1 ||
        e.identity == Identity{} || e.category >= MARVIN_SNAPSHOT_CATEGORIES || parent >= nodes_.size()) throw StoreError{13};
    auto& p = nodes_[parent];
    if (!visible(parent)) return false;
    if (!(p.flags & MARVIN_SNAPSHOT_DIRECTORY) || p.enumeration_done) throw StoreError{13};
    const U64 hash = name_hash(parent, e.name);
    const bool directory = (e.flags & MARVIN_SNAPSHOT_DIRECTORY) != 0;
    if (Index old = find_name(parent, e.name, hash); old != none) {
        if (!visible(old)) return false; // Revocation is monotonic, including pause replay.
        const auto& previous = nodes_[old];
        if (!(previous.identity == e.identity) || bool(previous.flags & MARVIN_SNAPSHOT_DIRECTORY) != directory ||
            (!directory && (previous.logical != U64(e.logical) || previous.allocated != U64((std::max)(e.allocated, std::int64_t(0)))))) {
            if (deferred_changes) { ++*deferred_changes; return false; }
            ++status_.changed_entries;
            for (auto n = parent; n != none; n = nodes_[n].parent) nodes_[n].flags |= MARVIN_SNAPSHOT_PARTIAL;
            ++status_.revision;
        }
        return false; // Replay of a paused directory never contributes twice.
    }
    if (nodes_.size() >= none) throw MemoryLimit{};
    Index same = directory || deferred_changes ? none : find_identity(e.identity);
    // Every possible allocation occurs before the new node becomes observable.
    prepare_table(by_name_, nodes_.size(), false);
    if (!deferred_changes && !directory && same == none) prepare_table(by_identity_, identities_ + 1, true);
    nodes_.ensure(nodes_.size() + 1);
    names_.ensure(names_.size() + e.name.size());
    if (directory) categories_.ensure(categories_.size() + 1);
    const U64 logical = directory ? 0 : U64(e.logical);
    const U64 allocated = directory || e.allocated < 0 ? 0 : U64(e.allocated);
    const U64 next_logical = add_checked(delta.logical, logical);
    const U64 next_allocated = add_checked(delta.allocated, allocated);
    // Preflight every byte sum before touching this entry or its delta. A rare
    // arithmetic failure must not leave an uninserted contribution to apply().
    add_checked(nodes_[0].logical, next_logical);
    add_checked(nodes_[0].allocated, next_allocated);
    if (!directory && !deferred_changes) {
        add_checked(status_.logical_bytes, logical);
        add_checked(status_.category_bytes[e.category], logical);
        if (same == none || !nodes_[same].next_pending) add_checked(status_.allocated_unique_bytes, allocated);
    }
    Node n; n.identity = e.identity; n.parent = parent; n.name_offset = names_.size(); n.name_length = Index(e.name.size());
    n.name_hash = hash; n.flags = e.flags; n.category = directory ? Index(categories_.size()) : e.category;
    n.logical = logical; n.allocated = allocated; n.unknown_allocations = !directory && e.allocated < 0 ? 1 : 0;
    n.files = directory ? 0 : 1; n.directories = directory ? 1 : 0;
    n.modified = e.modified; n.created = e.created;
    if (!directory) {
        n.flags |= MARVIN_SNAPSHOT_COMPLETE; n.enumeration_done = n.subtree_done = true;
        n.next_pending = same == none ? 1 : 0;
        if (historical(reader_)) n.next_alias = none;
    }
    const Index id = Index(nodes_.size());
    for (auto ch : e.name) names_.append(ch);
    if (directory) categories_.append({});
    nodes_.append(n); index_name(id);
    delta.logical = next_logical; delta.allocated = next_allocated;
    rank_insert(nodes_[parent].children, id, 0);
#ifdef MARVIN_STORE_FAULTS
    if (deferred_changes && fail_rank_after && !--fail_rank_after) throw StoreError{13};
#endif
    rank_insert(directory ? directories_rank_ : files_rank_, id, 1);
#ifdef MARVIN_STORE_FAULTS
    if (deferred_changes && fail_rank_after && !--fail_rank_after) throw StoreError{13};
#endif
    if (!deferred_changes) account(id, same, delta);
    return true;
}
void Store::account(Index id, Index same, Delta& delta) noexcept {
    auto& n = nodes_[id];
    const Index parent = n.parent;
    const bool directory = (n.flags & MARVIN_SNAPSHOT_DIRECTORY) != 0;
    const U64 logical = n.logical, allocated = n.allocated;
    // Only propagate input coverage after the whole block has succeeded.
    if (historical(reader_) && (n.flags & MARVIN_SNAPSHOT_PARTIAL)) mark_partial(id);
    ++status_.entries;
    if (directory) {
        ++delta.directories; ++nodes_[parent].open_children; ++status_.directories; enqueue(id);
    } else {
        ++delta.files; delta.unknown += n.unknown_allocations; ++status_.files;
        status_.logical_bytes += logical;
        status_.category_bytes[n.category] += logical;
        ++status_.category_files[n.category];
        delta.categories.bytes[n.category] += logical; ++delta.categories.files[n.category];
        if (same == none || !nodes_[same].next_pending) {
            if (same == none) index_identity(id);
            else if (historical(reader_)) {
                by_identity_[identity_slot(n.identity)] = id;
                n.next_pending = 1;
            } else {
                // Its former aliases were all withheld. The identity index is
                // retained, but a newly observed allowed alias is a fresh size
                // observation and the sole contributor to unique allocation.
                nodes_[same].next_pending = 1;
                nodes_[same].logical = logical;
                nodes_[same].link_conflict = LinkConflict::none;
                nodes_[same].allocated = allocated;
                nodes_[same].unknown_allocations = n.unknown_allocations;
            }
            status_.allocated_unique_bytes += allocated;
            status_.allocated_unknown_files += n.unknown_allocations;
        } else {
            n.next_pending = 0;
            auto& first = nodes_[same];
            ++first.next_pending;
            ++status_.hardlink_names;
            if (historical(reader_)) reconcile_link(same, id);
            else if (first.allocated != allocated || first.unknown_allocations != n.unknown_allocations) {
                ++status_.changed_entries;
                for (auto ancestor = parent; ancestor != none; ancestor = nodes_[ancestor].parent) nodes_[ancestor].flags |= MARVIN_SNAPSHOT_PARTIAL;
            }
        }
    }
}
void Store::mark_partial(Index id) noexcept {
    for (auto at = id; at != none; at = nodes_[at].parent)
        nodes_[at].flags = (nodes_[at].flags | MARVIN_SNAPSHOT_PARTIAL) & ~MARVIN_SNAPSHOT_COMPLETE;
}
void Store::reconcile_link(Index primary, Index alias) {
    auto& first = nodes_[primary];
    auto& current = nodes_[alias];
    current.next_alias = first.next_alias;
    first.next_alias = alias;
    const auto previous = first.link_conflict;
    first.link_conflict = (std::max)(previous, compare_sizes(first, current));
    if (first.link_conflict == LinkConflict::none) return;
    if (first.link_conflict == LinkConflict::allocation && previous != LinkConflict::allocation) {
        status_.allocated_unique_bytes -= first.allocated;
        if (!first.unknown_allocations) ++status_.allocated_unknown_files;
    }
    if (previous == LinkConflict::none) {
        ++status_.changed_entries;
        // A pre-existing PARTIAL says nothing about the other aliases.
        for (auto link = primary; link != none; link = nodes_[link].next_alias) mark_partial(link);
    } else {
        mark_partial(alias);
    }
}
void Store::apply(Index parent, const Delta& delta) {
    if (!(delta.logical || delta.allocated || delta.files || delta.directories || delta.unknown)) return;
    for (auto id = parent; id != none; id = nodes_[id].parent) {
        auto& n = nodes_[id];
        if (id) { rank_remove(nodes_[n.parent].children, id, 0); rank_remove(directories_rank_, id, 1); }
        n.logical = add_checked(n.logical, delta.logical); n.allocated = add_checked(n.allocated, delta.allocated);
        n.files += delta.files; n.directories += delta.directories; n.unknown_allocations += Index(delta.unknown);
        auto& categories = categories_[n.category];
        for (Index category = 0; category < MARVIN_SNAPSHOT_CATEGORIES; ++category) {
            categories.bytes[category] += delta.categories.bytes[category];
            categories.files[category] += delta.categories.files[category];
        }
        if (id) { rank_insert(nodes_[n.parent].children, id, 0); rank_insert(directories_rank_, id, 1); }
    }
    ++status_.revision;
}
void Store::complete_subtree(Index id) {
    while (id != none) {
        auto& n = nodes_[id];
        if (!n.enumeration_done || n.open_children || n.subtree_done) break;
        n.subtree_done = true;
        if (!(n.flags & MARVIN_SNAPSHOT_PARTIAL)) n.flags |= MARVIN_SNAPSHOT_COMPLETE;
        id = n.parent;
        if (id != none) { assert(nodes_[id].open_children); --nodes_[id].open_children; }
    }
}
void Store::finish(Index id, const Coverage& c, Index error) {
    auto& n = nodes_[id];
    if (n.enumeration_done || !visible(id)) return;
    n.enumeration_done = true; n.error = error; ++status_.directories_done;
    status_.policy_excluded = add_checked(status_.policy_excluded, c.policy);
    status_.reparse_excluded = add_checked(status_.reparse_excluded, c.reparse);
    status_.inaccessible_files = add_checked(status_.inaccessible_files, c.denied_files);
    status_.inaccessible_directories = add_checked(status_.inaccessible_directories, c.denied_directories);
    status_.changed_entries = add_checked(status_.changed_entries, c.changed);
    status_.io_errors = add_checked(status_.io_errors, c.errors);
    if (error || c.policy || c.reparse || c.denied_files || c.denied_directories || c.changed || c.errors) {
        for (auto ancestor = id; ancestor != none; ancestor = nodes_[ancestor].parent) nodes_[ancestor].flags |= MARVIN_SNAPSHOT_PARTIAL;
    }
    complete_subtree(id); ++status_.revision;
}
bool Store::inside(Index id, Index ancestor) const {
    for (auto parent = nodes_[id].parent; parent != none; parent = nodes_[parent].parent) if (parent == ancestor) return true;
    return false;
}
Index Store::path_units(Index id) const {
    if (!id) return 1;
    Index units = 0;
    for (auto at = id; at; at = nodes_[at].parent) {
        const auto& node = nodes_[at];
        units += node.name_length + (at == id ? 0 : 1);
    }
    return units;
}
void Store::copy_path(Index id, unsigned char* output, Index units) const {
    if (!id) { const char16_t dot = u'.'; std::memcpy(output, &dot, 2); return; }
    for (auto at = id; at; at = nodes_[at].parent) {
        const auto& node = nodes_[at]; units -= node.name_length;
        for (Index i = 0; i < node.name_length; ++i) {
            const char16_t ch = names_[node.name_offset + i]; std::memcpy(output + 2 * (units + i), &ch, 2);
        }
        if (units) { const char16_t slash = u'\\'; --units; std::memcpy(output + 2 * units, &slash, 2); }
    }
}
std::u16string Store::relative(Index id) const {
    if (!id) return u".";
    std::u16string result(path_units(id), u'\0');
    copy_path(id, reinterpret_cast<unsigned char*>(result.data()), Index(result.size())); return result;
}
void Store::fill(MarvinSnapshotStatus& status, bool include_tree) const {
    status = include_tree ? status_ : MarvinSnapshotStatus{};
    status.size = sizeof(status); status.abi = MARVIN_SNAPSHOT_ABI;
    status.directories_pending = include_tree ? directories_pending() : 0;
    status.memory_bytes = budget_.current(); status.memory_peak_bytes = budget_.peak();
    status.memory_limit_bytes = budget_.limit(); status.worker_reserve_bytes = budget_.reserve();
}
std::uint32_t Store::resolve(std::u16string_view path, U64 expected, U64* id, U64* revision) const {
    if (!id || !revision) return 87;
    *id = MARVIN_SNAPSHOT_UNKNOWN; *revision = 0;
    if (expected && expected != status_.revision) return 1237;
    if (path.empty() || path.size() > 32000) return 87;
    Index current = 0;
    if (path != u".") {
        for (std::size_t start = 0;;) {
            auto end = path.find(u'\\', start);
            if (end == std::u16string_view::npos) end = path.size();
            const auto part = path.substr(start, end - start);
            if (part.empty() || part.size() > 255 || part == u"." || part == u".." ||
                part.find_first_of(u"/:\0", 0, 3) != std::u16string_view::npos) return 87;
            if (!visible(current) || !(nodes_[current].flags & MARVIN_SNAPSHOT_DIRECTORY)) return 2;
            current = find_name(current, part, name_hash(current, part));
            if (current == none || !visible(current)) return 2;
            if (end == path.size()) break;
            start = end + 1;
        }
    }
    if (!visible(current)) return 2;
    *id = current; *revision = status_.revision; return 0;
}
std::uint32_t Store::summary(U64 value, U64 expected, MarvinSnapshotSummary* result, Index size) const {
    if (!result || size != sizeof(*result) || value >= nodes_.size()) return 87;
    if (expected && expected != status_.revision) return 1237;
    const auto id = Index(value);
    if (!visible(id)) return 2;
    const auto& n = nodes_[id];
    *result = {};
    result->size = sizeof(*result); result->abi = MARVIN_SNAPSHOT_ABI;
    result->revision = status_.revision; result->node_id = id;
    result->logical_bytes = n.logical;
    result->allocated_bytes = n.unknown_allocations ? MARVIN_SNAPSHOT_UNKNOWN : n.allocated;
    result->file_count = n.files; result->directory_count = n.directories;
    result->flags = n.flags; result->error = n.error;
    if (n.flags & MARVIN_SNAPSHOT_DIRECTORY) {
        const auto& categories = categories_[n.category];
        std::copy(std::begin(categories.bytes), std::end(categories.bytes), result->category_bytes);
        std::copy(std::begin(categories.files), std::end(categories.files), result->category_files);
    } else {
        result->category_bytes[n.category] = n.logical;
        result->category_files[n.category] = 1;
    }
    return 0;
}
void Store::unlink_alias(Index id) noexcept {
    auto& slot = by_identity_[identity_slot(nodes_[id].identity)];
    auto& old = nodes_[slot];
    const Index remaining = --old.next_pending;
    if (old.link_conflict == LinkConflict::allocation) --status_.allocated_unknown_files;
    else {
        status_.allocated_unique_bytes -= old.allocated;
        status_.allocated_unknown_files -= old.unknown_allocations;
    }
    if (!remaining) return; // Keep the occupied hash slot for a later observation.
    --status_.hardlink_names;
    Index* link = &slot;
    while (*link != id) link = &nodes_[*link].next_alias;
    *link = nodes_[id].next_alias;
    auto& first = nodes_[slot];
    first.next_pending = remaining;
    // Removal can prove agreement among surviving sizes. It cannot prove
    // coverage or undo a contradictory observation in this historical scan.
    first.link_conflict = LinkConflict::none;
    for (auto at = first.next_alias; at != none; at = nodes_[at].next_alias)
        first.link_conflict = (std::max)(first.link_conflict, compare_sizes(first, nodes_[at]));
    if (first.link_conflict == LinkConflict::allocation || first.unknown_allocations)
        ++status_.allocated_unknown_files;
    else status_.allocated_unique_bytes += first.allocated;
}
void Store::hide_tree(Index first) {
    // Sibling treaps stay intact inside a withheld subtree. Their stable parent
    // links provide allocation-free DFS, while its nodes leave global ranks.
    Index id = first;
    for (;;) {
        auto& n = nodes_[id];
        n.flags = (n.flags | hidden | MARVIN_SNAPSHOT_PARTIAL) & ~MARVIN_SNAPSHOT_COMPLETE;
        if (id) { --status_.entries; ++status_.visibility_excluded; }
        if (n.flags & MARVIN_SNAPSHOT_DIRECTORY) {
            if (id) rank_remove(directories_rank_, id, 1);
            --status_.directories;
            if (n.enumeration_done) --status_.directories_done;
            if (n.enqueued) { n.enqueued = false; --status_.queue_depth; }
        } else {
            rank_remove(files_rank_, id, 1);
            --status_.files; status_.logical_bytes -= n.logical;
            status_.category_bytes[n.category] -= n.logical; --status_.category_files[n.category];
            if (historical(reader_)) unlink_alias(id);
            else {
                const Index primary = find_identity(n.identity); assert(primary != none);
                auto& identity = nodes_[primary]; assert(identity.next_pending);
                if (--identity.next_pending) --status_.hardlink_names;
                else if (identity.link_conflict == LinkConflict::allocation) --status_.allocated_unknown_files;
                else {
                    status_.allocated_unique_bytes -= identity.allocated;
                    status_.allocated_unknown_files -= identity.unknown_allocations;
                }
            }
        }
        if (n.children != none) { id = rank_select(n.children, 0, 0); continue; }
        for (;;) {
            if (id == first) return;
            const Index next = rank_next(id, 0);
            if (next != none) { id = next; break; }
            id = nodes_[id].parent;
        }
    }
}
std::uint32_t Store::hide(U64 value, U64 expected) {
    if (value >= nodes_.size()) return 87;
    if (expected && expected != status_.revision) return 1237;
    const auto id = Index(value);
    if (!visible(id)) return 2;
    const auto& removed = nodes_[id];
    const Index parent = removed.parent;
    const bool directory = (removed.flags & MARVIN_SNAPSHOT_DIRECTORY) != 0;
    Categories categories;
    if (directory) categories = categories_[removed.category];
    else { categories.bytes[removed.category] = removed.logical; categories.files[removed.category] = 1; }
    if (id) rank_remove(nodes_[parent].children, id, 0);
    for (auto at = parent; at != none; at = nodes_[at].parent) {
        auto& n = nodes_[at];
        if (at) { rank_remove(nodes_[n.parent].children, at, 0); rank_remove(directories_rank_, at, 1); }
        n.logical -= removed.logical; n.allocated -= removed.allocated;
        n.files -= removed.files; n.directories -= removed.directories;
        n.unknown_allocations -= removed.unknown_allocations;
        n.flags = (n.flags | MARVIN_SNAPSHOT_PARTIAL) & ~MARVIN_SNAPSHOT_COMPLETE;
        auto& aggregate = categories_[n.category];
        for (Index category = 0; category < MARVIN_SNAPSHOT_CATEGORIES; ++category) {
            aggregate.bytes[category] -= categories.bytes[category];
            aggregate.files[category] -= categories.files[category];
        }
        if (at) { rank_insert(nodes_[n.parent].children, at, 0); rank_insert(directories_rank_, at, 1); }
    }
    if (directory && parent != none && !removed.subtree_done) {
        assert(nodes_[parent].open_children); --nodes_[parent].open_children;
    }
    hide_tree(id);
    if (parent != none) complete_subtree(parent);
    ++status_.revision; return 0;
}
bool Store::matches(Index id, const Filter& filter) const {
    const auto& n = nodes_[id];
    if (n.logical < filter.min_bytes ||
        ((filter.flags & MARVIN_SNAPSHOT_FOLDERS_ONLY) && !(n.flags & MARVIN_SNAPSHOT_DIRECTORY)) ||
        ((filter.flags & MARVIN_SNAPSHOT_CANDIDATES_ONLY) && !(n.flags & MARVIN_SNAPSHOT_TEMP_CANDIDATE))) return false;
    if (filter.name.empty()) return true;
    if (filter.name.size() > n.name_length) return false;
    char16_t name[255]; bool ascii = true;
    for (Index i = 0; i < n.name_length; ++i) { name[i] = names_[n.name_offset + i]; ascii &= name[i] < 128; }
    for (auto ch : filter.name) ascii &= ch < 128;
    const auto fold = [](char16_t ch) { return ch >= u'A' && ch <= u'Z' ? char16_t(ch + 32) : ch; };
    for (std::size_t start = 0; start <= n.name_length - filter.name.size(); ++start) {
#ifdef _WIN32
        if (!ascii) {
            wchar_t left[255], right[255];
            for (std::size_t i = 0; i < filter.name.size(); ++i) {
                left[i] = wchar_t(name[start + i]); right[i] = wchar_t(filter.name[i]);
            }
            if (CompareStringOrdinal(left, int(filter.name.size()), right, int(filter.name.size()), TRUE) == CSTR_EQUAL) return true;
            continue;
        }
#else
        (void)ascii; // Portable tests use ASCII; Windows owns Unicode ordinal rules.
#endif
        std::size_t matched = 0;
        while (matched < filter.name.size() && fold(name[start + matched]) == fold(filter.name[matched])) ++matched;
        if (matched == filter.name.size()) return true;
    }
    return false;
}
std::uint32_t Store::query(Index kind, U64 parent_value, U64 expected, U64 offset, Index limit,
                          void* destination, Index capacity, Index* length, const Filter& filter) const {
    if (!length) return 87;
    *length = 0;
    if (!destination || kind > MARVIN_SNAPSHOT_NODE || parent_value >= nodes_.size() || !limit || limit > 4096 ||
        filter.name.size() > 255 || (filter.flags & ~(MARVIN_SNAPSHOT_CANDIDATES_ONLY | MARVIN_SNAPSHOT_FOLDERS_ONLY)) ||
        ((filter.flags & MARVIN_SNAPSHOT_FOLDERS_ONLY) && kind != MARVIN_SNAPSHOT_CHILDREN)) return 87;
    if (expected && expected != status_.revision) return 1237;
    const Index parent = Index(parent_value);
    if (!visible(parent)) return 2;
    const bool filtered = !filter.name.empty() || filter.min_bytes || filter.flags;
    if (kind == MARVIN_SNAPSHOT_NODE && filtered) return 87;
    if (kind != MARVIN_SNAPSHOT_NODE && !(nodes_[parent].flags & MARVIN_SNAPSHOT_DIRECTORY)) return 87;
    U64 total = kind == MARVIN_SNAPSHOT_NODE ? 1 : kind == MARVIN_SNAPSHOT_CHILDREN ? rank_count(nodes_[parent].children, 0) :
        kind == MARVIN_SNAPSHOT_FILES ? nodes_[parent].files : nodes_[parent].directories - 1;
    if (!filtered && offset > total) return 87;
    *length = sizeof(MarvinSnapshotPage);
    if (capacity < *length) return 122;
    const unsigned which = kind == MARVIN_SNAPSHOT_CHILDREN ? 0 : 1;
    const Index root = kind == MARVIN_SNAPSHOT_CHILDREN ? nodes_[parent].children : kind == MARVIN_SNAPSHOT_FILES ? files_rank_ : directories_rank_;
    const bool direct_offset = !filtered && (kind == MARVIN_SNAPSHOT_CHILDREN || !parent || kind == MARVIN_SNAPSHOT_NODE);
    Index id = kind == MARVIN_SNAPSHOT_NODE ? (offset ? none : parent) : rank_select(root, direct_offset ? offset : 0, which);
    U64 matched = direct_offset ? offset : 0;
    MarvinSnapshotPage page{sizeof(page), MARVIN_SNAPSHOT_ABI, 0, 0, status_.revision, total, offset};
    auto* bytes = static_cast<unsigned char*>(destination);
    bool buffer_full = false;
    while (id != none && (filtered || page.count < limit) && (!buffer_full || filtered)) {
        if (nodes_[id].logical < filter.min_bytes) break; // Rank order gives an exact threshold stop.
        bool scoped = kind == MARVIN_SNAPSHOT_NODE || kind == MARVIN_SNAPSHOT_CHILDREN || !parent || inside(id, parent);
        const bool selected = scoped && matches(id, filter);
        if (selected && matched++ >= offset && page.count < limit && !buffer_full) {
            const auto& n = nodes_[id]; const Index units = path_units(id);
            const Index required = sizeof(MarvinSnapshotRow) + units * 2;
            if (required > capacity - *length) {
                if (!page.count) { *length += required; return 122; }
                buffer_full = true;
            } else {
                MarvinSnapshotRow row{ id, n.parent == none ? MARVIN_SNAPSHOT_UNKNOWN : n.parent, n.identity.low, n.identity.high, n.logical,
                    n.unknown_allocations ? MARVIN_SNAPSHOT_UNKNOWN : n.allocated, n.files, n.directories,
                    n.modified, n.created, n.flags, (n.flags & MARVIN_SNAPSHOT_DIRECTORY) ? 0u : n.category, units, n.error };
                std::memcpy(bytes + *length, &row, sizeof(row)); *length += sizeof(row);
                copy_path(id, bytes + *length, units); *length += units * 2;
                ++page.count; ++page.next_offset;
            }
        }
        id = kind == MARVIN_SNAPSHOT_NODE ? none : rank_next(id, which);
    }
    if (filtered) {
        total = matched;
        if (offset > total) return 87;
        page.total_matches = total;
    }
    page.more = page.next_offset < total ? 1u : 0u;
    std::memcpy(bytes, &page, sizeof(page)); return 0;
}
std::uint32_t Store::view(Index kind, U64 parent, U64 expected, U64 offset, Index limit,
                         void* destination, Index capacity, Index* length,
                         MarvinSnapshotSummary* result, Index size, const Filter& filter) const {
    if ((result && size != sizeof(*result)) || (!result && size)) {
        if (length) *length = 0;
        return 87;
    }
    const auto code = query(kind, parent, expected, offset, limit, destination, capacity, length, filter);
    if (code || !result) return code;
    return summary(parent, expected, result, size);
}
Index category(std::u16string_view name) {
    auto at = name.find_last_of(u'.');
    if (at == std::u16string_view::npos || name.size() - at > 8) return 0;
    char16_t extension[8]{}; auto length = name.size() - at - 1;
    for (std::size_t i = 0; i < length; ++i) {
        auto ch = name[at + 1 + i]; extension[i] = ch >= u'A' && ch <= u'Z' ? char16_t(ch + 32) : ch;
    }
    const std::u16string_view ext(extension, length);
    for (auto value : {u"txt",u"pdf",u"doc",u"docx",u"xls",u"xlsx",u"ppt",u"pptx",u"md",u"odt",u"ods",u"csv"}) if (ext == value) return 1;
    for (auto value : {u"jpg",u"jpeg",u"png",u"gif",u"bmp",u"webp",u"tif",u"raw",u"svg",u"heic"}) if (ext == value) return 2;
    for (auto value : {u"mp4",u"mkv",u"avi",u"mov",u"m4v",u"webm"}) if (ext == value) return 3;
    for (auto value : {u"mp3",u"wav",u"flac",u"aac",u"ogg",u"m4a"}) if (ext == value) return 4;
    for (auto value : {u"zip",u"7z",u"rar",u"gz",u"tar",u"bz2",u"iso"}) if (ext == value) return 5;
    for (auto value : {u"exe",u"dll",u"msi",u"sys",u"appx",u"msix"}) if (ext == value) return 6;
    return 0;
}
static_assert(sizeof(MarvinSnapshotPage) == 40);
static_assert(sizeof(MarvinSnapshotRow) == 96);
static_assert(sizeof(MarvinSnapshotSummary) == 192);
static_assert(sizeof(Node) == 152);
}
