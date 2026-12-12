"""Record only boundary timings and counts in an ephemeral WinDirStat checkout."""
from pathlib import Path

src = Path("reference/windirstat/DirStatDoc.cpp")
s = src.read_text(encoding="utf-8-sig")
def inject(marker, code):
    global s
    assert s.count(marker) == 1, marker
    s = s.replace(marker, code + "\n        " + marker)

inject("// Create subordinate threads if there is work to do", """
        LARGE_INTEGER labFreq, labBegin, labEnd, labReady;
        QueryPerformanceFrequency(&labFreq);
        QueryPerformanceCounter(&labBegin);""")
inject("// Restore unknown and freespace items", "QueryPerformanceCounter(&labEnd);")
inject("// Invoke a UI thread to do updates", """
        QueryPerformanceCounter(&labReady);
        FILE* labOut = nullptr;
        if (_wfopen_s(&labOut, L"wds.txt", L"w") == 0) {
            fprintf(labOut, "%lld %lld %lld %lld %lu %lu %llu %llu\\n",
                labFreq.QuadPart, labBegin.QuadPart, labEnd.QuadPart, labReady.QuadPart,
                GetRootItem()->GetFilesCount(), GetRootItem()->GetFoldersCount(),
                GetRootItem()->GetSizeLogical(), GetRootItem()->GetSizePhysical());
            fclose(labOut);
        }
        ExitProcess(0);""")
src.write_text(s,encoding="utf-8-sig")
# Scanner call sites, excluding UI and unrelated process activity.
finder = src.with_name('FileFind.cpp')
s = finder.read_text(encoding='utf-8-sig')
s = s.replace('FileFindEnhanced::~FileFindEnhanced()', 'volatile LONG64 labCalls[5]{};\nFileFindEnhanced::~FileFindEnhanced()')
for i,marker in enumerate(['if (const NTSTATUS status = NtOpenFile', 'const NTSTATUS Status = NtQueryDirectoryFile', 'DWORD lowPart = GetCompressedFileSize', 'm_CurrentInfo->FileAttributes = GetFileAttributes', 'if (m_Handle != nullptr) NtClose']):
    inject(marker, f'InterlockedIncrement64(&labCalls[{i}]);')
finder.write_text(s,encoding='utf-8-sig')
s = src.read_text(encoding='utf-8-sig')
inject('LARGE_INTEGER labFreq,', '''
        extern volatile LONG64 labCalls[5];
        FILETIME created{}, exitTime{}, kernel0{}, user0{}, kernel1{}, user1{};
        auto ft = [](FILETIME t) { return (static_cast<ULONGLONG>(t.dwHighDateTime) << 32) | t.dwLowDateTime; };
        GetProcessTimes(GetCurrentProcess(), &created, &exitTime, &kernel0, &user0);
        for (auto& v : labCalls) v = 0;
''')
inject('fclose(labOut);', '''
            GetProcessTimes(GetCurrentProcess(), &created, &exitTime, &kernel1, &user1);
            fprintf(labOut, "%llu %lld %lld %lld %lld %lld\\n",
                ft(kernel1)+ft(user1)-ft(kernel0)-ft(user0), labCalls[0],labCalls[1],labCalls[2],labCalls[3],labCalls[4]);
''')
src.write_text(s,encoding='utf-8-sig')
