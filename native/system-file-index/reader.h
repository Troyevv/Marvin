#pragma once
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <vector>

namespace marvin_index {
struct RootIdentity { std::uint64_t volume, file; };

struct ListingFile {
    std::wstring name;
    std::uint64_t file_id, logical, allocated;
    std::int64_t modified_ns, created_ns;
};

// These fields come from original-user handles. The private layout never leaves the reader.
struct Entry {
    std::wstring path;
    std::uint64_t file_id, logical;
    std::optional<std::uint64_t> allocated;
    bool directory;
    bool empty = false; // actual unfiltered directory listing reached EOF
    std::vector<ListingFile> children{};
    std::uint64_t journal_id = 0;
    std::int64_t journal_cut = 0;
};

struct ReaderStats {
    std::uint64_t select_ms = 0, verify_ms = 0, size_ms = 0;
    // Examined all candidates in this pass. A live volume is not an atomic snapshot.
    bool exhausted = false;
};

ReaderStats enumerate_layout(wchar_t drive_letter, RootIdentity approved_root, HANDLE original_token,
                             const std::vector<std::wstring>& denied_absolute,
                             const std::function<bool()>& cancelled,
                             const std::function<bool(const Entry&)>& emit);
}
