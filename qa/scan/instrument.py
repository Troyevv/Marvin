"""Generate a throwaway copy of #542 in the runner temp folder. No product switches."""
import shutil
import sys
from pathlib import Path

out = Path(sys.argv[1])
shutil.copytree("native/system-directory-scan", out)
def patch(path, edits):
    p = out / path
    s = p.read_text()
    for old, new in edits:
        assert s.count(old) == 1, old
        s = s.replace(old, new)
    p.write_text(s)

# Counters at the scanner API call sites. Not a kernel trace.
apis = ['CreateFileW','GetFileInformationByHandle','GetFileInformationByHandleEx',
        'GetFinalPathNameByHandleW','GetFileType','GetFileAttributesW','CloseHandle']
patch('directory.h', [("namespace marvin_scan {", """
#include <atomic>
namespace lab {
inline std::atomic<unsigned long long> calls[16]{};
inline unsigned variant = 0;
inline bool lifo = false;
}
#define LAB_API(N,F,...) (++lab::calls[N], F(__VA_ARGS__))
""" + '\n'.join(f'#define {f}(...) LAB_API({i},{f},__VA_ARGS__)' for i,f in enumerate(apis))
+ "\nnamespace marvin_scan {")])
# Only one process / one snapshot, choices fixed before opening. A=0 B=1 C=2 F=3.
patch('snapshot.cpp', [('using namespace marvin_snapshot;\nextern "C"', '''using namespace marvin_snapshot;
extern "C" __declspec(dllexport) void lab_config(unsigned mode, unsigned lifo) {
    lab::variant = mode; lab::lifo = lifo != 0;
}
extern "C" __declspec(dllexport) U64 lab_count(unsigned i) {
    return i < 16 ? lab::calls[i].load() : 0;
}
extern "C"'''),
('store_.finish(directory, coverage, failure);','''store_.finish(directory, coverage, failure);
                    // Deferred directory validation in an unpublished fixture only.
                    if (directory && (lab::variant == 1 || lab::variant == 2 || lab::variant == 4))
                        store_.hide(directory, 0);''')])
patch('snapshot_store.cpp', [('#include "snapshot_store.h"', '''#include "snapshot_store.h"
namespace lab { extern bool lifo; }'''),
('if (pending_tail_ == none) pending_head_ = id;', '''if (lab::lifo && pending_head_ != none) {
        node.next_pending = pending_head_; pending_head_ = id; ++status_.queue_depth; return;
    }
    if (pending_tail_ == none) pending_head_ = id;''')])
patch('directory.cpp', [
('if (reusable) cache->prefix.push_back({name, held});',
 'if (reusable || (lab::variant == 4 && cache && i + 1 == parts.size() && i < 32)) cache->prefix.push_back({name, held});'),
('auto initial = chain.pin(&cache, work);','''const bool fast = lab::variant == 1 || lab::variant == 2 || lab::variant == 4;
    std::vector<std::shared_ptr<Opened>> initial;
    if (lab::variant == 1) {
        // B lower bound, sealed synthetic fixture only. No child path walk.
        Measure measure{work.pin};
        auto path = physical(g, chain.path);
        Handle h(CreateFileW(path.c_str(), list_access, shares, nullptr, OPEN_EXISTING, pin_flags, nullptr));
        if (!h) throw Error{GetLastError()};
        if (profile(path)) throw Error{ERROR_ACCESS_DISABLED_BY_POLICY};
        initial.push_back(std::make_shared<Opened>(Opened{std::move(h), task.id, {}}));
    } else initial = chain.pin(&cache, work);'''),
('Measure elapsed{work.page};','Measure elapsed{work.page}; ++lab::calls[7];'),
('if (initial.empty()) initial = chain.pin(&cache, work);','if (initial.empty()) initial = chain.pin(&cache, work); ++lab::calls[8];'),
('auto leaf = [&] {','''if (entries_output && lab::variant && (!n.directory || fast) &&
                        n.size >= 0 && n.allocated >= 0 && !n.special) {
                        auto m = unix_ns(n.modified), c = unix_ns(n.created);
                        batch.entries.push_back({n.value, n.id, n.directory ? 0 : n.size,
                            n.directory ? -1 : n.allocated, m.value_or(0), c.value_or(0),
                            unsigned(n.directory) | (m ? 2u : 0u) | (c ? 4u : 0u), 0});
                        if (!n.directory) ++work.page_facts;
                        ++page.rows; continue;
                    }
                    ++lab::calls[n.directory ? 9 : 10];
                    auto leaf = [&] {'''),
('bool directory;\n    std::int64_t size, allocated, modified, created;', 'bool directory;\n    std::int64_t size, allocated, modified, created; bool special;'),
('row->LastWriteTime.QuadPart, row->CreationTime.QuadPart});','''row->LastWriteTime.QuadPart, row->CreationTime.QuadPart,
                              !dir && (row->FileAttributes & (FILE_ATTRIBUTE_SPARSE_FILE | FILE_ATTRIBUTE_COMPRESSED)) != 0});'''),
('auto final_ancestors = chain.pin(nullptr, work);','''std::vector<std::shared_ptr<Opened>> final_ancestors;
            if (!fast) final_ancestors = chain.pin(nullptr, work);'''),
('if (done) return;\n            initial.clear();','if (done) return;\n            if (!fast) initial.clear();'),
('Measure measure{cache ? work.pin : work.acl};','Measure measure{cache ? work.pin : work.acl}; ++lab::calls[cache ? 11 : 12];')])
# Force a single definition across compilation units.
patch('directory.h',[('inline bool lifo = false;', 'extern bool lifo;')])
patch('snapshot.cpp',[('using namespace marvin_snapshot;\nextern "C"', 'namespace lab { bool lifo = false; }\nusing namespace marvin_snapshot;\nextern "C"')])
