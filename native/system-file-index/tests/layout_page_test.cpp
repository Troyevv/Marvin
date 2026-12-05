#include "../layout_page.h"
#include <iostream>

using marvin_index::layout::File;
using Page = std::vector<unsigned char>;

static void expect(bool yes) {
    if (!yes) throw std::runtime_error("layout test failed");
}

template<class T> void field(Page& page, std::size_t offset, T value) {
    expect(offset <= page.size() && sizeof(value) <= page.size() - offset);
    std::memcpy(page.data() + offset, &value, sizeof(value));
}
static void name(Page& page, unsigned at, unsigned next, unsigned flags,
                 std::uint64_t parent, const std::u16string& text) {
    field(page, at, next);
    field(page, at + 4, flags);
    field(page, at + 8, parent);
    field(page, at + 16, static_cast<unsigned>(text.size() * 2));
    std::memcpy(page.data() + at + 24, text.data(), text.size() * 2);
}
static void stream(Page& page, unsigned at, unsigned next, std::int64_t eof, const std::u16string& text) {
    field(page, at, 2u);
    field(page, at + 4, next);
    field(page, at + 24, eof);
    field(page, at + 44, static_cast<unsigned>(text.size() * 2));
    std::memcpy(page.data() + at + 48, text.data(), text.size() * 2);
}
static Page fixture() {
    Page data(368);
    field(data, 0, 2u);
    field(data, 4, 16u);
    field(data, 8, 1u);
    constexpr unsigned first = 16;
    field(data, first, 1u);
    field(data, first + 4, 312u);
    field(data, first + 16, UINT64_C(0x1000000000007));
    field(data, first + 24, 40u);
    field(data, first + 28, 160u);
    name(data, first + 40, 40, 1, 17, u"hello");
    name(data, first + 80, 40, 2, 17, u"HELLO~1");
    name(data, first + 120, 0, 3, 42, u"link");
    stream(data, first + 160, 64, 254, u"::$DATA");
    stream(data, first + 224, 0, 99999, u":hidden:$DATA");
    field(data, first + 312, 1u);
    field(data, first + 312 + 12, 0x10u);
    field(data, first + 312 + 16, UINT64_C(17));
    return data;
}
static std::vector<File> decode(const Page& b) {
    std::vector<File> files;
    marvin_index::layout::parse({b.data(), b.size()}, [&](File&& f) { files.push_back(std::move(f)); });
    return files;
}
static void malformed(unsigned at, unsigned value) {
    auto page = fixture();
    field(page, at, value);
    try { decode(page); } catch (const std::runtime_error&) { return; }
    throw std::runtime_error("accepted malformed layout at " + std::to_string(at));
}
int main() {
    try {
        auto files = decode(fixture());
        expect(files.size() == 2 && files[0].id == UINT64_C(0x1000000000007));
        expect(files[0].names.size() == 2 && files[0].names[0].name == u"hello");
        expect(files[0].names[1].parent == 42 && files[0].names[1].name == u"link");
        expect(files[0].size_hint == 254 && files[1].id == 17 && files[1].names.empty());
        auto utf16 = fixture();
        field(utf16, 16 + 40 + 24, char16_t{0xd800});
        expect(decode(utf16)[0].names.size() == 1); // other hard link still available
        field(utf16, 16 + 40 + 26, char16_t{0xdc00});
        expect(decode(utf16)[0].names.size() == 2);
        auto unnamed = fixture();
        field(unnamed, 16 + 160 + 44, 0u);
        expect(decode(unnamed)[0].size_hint == 254);
        malformed(0, 0xffffffffu);         // count
        malformed(4, 15);                  // page header overlap
        malformed(8, 0);                   // not NTFS single-instance format
        malformed(16, 42);                 // unknown file version
        malformed(16 + 4, 0);              // missing next file
        malformed(16 + 24, 312);           // name outside of its file
        malformed(16 + 40, 1);             // linked names overlap
        malformed(16 + 120 + 16, 513);     // invalid UTF-16 name byte count
        malformed(16 + 28, 0xffffffffu);   // integer offset overflow
        malformed(16 + 160, 42);           // unknown stream version
        malformed(16 + 224 + 44, 88);      // stream spans next file
        auto truncated = fixture();
        truncated.pop_back();
        try { decode(truncated); } catch (const std::runtime_error&) { return 0; }
        throw std::runtime_error("accepted truncated file header");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
