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
