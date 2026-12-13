// One-off fixture generator, never part of the read-only component.
#include <windows.h>
#include <thread>
#include <vector>
#include <string>
#include <cstdio>
static void fail() { std::fprintf(stderr,"fixture error %lu\n",GetLastError()); ExitProcess(4); }
int wmain(int argc,wchar_t** argv) {
    if (argc!=3 || wcslen(argv[1])!=16 || wcscmp(argv[1]+1,L":\\permitted\\lab")) return 2;
    wchar_t drive[]={argv[1][0],L':',L'\\',0}, label[64]{}, fs[32]{};
    if (!GetVolumeInformationW(drive,label,64,nullptr,nullptr,nullptr,fs,32) ||
        wcscmp(label,L"Marvin analysis QA") || wcscmp(fs,L"NTFS")) return 3;
    int groups=_wtoi(argv[2]);
    if ((groups!=256 && groups!=512) || !CreateDirectoryW(argv[1],nullptr)) return 5;
    std::vector<std::thread> workers;
    for (int i=0;i<6;i++) workers.emplace_back([=]{
        for(int g=i;g<groups;g+=6){
            auto prefix=std::wstring(argv[1])+L"\\g"+std::to_wstring(g);
            if(!CreateDirectoryW(prefix.c_str(),nullptr)) fail();
            for(int d=0;d<256;d++){
                auto dir=prefix+L"\\dir"+std::to_wstring(d);
                if(!CreateDirectoryW(dir.c_str(),nullptr)) fail();
                for(DWORD f=0;f<16;f++){
                    auto path=dir+L"\\item-"+std::to_wstring(f)+L".bin";
                    HANDLE h=CreateFileW(path.c_str(),GENERIC_WRITE,0,nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);
                    if(h==INVALID_HANDLE_VALUE) fail();
                    char buf[32]{};
                    DWORD n=0;
                    if(!WriteFile(h,buf,17+f,&n,nullptr) || n!=17+f || !CloseHandle(h)) fail();
                }
            }
        }
    });
    for(auto& t:workers) t.join();
}
