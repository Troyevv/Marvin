// Isolated console program built with WinDirStat sources under GPL v2.
// Synthetic lab only. No arbitrary input path, network, or mutating commands.
#include "FileFind.h"
#include "BlockingQueue.h"
#include <cstdio>
#include <new>
#include <climits>
#include <memory>
#include <cstring>
#include <cstddef>
#include <io.h>
#include <fcntl.h>

using U = unsigned long long;
using Id = FILE_ID_128;
static int cmp(const Id& a,const Id& b) { return std::memcmp(&a,&b,sizeof(Id)); }
static std::string hex(const void* ptr,size_t size) {
    auto p=static_cast<const unsigned char*>(ptr);
    const char* digits="0123456789abcdef";
    std::string result;
    for (size_t i=0;i<size;i++) {
        result.push_back(digits[p[i]>>4]);
        result.push_back(digits[p[i]&15]);
    }
    return result;
}
static std::string idstr(const Id& id) { return hex(&id,sizeof(id)); }
static U tick() {
    LARGE_INTEGER t{};
    QueryPerformanceCounter(&t);
    return t.QuadPart;
}
static U volume;
static std::atomic<U> denied{},reparse{},policy{},changed{},errors{},opens{};
extern volatile LONG64 labCalls[5];
struct Pin {
    HANDLE handle=INVALID_HANDLE_VALUE;
    std::shared_ptr<Pin> parent;
    ~Pin() { if (handle!=INVALID_HANDLE_VALUE) CloseHandle(handle); }
};
struct Node {
    Node* parent=nullptr;
    Id id{};
    std::wstring name;
    bool directory=true, hidden=false;
    U size=0, bytes=0, files=0, dirs=0;
    std::vector<std::unique_ptr<Node>> children;
    std::wstring path() const {
        return !parent || !parent->parent ? name : parent->path()+L"\\"+name;
    }
};
struct Task { Node* node; std::shared_ptr<Pin> parent; unsigned depth; };
static bool equal(const std::wstring& n,const wchar_t* pattern) {
    return CompareStringOrdinal(n.data(),int(n.size()),pattern,-1,TRUE)==CSTR_EQUAL;
}
static bool valid(const std::wstring& n) {
    if (n.empty() || n.size()>255 || n.back()==L'.' || n.back()==L' ') return false;
    for (auto c:n) if (c<32 || wcschr(L"<>:\"/\\|?*",c)) return false;
    return true;
}
static bool checked(HANDLE h, Id& id) {
    FILE_ATTRIBUTE_TAG_INFO attributes{};
    FILE_ID_INFO info{};
    if (!GetFileInformationByHandleEx(h,FileAttributeTagInfo,&attributes,sizeof(attributes)) ||
        !(attributes.FileAttributes & FILE_ATTRIBUTE_DIRECTORY) ||
        (attributes.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) ||
        !GetFileInformationByHandleEx(h,FileIdInfo,&info,sizeof(info)) ||
        !cmp(info.FileId,Id{})) return false;
    id=info.FileId;
    return info.VolumeSerialNumber==volume;
}
static std::shared_ptr<Pin> enter(const Task& task) {
    auto& n=*task.node;
    auto result=std::make_shared<Pin>();
    result->parent=task.parent;
    UNICODE_STRING component{};
    component.Length=component.MaximumLength=USHORT(n.name.size()*sizeof(wchar_t));
    component.Buffer=n.name.data();
    OBJECT_ATTRIBUTES oa{};
    InitializeObjectAttributes(&oa,&component,0,task.parent->handle,nullptr);
    HANDLE h=nullptr;
    IO_STATUS_BLOCK io{};
    ++opens;
    auto rc=NtOpenFile(&h,FILE_LIST_DIRECTORY|FILE_READ_ATTRIBUTES|SYNCHRONIZE,&oa,&io,
        FILE_SHARE_READ|FILE_SHARE_WRITE,FILE_DIRECTORY_FILE|FILE_SYNCHRONOUS_IO_NONALERT|FILE_FLAG_OPEN_REPARSE_POINT);
    if (rc!=0) {
        if (DWORD(rc)==0xc0000022 || DWORD(rc)==0xc0000043) ++denied;
        else if (DWORD(rc)==0xc0000034 || DWORD(rc)==0xc000003a) ++changed;
        else ++errors;
        return {};
    }
    result->handle=h;
    Id live{};
    if (!checked(h,live) || cmp(live,n.id)) { ++changed; return {}; }
    return result;
}
static BlockingQueue<Task> jobs;
// Only the bounded synthetic policy manifest is accepted on this test channel.
static std::vector<Id> excluded;
static char fixture='0';
static bool excludedId(const Id& value) {
    return std::binary_search(excluded.begin(),excluded.end(),value,
        [](const Id& a,const Id& b){return cmp(a,b)<0;});
}
static void consume(Task task) {
    Node& dir=*task.node;
    auto handle=dir.parent ? enter(task) : task.parent;
    if (!handle) { dir.hidden=true; return; }
    FileFindEnhanced reader;
    reader.attach(handle->handle);
    bool core=false, settings=false;
    while (reader.FindNextFile()) {
        if (reader.IsDots()) continue;
        // Force a real NT failure on the next refill, after a successful page.
        if ((fixture=='3' && dir.parent && dir.name==L"fault") ||
            (fixture=='4' && !dir.parent)) reader.attach(INVALID_HANDLE_VALUE);
        auto name=reader.GetFileName();
        core |= equal(name,L"core.sqlite");
        settings |= equal(name,L"settings.json") || equal(name,L"instance.json") || equal(name,L"system.sqlite");
        // This fixture's sole explicit private root under the selected scope.
        if (!valid(name) || (!dir.parent && equal(name,L"policy"))) { ++policy; continue; }
        if (reader.GetAttributes() & FILE_ATTRIBUTE_REPARSE_POINT) { ++reparse; continue; }
        if (!cmp(reader.identity(),Id{}) || task.depth>=128) { ++errors; continue; }
        if (!excluded.empty() && excludedId(reader.identity())) { ++policy; continue; }
        auto node=std::make_unique<Node>();
        node->id=reader.identity(); node->parent=&dir;
        node->name=std::move(name);
        node->directory=reader.IsDirectory();
        if (!node->directory) {
            node->size=reader.GetFileSizeLogical();
            node->bytes=reader.allocation();
            if (node->size>LLONG_MAX || node->bytes>LLONG_MAX) { ++errors; continue; }
        }
        dir.children.push_back(std::move(node));
    }
    // No child is scheduled or published before true EOF and the marker test.
    if (!reader.complete() || (core && settings)) {
        if (!reader.complete()) ++errors; else ++policy;
        dir.hidden=true;
        dir.children.clear();
        return;
    }
    if ((fixture=='1' && !dir.parent) ||
        (fixture=='2' && dir.parent && !dir.parent->parent && dir.name==L"phase")) {
        puts("PAUSED"); fflush(stdout);
        if (getchar()!='+') std::abort();
    }
    for (auto& n:dir.children) if (n->directory) jobs.Push({n.get(),handle,task.depth+1});
}
static void add(U& total,U value) {
    if (total>ULLONG_MAX-value) std::abort();
    total+=value;
}
static void finish(Node& n,std::vector<Node*>& identities) {
    std::erase_if(n.children,[](auto& item){ return item->hidden; });
    for (auto& child:n.children) {
        if (child->directory) {
            finish(*child,identities);
            n.dirs+=1+child->dirs;
            n.files+=child->files;
        } else { identities.push_back(child.get()); ++n.files; }
        add(n.size,child->size); add(n.bytes,child->bytes);
    }
}
static std::pair<U,U> aggregate(Node& root) {
    std::vector<Node*> sorted;
    finish(root,sorted);
    std::sort(sorted.begin(), sorted.end(),[](auto a,auto b){return cmp(a->id,b->id)<0;});
    U unique=0,aliases=0;
    Node* last=nullptr;
    for (auto file:sorted) {
        if (last && !cmp(file->id,last->id)) {
            ++aliases;
            if (last->size!=file->size || last->bytes!=file->bytes) ++changed;
        } else add(unique,file->bytes);
        last=file;
    }
    return {unique,aliases};
}
static U proof(Node& node,bool ids) {
    U sum=0;
    for (auto& child:node.children) {
        U h=child->directory?2:1;
        for (auto c:child->path()) h=(h^c)*1099511628211ULL;
        if (ids) for (auto c:child->id.Identifier) h=(h^c)*1099511628211ULL;
        sum+=(h^(child->directory?0:child->size))*1099511628211ULL;
        if (child->directory) sum+=proof(*child,ids);
    }
    return sum;
}
using Best=std::vector<Node*>;
static void top(Node& dir,char kind,Best& best) {
    auto greater=[](Node* a,Node* b){return a->size>b->size;};
    for (auto& child:dir.children) {
        if (kind=='C' || (kind=='D' && child->directory) || (kind=='F' && !child->directory)) {
            if (best.size()<20 || child->size>best.front()->size) {
                best.push_back(child.get());
                std::push_heap(best.begin(),best.end(),greater);
                if (best.size()>20) {
                    std::pop_heap(best.begin(),best.end(),greater);
                    best.pop_back();
                }
            }
        }
        if (kind!='C' && child->directory) top(*child,kind,best);
    }
}
static std::string chain(const Node& n) {
    return n.parent && n.parent->parent ? chain(*n.parent)+","+idstr(n.id) : idstr(n.id);
}
static void rows(Node& root,char kind) {
    Best best;
    top(root,kind,best);
    std::sort(best.begin(),best.end(),[](auto a,auto b){return a->size>b->size;});
    printf("ROWS %zu %llu\n",best.size(),root.size);
    for (auto n:best) {
        auto path=n->path();
        printf("%c %llu %s %s\n",n->directory?'D':'F',n->size,
               hex(path.data(),path.size()*2).c_str(),chain(*n).c_str());
    }
    fflush(stdout);
}

static bool ordinary() {
    HANDLE token=nullptr;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY,&token)) return false;
    TOKEN_ELEVATION elevated{};
    DWORD size=0;
    bool ok=GetTokenInformation(token,TokenElevation,&elevated,sizeof(elevated),&size)!=0;
    CloseHandle(token);
    return ok && !elevated.TokenIsElevated;
}
static bool line(std::string& dst) {
    dst.clear();
    for (int i=0;i<128;i++) {
        int c=getchar();
        if (c=='\n') return true;
        if (c<32 || c>126) break;
        dst+=char(c);
    }
    return false;
}
int wmain(int argc,wchar_t** argv) {
    if (argc!=2 || wcslen(argv[1])!=16 || wcscmp(argv[1]+1,L":\\permitted\\lab") || !ordinary()) return 2;
    wchar_t drive[]={argv[1][0],L':',L'\\',0}, label[64]{}, fs[32]{};
    if (!GetVolumeInformationW(drive,label,64,nullptr,nullptr,nullptr,fs,32) ||
        wcscmp(label,L"Marvin analysis QA") || wcscmp(fs,L"NTFS")) return 3;
    for (auto stream:{STD_INPUT_HANDLE,STD_OUTPUT_HANDLE}) {
        if (GetFileType(GetStdHandle(stream))!=FILE_TYPE_PIPE) return 4;
    }
    _setmode(_fileno(stdin),_O_BINARY);
    _setmode(_fileno(stdout),_O_BINARY);
    std::string msg;
    if (!line(msg) || msg.size()<68) return 5;
    auto sid=msg.substr(0,32);
    if (sid.find_first_not_of("0123456789abcdef")!=std::string::npos) return 5;
    volume=_strtoui64(msg.c_str()+33,nullptr,10);
    fixture=msg.back();
    if (fixture<'0' || fixture>'4') return 5;
    // No unwinding, allocator use or DLL detach under multi-threaded exhaustion.
    std::set_new_handler([]{ TerminateProcess(GetCurrentProcess(),71); std::abort(); });
    Node root;
    U start=tick();
    auto anchor=std::make_shared<Pin>();
    anchor->handle=CreateFileW(argv[1],FILE_LIST_DIRECTORY|FILE_READ_ATTRIBUTES,3,nullptr,OPEN_EXISTING,
                              FILE_FLAG_BACKUP_SEMANTICS|FILE_FLAG_OPEN_REPARSE_POINT,nullptr);
    if (!volume || !checked(anchor->handle,root.id) ||
        msg!=sid+" "+std::to_string(volume)+" "+idstr(root.id)+" "+fixture) return 6;
    for (;;) {
        if (!line(msg)) return 5;
        if (msg=="END") break;
        if (excluded.size()>=64 || msg.size()!=32 ||
            msg.find_first_not_of("0123456789abcdef")!=std::string::npos) return 5;
        Id id{};
        for(int i=0;i<16;++i)
            id.Identifier[i]=BYTE(strtoul(msg.substr(i*2,2).c_str(),nullptr,16));
        if (!cmp(id,Id{})) return 5;
        excluded.push_back(id);
    }
    std::sort(excluded.begin(),excluded.end(),[](const Id& a,const Id& b){return cmp(a,b)<0;});
    jobs.Push({&root,anchor,0});
    jobs.StartThreads(4,[]{
        for (;;) {
            auto task=jobs.Pop();
            try { consume(std::move(task)); } catch (...) { std::abort(); }
        }
    });
    jobs.WaitForCompletion();
    U end=tick();
    jobs.CancelExecution();
    anchor.reset();
    if (root.hidden) return 7;
    auto [unique,aliases]=aggregate(root);
    U ready=tick();
    printf("READY %s",sid.c_str());
    for (U v:{root.files,root.dirs,root.size,root.bytes,unique,aliases,denied.load(),
              reparse.load(),policy.load(),changed.load(),errors.load(),opens.load()+1,
              U(labCalls[1]),start,end,ready}) printf(" %llu",v);
    puts(""); fflush(stdout);
    while (line(msg)) {
        if (msg.size()!=34 || msg.substr(0,33)!=sid+" ") return 8;
        switch(msg.back()) {
            case 'X': return 0;
            case 'V': printf("%llu %llu\n",proof(root,false),proof(root,true)); fflush(stdout); break;
            case 'C': case 'D': case 'F': rows(root,msg.back()); break;
            default: return 9;
        }
    }
    return 0;
}
