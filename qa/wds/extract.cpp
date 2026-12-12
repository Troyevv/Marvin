// Isolated test harness. The combined WinDirStat program is subject to GPL-2.0-or-later.
// Only for the sealed, read-only synthetic lab disk. No production interface.
#include "FileFind.h"
#include "BlockingQueue.h"
#include <memory>
#include <cstdio>
#include <cwchar>
#include <psapi.h>

struct Node {
    std::wstring name;
    DWORD attrs{};
    ULONGLONG logical{}, allocated{}, files{}, dirs{};
    FILETIME modified{};
    Node* parent{};
    std::vector<Node*> children;
    const auto& GetChildren() const { return children; }
    const auto& GetName() const { return name; }
    auto GetSizeLogical() const { return logical; }
    std::wstring path() const { return parent ? parent->path() + L"\\" + name : name; }
    ~Node() { for (auto p : children) delete p; }
};
bool labDirectory(Node* n) { return (n->attrs & FILE_ATTRIBUTE_DIRECTORY) != 0; }
#include "answers.h"

extern volatile LONG64 labCalls[5];
extern std::atomic<unsigned> labErrors;
static void accumulate(Node& n) {
    for (auto c : n.children) {
        if (labDirectory(c)) {
            accumulate(*c);
            n.dirs += c->dirs + 1;
            n.files += c->files;
        } else ++n.files;
        n.logical += c->logical;
        n.allocated += c->allocated;
    }
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 2 || wcslen(argv[1]) != 16 || wcscmp(argv[1]+1, L":\\permitted\\lab")) return 2;
    wchar_t drive[] = {argv[1][0],L':',L'\\',0}, label[64]{}, fs[32]{};
    DWORD flags{};
    if (!GetVolumeInformationW(drive,label,64,nullptr,nullptr,&flags,fs,32) ||
        wcscmp(label,L"Marvin analysis QA") || wcscmp(fs,L"NTFS") || !(flags & FILE_READ_ONLY_VOLUME)) return 3;
    LARGE_INTEGER hz{};
    QueryPerformanceFrequency(&hz);
    FILETIME created{}, finished{}, kernel{}, user{};
    auto cpu = [&]() {
        GetProcessTimes(GetCurrentProcess(),&created,&finished,&kernel,&user);
        auto stamp = [](FILETIME t) { return (ULONGLONG(t.dwHighDateTime)<<32)|t.dwLowDateTime; };
        return stamp(kernel)+stamp(user);
    };
    const auto c0=cpu();
    const auto start=lab222::tick();
    Node root;
    root.name=argv[1];
    root.attrs=FILE_ATTRIBUTE_DIRECTORY;
    BlockingQueue<Node*> jobs;
    jobs.Push(&root);
    jobs.StartThreads(4,[&] {
        while (auto parent=jobs.Pop()) {
            FileFindEnhanced cursor;
            if (!cursor.FindFile(parent->path(), L"", parent->attrs)) { ++labErrors; continue; }
            do {
                if (cursor.IsDots()) continue;
                DWORD attr=cursor.GetAttributes();
                if (attr & FILE_ATTRIBUTE_REPARSE_POINT) { ++labErrors; continue; }
                auto child=new Node;
                child->name=cursor.GetFileName();
                child->attrs=attr;
                child->parent=parent;
                child->modified=cursor.GetLastWriteTime();
                parent->children.push_back(child);
                if (cursor.IsDirectory()) jobs.Push(child);
                else {
                    child->logical=cursor.GetFileSizeLogical();
                    child->allocated=cursor.GetFileSizePhysical();
                }
            } while (cursor.FindNextFile());
        }
    });
    jobs.WaitForCompletion();
    const auto end=lab222::tick();
    jobs.CancelExecution();
    if (labErrors.load()) return 4;
    accumulate(root);
    const auto ready=lab222::tick();
    auto used=cpu()-c0;
    FILE* out=nullptr;
    if (_wfopen_s(&out,L"wds.txt",L"w") != 0) return 5;
    fprintf(out,"%lld %lld %lld %lld %llu %llu %llu %llu %llu\n",hz.QuadPart,start,end,ready,
        root.files,root.dirs,root.logical,root.allocated,used);
    for (auto v : labCalls) fprintf(out,"%lld ",v);
    fputc('\n',out);
    lab222::queries(&root,out);
    fclose(out);
    return 0;
}
