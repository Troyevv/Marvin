#include "../small_listing.h"
#include <iostream>

using namespace marvin_index::listing;
using Page = std::vector<unsigned char>;
constexpr std::int64_t epoch = 116444736000000000LL;
void expect(bool ok) { if (!ok) throw std::runtime_error("small NTFS directory test failed"); }
template<class T> void put(Page& data, std::size_t pos, T value) {
    expect(pos + sizeof(value) <= data.size());
    std::memcpy(data.data() + pos, &value, sizeof(value));
}
Page row(std::u16string name, std::uint64_t id = 87, std::uint32_t attrs = 0x20) {
    Page data((88 + 2 * name.size() + 7) / 8 * 8);
    put(data, 8, epoch - INT64_C(12345));
    put(data, 24, epoch + INT64_C(13579));
    put(data, 32, epoch);
    put(data, 40, INT64_C(120));
    put(data, 48, INT64_C(4096));
    put(data, 56, attrs);
    put(data, 60, static_cast<std::uint32_t>(name.size() * 2));
    put(data, 72, id);
    std::memcpy(data.data() + 88, name.data(), name.size() * 2);
    return data;
}
bool decode(const Page& data, std::vector<Observed>& found, std::size_t& wire) {
    return append_page({data.data(), data.size()}, found, wire);
}
void rejected(Page data) {
    std::vector<Observed> found;
    std::size_t wire = 64;
    expect(!decode(data, found, wire));
}
int main() {
    try {
        auto file = row(u"\u043e\u0442\u0447\u0451\u0442.txt");
        auto page = row(u".", 3, 0x10);
        put(page, 0, static_cast<std::uint32_t>(page.size()));
        page.insert(page.end(), file.begin(), file.end());
        std::vector<Observed> found;
        std::size_t wire = 64;
        expect(decode(page, found, wire));
        expect(found.size() == 1 && found.front().id == 87 && found.front().name == u"\u043e\u0442\u0447\u0451\u0442.txt");
        expect(found.front().logical == 120 && found.front().allocated == 4096);
        expect(unix_ns(found.front().created) == -1234500 && unix_ns(found.front().modified) == 1357900);
        for (auto attr : {0x10, 0x02, 0x04, 0x200, 0x400, 0x800, 0x1000, 0x80000})
            rejected(row(u"special", 12, attr));
        rejected(row(u"invalid-id", 0));
        rejected(row(std::u16string(1, char16_t{0xd800})));
        for (unsigned field : {64, 68, 80}) {
            auto invalid = file;
            put(invalid, field, 1u);
            rejected(invalid);
        }
        auto overlap = page;
        put(overlap, 0, 8u);
        rejected(overlap);
        auto out_of_range = file;
        put(out_of_range, 24, INT64_MAX);
        rejected(out_of_range);
        put(out_of_range, 24, INT64_MIN);
        rejected(out_of_range);
        auto negative = file;
        put(negative, 48, INT64_C(-1));
        rejected(negative);
        while (found.size() < maximum_files) expect(decode(file, found, wire));
        expect(!decode(file, found, wire));
        found.clear();
        wire = maximum_frame - 2;
        expect(!decode(file, found, wire));
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
