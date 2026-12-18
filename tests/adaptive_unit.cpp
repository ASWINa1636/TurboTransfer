#include "capability.hpp"
#include "profile.hpp"
#include "selector.hpp"

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <string>

namespace fs = std::filesystem;

namespace {
int failures = 0;

void check(bool condition, const std::string& message) {
    if (condition) return;
    ++failures;
    std::cerr << "FAIL: " << message << '\n';
}

turbo::VolumeInfo volume(std::string id, std::string filesystem, std::string device,
                         unsigned alignment, bool direct, bool direct_known = true) {
    turbo::VolumeInfo value;
    value.path = "/benchmark/endpoint";
    value.mount = "/benchmark";
    value.volume_id = std::move(id);
    value.filesystem = std::move(filesystem);
    value.device_id = std::move(device);
    value.alignment_bytes = alignment;
    value.direct_io = direct;
    value.direct_io_known = direct_known;
    return value;
}

turbo::SelectionInput input(const turbo::VolumeInfo& destination) {
    turbo::SelectionInput value;
    value.capabilities.source = volume("source-volume", "ext4", "sda", 4096, true);
    value.capabilities.destination = destination;
    value.capabilities.same_volume = false;
    value.capabilities.same_device_known = true;
    return value;
}

turbo::StrategyRecord record(std::string strategy, double mib_s, unsigned runs = 3,
                             bool checksum = true, bool flush = true,
                             std::uint64_t bytes = 256ULL << 20U) {
    turbo::StrategyRecord value;
    value.strategy = std::move(strategy);
    value.mib_s = mib_s;
    value.bytes = bytes;
    value.runs = runs;
    value.checksum_verified = checksum;
    value.flush_included = flush;
    value.report = "test-fixture";
    value.recorded = "2026-12-09T00:00:00Z";
    return value;
}

turbo::DeviceProfile profile_for(const turbo::VolumeInfo& destination) {
    turbo::DeviceProfile profile;
    profile.volume_id = destination.volume_id;
    profile.filesystem = destination.filesystem;
    profile.device_id = destination.device_id;
    profile.fingerprint = turbo::capability_fingerprint(destination);
    profile.recorded = "2026-12-09T00:00:00Z";
    return profile;
}

void test_unknown_device_defaults_to_buffered() {
    auto in = input(volume("unknown", "unknown", "unknown", 0, false, false));
    auto selection = turbo::select_strategy(in, {});
    check(selection.valid, "unknown device: selection is valid");
    check(selection.strategy == "buffered", "unknown device: buffered is chosen");
    check(selection.profile_status == "missing", "unknown device: profile status missing");
    for (const auto& candidate : selection.candidates) {
        if (candidate.strategy == "direct")
            check(!candidate.capability_ok, "unknown device: direct is not claimed");
    }
}

void test_invalid_override() {
    auto in = input(volume("vol", "ext4", "sda", 4096, true));
    turbo::SelectionRequest request;
    request.override_strategy = "warp";
    auto selection = turbo::select_strategy(in, request);
    check(!selection.valid, "invalid override: rejected");
    check(selection.error.find("unknown strategy") != std::string::npos,
          "invalid override: diagnostic names the problem");
    check(selection.strategy.empty(), "invalid override: no strategy is returned");
}

void test_unsupported_override_and_fallback() {
    auto in = input(volume("vol", "tmpfs", "unknown", 0, false));
    turbo::SelectionRequest request;
    request.override_strategy = "direct";
    auto selection = turbo::select_strategy(in, request);
    check(!selection.valid, "unsupported override: rejected without fallback");
    check(selection.error.find("not supported") != std::string::npos,
          "unsupported override: reason explains the capability gap");

    request.allow_fallback = true;
    selection = turbo::select_strategy(in, request);
    check(selection.valid, "unsupported override: fallback is valid");
    check(selection.strategy == "buffered", "unsupported override: falls back to buffered");
    check(selection.is_fallback, "unsupported override: fallback flag is set");
}

void test_alignment_constraint() {
    auto in = input(volume("vol", "ext4", "sda", 4096, true));
    turbo::SelectionRequest request;
    request.override_strategy = "direct";
    request.file_size = 1000;
    auto selection = turbo::select_strategy(in, request);
    check(!selection.valid, "misaligned file: direct override rejected");
    check(selection.error.find("not a multiple") != std::string::npos,
          "misaligned file: alignment is named");

    request.allow_fallback = true;
    selection = turbo::select_strategy(in, request);
    check(selection.valid && selection.strategy == "buffered" && selection.is_fallback,
          "misaligned file: falls back to buffered");

    request.allow_fallback = false;
    request.file_size = 4ULL << 20U;
    selection = turbo::select_strategy(in, request);
    check(selection.valid, "aligned file: direct override accepted");
    check(selection.strategy == "direct", "aligned file: direct is selected");
    check(selection.level == turbo::SupportLevel::experimental,
          "aligned file: direct remains experimental without a profile");
}

void test_stale_profile() {
    auto destination = volume("vol", "ext4", "sda", 4096, true);
    auto in = input(destination);
    in.profile_loaded = true;
    in.profile_error = "unsupported profile version 9";
    auto selection = turbo::select_strategy(in, {});
    check(selection.valid && selection.strategy == "buffered",
          "stale profile: buffered is chosen");
    check(selection.profile_status == "stale", "stale profile: status is stale");
    check(selection.reason.find("unusable") != std::string::npos,
          "stale profile: reason is recorded");
}

void test_mismatched_profile() {
    auto destination = volume("vol", "ext4", "sda", 4096, true);
    auto in = input(destination);
    in.profile_loaded = true;
    in.profiles.profiles.push_back(profile_for(volume("other", "xfs", "sdb", 512, true)));
    auto selection = turbo::select_strategy(in, {});
    check(selection.strategy == "buffered", "foreign profile: buffered is chosen");
    check(selection.profile_status == "missing", "foreign profile: nothing matches");

    auto forged = profile_for(destination);
    forged.filesystem = "xfs";
    in.profiles.profiles.clear();
    in.profiles.profiles.push_back(forged);
    selection = turbo::select_strategy(in, {});
    check(selection.profile_status == "stale", "forged profile: detected as stale");
    check(selection.strategy == "buffered", "forged profile: buffered is chosen");
}

void test_validated_promotion() {
    auto destination = volume("vol", "ext4", "sda", 4096, true);
    auto in = input(destination);
    in.profile_loaded = true;
    auto profile = profile_for(destination);
    profile.records.push_back(record("buffered", 100.0));
    profile.records.push_back(record("direct", 140.0));
    in.profiles.profiles.push_back(profile);
    auto selection = turbo::select_strategy(in, {});
    check(selection.valid, "validated profile: selection valid");
    check(selection.profile_status == "matched", "validated profile: status matched");
    check(selection.strategy == "direct", "validated profile: direct is promoted");
    check(selection.level == turbo::SupportLevel::validated,
          "validated profile: level is validated");
    check(selection.reason.find("40.0%") != std::string::npos,
          "validated profile: gain is explained");
    check(selection.reason.find("test-fixture") != std::string::npos,
          "validated profile: evidence report is cited");

    auto second = turbo::select_strategy(in, {});
    check(second.strategy == selection.strategy && second.reason == selection.reason,
          "validated profile: selection is deterministic");
}

void test_gain_threshold_and_evidence_gate() {
    auto destination = volume("vol", "ext4", "sda", 4096, true);
    auto in = input(destination);
    in.profile_loaded = true;
    auto profile = profile_for(destination);
    profile.records.push_back(record("buffered", 100.0));
    profile.records.push_back(record("direct", 104.0));
    in.profiles.profiles.push_back(profile);
    auto selection = turbo::select_strategy(in, {});
    check(selection.strategy == "buffered", "small gain: buffered is retained");

    profile.records.clear();
    profile.records.push_back(record("buffered", 100.0));
    profile.records.push_back(record("direct", 200.0, 2));
    in.profiles.profiles.clear();
    in.profiles.profiles.push_back(profile);
    selection = turbo::select_strategy(in, {});
    check(selection.strategy == "buffered", "too few runs: not auto-promoted");

    profile.records.clear();
    profile.records.push_back(record("buffered", 100.0));
    profile.records.push_back(record("direct", 200.0, 3, false));
    in.profiles.profiles.clear();
    in.profiles.profiles.push_back(profile);
    selection = turbo::select_strategy(in, {});
    check(selection.strategy == "buffered", "unverified record: not auto-promoted");

    profile.records.clear();
    profile.records.push_back(record("direct", 200.0));
    in.profiles.profiles.clear();
    in.profiles.profiles.push_back(profile);
    selection = turbo::select_strategy(in, {});
    check(selection.strategy == "buffered", "missing baseline: not auto-promoted");
    check(selection.reason.find("conservative default") != std::string::npos,
          "missing baseline: reason states the default");
}

void test_profile_roundtrip_and_rejection() {
    auto folder = fs::temp_directory_path() /
                  ("turbo-adaptive-" + std::to_string(std::random_device{}()));
    fs::create_directories(folder);
    auto file = folder / "profiles.v1";

    auto destination = volume("vol", "ext4", "sda", 4096, true);
    auto profile = profile_for(destination);
    profile.records.push_back(record("buffered", 100.0));
    profile.records.push_back(record("direct", 140.0));
    turbo::ProfileStore store;
    store.profiles.push_back(profile);
    std::string error;
    check(turbo::save_profiles(file, store, error), "roundtrip: save succeeds");
    check(error.empty(), "roundtrip: no save error");

    auto loaded = turbo::load_profiles(file);
    check(loaded.loaded && loaded.error.empty(), "roundtrip: load succeeds");
    check(loaded.store.profiles.size() == 1, "roundtrip: one profile");
    check(loaded.store.profiles[0].records.size() == 2, "roundtrip: two records");
    check(loaded.store.profiles[0].fingerprint == profile.fingerprint,
          "roundtrip: fingerprint preserved");
    check(loaded.store.profiles[0].records[1].mib_s == 140.0,
          "roundtrip: measurement preserved");

    auto missing = turbo::load_profiles(folder / "absent.v1");
    check(!missing.loaded && missing.error.empty(), "missing store: not an error");

    {
        std::ofstream bad(folder / "bad-version.v1");
        bad << "turbo-profile-version=99\n[profile]\nfingerprint=deadbeef\n";
    }
    auto bad_version = turbo::load_profiles(folder / "bad-version.v1");
    check(!bad_version.loaded, "bad version: rejected");
    check(bad_version.error.find("unsupported profile version") != std::string::npos,
          "bad version: diagnostic");

    {
        std::ofstream garbage(folder / "garbage.v1");
        garbage << "not a profile\n";
    }
    auto garbage = turbo::load_profiles(folder / "garbage.v1");
    check(!garbage.loaded, "garbage: rejected");
    check(garbage.error.find("missing turbo-profile-version") != std::string::npos,
          "garbage: diagnostic");

    {
        std::ofstream oversized(folder / "oversized.v1");
        oversized << "turbo-profile-version=1\n";
        oversized << std::string(4096, 'x');
    }
    auto oversized = turbo::load_profiles(folder / "oversized.v1", 1024);
    check(!oversized.loaded, "oversized: rejected");
    check(oversized.error.find("exceeds") != std::string::npos,
          "oversized: diagnostic");

    fs::remove_all(folder);
}

void test_fingerprint_sensitivity() {
    auto base = volume("vol", "ext4", "sda", 4096, true);
    auto same = base;
    same.free_bytes = 12345;
    same.total_bytes = 99999;
    check(turbo::capability_fingerprint(base) == turbo::capability_fingerprint(same),
          "fingerprint: capacity does not invalidate a profile");

    auto alignment = base;
    alignment.alignment_bytes = 512;
    check(turbo::capability_fingerprint(base) != turbo::capability_fingerprint(alignment),
          "fingerprint: alignment change invalidates a profile");

    auto direct = base;
    direct.direct_io = false;
    check(turbo::capability_fingerprint(base) != turbo::capability_fingerprint(direct),
          "fingerprint: direct-I/O change invalidates a profile");

    auto device = base;
    device.device_id = "sdb";
    check(turbo::capability_fingerprint(base) != turbo::capability_fingerprint(device),
          "fingerprint: device change invalidates a profile");
}

void test_override_records_profile_validation() {
    auto destination = volume("vol", "ext4", "sda", 4096, true);
    auto in = input(destination);
    in.profile_loaded = true;
    auto profile = profile_for(destination);
    profile.records.push_back(record("buffered", 100.0));
    profile.records.push_back(record("pipeline", 130.0));
    in.profiles.profiles.push_back(profile);

    turbo::SelectionRequest request;
    request.override_strategy = "direct";
    request.file_size = 1ULL << 20U;
    auto selection = turbo::select_strategy(in, request);
    check(selection.valid && selection.strategy == "direct",
          "override: explicit experimental choice is honored");
    check(selection.reason.find("not benchmark-validated") != std::string::npos,
          "override: unvalidated status is disclosed");
}

void test_device_classification() {
    auto make = [](std::string bus, std::string kind, bool rotational, bool rotational_known,
                   bool removable, bool removable_known, bool remote = false) {
        auto v = volume("vol", "exfat", "disk1", 512, true);
        v.bus = std::move(bus);
        v.kind = std::move(kind);
        v.rotational = rotational;
        v.rotational_known = rotational_known;
        v.removable = removable;
        v.removable_known = removable_known;
        v.remote = remote;
        return v;
    };

    check(turbo::classify_device(make("usb", "removable", false, false, true, true)) == "unknown",
          "classify: removable USB without rotational_known stays unknown");
    check(turbo::classify_device(make("usb", "removable", false, false, false, false)) == "unknown",
          "classify: removable USB kind without rotational_known stays unknown");
    check(turbo::classify_device(make("usb", "removable", false, true, true, true)) == "usb_flash",
          "classify: removable USB with rotational=false is usb_flash");
    check(turbo::classify_device(make("usb", "removable", false, true, false, false)) == "usb_flash",
          "classify: removable USB kind with rotational=false is usb_flash");
    check(turbo::classify_device(make("usb", "fixed", true, true, false, true)) == "external_hdd",
          "classify: fixed rotational USB is external_hdd");
    check(turbo::classify_device(make("usb", "removable", true, true, true, true)) == "external_hdd",
          "classify: removable rotational USB is external_hdd");
    check(turbo::classify_device(make("usb", "fixed", false, true, false, true)) == "usb_ssd",
          "classify: fixed non-rotational USB is usb_ssd");
    check(turbo::classify_device(make("usb", "fixed", false, true, false, false)) == "usb_ssd",
          "classify: fixed USB kind with rotational=false is usb_ssd");
    check(turbo::classify_device(make("usb", "fixed", false, false, false, true)) == "unknown",
          "classify: fixed USB without rotational_known stays unknown");
    check(turbo::classify_device(make("usb", "unknown", false, true, false, false)) == "unknown",
          "classify: USB with unknown removability stays unknown");
    check(turbo::classify_device(make("sata", "fixed", false, true, false, true)) == "sata_ssd",
          "classify: non-rotational SATA is sata_ssd");
    check(turbo::classify_device(make("sata", "fixed", true, true, false, true)) == "internal_hdd",
          "classify: rotational SATA is internal_hdd");
    check(turbo::classify_device(make("sata", "fixed", false, false, false, true)) == "unknown",
          "classify: SATA without rotational_known stays unknown");
    check(turbo::classify_device(make("nvme", "fixed", false, true, false, true)) == "nvme_ssd",
          "classify: NVMe is nvme_ssd");
    check(turbo::classify_device(make("network", "network", false, false, false, false, true)) ==
              "network",
          "classify: remote volume is network");
    check(turbo::classify_device(make("unknown", "network", false, false, false, false, false)) ==
              "network",
          "classify: network kind is network");
    check(turbo::classify_device(make("unknown", "memory", false, false, false, false, false)) ==
              "unknown",
          "classify: memory volume stays unknown");
}
}  // namespace

int main() {
    test_unknown_device_defaults_to_buffered();
    test_invalid_override();
    test_unsupported_override_and_fallback();
    test_alignment_constraint();
    test_stale_profile();
    test_mismatched_profile();
    test_validated_promotion();
    test_gain_threshold_and_evidence_gate();
    test_profile_roundtrip_and_rejection();
    test_fingerprint_sensitivity();
    test_override_records_profile_validation();
    test_device_classification();
    if (failures) {
        std::cerr << failures << " adaptive check(s) failed\n";
        return 1;
    }
    std::cout << "adaptive unit checks passed\n";
    return 0;
}
