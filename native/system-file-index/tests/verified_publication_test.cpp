#include "../verified_publication.h"
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
struct Row {
    bool directory = false;
    bool empty = false;
    std::vector<int> children;
    unsigned journal_id = 0;
    unsigned journal_cut = 0;
};

void require(bool value, const char* message) {
    if (!value) throw std::runtime_error(message);
}

void check_each_frame(bool directory) {
    Row first, second;
    first.directory = second.directory = directory;
    bool allowed = true;
    unsigned frames_checked = 0, published = 0;
    auto check = [&] { ++frames_checked; return allowed; };
    auto unused_child = [](int) -> bool { throw std::runtime_error("Unexpected listing"); };
    auto consume = [&](const Row&) { ++published; return true; };
    require(marvin_index::publish_current(first, unused_child, check, consume), "Allowed frame stopped");
    allowed = false;
    require(marvin_index::publish_current(second, unused_child, check, consume), "Denied frame stopped stream");
    require(frames_checked == 2 && published == 1, "Each sibling needs its own current permission");
}

void check_listing(bool child_allowed, bool frame_allowed) {
    Row directory{true, false, {1, 2}, 19, 51};
    unsigned frames_checked = 0, published = 0;
    auto check_child = [&](int child) { return child != 2 || child_allowed; };
    auto check_frame = [&] { ++frames_checked; return frame_allowed; };
    auto consume = [&](const Row& row) {
        ++published;
        require(row.directory && !row.empty, "Listing validation changed the directory kind");
        if (child_allowed) {
            require(row.children == std::vector<int>{1, 2} && row.journal_id == 19 && row.journal_cut == 51,
                    "Intact verified listing lost its journal boundary");
        } else {
            require(row.children.empty() && !row.journal_id && !row.journal_cut,
                    "Incomplete listing retained a child or journal boundary");
        }
        return true;
    };
    require(marvin_index::publish_current(directory, check_child, check_frame, consume), "Frame stopped stream");
    require(frames_checked == 1 && published == (frame_allowed ? 1u : 0u),
            "Frame publication must independently check the directory");
}
} // namespace

int main() {
    try {
        check_each_frame(false);
        check_each_frame(true);
        for (bool child_allowed : {false, true})
            for (bool frame_allowed : {false, true})
                check_listing(child_allowed, frame_allowed);
        Row ordinary;
        require(!marvin_index::publish_current(ordinary, [](int) { return true; }, [] { return true; },
                                               [](const Row&) { return false; }),
                "Consumer cancellation did not stop publication");
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
