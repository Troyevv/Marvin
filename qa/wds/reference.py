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

# GPL-2.0-or-later. Lab only. Do not distribute resulting binaries.
import shutil
qa=Path(__file__).parent
shutil.copyfile(qa/'answers.h',src.with_name('answers.h'))
s=src.read_text(encoding="utf-8-sig")
s=s.replace('#include "Item.h"', '''#include "Item.h"
static bool labDirectory(CItem* item) { return item->IsType(IT_DIRECTORY); }
#include "answers.h"''',1)
inject('fclose(labOut);','lab222::queries(GetRootItem(),labOut);')
src.write_text(s,encoding="utf-8-sig")

dest=Path('standalone')
dest.mkdir()
for name in ['answers.h','extract.cpp']:
    shutil.copyfile(qa/name,dest/name)
for name in ['FileFind.h','BlockingQueue.h','FileFind.cpp']:
    s=src.with_name(name).read_text(encoding='utf-8-sig')
    assert 'any later version' in s
    if name=='FileFind.cpp':
        s=s.replace('#include "Options.h"','').replace('#include "Tracer.h"', '#define VTRACE(...) ((void)0)\nstd::atomic<unsigned> labErrors{};')
        inject('success = (Status == 0);','if (Status != 0 && DWORD(Status) != 0x80000006u) ++labErrors;')
    if name=='BlockingQueue.h':
        # Synchronize the stop flag with Pop during worker teardown.
        s=s.replace('        m_Cancelled = true;', '        { std::lock_guard lock(m_Mutex); m_Cancelled = true; }')
    (dest/name).write_text(s,encoding='utf-8-sig')
(dest/'stdafx.h').write_text('''#pragma once
#define NOMINMAX
#include <windows.h>
#include <winternl.h>
#include <string>
#include <vector>
#include <thread>
#include <atomic>
#include <algorithm>
#include <ranges>
''')
(dest/'CMakeLists.txt').write_text('''cmake_minimum_required(VERSION 3.20)
project(sealed LANGUAGES CXX)
add_executable(extract extract.cpp FileFind.cpp)
target_compile_features(extract PRIVATE cxx_std_20)
target_compile_definitions(extract PRIVATE UNICODE _UNICODE)
target_compile_options(extract PRIVATE /utf-8)
''')
