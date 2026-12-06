#pragma once
#include <windows.h>
#include <cstdint>
extern "C" {
__declspec(dllexport) unsigned marvin_scan_abi() noexcept;
__declspec(dllexport) DWORD marvin_scan_open(const wchar_t* root, const wchar_t* guid,
    std::uint64_t volume, std::uint64_t id_low, std::uint64_t id_high,
    const wchar_t* const* deny, unsigned deny_count, unsigned workers, void** out) noexcept;
__declspec(dllexport) DWORD marvin_scan_submit(void* handle, std::uint64_t job, const wchar_t* relative,
    std::uint64_t id_low, std::uint64_t id_high) noexcept;
__declspec(dllexport) DWORD marvin_scan_poll(void* handle, void* destination, unsigned capacity,
    unsigned timeout_ms, unsigned* length) noexcept;
__declspec(dllexport) void marvin_scan_cancel(void* handle) noexcept;
__declspec(dllexport) void marvin_scan_close(void* handle) noexcept;
}
