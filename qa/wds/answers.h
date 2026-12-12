// Isolated test harness. The combined WinDirStat program is subject to GPL-2.0-or-later.
// Fixture-only analytics shared by the reference and extracted reader.
// No index: keep 20 rows per query and discard them after serialization.
#pragma once
#include <algorithm>
#include <cstdlib>
#include <functional>
#include <string>
#include <vector>

namespace lab222 {
using U = unsigned long long;
inline long long tick() {
    LARGE_INTEGER value{};
    QueryPerformanceCounter(&value);
    return value.QuadPart;
}
inline U fingerprint(const std::wstring& path, bool folder, U bytes) {
    U h = folder ? 2 : 1;
    for (auto c : path) h = (h ^ c) * 1099511628211ULL;
    return (h ^ bytes) * 1099511628211ULL;
}
template<class T> U check(T* node, std::wstring prefix = {}) {
    U h = 0;
    for (auto child : node->GetChildren()) {
        auto path = prefix + child->GetName();
        bool dir = labDirectory(child);
        h += fingerprint(path, dir, dir ? 0 : child->GetSizeLogical());
        if (dir) h += check(child, path + L"\\");
    }
    return h;
}
using Row = std::pair<U, std::wstring>;
template<class T> void visit(T* node, const std::wstring& prefix, int kind, std::vector<Row>& best) {
    for (auto child : node->GetChildren()) {
        bool dir = labDirectory(child);
        auto name = child->GetName();
        if (kind == 0 || (kind == 1 && dir) || (kind == 2 && !dir && name.find(L".bin") != std::wstring::npos)) {
            U bytes = child->GetSizeLogical();
            if (best.size() < 20 || best.front().first <= bytes) {
                best.emplace_back(bytes, prefix + name);
                std::push_heap(best.begin(), best.end(), std::greater<Row>{});
                if (best.size() > 20) {
                    std::pop_heap(best.begin(), best.end(), std::greater<Row>{});
                    best.pop_back();
                }
            }
        }
        if (dir && kind != 0) visit(child, prefix + name + L"\\", kind, best);
    }
}
template<class T> void queries(T* root, FILE* out) {
    for (int kind = 0; kind < 3; ++kind) {
        std::vector<long long> times;
        U sum = 0, length = 0;
        long long first = 0;
        auto begin = tick();
        for (int round = 0; round < 21; ++round) {
            auto start = tick();
            std::vector<Row> best;
            best.reserve(21);
            visit(root, L"", kind, best);
            std::sort_heap(best.begin(), best.end(), std::greater<Row>{});
            if (best.size() != (kind == 0 ? 4 : 20)) std::abort();
            // Fixture names use only letters, digits and dots. JSON rows stay private.
            std::wstring payload = L"[" + std::to_wstring(root->GetSizeLogical());
            sum = 0;
            for (const auto& row : best) {
                payload += L",[\"";
                for (auto c : row.second) {
                    if (c == L'\\') payload += L'\\';
                    payload += c;
                }
                payload += L"\"," + std::to_wstring(row.first) + L"]";
                sum += row.first;
            }
            payload += L"]";
            length = payload.size();
            times.push_back(tick()-start);
            if (!round) first = times.back();
        }
        auto end = tick();
        std::sort(times.begin(), times.end());
        fprintf(out, "%lld %lld %lld %llu %llu %lld %lld\n", first, times[10], times[19], sum, length, begin, end);
    }
    fprintf(out, "%llu\n", check(root));
}
}
