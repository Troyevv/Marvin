#include "snapshot_store.h"
#include <algorithm>
#include <cassert>

namespace marvin_snapshot {
namespace {
constexpr U64 overhead = 32;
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
Index Store::find_identity(Identity identity) const {
    if (by_identity_.empty()) return none;
    auto slot = static_cast<std::size_t>(identity_hash(identity)) & (by_identity_.size() - 1);
    while (by_identity_[slot] != none) {
        auto id = by_identity_[slot];
        if (nodes_[id].identity == identity) return id;
        slot = (slot + 1) & (by_identity_.size() - 1);
    }
    return none;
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
Store::Store(Identity root, U64 limit, U64 reserve) : budget_(limit, reserve), nodes_(&budget_),
    names_(&budget_), by_name_(&budget_), by_identity_(&budget_) {
    nodes_.ensure(1);
    Node node; node.identity = root; node.flags = MARVIN_SNAPSHOT_DIRECTORY; node.directories = 1;
    nodes_.append(node);
    status_.revision = 1; status_.directories = 1;
    enqueue(0);
}
const Node& Store::node(Index id) const {
    if (id >= nodes_.size()) throw StoreError{87};
    return nodes_[id];
}
void Store::enqueue(Index id) {
    auto& node = nodes_[id];
    if (node.enqueued || node.enumeration_done) return;
    node.next_pending = none; node.enqueued = true;
    if (pending_tail_ == none) pending_head_ = id;
    else nodes_[pending_tail_].next_pending = id;
    pending_tail_ = id; ++status_.queue_depth;
}
Index Store::claim() {
    Index id = pending_head_;
    if (id != none) {
        auto& node = nodes_[id]; pending_head_ = node.next_pending;
        if (pending_head_ == none) pending_tail_ = none;
        node.enqueued = false; node.next_pending = none; --status_.queue_depth;
    }
    return id;
}
void Store::requeue(Index id) { enqueue(id); }
bool Store::add(Index parent, const Entry& e, Delta& delta) {
    if (e.name.empty() || e.name.size() > 255 || e.logical < 0 || e.allocated < -1 ||
        e.identity == Identity{} || e.category >= MARVIN_SNAPSHOT_CATEGORIES || parent >= nodes_.size()) throw StoreError{13};
    auto& p = nodes_[parent];
    if (!(p.flags & MARVIN_SNAPSHOT_DIRECTORY) || p.enumeration_done) throw StoreError{13};
    const U64 hash = name_hash(parent, e.name);
    const bool directory = (e.flags & MARVIN_SNAPSHOT_DIRECTORY) != 0;
    if (Index old = find_name(parent, e.name, hash); old != none) {
        const auto& previous = nodes_[old];
        if (!(previous.identity == e.identity) || bool(previous.flags & MARVIN_SNAPSHOT_DIRECTORY) != directory ||
            (!directory && (previous.logical != U64(e.logical) || previous.allocated != U64((std::max)(e.allocated, std::int64_t(0)))))) {
            ++status_.changed_entries;
            for (auto n = parent; n != none; n = nodes_[n].parent) nodes_[n].flags |= MARVIN_SNAPSHOT_PARTIAL;
            ++status_.revision;
        }
        return false; // Replay of a paused directory never contributes twice.
    }
    if (nodes_.size() >= none) throw MemoryLimit{};
    Index same = directory ? none : find_identity(e.identity);
    // Every possible allocation occurs before the new node becomes observable.
    prepare_table(by_name_, nodes_.size(), false);
    if (!directory && same == none) prepare_table(by_identity_, identities_ + 1, true);
    nodes_.ensure(nodes_.size() + 1);
    names_.ensure(names_.size() + e.name.size());
    const U64 logical = directory ? 0 : U64(e.logical);
    const U64 allocated = directory || e.allocated < 0 ? 0 : U64(e.allocated);
    const U64 next_logical = add_checked(delta.logical, logical);
    const U64 next_allocated = add_checked(delta.allocated, allocated);
    // Preflight every byte sum before touching this entry or its delta. A rare
    // arithmetic failure must not leave an uninserted contribution to apply().
    add_checked(nodes_[0].logical, next_logical);
    add_checked(nodes_[0].allocated, next_allocated);
    if (!directory) {
        add_checked(status_.logical_bytes, logical);
        add_checked(status_.category_bytes[e.category], logical);
        if (same == none) add_checked(status_.allocated_unique_bytes, allocated);
    }
    Node n; n.identity = e.identity; n.parent = parent; n.name_offset = names_.size(); n.name_length = Index(e.name.size());
    n.name_hash = hash; n.flags = e.flags; n.category = e.category;
    n.logical = logical; n.allocated = allocated; n.unknown_allocations = !directory && e.allocated < 0 ? 1 : 0;
    n.files = directory ? 0 : 1; n.directories = directory ? 1 : 0;
    n.modified = e.modified; n.created = e.created;
    if (!directory) { n.flags |= MARVIN_SNAPSHOT_COMPLETE; n.enumeration_done = n.subtree_done = true; }
    const Index id = Index(nodes_.size());
    for (auto ch : e.name) names_.append(ch);
    nodes_.append(n); index_name(id);
    delta.logical = next_logical; delta.allocated = next_allocated;
    rank_insert(nodes_[parent].children, id, 0);
    rank_insert(directory ? directories_rank_ : files_rank_, id, 1);
    ++status_.entries;
    if (directory) {
        ++delta.directories; ++nodes_[parent].open_children; ++status_.directories; enqueue(id);
    } else {
        ++delta.files; delta.unknown += n.unknown_allocations; ++status_.files;
        status_.logical_bytes += logical;
        status_.category_bytes[e.category] += logical;
        ++status_.category_files[e.category];
        if (same == none) {
            index_identity(id);
            status_.allocated_unique_bytes += allocated;
            status_.allocated_unknown_files += n.unknown_allocations;
        } else {
            ++status_.hardlink_names;
            if (nodes_[same].allocated != allocated || nodes_[same].unknown_allocations != n.unknown_allocations) {
                ++status_.changed_entries;
                for (auto ancestor = parent; ancestor != none; ancestor = nodes_[ancestor].parent) nodes_[ancestor].flags |= MARVIN_SNAPSHOT_PARTIAL;
            }
        }
    }
    return true;
}
void Store::apply(Index parent, const Delta& delta) {
    if (!(delta.logical || delta.allocated || delta.files || delta.directories || delta.unknown)) return;
    for (auto id = parent; id != none; id = nodes_[id].parent) {
        auto& n = nodes_[id];
        if (id) { rank_remove(nodes_[n.parent].children, id, 0); rank_remove(directories_rank_, id, 1); }
        n.logical = add_checked(n.logical, delta.logical); n.allocated = add_checked(n.allocated, delta.allocated);
        n.files += delta.files; n.directories += delta.directories; n.unknown_allocations += Index(delta.unknown);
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
    if (n.enumeration_done) return;
    n.enumeration_done = true; n.error = error; ++status_.directories_done;
    status_.policy_excluded += c.policy; status_.reparse_excluded += c.reparse;
    status_.inaccessible_files += c.denied_files; status_.inaccessible_directories += c.denied_directories;
    status_.changed_entries += c.changed; status_.io_errors += c.errors;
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
    Index units = 0;
    for (auto at = id; at; at = nodes_[at].parent) {
        const auto& node = nodes_[at];
        units += node.name_length + (at == id ? 0 : 1);
    }
    return units;
}
void Store::copy_path(Index id, unsigned char* output, Index units) const {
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
void Store::fill(MarvinSnapshotStatus& status) const {
    status = status_;
    status.size = sizeof(status); status.abi = MARVIN_SNAPSHOT_ABI;
    status.directories_pending = directories_pending();
    status.memory_bytes = budget_.current(); status.memory_peak_bytes = budget_.peak();
    status.memory_limit_bytes = budget_.limit(); status.worker_reserve_bytes = budget_.reserve();
}
std::uint32_t Store::query(Index kind, U64 parent_value, U64 expected, U64 offset, Index limit,
                          void* destination, Index capacity, Index* length) const {
    if (!length) return 87;
    *length = 0;
    if (!destination || kind > 2 || parent_value >= nodes_.size() || !limit || limit > 4096) return 87;
    if (expected && expected != status_.revision) return 1237;
    const Index parent = Index(parent_value);
    if (!(nodes_[parent].flags & MARVIN_SNAPSHOT_DIRECTORY)) return 87;
    U64 total = kind == MARVIN_SNAPSHOT_CHILDREN ? rank_count(nodes_[parent].children, 0) :
        kind == MARVIN_SNAPSHOT_FILES ? nodes_[parent].files : nodes_[parent].directories - 1;
    if (offset > total) return 87;
    *length = sizeof(MarvinSnapshotPage);
    if (capacity < *length) return 122;
    const unsigned which = kind == MARVIN_SNAPSHOT_CHILDREN ? 0 : 1;
    const Index root = kind == MARVIN_SNAPSHOT_CHILDREN ? nodes_[parent].children : kind == MARVIN_SNAPSHOT_FILES ? files_rank_ : directories_rank_;
    Index id = rank_select(root, (kind == MARVIN_SNAPSHOT_CHILDREN || !parent) ? offset : 0, which);
    U64 skipped = 0;
    MarvinSnapshotPage page{sizeof(page), MARVIN_SNAPSHOT_ABI, 0, 0, status_.revision, total, offset};
    auto* bytes = static_cast<unsigned char*>(destination);
    while (id != none && page.count < limit) {
        bool scoped = kind == MARVIN_SNAPSHOT_CHILDREN || !parent || inside(id, parent);
        if (scoped && kind != MARVIN_SNAPSHOT_CHILDREN && parent && skipped++ < offset) scoped = false;
        if (scoped) {
            const auto& n = nodes_[id]; const Index units = path_units(id);
            const Index required = sizeof(MarvinSnapshotRow) + units * 2;
            if (required > capacity - *length) {
                if (!page.count) { *length += required; return 122; }
                break;
            }
            MarvinSnapshotRow row{ id, n.parent, n.identity.low, n.identity.high, n.logical,
                n.unknown_allocations ? MARVIN_SNAPSHOT_UNKNOWN : n.allocated, n.files, n.directories,
                n.modified, n.created, n.flags, n.category, units, n.error };
            std::memcpy(bytes + *length, &row, sizeof(row)); *length += sizeof(row);
            copy_path(id, bytes + *length, units); *length += units * 2;
            ++page.count; ++page.next_offset;
        }
        id = rank_next(id, which);
    }
    page.more = page.next_offset < total ? 1u : 0u;
    std::memcpy(bytes, &page, sizeof(page)); return 0;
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
}
