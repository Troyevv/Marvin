#pragma once
#include "layout_page.h"
#include <limits>
#include <optional>

namespace marvin_index::listing {
constexpr std::size_t maximum_files = 64;
constexpr std::size_t maximum_frame = 65536;
// READONLY, ARCHIVE, NORMAL, NOT_CONTENT_INDEXED are ordinary NTFS metadata.
constexpr std::uint32_t ordinary_attributes = 0x01 | 0x20 | 0x80 | 0x2000;
struct Observed {
    std::u16string name;
    std::uint64_t id;
    std::int64_t logical, allocated, modified, created;
};
inline std::optional<std::int64_t> unix_ns(std::int64_t ticks) {
    constexpr std::int64_t epoch = 116444736000000000LL;
    if (ticks < epoch + std::numeric_limits<std::int64_t>::min() / 100 ||
        ticks > epoch + std::numeric_limits<std::int64_t>::max() / 100) return std::nullopt;
    return (ticks - epoch) * 100;
}

// FILE_ID_EXTD_DIR_INFO, fixed prefix and UTF-16 name. Reject the entire
// certificate if any entry has semantics outside the portable regular-file case.
inline bool append_page(layout::Bytes page, std::vector<Observed>& rows, std::size_t& wire_bytes) {
    constexpr std::size_t prefix = 88;
    for (;;) {
        if (page.length < prefix) return false;
        auto next = page.read<std::uint32_t>(0), length = page.read<std::uint32_t>(60);
        if (!length || length % 2 || length > 510 || length > page.length - prefix) return false;
        if (next && (next % 8 || next < prefix + length || next > page.length - prefix)) return false;
        auto name = page.text(prefix, length);
        if (name != u"." && name != u"..") {
            auto attrs = page.read<std::uint32_t>(56);
            if (!attrs || (attrs & ~ordinary_attributes) || page.read<std::uint32_t>(64) ||
                page.read<std::uint32_t>(68) || page.read<std::uint64_t>(80) ||
                !layout::valid_utf16(name) || rows.size() == maximum_files) return false;
            Observed row{std::move(name), page.read<std::uint64_t>(72), page.read<std::int64_t>(40),
                         page.read<std::int64_t>(48), page.read<std::int64_t>(24),
                         page.read<std::int64_t>(8)};
            if (!row.id || row.logical < 0 || row.allocated < 0 || !unix_ns(row.modified) ||
                !unix_ns(row.created) || wire_bytes > maximum_frame - (43 + length)) return false;
            wire_bytes += 43 + length;
            rows.push_back(std::move(row));
        }
        if (!next) return true;
        page = page.rest(next, prefix);
    }
}
}
