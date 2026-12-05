#pragma once
#include <algorithm>

namespace marvin_index {
// One check per transfer. Directory certificates are indivisible: if any child
// no longer qualifies, only the independently reauthorized parent may be sent.
template<class Row, class ChildCheck, class FrameCheck, class Publish>
bool publish_current(Row& row, ChildCheck&& check_child, FrameCheck&& check_frame, Publish&& publish) {
    if (!std::all_of(row.children.begin(), row.children.end(), check_child)) {
        row.children.clear();
        row.journal_id = 0;
        row.journal_cut = 0;
    }
    if (!check_frame()) return true;
    return publish(row);
}
}
