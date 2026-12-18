#pragma once

#include "capability.hpp"
#include "profile.hpp"
#include "selector.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace turbo {
// Input for the smart configuration planner. Detection values live in
// SelectionInput::capabilities; this structure only carries the workload and
// any manual override chosen in the dashboard.
struct SmartRequest {
    std::uint64_t file_size{};  // 0 means unknown or a folder.
    bool source_is_directory{};
    bool use_profile{true};
    bool manual{};
    std::string strategy;       // Manual strategy; empty keeps automatic selection.
    unsigned chunk_kib{};       // Manual chunk; 0 keeps the device candidate.
    bool preallocate{};
    bool allow_fallback{true};
};

struct SmartConfig {
    bool valid{true};
    std::string error;
    std::string source_class{"unknown"};
    std::string destination_class{"unknown"};
    std::string source_bus{"unknown"};
    std::string destination_bus{"unknown"};
    std::string source_filesystem{"unknown"};
    std::string destination_filesystem{"unknown"};
    std::string workload{"unknown"};
    std::string bottleneck{"unknown"};
    std::string mode{"automatic"};  // automatic or manual
    std::string strategy{"buffered"};
    std::string level{"supported"};
    unsigned chunk_kib{4096};
    bool preallocate{};
    bool buffered_fallback{true};
    bool chunk_evidence{};
    bool preallocate_evidence{};
    std::string profile_status{"missing"};
    std::string profile_error;
    std::string reason;
    std::vector<std::string> notes;
    Selection selection;
};

// Conservative starting candidates. They are not validated optima.
unsigned candidate_chunk_kib(const std::string& device_class);

// small (< 8 MiB), medium (< 256 MiB), large, or unknown for 0 bytes.
std::string file_size_category(std::uint64_t bytes);

// Reads the already-detected capability metadata, consults validated
// combination profiles and returns the effective settings plus a readable
// reason. Never writes payload data, benchmarks a device or promotes a mode
// without qualifying evidence.
SmartConfig configure_smart(const SmartRequest& request, const SelectionInput& input);
}  // namespace turbo
