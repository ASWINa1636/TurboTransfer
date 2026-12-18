#pragma once

#include "capability.hpp"
#include "profile.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace turbo {
enum class SupportLevel { unsupported, experimental, supported, validated };
const char* support_level_name(SupportLevel level);

struct StrategyCandidate {
    std::string strategy;
    SupportLevel level{SupportLevel::unsupported};
    bool capability_ok{};
    bool profile_validated{};
    std::string reason;
};

struct SelectionRequest {
    std::string override_strategy;  // Empty selects automatically.
    bool allow_fallback{};          // Only affects an unsupported override.
    std::uint64_t file_size{};      // 0 means unknown.
    bool use_profile{true};
};

struct Selection {
    bool valid{true};
    std::string error;
    std::string strategy{"buffered"};
    SupportLevel level{SupportLevel::supported};
    bool overridden{};
    bool is_fallback{};
    std::string reason;
    std::string profile_status{"missing"};  // missing, matched, stale, not-requested
    std::string profile_error;
    std::vector<StrategyCandidate> candidates;
};

struct SelectionInput {
    CapabilityReport capabilities;
    ProfileStore profiles;
    bool profile_loaded{};
    std::string profile_error;
};

// Shared evidence gates. A record is usable only with repeated,
// checksum-verified, flush-inclusive runs of at least 64 MiB.
constexpr unsigned profile_minimum_runs = 3;
constexpr std::uint64_t profile_minimum_bytes = 64ULL << 20U;
constexpr double profile_minimum_gain = 1.05;
bool record_is_usable(const StrategyRecord& record);

// Deterministic: identical inputs always produce the same strategy and reason.
// Only a profile-validated strategy with at least a 5% measured gain over the
// same-device buffered baseline may be selected automatically.
Selection select_strategy(const SelectionInput& input, const SelectionRequest& request);

bool is_known_strategy(std::string_view name);
}
