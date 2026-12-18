#include "selector.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdio>
#include <string_view>

namespace turbo {
namespace {
struct Definition {
    std::string_view name;
    SupportLevel level;
    std::string_view description;
};

// Fixed order: this is the candidate order exposed to callers and tests.
constexpr std::array definitions{
    Definition{"buffered", SupportLevel::supported,
               "always available; staging, final flush and no-replace publication"},
    Definition{"preallocate", SupportLevel::supported,
               "file allocation hint when the filesystem supports it; otherwise buffered"},
    Definition{"kernel", SupportLevel::supported,
               "kernel-assisted copy when available; otherwise buffered"},
    Definition{"async", SupportLevel::experimental,
               "depth-one asynchronous writes; opt-in, not benchmark-validated by default"},
    Definition{"pipeline", SupportLevel::experimental,
               "two-slot reader/writer pipeline; opt-in, not benchmark-validated by default"},
    Definition{"direct", SupportLevel::experimental,
               "direct I/O with alignment checks; opt-in, not benchmark-validated by default"},
};

// Automatic preference when several strategies are validated. Order only breaks
// ties; measured gain decides first.
constexpr std::array preference{"direct", "pipeline", "async", "preallocate", "kernel"};

constexpr unsigned minimum_validated_runs = profile_minimum_runs;
constexpr std::uint64_t minimum_validated_bytes = profile_minimum_bytes;
constexpr double minimum_validated_gain = profile_minimum_gain;

const Definition* definition(std::string_view name) {
    for (const auto& item : definitions)
        if (item.name == name) return &item;
    return nullptr;
}

const StrategyRecord* record(const DeviceProfile& profile, std::string_view name) {
    for (const auto& item : profile.records)
        if (item.strategy == name) return &item;
    return nullptr;
}

bool usable(const StrategyRecord& item) { return record_is_usable(item); }

std::string direct_gate(const VolumeInfo& destination, std::uint64_t file_size) {
    if (!destination.direct_io_known)
        return "direct I/O support is unknown for the destination";
    if (!destination.direct_io)
        return "the destination filesystem does not report direct I/O";
    if (destination.alignment_bytes == 0)
        return "direct I/O alignment is unknown";
    if (!std::has_single_bit(destination.alignment_bytes))
        return "direct I/O alignment is not a power of two";
    if (file_size && file_size % destination.alignment_bytes != 0)
        return "file size " + std::to_string(file_size) + " is not a multiple of the " +
               std::to_string(destination.alignment_bytes) + " byte direct I/O alignment";
    return {};
}

std::string percent(double gain) {
    char text[32];
    std::snprintf(text, sizeof(text), "%.1f%%", (gain - 1.0) * 100.0);
    return text;
}
}  // namespace

const char* support_level_name(SupportLevel level) {
    switch (level) {
    case SupportLevel::unsupported: return "unsupported";
    case SupportLevel::experimental: return "experimental";
    case SupportLevel::supported: return "supported";
    case SupportLevel::validated: return "validated";
    }
    return "unsupported";
}

bool record_is_usable(const StrategyRecord& item) {
    return item.runs >= profile_minimum_runs && item.checksum_verified &&
           item.flush_included && item.bytes >= profile_minimum_bytes && item.mib_s > 0;
}

Selection select_strategy(const SelectionInput& input, const SelectionRequest& request) {
    Selection selection;
    const auto& destination = input.capabilities.destination;

    for (const auto& item : definitions) {
        StrategyCandidate candidate;
        candidate.strategy = std::string(item.name);
        candidate.level = item.level;
        candidate.capability_ok = true;
        candidate.reason = std::string(item.description);
        selection.candidates.push_back(std::move(candidate));
    }

    auto direct_position = std::find_if(selection.candidates.begin(), selection.candidates.end(),
                                        [](const auto& candidate) {
                                            return candidate.strategy == "direct";
                                        });
    if (direct_position == selection.candidates.end()) {
        selection.valid = false;
        selection.error = "internal: direct strategy is not defined";
        return selection;
    }
    auto& direct = *direct_position;
    auto gate = direct_gate(destination, request.file_size);
    if (!gate.empty()) {
        direct.capability_ok = false;
        direct.level = SupportLevel::unsupported;
        direct.reason = std::move(gate);
    }

    // Resolve the profile. A stale or unusable store is never used.
    const DeviceProfile* matched = nullptr;
    std::string profile_note;
    if (!request.use_profile) {
        selection.profile_status = "not-requested";
        profile_note = "profile lookup was disabled";
    } else if (!input.profile_error.empty()) {
        selection.profile_status = "stale";
        selection.profile_error = input.profile_error;
        profile_note = "device profile is unusable: " + input.profile_error;
    } else if (!input.profile_loaded) {
        selection.profile_status = "missing";
        profile_note = "no device profile is stored";
    } else if (destination.volume_id.empty() || destination.volume_id == "unknown") {
        selection.profile_status = "missing";
        profile_note = "the destination volume identity is unknown, so no profile can be matched";
    } else {
        auto fingerprint = capability_fingerprint(destination);
        matched = find_profile(input.profiles, fingerprint);
        if (!matched) {
            selection.profile_status = "missing";
            profile_note = "no profile matches this destination device and filesystem";
        } else if (matched->filesystem != destination.filesystem ||
                   (!matched->volume_id.empty() && matched->volume_id != destination.volume_id) ||
                   (!matched->device_id.empty() && matched->device_id != "unknown" &&
                    matched->device_id != destination.device_id)) {
            selection.profile_status = "stale";
            selection.profile_error = "profile hardware fields do not match the destination";
            profile_note = "device profile is stale: " + selection.profile_error;
            matched = nullptr;
        } else {
            selection.profile_status = "matched";
        }
    }

    const StrategyRecord* baseline = nullptr;
    bool baseline_valid = false;
    if (matched) {
        baseline = record(*matched, "buffered");
        baseline_valid = baseline && usable(*baseline);
        for (auto& candidate : selection.candidates) {
            if (candidate.strategy == "buffered") {
                if (baseline_valid) {
                    candidate.profile_validated = true;
                    candidate.reason += "; profile baseline " +
                                        std::to_string(baseline->mib_s) + " MiB/s";
                }
                continue;
            }
            const auto* item = record(*matched, candidate.strategy);
            if (!item) continue;
            if (!candidate.capability_ok) continue;
            if (!usable(*item)) {
                candidate.reason += "; profile record lacks " +
                                    std::to_string(minimum_validated_runs) +
                                    " repeated, checksum-verified, flush-inclusive runs of at least " +
                                    std::to_string(minimum_validated_bytes >> 20) + " MiB";
                continue;
            }
            if (!baseline_valid) {
                candidate.reason += "; profile has a record but no validated buffered baseline";
                continue;
            }
            double gain = item->mib_s / baseline->mib_s;
            if (gain < minimum_validated_gain) {
                candidate.reason += "; measured " + std::to_string(item->mib_s) +
                                    " MiB/s, below the 5% gain threshold over buffered";
                continue;
            }
            candidate.profile_validated = true;
            candidate.level = SupportLevel::validated;
            candidate.reason += "; benchmark-validated at " + std::to_string(item->mib_s) +
                                " MiB/s (+" + percent(gain) + " vs buffered)";
        }
    }

    if (request.override_strategy.empty()) {
        const StrategyCandidate* best = nullptr;
        double best_gain = 0;
        for (auto name : preference) {
            auto position = std::find_if(selection.candidates.begin(), selection.candidates.end(),
                                         [&](const auto& candidate) {
                                             return candidate.strategy == name &&
                                                    candidate.capability_ok &&
                                                    candidate.profile_validated &&
                                                    candidate.level == SupportLevel::validated;
                                         });
            if (position == selection.candidates.end()) continue;
            auto item = record(*matched, name);
            double gain = item->mib_s / baseline->mib_s;
            if (!best || gain > best_gain) {
                best = &*position;
                best_gain = gain;
            }
        }
        if (best) {
            selection.strategy = best->strategy;
            selection.level = SupportLevel::validated;
            selection.reason = "automatic: '" + best->strategy +
                               "' is benchmark-validated on this device (+" + percent(best_gain) +
                               " over buffered)";
            for (const auto& item : matched->records)
                if (item.strategy == best->strategy && !item.report.empty())
                    selection.reason += "; evidence " + item.report;
        } else {
            selection.strategy = "buffered";
            selection.level = baseline_valid ? SupportLevel::validated : SupportLevel::supported;
            selection.reason = "automatic: buffered is the conservative default";
            if (!profile_note.empty()) selection.reason += "; " + profile_note;
            else selection.reason += "; no strategy clears the 5% validated-gain gate";
        }
        return selection;
    }

    const Definition* requested = definition(request.override_strategy);
    if (!requested) {
        selection.valid = false;
        selection.strategy.clear();
        selection.error = "unknown strategy '" + request.override_strategy +
                          "'; expected buffered, preallocate, kernel, async, pipeline or direct";
        selection.reason = "rejected invalid strategy override";
        return selection;
    }

    selection.overridden = true;
    auto position = std::find_if(selection.candidates.begin(), selection.candidates.end(),
                                 [&](const auto& candidate) {
                                     return candidate.strategy == requested->name;
                                 });
    if (position == selection.candidates.end()) {
        selection.valid = false;
        selection.strategy.clear();
        selection.error = "strategy '" + request.override_strategy + "' is not available";
        selection.reason = selection.error;
        return selection;
    }

    if (!position->capability_ok && requested->name != "buffered") {
        if (request.allow_fallback) {
            selection.strategy = "buffered";
            selection.level = SupportLevel::supported;
            selection.is_fallback = true;
            selection.reason = "override '" + std::string(requested->name) + "' is unavailable: " +
                               position->reason + "; fell back to buffered";
            return selection;
        }
        selection.valid = false;
        selection.strategy.clear();
        selection.error = "strategy '" + std::string(requested->name) + "' is not supported here: " +
                          position->reason;
        selection.reason = selection.error;
        return selection;
    }

    selection.strategy = std::string(requested->name);
    selection.level = position->level;
    selection.reason = "explicit override";
    if (position->profile_validated)
        selection.reason += "; benchmark-validated on this device";
    else if (position->level == SupportLevel::experimental)
        selection.reason += "; experimental and not benchmark-validated on this device";
    if (!position->capability_ok) selection.reason += "; " + position->reason;
    return selection;
}

bool is_known_strategy(std::string_view name) { return definition(name) != nullptr; }
}  // namespace turbo
