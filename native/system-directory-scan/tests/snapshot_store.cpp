// Independent vector oracle: no Windows claims and no timing acceptance here.
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "../snapshot_store.h"
#include <algorithm>
#include <cassert>
#include <chrono>
#include <iostream>
#include <random>
#include <vector>
using namespace marvin_snapshot;
namespace {
std::u16string name(char16_t prefix, unsigned value) {
    std::u16string text(1, prefix);
    for (auto ch : std::to_string(value)) text.push_back(char16_t(ch));
    return text;
}
std::vector<unsigned> read(Store& store, unsigned kind, unsigned parent, const Filter& filter = {}) {
    std::vector<unsigned> output;
    unsigned char buffer[400]; unsigned bytes{};
    U64 revision = store.revision(), offset = 0;
    do {
        assert(store.query(kind, parent, revision, offset, 7, buffer, sizeof(buffer), &bytes, filter) == 0);
        MarvinSnapshotPage page{}; std::memcpy(&page, buffer, sizeof(page));
        unsigned at = sizeof(page);
        assert(page.next_offset == offset + page.count && page.revision == revision);
        for (unsigned row = 0; row < page.count; ++row) {
            MarvinSnapshotRow value{}; std::memcpy(&value, buffer + at, sizeof(value));
            at += sizeof(value) + value.path_units * 2; output.push_back(unsigned(value.node_id));
        }
        assert(at == bytes); offset = page.next_offset;
        if (!page.more) { assert(offset == page.total_matches); break; }
        assert(page.count);
    } while (true);
    return output;
}
void topology_and_pagination(Reader reader) {
    Store store({1, 0}, 256ULL << 20, 4ULL << 20, reader);
    assert(store.claim() == 0);
    struct Truth { unsigned parent; U64 bytes; bool directory; unsigned category; bool candidate; };
    std::vector<Truth> truth{{none, 0, true, 0, false}};
    std::mt19937 random(7);
    for (unsigned i = 1; i <= 180; ++i) {
        unsigned parent = i < 30 ? 0 : random() % i;
        auto text = name(u'd', i);
        Entry entry{text, {i + 1, 0}, 0, -1, 0, 0, 1, 0}; Delta delta;
        assert(store.add(parent, entry, delta)); store.apply(parent, delta);
        truth.push_back({parent, 0, true, 0, false});
    }
    for (unsigned i = 181; i < 30181; ++i) {
        unsigned parent = random() % 181; U64 size = random() % 5000;
        auto text = name(u'f', i);
        const unsigned category = i % 8;
        const bool candidate = category == 7 && !(i % 17);
        Entry entry{text, {i + 1, 0}, std::int64_t(size), 4096, 0, 0,
                    candidate ? MARVIN_SNAPSHOT_TEMP_CANDIDATE : 0u, category}; Delta delta;
        assert(store.add(parent, entry, delta));
        if (!(i % 11)) assert(!store.add(parent, entry, delta));
        store.apply(parent, delta); truth.push_back({parent, size, false, category, candidate});
        for (auto at = parent; at != none; at = truth[at].parent) truth[at].bytes += size;
    }
    for (int i = 180; i >= 0; --i) store.finish(unsigned(i));
    store.seal();
    auto inside = [&](unsigned node, unsigned parent) {
        for (auto at = truth[node].parent; at != none; at = truth[at].parent) if (at == parent) return true;
        return false;
    };
    std::vector<bool> visible(truth.size(), true);
    const auto expected_rows = [&](unsigned parent, unsigned kind, const Filter& filter) {
        std::vector<unsigned> expected;
        for (unsigned id = 1; id < truth.size(); ++id) {
            if (!visible[id]) continue;
            const auto& node = truth[id];
            const auto text = name(node.directory ? u'd' : u'f', id);
            auto needle = std::u16string(filter.name);
            for (auto& ch : needle) if (ch >= u'A' && ch <= u'Z') ch += 32;
            if (node.bytes < filter.min_bytes || ((filter.flags & MARVIN_SNAPSHOT_CANDIDATES_ONLY) && !node.candidate) ||
                ((filter.flags & MARVIN_SNAPSHOT_FOLDERS_ONLY) && !node.directory) ||
                text.find(needle) == std::u16string::npos) continue;
            if (kind == 0 ? node.parent == parent : inside(id, parent) && (kind == 2) == node.directory)
                expected.push_back(id);
        }
        std::sort(expected.begin(), expected.end(), [&](auto a, auto b) {
            return truth[a].bytes != truth[b].bytes ? truth[a].bytes > truth[b].bytes : a < b;
        });
        return expected;
    };
    for (unsigned parent : {0, 1, 20, 50, 100, 180}) for (unsigned kind = 0; kind < 3; ++kind) {
        if (kind == MARVIN_SNAPSHOT_CHILDREN) {
            Filter folders{{}, 0, MARVIN_SNAPSHOT_FOLDERS_ONLY};
            assert(read(store, kind, parent, folders) == expected_rows(parent, kind, folders));
        }
        for (const Filter filter : {Filter{}, Filter{u"F2", 1000, 0}, Filter{{}, 0, MARVIN_SNAPSHOT_CANDIDATES_ONLY},
                                   Filter{u"7", 4000, MARVIN_SNAPSHOT_CANDIDATES_ONLY}})
            assert(read(store, kind, parent, filter) == expected_rows(parent, kind, filter));
    }
    for (unsigned i = 0; i < truth.size(); ++i) assert(store.node(i).logical == truth[i].bytes);
    MarvinSnapshotStatus status{}; store.fill(status);
    assert(status.files == 30000 && status.directories == 181 && status.directories_pending == 0);
    assert(store.node(0).flags & MARVIN_SNAPSHOT_COMPLETE);
    std::cout << "RAM oracle: " << status.files << " files, " << status.directories << " directories; "
              << status.memory_peak_bytes << " accounted bytes; node=" << sizeof(Node) << '\n';
    const auto check_summaries = [&] {
        for (unsigned parent : {0, 1, 20, 50, 100, 180}) if (visible[parent]) {
            U64 files = 0, directories = 1, bytes = 0; Categories categories;
            for (unsigned id = 1; id < truth.size(); ++id) if (visible[id] && inside(id, parent)) {
                if (truth[id].directory) ++directories;
                else {
                    ++files; bytes += truth[id].bytes;
                    categories.bytes[truth[id].category] += truth[id].bytes;
                    ++categories.files[truth[id].category];
                }
            }
            MarvinSnapshotSummary summary{};
            assert(store.summary(parent, store.revision(), &summary, sizeof(summary)) == 0);
            assert(summary.logical_bytes == bytes && summary.allocated_bytes == files * 4096);
            assert(summary.file_count == files && summary.directory_count == directories);
            assert(std::equal(std::begin(categories.bytes), std::end(categories.bytes), summary.category_bytes));
            assert(std::equal(std::begin(categories.files), std::end(categories.files), summary.category_files));
        }
    };
    check_summaries();
    for (unsigned target : {0, 1, 180, 194, 28000}) {
        U64 resolved, revision;
        assert(store.resolve(store.relative(target), 0, &resolved, &revision) == 0);
        assert(resolved == target && revision == store.revision());
        assert(read(store, MARVIN_SNAPSHOT_NODE, target) == std::vector<unsigned>{target});
    }
    U64 resolved, revision;
    assert(store.resolve(u"D1", 0, &resolved, &revision) == 2); // Exact namespace spelling.
    assert(store.resolve(u"d1\\..", 0, &resolved, &revision) == 87);
    const U64 memory = status.memory_bytes;
    for (unsigned target : {1, 50, 100, 21000, 24000}) {
        const auto path = store.relative(target);
        const bool was_visible = visible[target];
        assert(store.hide(target, store.revision()) == (was_visible ? 0u : 2u));
        for (unsigned id = 0; id < truth.size(); ++id)
            if (id == target || inside(id, target)) visible[id] = false;
        // Independent recomputation, rather than reversing Store's deltas.
        for (unsigned id = 0; id < truth.size(); ++id) if (truth[id].directory && visible[id]) {
            truth[id].bytes = 0;
            for (unsigned file = 181; file < truth.size(); ++file)
                if (visible[file] && inside(file, id)) truth[id].bytes += truth[file].bytes;
        }
        assert(store.resolve(path, 0, &resolved, &revision) == 2);
        check_summaries();
        for (unsigned parent : {0, 20, 180}) if (visible[parent]) for (unsigned kind = 0; kind < 3; ++kind)
            for (const Filter filter : {Filter{}, Filter{u"F2", 1000, 0}, Filter{{}, 0, MARVIN_SNAPSHOT_CANDIDATES_ONLY}})
                assert(read(store, kind, parent, filter) == expected_rows(parent, kind, filter));
        store.fill(status);
        U64 files = 0, directories = 0;
        for (unsigned id = 0; id < truth.size(); ++id) if (visible[id])
            truth[id].directory ? ++directories : ++files;
        assert(status.files == files && status.directories == directories && status.entries == files + directories - 1);
        assert(status.allocated_unique_bytes == files * 4096 && status.memory_bytes == memory);
        assert(status.visibility_excluded == truth.size() - files - directories);
        assert(!(store.node(0).flags & MARVIN_SNAPSHOT_COMPLETE));
    }
}
void hardlinks_and_replay() {
    Store store({1, 0}, 16ULL << 20, 1ULL << 20);
    Delta delta;
    Entry first{u"a.txt", {2, 0}, 100, 4096, 0, 0, 0, 1};
    Entry second{u"b.txt", {2, 0}, 100, 4096, 0, 0, 0, 1};
    assert(store.add(0, first, delta)); assert(store.add(0, second, delta));
    assert(!store.add(0, first, delta)); store.apply(0, delta);
    MarvinSnapshotStatus status{}; store.fill(status);
    assert(status.files == 2 && status.logical_bytes == 200 && status.allocated_unique_bytes == 4096 && status.hardlink_names == 1);
    assert(store.node(0).allocated == 8192);
    auto revision = store.revision(); first.logical = 101; delta = {};
    assert(!store.add(0, first, delta)); store.apply(0, delta);
    assert(store.revision() != revision && (store.node(0).flags & MARVIN_SNAPSHOT_PARTIAL));
    unsigned char buffer[256]; unsigned bytes;
    assert(store.query(1, 0, revision, 0, 1, buffer, sizeof(buffer), &bytes) == 1237);
    assert(store.query(1, 0, 0, 0, 1, buffer, 40, &bytes) == 122 && bytes > 40);
}
void bounded_failure_keeps_accepted_rows() {
    Store store({1, 0}, 2ULL << 20, 1ULL << 20);
    U64 accepted = 0;
    for (unsigned i = 0; i < 100000; ++i) {
        auto text = name(u'f', i); Delta delta;
        try {
            if (store.add(0, {text, {i + 2, 0}, 3, 4096, 0, 0, 0, 0}, delta)) ++accepted;
            store.apply(0, delta);
        } catch (const MemoryLimit&) { store.apply(0, delta); break; }
    }
    MarvinSnapshotStatus status{}; store.fill(status);
    assert(accepted && accepted < 100000 && status.files == accepted && status.logical_bytes == accepted * 3);
    assert(status.memory_bytes <= status.memory_peak_bytes && status.memory_peak_bytes <= status.memory_limit_bytes);
    assert(read(store, MARVIN_SNAPSHOT_FILES, 0).size() == accepted);
    assert(store.node(0).logical == accepted * 3);
}
void overflow_has_no_phantom_entry() {
    Store store({1, 0}, 16ULL << 20, 1ULL << 20);
    Delta delta;
    for (unsigned i = 0; i < 2; ++i) {
        auto text = name(u'f', i);
        assert(store.add(0, {text, {i + 2, 0}, INT64_MAX, INT64_MAX, 0, 0, 0, 0}, delta));
    }
    store.apply(0, delta); delta = {};
    bool rejected = false;
    try { store.add(0, {u"overflow", {9, 0}, 1, 2, 0, 0, 0, 0}, delta); }
    catch (const StoreError& error) { rejected = error.code == 534; }
    assert(rejected && !delta.logical && !delta.allocated); store.apply(0, delta);
    MarvinSnapshotStatus status{}; store.fill(status);
    assert(status.files == 2 && store.node(0).logical == 2 * U64(INT64_MAX));
}
void visibility_during_scan_and_hardlinks() {
    Store store({1, 0}, 16ULL << 20, 1ULL << 20);
    assert(store.claim() == 0);
    Delta delta;
    assert(store.add(0, {u"revoked", {2, 0}, 0, -1, 0, 0, 1, 0}, delta));
    assert(store.add(0, {u"allowed", {3, 0}, 0, -1, 0, 0, 1, 0}, delta));
    store.apply(0, delta); delta = {};
    assert(store.claim() == 1);
    assert(store.add(1, {u"shared.txt", {4, 0}, 10, 4096, 0, 0, 0, 1}, delta));
    assert(store.add(1, {u"pending", {5, 0}, 0, -1, 0, 0, 1, 0}, delta));
    store.apply(1, delta); delta = {};
    assert(store.add(2, {u"alias.txt", {4, 0}, 10, 4096, 0, 0, 0, 1}, delta));
    assert(store.add(2, {u"unknown.bin", {6, 0}, 3, -1, 0, 0, 0, 0}, delta));
    store.apply(2, delta); delta = {};
    const auto old_revision = store.revision();
    assert(store.hide(1, old_revision) == 0);
    MarvinSnapshotSummary summary{};
    assert(store.summary(0, old_revision, &summary, sizeof(summary)) == 1237);
    assert(store.summary(0, 0, &summary, sizeof(summary)) == 0 && summary.logical_bytes == 13 && summary.allocated_bytes == MARVIN_SNAPSHOT_UNKNOWN);
    assert(!store.add(1, {u"late.txt", {7, 0}, 100000, 4096, 0, 0, 0, 1}, delta));
    store.apply(1, delta); store.finish(1);
    assert(store.claim() == 2 && store.claim() == none); // Hidden queued child never gets read.
    MarvinSnapshotStatus status{}; store.fill(status);
    assert(status.files == 2 && status.allocated_unique_bytes == 4096 && !status.hardlink_names);
    assert(status.directories == 2 && status.directories_pending == 2 && !status.queue_depth);
    assert(store.hide(5, 0) == 0); // Last visible alias removes unique allocation.
    store.fill(status); assert(!status.allocated_unique_bytes && !status.hardlink_names);
    assert(store.add(2, {u"new-alias.txt", {4, 0}, 12, 8192, 0, 0, 0, 1}, delta));
    store.apply(2, delta); delta = {};
    store.fill(status); assert(status.allocated_unique_bytes == 8192 && !status.hardlink_names);
    store.finish(2); store.finish(0);
    assert(!store.directories_pending());
    assert(store.hide(0, 0) == 0);
    store.fill(status);
    assert(!status.files && !status.directories && !status.entries && !status.allocated_unique_bytes && !status.allocated_unknown_files);
    U64 id, revision; assert(store.resolve(u".", 0, &id, &revision) == 2);
    unsigned char buffer[256]; unsigned bytes;
    assert(store.query(1, 0, 0, 0, 10, buffer, sizeof(buffer), &bytes) == 2);
}
void scale(Reader reader, Index count) {
    using Clock = std::chrono::steady_clock;
    const auto start = Clock::now();
    Store store({1, 0}, 1024ULL << 20, 4ULL << 20, reader);
    assert(store.claim() == 0);
    constexpr Index width = 4000;
    const Index folders = count / width;
    auto pending = store.pending();
    auto populate = [&](Index parent, Index size) {
        Delta delta;
        for (Index i = 0; i < size; ++i) {
            auto text = name(parent ? u'f' : u'd', i);
            Entry row{text, {parent + 1, i + 1}, i % 1024, 4096, 0, 0,
                      parent ? 0u : MARVIN_SNAPSHOT_DIRECTORY};
            if (reader == Reader::blocks) store.stage(pending, row);
            else {
                assert(store.add(parent, row, delta));
                if (i % 128 == 127) { store.apply(parent, delta); delta = {}; }
            }
        }
        while (!pending.empty()) store.commit_block(parent, pending);
        store.apply(parent, delta); store.finish(parent);
    };
    populate(0, folders);
    for (auto id = store.claim(); id != none; id = store.claim()) populate(id, width);
    const auto elapsed = std::chrono::duration<double>(Clock::now() - start).count();
    MarvinSnapshotStatus status{}; store.fill(status);
    U64 bytes = 0;
    for (Index i = 0; i < width; ++i) bytes += i % 1024;
    assert(status.files == count && status.directories_done == folders + 1 && !status.directories_pending);
    assert(status.logical_bytes == bytes * folders && status.allocated_unique_bytes == U64(count) * 4096);
    assert(!status.hardlink_names && (store.node(0).flags & MARVIN_SNAPSHOT_COMPLETE));
    std::cout << "files=" << count << " reader=" << int(reader) << " seconds=" << elapsed
              << " peak=" << status.memory_peak_bytes << " logical=" << status.logical_bytes
              << " unique=" << status.allocated_unique_bytes << std::endl;
}
void failed_block() {
    Store store({1, 0}, 8ULL << 20, 1ULL << 20, Reader::blocks);
    assert(store.claim() == 0);
    auto pending = store.pending();
    store.stage(pending, {u"dir", {2, 0}, 0, -1, 0, 0, MARVIN_SNAPSHOT_DIRECTORY});
    store.stage(pending, {u"peer", {3, 4}, 25, 4096});
    store.commit_block(0, pending);
    assert(store.claim() == 1);
    store.stage(pending, {u"alias", {3, 4}, 45, 8192, 0, 0, MARVIN_SNAPSHOT_PARTIAL});
    store.stage(pending, {u"queued", {4, 0}, 0, -1, 0, 0, MARVIN_SNAPSHOT_DIRECTORY});
    store.stage(pending, {u"last", {}, 12, 0});
    const auto rev = store.revision();
    auto unchanged = [&] {
        MarvinSnapshotStatus s{};
        store.fill(s);
        assert(s.revision == rev && pending.size() == 1 && !s.queue_depth);
        assert(s.entries == 2 && s.directories == 2 && s.files == 1 && s.logical_bytes == 25);
        assert(!s.changed_entries && !s.hardlink_names && !s.allocated_unknown_files && s.allocated_unique_bytes == 4096);
        assert(s.category_files[0] == 1 && s.category_bytes[0] == 25 && store.node(0).allocated == 4096);
        assert(!store.node(1).open_children && !store.node(1).files && !store.node(1).logical);
        assert(store.node(0).flags == MARVIN_SNAPSHOT_DIRECTORY && store.node(1).flags == MARVIN_SNAPSHOT_DIRECTORY);
        assert(store.node(2).flags == MARVIN_SNAPSHOT_COMPLETE && !store.visible(3));
        assert(read(store, MARVIN_SNAPSHOT_FILES, 0) == std::vector<unsigned>{2});
        assert(read(store, MARVIN_SNAPSHOT_DIRECTORIES, 0) == std::vector<unsigned>{1});
        assert(read(store, MARVIN_SNAPSHOT_CHILDREN, 0) == std::vector<unsigned>({2, 1}));
        assert(read(store, MARVIN_SNAPSHOT_CHILDREN, 1).empty());
        U64 id{}, revision{};
        assert(store.resolve(u"dir\\alias", rev, &id, &revision) == 2);
        assert(store.resolve(u"peer", rev, &id, &revision) == 0 && id == 2);
    };
    try { store.commit_block(1, pending); assert(false); }
    catch (StoreError e) { assert(e.code == 13); }
    unchanged();
    pending.front().rows[2].identity = {5, 0};
    pending.front().rows[2].logical = INT64_MAX;
    pending.front().rows[0].logical = INT64_MAX;
    try { store.commit_block(1, pending); assert(false); }
    catch (StoreError e) { assert(e.code == 534); }
    unchanged();
    pending.front().rows[0].logical = 45;
    pending.front().rows[2].logical = 12;
#ifdef MARVIN_STORE_FAULTS
    for (Index step = 1; step <= 6; ++step) {
        store.fail_rank_after = step;
        try { store.commit_block(1, pending); assert(false); }
        catch (StoreError e) { assert(e.code == 13); }
        unchanged();
    }
#endif
    store.commit_block(1, pending);
    assert(pending.empty() && store.claim() == 4 && store.claim() == none);
    MarvinSnapshotStatus s{};
    store.fill(s);
    assert(s.entries == 5 && s.logical_bytes == 82 && s.changed_entries == 1 && s.hardlink_names == 1);
    assert(!s.allocated_unique_bytes && s.allocated_unknown_files == 1);
    assert(read(store, MARVIN_SNAPSHOT_FILES, 0) == std::vector<unsigned>({3, 2, 5}));
    assert(read(store, MARVIN_SNAPSHOT_CHILDREN, 1) == std::vector<unsigned>({3, 5, 4}));
    assert(read(store, MARVIN_SNAPSHOT_DIRECTORIES, 0) == std::vector<unsigned>({1, 4}));
}
#ifdef MARVIN_STORE_FAULTS
void rollback_across_pages() {
    std::mt19937 rng{120};
    for (Reader reader : {Reader::blocks, Reader::blocks_fifo}) {
        Store store({1, 0}, 32ULL << 20, 1ULL << 20, reader);
        assert(store.claim() == 0);
        auto block = store.pending();
        std::vector<Index> ranked;
        std::vector<std::u16string> names;
        std::vector<U64> sizes{0};
        for (Index round = 0; round < 100; ++round) {
            for (Index i = 0; i < 128; ++i) {
                names.push_back(name(u'r', Index(names.size() + 1)));
                sizes.push_back(rng() % 11);
                store.stage(block, {names.back(), {2, rng() % 1500}, std::int64_t(sizes.back()), 4096});
            }
            const auto before = store.revision();
            for (Index trial = 0; trial < 4; ++trial) {
                store.fail_rank_after = trial ? Index(1 + rng() % 256) : 256;
                try { store.commit_block(0, block); assert(false); }
                catch (StoreError e) { assert(e.code == 13); }
                assert(store.revision() == before && store.files() == ranked.size());
                assert(read(store, MARVIN_SNAPSHOT_FILES, 0) == ranked);
                assert(read(store, MARVIN_SNAPSHOT_CHILDREN, 0) == ranked);
                for (Index i = 0; i < names.size(); ++i) {
                    U64 id{}, revision{};
                    const auto result = store.resolve(names[i], before, &id, &revision);
                    if (i < ranked.size()) assert(!result && id == i + 1 && revision == before);
                    else assert(result == 2);
                }
            }
            store.commit_block(0, block);
            for (Index i = 0; i < 128; ++i) ranked.push_back(Index(ranked.size() + 1));
            std::stable_sort(ranked.begin(), ranked.end(), [&](Index a, Index b) { return sizes[a] > sizes[b]; });
            assert(read(store, MARVIN_SNAPSHOT_FILES, 0) == ranked);
            assert(read(store, MARVIN_SNAPSHOT_CHILDREN, 0) == ranked);
        }
    }
}
#endif
void budget_during_commit() {
    // The first row occupies the last slot of the initial node slab. The
    // second needs another slab, larger than the remaining real PMR budget.
    Store store({1, 0}, 1600ULL << 10, 1ULL << 20, Reader::blocks);
    assert(store.claim() == 0);
    auto pending = store.pending();
    for (Index i = 0; i < 2046; ++i) {
        auto text = name(u'f', i);
        store.stage(pending, {text, {2, i}, 3, 5});
        if (pending.front().count == 128) store.commit_block(0, pending);
    }
    while (!pending.empty()) store.commit_block(0, pending);
    const auto files = read(store, MARVIN_SNAPSHOT_FILES, 0);
    const auto revision = store.revision();
    store.stage(pending, {u"first", {2, 1}, 9, -1});
    store.stage(pending, {u"second", {3, 2}, 8, 10});
    try { store.commit_block(0, pending); assert(false); }
    catch (const MemoryLimit&) {}
    MarvinSnapshotStatus s{};
    store.fill(s);
    assert(s.revision == revision && s.memory_peak_bytes <= s.memory_limit_bytes && pending.size() == 1);
    assert(s.entries == 2046 && s.logical_bytes == 6138 && s.allocated_unique_bytes == 10230);
    assert(!s.allocated_unknown_files && !s.hardlink_names && !s.changed_entries);
    assert(store.node(0).logical == 6138 && store.node(0).allocated == 10230);
    assert(files == read(store, MARVIN_SNAPSHOT_FILES, 0) && files == read(store, MARVIN_SNAPSHOT_CHILDREN, 0));
    pending.clear(); // Drop the uncommitted cursor, like cancellation.
    store.stage(pending, {u"first", {2, 1}, 3, 5});
    store.commit_block(0, pending);
    store.fill(s);
    assert(s.entries == 2047 && s.hardlink_names == 1 && s.allocated_unique_bytes == 10230);
    store.fill(s, false);
    assert(!s.entries && !s.files && !s.directories && !s.logical_bytes && !s.allocated_unique_bytes && s.memory_bytes);
}
void unlink_preserves_independent_partial() {
    Store store({1, 0}, 8ULL << 20, 1ULL << 20, Reader::blocks);
    assert(store.claim() == 0);
    auto pending = store.pending();
    store.stage(pending, {u"kept", {2, 1}, 7, 4096, 0, 0, MARVIN_SNAPSHOT_PARTIAL});
    store.stage(pending, {u"removed", {2, 1}, 7, 8192});
    store.commit_block(0, pending);
    store.finish(0);
    assert(store.node(1).flags & MARVIN_SNAPSHOT_PARTIAL);
    assert(!store.hide(2, store.revision()));
    assert(store.node(1).flags & MARVIN_SNAPSHOT_PARTIAL);
    assert(!(store.node(1).flags & MARVIN_SNAPSHOT_COMPLETE));
}
void coverage_after_unlink() {
    // Reader coverage is reported on the directory, independently of any
    // size contradiction among files in this or a previously finished branch.
    for (Coverage loss : {Coverage{0, 0, 1}, Coverage{0, 0, 0, 1}, Coverage{1},
                          Coverage{0, 0, 0, 0, 1}, Coverage{0, 0, 0, 0, 0, 1}})
    for (Reader reader : {Reader::blocks, Reader::blocks_fifo})
    for (bool subtree : {false, true})
    for (bool logical_only : {false, true}) {
        Store store({1, 0}, 8ULL << 20, 1ULL << 20, reader);
        assert(store.claim() == 0);
        auto pending = store.pending();
        store.stage(pending, {u"keep", {2, 0}, 0, -1, 0, 0, MARVIN_SNAPSHOT_DIRECTORY});
        store.stage(pending, {u"drop", {3, 0}, 0, -1, 0, 0, MARVIN_SNAPSHOT_DIRECTORY});
        store.commit_block(0, pending);
        store.finish(0);
        Index kept{}, dropped{};
        for (auto dir = store.claim(); dir != none; dir = store.claim()) {
            const bool keep = dir == 1;
            (keep ? kept : dropped) = Index(3 + store.files());
            store.stage(pending, {u"name", {9, 7}, keep || !logical_only ? 10 : 11,
                                  keep || logical_only ? 4096 : 8192, 0, 0, 0, 1});
            store.commit_block(dir, pending);
            store.finish(dir, keep ? loss : Coverage{}, keep && loss.errors ? 23 : 0);
            if (keep && !dropped) {
                // In FIFO the coverage loss precedes discovery of the peer.
                assert(store.node(kept).flags == MARVIN_SNAPSHOT_COMPLETE);
                for (Index at : {0u, 1u})
                    assert((store.node(at).flags & MARVIN_SNAPSHOT_PARTIAL) && !(store.node(at).flags & MARVIN_SNAPSHOT_COMPLETE));
            }
        }
        auto check = [&](Index id, U64 files, U64 logical, U64 allocated) {
            MarvinSnapshotSummary summary{};
            unsigned char data[256];
            Index length{};
            assert(!store.view(MARVIN_SNAPSHOT_NODE, id, store.revision(), 0, 1, data, sizeof(data),
                               &length, &summary, sizeof(summary)));
            MarvinSnapshotRow row{};
            std::memcpy(&row, data + sizeof(MarvinSnapshotPage), sizeof(row));
            assert(row.node_id == id && row.flags == summary.flags);
            assert((row.flags & MARVIN_SNAPSHOT_PARTIAL) && !(row.flags & MARVIN_SNAPSHOT_COMPLETE));
            assert(summary.file_count == files && summary.category_files[1] == files);
            assert(summary.logical_bytes == logical && summary.category_bytes[1] == logical);
            assert(summary.allocated_bytes == allocated);
        };
        MarvinSnapshotStatus s{};
        store.fill(s);
        assert(s.changed_entries == 1 + loss.changed && s.allocated_unknown_files == !logical_only);
        assert(s.allocated_unique_bytes == (logical_only ? 4096 : 0));
        check(0, 2, logical_only ? 21 : 20, logical_only ? 8192 : 12288);
        check(1, 1, 10, 4096);
        check(kept, 1, 10, 4096);
        assert(!store.hide(subtree ? 2 : dropped, store.revision()));
        check(0, 1, 10, 4096);
        check(1, 1, 10, 4096);
        check(kept, 1, 10, 4096);
        if (!subtree) check(2, 0, 0, 0);
        store.fill(s);
        assert(s.files == 1 && s.logical_bytes == 10 && !s.hardlink_names && s.allocated_unique_bytes == 4096);
        assert(!s.allocated_unknown_files && s.directories == (subtree ? 2u : 3u) && s.directories_done == s.directories);
        assert(s.inaccessible_files == loss.denied_files && s.inaccessible_directories == loss.denied_directories);
        assert(s.policy_excluded == loss.policy && s.io_errors == loss.errors && s.changed_entries == 1 + loss.changed);
        assert(store.node(1).error == (loss.errors ? 23u : 0u));
        assert(!store.visible(dropped) && read(store, MARVIN_SNAPSHOT_FILES, 0) == std::vector<unsigned>{kept});
        assert(!store.hide(kept, store.revision()));
        check(0, 0, 0, 0);
        check(1, 0, 0, 0);
        store.fill(s);
        assert(!s.files && !s.logical_bytes && !s.allocated_unique_bytes && !s.allocated_unknown_files);
    }
}
void independent_partial_is_not_a_conflict() {
    for (Index partial : {1u, 2u, 3u}) {
        Store store({1, 0}, 8ULL << 20, 1ULL << 20, Reader::blocks);
        assert(store.claim() == 0);
        auto pending = store.pending();
        for (Index i = 1; i <= 3; ++i) {
            auto text = name(u'f', i);
            store.stage(pending, {text, {5, 6}, 10, 4096, 0, 0, i == partial ? Index(MARVIN_SNAPSHOT_PARTIAL) : 0u});
        }
        store.commit_block(0, pending);
        MarvinSnapshotStatus s{};
        store.fill(s);
        assert(!s.changed_entries && s.allocated_unique_bytes == 4096 && s.hardlink_names == 2);
        assert(store.node(0).flags & MARVIN_SNAPSHOT_PARTIAL);
        for (Index i = 1; i <= 3; ++i)
            assert(store.node(i).flags == (i == partial ? MARVIN_SNAPSHOT_PARTIAL : MARVIN_SNAPSHOT_COMPLETE));
        store.stage(pending, {u"other", {5, 6}, 20, 4096});
        store.stage(pending, {u"unknown", {5, 6}, 10, -1});
        store.commit_block(0, pending);
        store.fill(s);
        assert(s.changed_entries == 1 && !s.allocated_unique_bytes && s.allocated_unknown_files == 1);
        for (Index i = 1; i <= 5; ++i) assert(store.node(i).flags == MARVIN_SNAPSHOT_PARTIAL);
        assert(!store.hide(5, store.revision())); // Logical conflict remains.
        store.fill(s);
        assert(s.changed_entries == 1 && s.allocated_unique_bytes == 4096 && !s.allocated_unknown_files);
        assert(!store.hide(4, store.revision()));
        store.stage(pending, {u"fresh", {5, 6}, 10, 4096});
        store.commit_block(0, pending);
        store.finish(0);
        for (Index i = 1; i <= 3; ++i) assert(store.node(i).flags == MARVIN_SNAPSHOT_PARTIAL);
        assert(store.node(6).flags == MARVIN_SNAPSHOT_COMPLETE);
        assert((store.node(0).flags & MARVIN_SNAPSHOT_PARTIAL) && !(store.node(0).flags & MARVIN_SNAPSHOT_COMPLETE));
    }
}
void aliases_permuted() {
    std::array<Index, 4> order{0, 1, 2, 3};
    const Identity key{3, 4};
    do {
        std::array<Index, 4> removal{0, 1, 2, 3};
        do {
            Store store({1, 0}, 8ULL << 20, 1ULL << 20, Reader::blocks);
            Entry rows[] = {{u"a", key, 7, 4096}, {u"b", key, 7, 4096},
                            {u"c", key, 9, 0}, {u"d", key, 7, -1}};
            Index ids[4]{};
            auto check = [&] {
                U64 count{}, logical{}, allocated{}, unknown{};
                bool conflict = false;
                std::int64_t first = -2;
                for (Index i = 0; i < 4; ++i) if (ids[i]) {
                    ++count;
                    logical += rows[i].logical;
                    if (rows[i].allocated < 0) ++unknown;
                    else allocated += rows[i].allocated;
                    if (first == -2) first = rows[i].allocated;
                    conflict |= first != rows[i].allocated;
                }
                MarvinSnapshotStatus s{};
                store.fill(s);
                assert(s.files == count && s.logical_bytes == logical && s.hardlink_names == (count ? count - 1 : 0));
                assert(s.allocated_unknown_files == U64(conflict || unknown));
                assert(s.allocated_unique_bytes == (conflict || first < 0 ? 0 : U64(first)));
                assert(store.node(0).allocated == allocated && store.node(0).unknown_allocations == unknown);
                assert(read(store, MARVIN_SNAPSHOT_FILES, 0).size() == count);
            };
            auto pending = store.pending();
            for (Index i : order) {
                store.stage(pending, rows[i]);
                store.commit_block(0, pending);
                ids[i] = Index(store.files());
                check();
            }
            for (Index i : removal) {
                const auto old = store.revision();
                assert(!store.hide(ids[i], old));
                assert(store.hide(ids[i], old) == 1237 && store.hide(ids[i], 0) == 2);
                ids[i] = 0;
                check();
                for (auto survivor : ids) if (survivor) assert(store.node(survivor).flags == MARVIN_SNAPSHOT_PARTIAL);
            }
            store.stage(pending, {u"new", key, 33, 8192});
            store.stage(pending, {u"again", key, 33, 8192});
            store.commit_block(0, pending);
            MarvinSnapshotStatus s{};
            store.fill(s);
            assert(s.allocated_unique_bytes == 8192 && !s.allocated_unknown_files && s.hardlink_names == 1);
            assert(store.node(5).flags == MARVIN_SNAPSHOT_COMPLETE && store.node(6).flags == MARVIN_SNAPSHOT_COMPLETE);
        } while (std::next_permutation(removal.begin(), removal.end()));
    } while (std::next_permutation(order.begin(), order.end()));
}
void directory_transaction() {
    Store store({1, 0}, 16ULL << 20, 1ULL << 20, Reader::blocks);
    assert(store.claim() == 0);
    MarvinSnapshotStatus before{}, after{};
    store.fill(before);
    {
        auto pending = store.pending();
        for (Index i = 0; i < 400; ++i) {
            auto text = name(u'x', i);
            store.stage(pending, {text, {2, i}, 20, 4096});
        }
        store.stage(pending, {u"sub", {3, 0}, 0, -1, 0, 0, MARVIN_SNAPSHOT_DIRECTORY});
        store.fill(after);
        assert(after.memory_bytes > before.memory_bytes && !after.entries && !after.queue_depth);
        assert(read(store, MARVIN_SNAPSHOT_CHILDREN, 0).empty());
        assert(read(store, MARVIN_SNAPSHOT_FILES, 0).empty());
        U64 id, rev;
        assert(store.resolve(u"sub", 0, &id, &rev) == 2);
    } // failed read or pause, no commit
    store.fill(after);
    assert(after.memory_bytes == before.memory_bytes && !after.logical_bytes && !after.allocated_unique_bytes);
    auto pending = store.pending();
    for (Index i = 0; i < 3; ++i) {
        auto text = name(u'd', i);
        store.stage(pending, {text, {3, i}, 0, -1, 0, 0, MARVIN_SNAPSHOT_DIRECTORY});
    }
    for (Index i = 0; i < 400; ++i) {
        auto text = name(u'x', i);
        store.stage(pending, {text, {2, i}, 20, 4096});
    }
    while (!pending.empty()) store.commit_block(0, pending);
    store.finish(0, {1, 2});
    assert(store.claim() == 3);
    store.requeue(3);
    assert(store.claim() == 3 && store.queue_depth() == 2);
    store.finish(3, {0, 0, 0, 1}, 5);
    assert(store.hide(3, 0) == 0);
    assert(store.claim() == 2 && store.claim() == 1 && store.claim() == none);
    store.finish(2); store.finish(1);
    store.fill(after);
    assert(after.directories_done == 3 && !after.directories_pending && !after.queue_depth);
    assert(after.policy_excluded == 1 && after.reparse_excluded == 2 && after.inaccessible_directories == 1);
    assert(after.files == 400 && after.logical_bytes == 8000 && after.allocated_unique_bytes == 400 * 4096);
    assert(!after.hardlink_names && (store.node(0).flags & MARVIN_SNAPSHOT_PARTIAL));
    assert(!(store.node(0).flags & MARVIN_SNAPSHOT_COMPLETE));
    assert(read(store, MARVIN_SNAPSHOT_DIRECTORIES, 0) == std::vector<unsigned>({1, 2}));
    assert(read(store, MARVIN_SNAPSHOT_FILES, 0, {u"X3", 20}).size() == 111);
}
void contradictory_links() {
    for (bool reverse : {true, false}) {
        Store store({7, 1}, 8ULL << 20, 1ULL << 20, Reader::blocks);
        Delta delta;
        Entry a{u"a", {9, 8}, 100, 0}, b{u"b", {9, 8}, 120, 4096};
        if (reverse) std::swap(a, b);
        assert(store.add(0, a, delta) && store.add(0, b, delta));
        assert(store.add(0, {u"c", {9, 9}, 0, 0}, delta));
        assert(store.add(0, {u"d", {9, 10}, 9, 8192}, delta));
        assert(store.add(0, {u"e", {9, 10}, 8, 8192}, delta));
        store.apply(0, delta); store.finish(0);
        MarvinSnapshotStatus status{}; store.fill(status);
        assert(status.files == 5 && status.logical_bytes == 237 && status.hardlink_names == 2);
        assert(status.changed_entries == 2 && status.allocated_unknown_files == 1);
        assert(status.allocated_unique_bytes == 8192 && store.node(0).allocated == 20480);
        assert(store.node(0).flags & MARVIN_SNAPSHOT_PARTIAL);
        assert(store.hide(0, 0) == 0);
        store.fill(status);
        assert(!status.allocated_unknown_files && !status.allocated_unique_bytes);
    }
}
void aliases_across_finished_branches() {
    for (unsigned changed : {1, 2, 3}) {
        Store store({1, 0}, 8ULL << 20, 1ULL << 20, Reader::blocks);
        assert(store.claim() == 0);
        Delta folders;
        for (Index i = 1; i <= 3; ++i) {
            auto text = name(u'd', i);
            assert(store.add(0, {text, {i, 1}, 0, -1, 0, 0, MARVIN_SNAPSHOT_DIRECTORY}, folders));
        }
        store.apply(0, folders); store.finish(0);
        for (auto id = store.claim(); id != none; id = store.claim()) {
            Delta files;
            assert(store.add(id, {u"alias", {42, 0}, 7, id == changed ? 8192 : 4096}, files));
            store.apply(id, files); store.finish(id);
        }
        MarvinSnapshotStatus status{}; store.fill(status);
        assert(status.hardlink_names == 2 && status.changed_entries == 1 && status.allocated_unknown_files == 1);
        assert(!status.allocated_unique_bytes && status.logical_bytes == 21 && store.node(0).allocated == 16384);
        for (Index i = 0; i < 7; ++i)
            assert((store.node(i).flags & MARVIN_SNAPSHOT_PARTIAL) && !(store.node(i).flags & MARVIN_SNAPSHOT_COMPLETE));
        assert(!store.hide(changed, store.revision()));
        store.fill(status);
        assert(status.hardlink_names == 1 && status.changed_entries == 1 && !status.allocated_unknown_files);
        assert(status.allocated_unique_bytes == 4096 && status.logical_bytes == 14 && store.node(0).allocated == 8192);
    }
}
void unfinished_directory_limit() {
    Store store({1, 2}, 2ULL << 20, 1ULL << 20, Reader::blocks);
    MarvinSnapshotStatus initial{}, end{};
    store.fill(initial);
    bool limited = false;
    try {
        auto pending = store.pending();
        for (Index i = 0; i < 50000; ++i)
            store.stage(pending, {u"entry", {1, i}, 3, 4096});
    } catch (const MemoryLimit&) { limited = true; }
    store.fill(end);
    assert(limited && !end.entries && end.memory_bytes == initial.memory_bytes);
    assert(end.memory_peak_bytes <= end.memory_limit_bytes);
}
void direct_node_boundaries() {
    Store store({1, 0}, 16ULL << 20, 1ULL << 20);
    unsigned char buffer[512]; unsigned bytes;
    assert(store.query(MARVIN_SNAPSHOT_NODE, 0, 0, 0, 1, buffer, sizeof(buffer), &bytes) == 0);
    MarvinSnapshotRow root; std::memcpy(&root, buffer + sizeof(MarvinSnapshotPage), sizeof(root));
    char16_t root_name; std::memcpy(&root_name, buffer + sizeof(MarvinSnapshotPage) + sizeof(root), sizeof(root_name));
    assert(root.node_id == 0 && root.parent_id == UINT64_MAX && root.path_units == 1 && root_name == u'.');
    assert(store.query(MARVIN_SNAPSHOT_NODE, 0, 0, 0, 1, buffer, sizeof(buffer), &bytes, {u"x", 0, 0}) == 87);
    assert(store.query(1, 0, 0, 0, 1, buffer, sizeof(buffer), &bytes, {{}, 0, 2}) == 87);
    U64 id, revision;
    for (auto invalid : {u"", u"\\x", u"x/child", u"C:\\root", u".\\child", u".."})
        assert(store.resolve(invalid, 0, &id, &revision) == 87);
    Delta delta;
    assert(store.add(0, {u"\u0444\u0430\u0439\u043b.txt", {2, 0}, 1, 1, 0, 0, 0, 1}, delta));
    store.apply(0, delta);
    assert(store.resolve(u"\u0444\u0430\u0439\u043b.txt", 0, &id, &revision) == 0 && id == 1);
#ifdef _WIN32
    assert(read(store, MARVIN_SNAPSHOT_FILES, 0, {u"\u0424\u0410\u0419\u041b", 0, 0}) == std::vector<unsigned>{1});
#endif
}
void atomic_bounded_view() {
    Store store({1, 0}, 16ULL << 20, 1ULL << 20);
    assert(store.claim() == 0);
    Delta delta;
    assert(store.add(0, {u"scope", {2, 0}, 0, -1, 0, 0, MARVIN_SNAPSHOT_DIRECTORY, 0}, delta));
    assert(store.add(0, {u"outside.bin", {3, 0}, 7, 1024, 0, 0, 0, 0}, delta));
    store.apply(0, delta); delta = {};
    assert(store.claim() == 1);
    assert(store.add(1, {u"target.tmp", {4, 0}, 20, 4096, 0, 0, MARVIN_SNAPSHOT_TEMP_CANDIDATE, 7}, delta));
    assert(store.add(1, {u"unknown.bin", {5, 0}, 3, -1, 0, 0, 0, 0}, delta));
    store.apply(1, delta); store.finish(1); store.finish(0);
    unsigned char buffer[512]; unsigned bytes;
    MarvinSnapshotSummary summary{};
    assert(store.view(MARVIN_SNAPSHOT_FILES, 1, 0, 0, 1, buffer, sizeof(buffer), &bytes,
                      &summary, sizeof(summary), {u"TARGET", 10, MARVIN_SNAPSHOT_CANDIDATES_ONLY}) == 0);
    MarvinSnapshotPage page; std::memcpy(&page, buffer, sizeof(page));
    MarvinSnapshotRow row; std::memcpy(&row, buffer + sizeof(page), sizeof(row));
    assert(page.count == 1 && page.total_matches == 1 && row.node_id == 3);
    assert(page.revision == summary.revision && summary.node_id == 1);
    // A filtered row set must not replace the whole selected subtree summary.
    assert(summary.file_count == 2 && summary.directory_count == 1 && summary.logical_bytes == 23);
    assert(summary.allocated_bytes == MARVIN_SNAPSHOT_UNKNOWN && summary.category_bytes[7] == 20 && summary.category_bytes[0] == 3);
    const auto previous = summary;
    assert(store.view(0, 1, 0, 0, 1, buffer, sizeof(MarvinSnapshotPage), &bytes, &summary, sizeof(summary)) == 122);
    assert(bytes > sizeof(MarvinSnapshotPage) && std::memcmp(&summary, &previous, sizeof(summary)) == 0);
    assert(store.hide(4, 0) == 0);
    assert(store.view(0, 1, previous.revision, 0, 1, buffer, sizeof(buffer), &bytes, &summary, sizeof(summary)) == 1237);
    assert(!bytes && std::memcmp(&summary, &previous, sizeof(summary)) == 0);
    assert(store.view(0, 1, 0, 0, 1, buffer, sizeof(buffer), &bytes, &summary, sizeof(summary)) == 0);
    std::memcpy(&page, buffer, sizeof(page));
    assert(page.revision == summary.revision && summary.file_count == 1 && summary.logical_bytes == 20);
    assert(summary.allocated_bytes == 4096 && (summary.flags & MARVIN_SNAPSHOT_PARTIAL));
    assert(store.view(0, 1, 0, 0, 1, buffer, sizeof(buffer), &bytes, nullptr, 0) == 0);
    assert(store.view(0, 1, 0, 0, 1, buffer, sizeof(buffer), &bytes, nullptr, sizeof(summary)) == 87 && !bytes);
    assert(store.view(0, 1, 0, 0, 1, buffer, sizeof(buffer), &bytes, &summary, sizeof(summary) - 1) == 87 && !bytes);
}
}
int main(int argc, char** argv) {
    if (argc == 2 && std::string_view(argv[1]) == "--scale") {
        for (auto count : {1000000u, 2000000u})
            for (int pass = 0; pass < 3; ++pass) {
                scale(pass == 1 ? Reader::blocks : Reader::current, count);
                scale(Reader::lifo, count);
                scale(pass == 1 ? Reader::current : Reader::blocks, count);
            }
        return 0;
    }
#ifdef MARVIN_STORE_FAULTS
    rollback_across_pages();
#endif
    unlink_preserves_independent_partial(); independent_partial_is_not_a_conflict(); coverage_after_unlink();
    failed_block(); budget_during_commit(); aliases_permuted(); directory_transaction(); contradictory_links(); aliases_across_finished_branches(); unfinished_directory_limit();
    topology_and_pagination(Reader::current); topology_and_pagination(Reader::volume);
    hardlinks_and_replay(); bounded_failure_keeps_accepted_rows(); overflow_has_no_phantom_entry();
    visibility_during_scan_and_hardlinks(); direct_node_boundaries(); atomic_bounded_view();
}
