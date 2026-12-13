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

# GPL v2. Lab only. Do not distribute resulting binaries.
import shutil
qa=Path(__file__).parent
shutil.copyfile(qa.parent/'wds'/'answers.h',src.with_name('answers.h'))
s=src.read_text(encoding="utf-8-sig")
s=s.replace('#include "Item.h"', '''#include "Item.h"
static bool labDirectory(CItem* item) { return item->IsType(IT_DIRECTORY); }
#include "answers.h"''',1)
inject('fclose(labOut);','lab222::queries(GetRootItem(),labOut);')
src.write_text(s,encoding="utf-8-sig")

dest=Path('standalone')
dest.mkdir()
for name in ['extract.cpp','seed.cpp']:
    shutil.copyfile(qa/name,dest/name)
for name in ['FileFind.h','BlockingQueue.h','FileFind.cpp']:
    s=src.with_name(name).read_text(encoding='utf-8-sig')
    assert 'any later version' in s
    if name=='FileFind.h':
        i=s.index('    using FILE_FULL_DIR_INFORMATION')
        j=s.index('    std::wstring m_Search;',i)
        s=s[:i]+"""    using FILE_FULL_DIR_INFORMATION = FILE_ID_EXTD_DIR_INFO;
    bool borrowed = false;
    bool ended = false;
    DWORD available = 0;
"""+s[j:]
        s=s.replace('    bool FindNextFile();',"""    void attach(HANDLE cursor) { m_Handle=cursor; borrowed=true; }
    FILE_ID_128 identity() const { return m_CurrentInfo->FileId; }
    ULONGLONG allocation() const { return m_CurrentInfo->AllocationSize.QuadPart; }
    bool complete() const { return ended; }
    bool FindNextFile();""")
    if name=='FileFind.cpp':
        s=s.replace('#include "Options.h"','').replace('#include "Tracer.h"', '#define VTRACE(...) ((void)0)\nstd::atomic<unsigned> labErrors{};')
        s=s.replace('if (m_Handle != nullptr) NtClose', 'if (!borrowed && m_Handle != nullptr) NtClose')
        s=s.replace('constexpr auto FileFullDirectoryInformation = 2;', 'constexpr auto FileFullDirectoryInformation = 60; // FileIdExtdDirectoryInformation')
        inject('success = (Status == 0);', """ended = DWORD(Status) == 0x80000006u;
        if (Status == 0) {
            if (IoStatusBlock.Information > BUFFER_SIZE) return false;
            available = DWORD(IoStatusBlock.Information);
        }""")
        inject('m_CurrentInfo = reinterpret_cast<FILE_FULL_DIR_INFORMATION*>(\n            &reinterpret_cast', 'available -= m_CurrentInfo->NextEntryOffset;')
        inject('ULONG nameLength =', """constexpr auto fixed = offsetof(FILE_ID_EXTD_DIR_INFO, FileName);
        static_assert(fixed == 88);
        if (available < fixed) return false;
        const auto len = m_CurrentInfo->FileNameLength, next = m_CurrentInfo->NextEntryOffset;
        if (!len || len > 510 || (len & 1) || len > available - fixed ||
            (next && (next % 8 || next < fixed + len || next > available - fixed))) return false;""")
        s=s.replace('if (m_Firstrun)\n', 'if (m_Firstrun && !borrowed)\n')
        assert 'm_Firstrun && !borrowed' in s
    if name=='BlockingQueue.h':
        # Synchronize the stop flag with Pop during worker teardown.
        s=s.replace('        m_Cancelled = true;', '        { std::lock_guard lock(m_Mutex); m_Cancelled = true; }')
    (dest/name).write_text('// Changed 2026-12-13 for the isolated NTFS experiment. See build.py.\n'+s,encoding='utf-8-sig')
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
add_executable(seed seed.cpp)
add_executable(extract extract.cpp FileFind.cpp)
target_compile_features(extract PRIVATE cxx_std_20)
target_compile_definitions(extract PRIVATE UNICODE _UNICODE _WIN32_WINNT=0x0A00)
target_compile_options(extract PRIVATE /utf-8)
''')
