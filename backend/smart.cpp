#include "smart.hpp"

#include <algorithm>
#include <string_view>

namespace turbo {
namespace {
constexpr unsigned default_chunk_kib = 4096;
constexpr unsigned conservative_chunk_kib = 1024;

bool unknown(const std::string& value) { return value.empty() || value == "unknown"; }

std::string workload(const CapabilityReport& capabilities) {
    if (capabilities.source.remote || capabilities.destination.remote ||
        capabilities.source.device_class == "network" ||
        capabilities.destination.device_class == "network")
        return "network";
    if (!capabilities.same_device_known) return "unknown";
    return capabilities.same_device ? "same-device" : "cross-device";
}

std::string bottleneck(const CapabilityReport& capabilities, const std::string& load) {
    if (load == "network") return "network";
    if (load == "same-device") return "shared-device";
    const auto& source = capabilities.source.device_class;
    const auto& destination = capabilities.destination.device_class;
    const bool source_slow = source == "usb_flash" || source == "external_hdd" || source == "internal_hdd";
    const bool destination_slow = destination == "usb_flash" || destination == "external_hdd" ||
                                  destination == "internal_hdd";
    if (source_slow && !destination_slow) return "source-read";
    if (destination_slow) return "destination-write";
    if (unknown(source) || unknown(destination)) return "unknown";
    return "balanced";
}

const DeviceProfile* combination_profile(const ProfileStore& store,
                                         const VolumeInfo& source,
                                         const VolumeInfo& destination,
                                         const std::string& load) {
    const auto destination_fingerprint = capability_fingerprint(destination);
    const auto source_fingerprint = capability_fingerprint(source);
    for (const auto& profile : store.profiles) {
        if (profile.fingerprint != destination_fingerprint) continue;
        // Only a profile that names the source side is a validated
        // combination. Legacy destination-only profiles stay informational and
        // cannot promote chunk size or preallocation.
        if (profile.source_fingerprint.empty()) continue;
        if (profile.source_fingerprint != source_fingerprint) continue;
        if (profile.workload != load || profile.volume_id != destination.volume_id ||
            profile.filesystem != destination.filesystem || profile.device_id != destination.device_id ||
            profile.source_device_id != source.device_id || load == "unknown") continue;
        if (profile.source_class.empty() || profile.source_class != source.device_class) continue;
        if (profile.destination_class.empty() ||
            profile.destination_class != destination.device_class)
            continue;
        return &profile;
    }
    return nullptr;
}

bool destination_profile_exists(const ProfileStore& store, const VolumeInfo& destination) {
    const auto fingerprint = capability_fingerprint(destination);
    return std::any_of(store.profiles.begin(), store.profiles.end(),
                       [&](const DeviceProfile& profile) {
                           return profile.fingerprint == fingerprint || profile.volume_id == destination.volume_id;
                       });
}

}  // namespace

unsigned candidate_chunk_kib(const std::string& device_class) {
    if (device_class == "usb_flash") return conservative_chunk_kib;
    if (device_class == "network") return conservative_chunk_kib;
    if (device_class == "usb_ssd" || device_class == "external_hdd" ||
        device_class == "internal_hdd" || device_class == "sata_ssd" ||
        device_class == "nvme_ssd")
        return default_chunk_kib;
    return conservative_chunk_kib;
}

std::string file_size_category(std::uint64_t bytes) {
    if (bytes == 0) return "unknown";
    if (bytes < (8ULL << 20U)) return "small";
    if (bytes < (256ULL << 20U)) return "medium";
    return "large";
}

SmartConfig configure_smart(const SmartRequest& request, const SelectionInput& input) {
    SmartConfig config;
    const auto& capabilities = input.capabilities;
    const auto& source = capabilities.source;
    const auto& destination = capabilities.destination;
    const std::string load = workload(capabilities);
    const std::string category = file_size_category(request.file_size);

    config.source_class = unknown(source.device_class) ? "unknown" : source.device_class;
    config.destination_class =
        unknown(destination.device_class) ? "unknown" : destination.device_class;
    config.source_bus = source.bus;
    config.destination_bus = destination.bus;
    config.source_filesystem = source.filesystem;
    config.destination_filesystem = destination.filesystem;
    config.workload = load;
    config.bottleneck = bottleneck(capabilities, load);
    config.mode = request.manual ? "manual" : "automatic";
    config.buffered_fallback = request.manual ? request.allow_fallback : true;

    SelectionRequest selection_request;
    selection_request.file_size = request.source_is_directory ? 0 : request.file_size;
    // The legacy selector supplies capability gates. Smart evidence is scoped to
    // both endpoints and must select a complete measured configuration.
    selection_request.use_profile = false;
    if (request.manual && !request.strategy.empty()) {
        selection_request.override_strategy = request.strategy;
        selection_request.allow_fallback = request.allow_fallback;
    }
    config.selection = select_strategy(input, selection_request);
    config.strategy = config.selection.strategy;
    config.level = support_level_name(config.selection.level);
    if (!config.selection.valid) {
        config.valid = false;
        config.error = config.selection.error;
        return config;
    }

    // Candidate chunk: the smaller endpoint candidate keeps the read/write
    // buffer bounded for a slow source and a fast destination.
    const unsigned source_candidate = candidate_chunk_kib(config.source_class);
    const unsigned destination_candidate = candidate_chunk_kib(config.destination_class);
    config.chunk_kib = std::min(source_candidate, destination_candidate);
    config.preallocate = false;

    // Resolve a source/destination combination profile. Destination-only
    // legacy profiles still inform the selector, but only a combination
    // profile can promote a chunk size or preallocation.
    config.profile_status = config.selection.profile_status;
    const DeviceProfile* profile = nullptr;
    if (!request.use_profile) {
        config.profile_status = "not-requested";
    } else if (!input.profile_error.empty()) {
        config.profile_status = "stale";
        config.profile_error = input.profile_error;
    } else if (!input.profile_loaded) {
        config.profile_status = "missing";
    } else if (unknown(destination.volume_id) || unknown(source.volume_id)) {
        config.profile_status = "missing";
        config.profile_error = "a volume identity is unknown, so a combination cannot be matched";
    } else {
        profile = combination_profile(input.profiles, source, destination, load);
        if (profile != nullptr) {
            config.profile_status = "matched";
        } else if (destination_profile_exists(input.profiles, destination)) {
            config.profile_status = "stale";
            config.profile_error =
                "a stored profile exists for the destination but its source, workload or "
                "device class does not match this transfer";
        } else {
            config.profile_status = "missing";
        }
    }

    config.selection.profile_status = config.profile_status;
    config.selection.profile_error = config.profile_error;
    if (profile && !request.source_is_directory && category != "unknown" && !request.manual) {
        const auto eligible = [&](const StrategyRecord& r) {
            if (!record_is_usable(r) || r.direction != "source-to-destination" ||
                r.workload != load || r.file_category != category ||
                file_size_category(r.bytes) != category ||
                r.source_class != source.device_class ||
                r.destination_class != destination.device_class ||
                r.chunk_kib == 0 || r.chunk_kib > 65536 || r.integrity.empty() ||
                r.report.empty())
                return false;
            if (r.strategy == "direct") {
                if (!destination.direct_io_known || !destination.direct_io ||
                    destination.alignment_bytes == 0)
                    return false;
                const std::uint64_t chunk_bytes =
                    static_cast<std::uint64_t>(r.chunk_kib) * 1024ULL;
                if (chunk_bytes % destination.alignment_bytes != 0) return false;
            }
            return true;
        };
        double baseline = 0;
        for (const auto& r : profile->records) {
            if (eligible(r) && r.strategy == "buffered" && !r.preallocate &&
                r.chunk_kib == config.chunk_kib)
                baseline = std::max(baseline, r.mib_s);
        }
        const StrategyRecord* best = nullptr;
        for (const auto& r : profile->records) {
            if (!eligible(r) || baseline == 0 || r.mib_s < baseline * profile_minimum_gain)
                continue;
            for (auto& candidate : config.selection.candidates) {
                if (candidate.strategy != r.strategy || !candidate.capability_ok) continue;
                candidate.profile_validated = true;
                candidate.level = SupportLevel::validated;
                candidate.reason = "Validated against the buffered baseline in " + r.report;
                if (!best || r.mib_s > best->mib_s) best = &r;
            }
        }
        if (best) {
            config.selection.strategy = config.strategy = best->strategy;
            config.selection.level = SupportLevel::validated;
            config.level = "validated";
            config.chunk_kib = best->chunk_kib;
            config.chunk_evidence = true;
            config.preallocate_evidence = config.preallocate = best->preallocate || best->strategy == "preallocate";
            config.notes.push_back("Profile evidence: " + best->report);
        }
    }

    if (request.manual) {
        config.chunk_kib = request.chunk_kib ? request.chunk_kib : config.chunk_kib;
        config.preallocate = request.preallocate;
        config.chunk_evidence = false;
        config.preallocate_evidence = false;
        if (config.chunk_kib < 1 || config.chunk_kib > 65536) {
            config.valid = false;
            config.error = "chunk_kib must be between 1 and 65536";
            return config;
        }
    }

    // Composition of the human-readable reason. It names the detected class,
    // the conservative candidate, and whether any profile evidence was used.
    const std::string destination_label = device_class_label(config.destination_class);
    const std::string source_label = device_class_label(config.source_class);
    std::string reason;
    if (request.manual) {
        reason = "Manual configuration for " + source_label + " to " + destination_label +
                 "; manual values are kept when the selection changes";
    } else {
        reason = destination_label + " destination";
        if (config.bottleneck == "source-read") reason += "; the source read path is the likely limit";
        else if (config.bottleneck == "destination-write")
            reason += "; the destination write path is the likely limit";
        else if (config.bottleneck == "network") reason += "; the network path is the likely limit";
        else if (config.bottleneck == "shared-device")
            reason += "; source and destination share a physical device";
        reason += (config.chunk_evidence ? ". Profile-backed candidate: " :
                                           ". Conservative candidate: ") +
                  config.strategy + ", " +
                  std::to_string(config.chunk_kib) + " KiB chunks, preallocation " +
                  (config.preallocate ? "on" : "off") + ".";
    }

    if (request.manual) {
        reason += "; buffered fallback " + std::string(config.buffered_fallback ? "on" : "off") + ".";
    } else if (config.chunk_evidence) {
        reason += " A validated profile supplies the chunk size and preallocation setting.";
    } else if (profile != nullptr) {
        reason += " The profile matches this device combination but does not clear the evidence "
                  "gate for chunk size or preallocation.";
    } else if (config.profile_status == "stale") {
        reason += " The stored device profile is stale for this combination; defaults apply.";
    } else {
        reason += " No validated profile covers this combination; buffered remains the default.";
    }
    config.selection.reason = config.reason = reason;

    if (source.bus == "usb" && !source.rotational_known)
        config.notes.push_back(
            "source USB rotational state is unknown so flash vs HDD cannot be distinguished");
    if (destination.bus == "usb" && !destination.rotational_known)
        config.notes.push_back(
            "destination USB rotational state is unknown so flash vs HDD cannot be distinguished; "
            "conservative 1024 KiB buffered defaults apply");
    if (config.chunk_evidence) {
        config.notes.push_back(
            "chunk size and preallocation are backed by the matched combination profile evidence");
    } else if (!request.manual) {
        config.notes.push_back(
            "chunk size and preallocation are conservative starting candidates, not validated optima");
    }
    config.notes.push_back(
        "buffered fallback stays available; an unavailable strategy continues buffered only when "
        "fallback is permitted and is reported");
    config.notes.push_back(
        "profiles match source and destination fingerprints, workload and file-size category");
    if (config.selection.is_fallback)
        config.notes.push_back("the manual strategy is unavailable and buffered will run");
    return config;
}
}  // namespace turbo
