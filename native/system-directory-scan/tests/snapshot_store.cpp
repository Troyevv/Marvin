// Independent vector oracle: no Windows claims and no timing acceptance here.
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "../snapshot_store.h"
#include <algorithm>
#include <cassert>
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
std::vector<unsigned> read(Store& store, unsigned kind, unsigned parent) {
    std::vector<unsigned> output;
    unsigned char buffer[400]; unsigned bytes{};
    U64 revision = store.revision(), offset = 0;
    do {
        assert(store.query(kind, parent, revision, offset, 7, buffer, sizeof(buffer), &bytes) == 0);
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
void topology_and_pagination() {
    Store store({1, 0}, 256ULL << 20, 4ULL << 20);
    assert(store.claim() == 0);
    struct Truth { unsigned parent; U64 bytes; bool directory; };
    std::vector<Truth> truth{{none, 0, true}};
    std::mt19937 random(7);
    for (unsigned i = 1; i <= 180; ++i) {
        unsigned parent = i < 30 ? 0 : random() % i;
        auto text = name(u'd', i);
        Entry entry{text, {i + 1, 0}, 0, -1, 0, 0, 1, 0}; Delta delta;
        assert(store.add(parent, entry, delta)); store.apply(parent, delta);
        truth.push_back({parent, 0, true});
    }
    for (unsigned i = 181; i < 30181; ++i) {
        unsigned parent = random() % 181; U64 size = random() % 5000;
        auto text = name(u'f', i);
        Entry entry{text, {i + 1, 0}, std::int64_t(size), 4096, 0, 0, 0, 0}; Delta delta;
        assert(store.add(parent, entry, delta));
        if (!(i % 11)) assert(!store.add(parent, entry, delta));
        store.apply(parent, delta); truth.push_back({parent, size, false});
        for (auto at = parent; at != none; at = truth[at].parent) truth[at].bytes += size;
    }
    for (int i = 180; i >= 0; --i) store.finish(unsigned(i));
    auto inside = [&](unsigned node, unsigned parent) {
        for (auto at = truth[node].parent; at != none; at = truth[at].parent) if (at == parent) return true;
        return false;
    };
    for (unsigned parent : {0, 1, 20, 50, 100, 180}) for (unsigned kind = 0; kind < 3; ++kind) {
        std::vector<unsigned> expected;
        for (unsigned id = 1; id < truth.size(); ++id) {
            auto node = truth[id];
            if (kind == 0 ? node.parent == parent : inside(id, parent) && (kind == 2) == node.directory) expected.push_back(id);
        }
        std::sort(expected.begin(), expected.end(), [&](auto a, auto b) {
            return truth[a].bytes != truth[b].bytes ? truth[a].bytes > truth[b].bytes : a < b;
        });
        assert(read(store, kind, parent) == expected);
    }
    for (unsigned i = 0; i < truth.size(); ++i) assert(store.node(i).logical == truth[i].bytes);
    MarvinSnapshotStatus status{}; store.fill(status);
    assert(status.files == 30000 && status.directories == 181 && status.directories_pending == 0);
    assert(store.node(0).flags & MARVIN_SNAPSHOT_COMPLETE);
    std::cout << "RAM oracle: " << status.files << " files, " << status.directories << " directories; "
              << status.memory_peak_bytes << " accounted bytes; node=" << sizeof(Node) << '\n';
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
}
int main() {
    topology_and_pagination(); hardlinks_and_replay(); bounded_failure_keeps_accepted_rows(); overflow_has_no_phantom_entry();
}
