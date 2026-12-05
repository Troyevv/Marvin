#pragma once
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <utility>
#include <string>
#include <vector>

namespace marvin_index::layout {
struct Name { std::uint64_t parent; std::u16string name; };
struct File { std::uint64_t id; std::uint32_t attributes; std::uint64_t size_hint; std::vector<Name> names; };

inline bool valid_utf16(const std::u16string& s) {
    for (std::size_t i = 0; i < s.size(); ++i) {
        if (s[i] >= 0xdc00 && s[i] <= 0xdfff) return false;
        if (s[i] < 0xd800 || s[i] > 0xdbff) continue;
        if (++i == s.size() || s[i] < 0xdc00 || s[i] > 0xdfff) return false;
    }
    return true;
}

inline void require(bool condition) {
    if (!condition) throw std::runtime_error("invalid_file_layout");
}

struct Bytes {
    const unsigned char* data;
    std::size_t length;
    template<class T> T read(std::size_t pos) const {
        require(pos <= length && sizeof(T) <= length - pos);
        T value{};
        std::memcpy(&value, data + pos, sizeof(value));
        return value;
    }
    Bytes rest(std::uint32_t offset, std::size_t minimum) const {
        require(offset >= minimum && offset <= length);
        return {data + offset, length - offset};
    }
    std::u16string text(std::size_t pos, std::uint32_t bytes) const {
        require(bytes % 2 == 0 && pos <= length && bytes <= length - pos);
        std::u16string value(bytes / 2, u'\0');
        if (bytes) std::memcpy(value.data(), data + pos, bytes);
        return value;
    }
};

// Windows SDK winioctl.h, FILE_LAYOUT_ENTRY V1, STREAM_LAYOUT_ENTRY V2.
// Fields are copied to avoid dependence on alignment. Offsets are record-relative.
template<class Accept>
void parse(Bytes page, Accept accept) {
    require(page.length >= 16);
    const auto count = page.read<std::uint32_t>(0);
    const auto first = page.read<std::uint32_t>(4);
    require(count > 0 && count <= page.length / 40 && (page.read<std::uint32_t>(8) & 1));
    Bytes record = page.rest(first, 16);
    for (std::uint32_t n = 0; n < count; ++n) {
        require(record.length >= 40 && record.read<std::uint32_t>(0) == 1);
        const auto step = record.read<std::uint32_t>(4);
        require((step != 0) == (n + 1 != count));
        if (step) require(step >= 40 && step <= record.length);
        Bytes file = {record.data, step ? step : record.length};
        File item{file.read<std::uint64_t>(16), file.read<std::uint32_t>(12), 0, {}};
        const auto first_name = file.read<std::uint32_t>(24);
        if (first_name) {
            Bytes name = file.rest(first_name, 40);
            for (;;) {
                const auto next = name.read<std::uint32_t>(0);
                const auto flags = name.read<std::uint32_t>(4);
                const auto bytes = name.read<std::uint32_t>(16);
                require(bytes > 0 && bytes <= 510 && (bytes % 2 == 0));
                // The DOS-only spelling is not a second hard link.
                if ((flags & 3) != 2) {
                    auto spelling = name.text(24, bytes);
                    if (valid_utf16(spelling))
                        item.names.push_back({name.read<std::uint64_t>(8), std::move(spelling)});
                } else {
                    require(name.length >= 24 && bytes <= name.length - 24);
                }
                if (!next) break;
                name = name.rest(next, 24 + bytes);
            }
        }
        const auto first_stream = file.read<std::uint32_t>(28);
        if (first_stream) {
            Bytes stream = file.rest(first_stream, 40);
            for (;;) {
                require(stream.length >= 48 && stream.read<std::uint32_t>(0) == 2);
                const auto next = stream.read<std::uint32_t>(4);
                const auto bytes = stream.read<std::uint32_t>(44);
                require(bytes % 2 == 0 && bytes <= stream.length - 48);
                // Sizes in this buffer only prioritize work. Never publish them.
                const bool unnamed_data = !bytes || (bytes == 14 && stream.text(48, bytes) == u"::$DATA");
                if (unnamed_data && !(item.attributes & 0x10)) {
                    const auto eof = stream.read<std::int64_t>(24);
                    if (eof > 0) item.size_hint = std::max(item.size_hint, static_cast<std::uint64_t>(eof));
                }
                if (!next) break;
                stream = stream.rest(next, 48 + bytes);
            }
        }
        accept(std::move(item));
        if (step) record = record.rest(step, 40);
    }
}
}
