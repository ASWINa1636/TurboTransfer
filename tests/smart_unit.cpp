#include "capability.hpp"
#include "profile.hpp"
#include "selector.hpp"
#include "smart.hpp"

#include <cstdint>
#include <iostream>
#include <string>

namespace {
int failures = 0;

void check(bool condition, const std::string& message) {
    if (condition) return;
    ++failures;
    std::cerr << "FAIL: " << message << '\n';
}

turbo::VolumeInfo volume(std::string id, std::string filesystem, std::string device,
                         std::string bus, bool rotational, bool rotational_known,
                         bool removable, bool remote = false) {
    turbo::VolumeInfo value;
    value.path = "/device/" + id;
    value.mount = "/" + id;
    value.volume_id = std::move(id);
    value.filesystem = std::move(filesystem);
    value.device_id = std::move(device);
    value.bus = std::move(bus);
    value.rotational = rotational;
    value.rotational_known = rotational_known;
    value.removable = removable;
    value.removable_known = true;
    value.remote = remote;
    value.kind = remote ? "network" : removable ? "removable" : "fixed";
    value.alignment_bytes = 4096;
    value.direct_io = true;
    value.direct_io_known = true;
    value.device_class = turbo::classify_device(value);
    return value;
}

turbo::SelectionInput input(const turbo::VolumeInfo& source,
                            const turbo::VolumeInfo& destination, bool same_device = false,
                            bool same_device_known = true) {
    turbo::SelectionInput value;
    value.capabilities.source = source;
    value.capabilities.destination = destination;
    value.capabilities.same_device = same_device;
    value.capabilities.same_device_known = same_device_known;
    value.capabilities.same_volume = false;
    value.profile_loaded = false;
    return value;
}

turbo::StrategyRecord record(std::string strategy, double mib_s, std::string category,
                             unsigned chunk_kib, bool preallocate = false) {
    turbo::StrategyRecord value;
    value.strategy = std::move(strategy);
    value.mib_s = mib_s;
    value.bytes = category == "large" ? 512ULL << 20U : 128ULL << 20U;
    value.runs = 3;
    value.checksum_verified = true;
    value.flush_included = true;
    value.file_category = std::move(category);
    value.workload = "cross-device";
    value.direction = "source-to-destination";
    value.source_class = "sata_ssd";
    value.destination_class = "usb_flash";
    value.chunk_kib = chunk_kib;
    value.preallocate = preallocate;
    value.cpu_seconds = 0.5;
    value.peak_memory_mib = 8.0;
    value.integrity = "sha256";
    value.report = "fixture-evidence";
    value.recorded = "2026-12-11T00:00:00Z";
    return value;
}

turbo::DeviceProfile combination(const turbo::VolumeInfo& source,
                                 const turbo::VolumeInfo& destination) {
    turbo::DeviceProfile profile;
    profile.volume_id = destination.volume_id;
    profile.filesystem = destination.filesystem;
    profile.device_id = destination.device_id;
    profile.fingerprint = turbo::capability_fingerprint(destination);
    profile.source_fingerprint = turbo::capability_fingerprint(source);
    profile.source_device_id = source.device_id;
    profile.source_class = source.device_class;
    profile.destination_class = destination.device_class;
    profile.workload = "cross-device";
    profile.recorded = "2026-12-11T00:00:00Z";
    return profile;
}

void test_classification() {
    check(turbo::classify_device(volume("a", "exfat", "disk1", "usb", false, true, true)) ==
              "usb_flash",
          "usb flash is classified from removable USB media");
    check(turbo::classify_device(volume("b", "ntfs", "disk2", "usb", true, true, false)) ==
              "external_hdd",
          "USB hard disk is not treated as flash");
    check(turbo::classify_device(volume("c", "ntfs", "disk3", "usb", false, true, false)) ==
              "usb_ssd",
          "USB SSD is distinguished from flash and HDD");
    check(turbo::classify_device(volume("d", "ext4", "sda", "sata", true, true, false)) ==
              "internal_hdd",
          "SATA HDD is internal HDD");
    check(turbo::classify_device(volume("e", "ext4", "sdb", "sata", false, true, false)) ==
              "sata_ssd",
          "SATA SSD is classified");
    check(turbo::classify_device(volume("f", "ntfs", "nvme0n1", "nvme", false, true, false)) ==
              "nvme_ssd",
          "NVMe SSD is classified");
    check(turbo::classify_device(volume("g", "nfs", "server", "network", false, false, false,
                                       true)) == "network",
          "network storage is classified");
    check(turbo::classify_device(volume("h", "ntfs", "disk4", "usb", false, false, false)) ==
              "unknown",
          "USB device without rotational information stays unknown");
    check(turbo::classify_device(volume("i", "ext4", "sdc", "unknown", false, true, false)) ==
              "unknown",
          "unreported bus stays unknown instead of guessing");
}

void test_fingerprint_invalidation() {
    auto base = volume("a", "ntfs", "disk1", "usb", false, true, true);
    auto capacity = base;
    capacity.free_bytes = 123;
    check(turbo::capability_fingerprint(base) == turbo::capability_fingerprint(capacity),
          "fingerprint: free space does not invalidate a profile");
    auto bus = base;
    bus.bus = "sata";
    check(turbo::capability_fingerprint(base) != turbo::capability_fingerprint(bus),
          "fingerprint: bus change invalidates a profile");
    auto device_class = base;
    device_class.device_class = "usb_ssd";
    check(turbo::capability_fingerprint(base) != turbo::capability_fingerprint(device_class),
          "fingerprint: device class change invalidates a profile");
}

void test_candidate_chunks() {
    check(turbo::candidate_chunk_kib("usb_flash") == 1024, "candidate: USB flash uses 1 MiB");
    check(turbo::candidate_chunk_kib("external_hdd") == 4096, "candidate: HDD uses 4 MiB");
    check(turbo::candidate_chunk_kib("internal_hdd") == 4096, "candidate: internal HDD uses 4 MiB");
    check(turbo::candidate_chunk_kib("sata_ssd") == 4096, "candidate: SATA SSD uses 4 MiB");
    check(turbo::candidate_chunk_kib("nvme_ssd") == 4096, "candidate: NVMe uses 4 MiB");
    check(turbo::candidate_chunk_kib("network") == 1024, "candidate: network uses 1 MiB");
    check(turbo::candidate_chunk_kib("unknown") == 1024, "candidate: unknown uses 1 MiB");
}

void test_automatic_usb_flash_configuration() {
    auto source = volume("src", "ext4", "sda", "sata", false, true, false);
    auto destination = volume("dst", "exfat", "disk1", "usb", false, true, true);
    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;
    auto config = turbo::configure_smart(request, input(source, destination));
    check(config.valid, "usb flash: configuration is valid");
    check(config.strategy == "buffered", "usb flash: buffered is the default");
    check(config.chunk_kib == 1024, "usb flash: 1 MiB chunk candidate");
    check(!config.preallocate, "usb flash: preallocation stays off");
    check(config.buffered_fallback, "usb flash: buffered fallback is available");
    check(config.workload == "cross-device", "usb flash: cross-device workload");
    check(config.bottleneck == "destination-write", "usb flash: write bottleneck");
    check(config.reason.find("USB flash") != std::string::npos,
          "usb flash: reason names the detected destination");
    check(config.reason.find("Conservative") != std::string::npos,
          "usb flash: candidate is disclosed as not validated");
    check(!config.chunk_evidence, "usb flash: chunk is not evidence-promoted");
}

void test_automatic_hdd_and_unknown_configuration() {
    auto source = volume("src", "ntfs", "disk0", "nvme", false, true, false);
    auto hdd = volume("dst", "ntfs", "disk1", "sata", true, true, false);
    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;
    auto config = turbo::configure_smart(request, input(source, hdd));
    check(config.chunk_kib == 4096, "hdd: 4 MiB candidate");
    check(config.destination_class == "internal_hdd", "hdd: class is reported");

    auto unknown = volume("dst", "ntfs", "disk2", "usb", false, false, false);
    config = turbo::configure_smart(request, input(source, unknown));
    check(config.destination_class == "unknown", "unknown: class stays unknown");
    check(config.chunk_kib == 1024, "unknown: conservative 1 MiB candidate");
    check(config.strategy == "buffered", "unknown: buffered default");
}

void test_manual_configuration_is_preserved() {
    auto source = volume("src", "ext4", "sda", "sata", false, true, false);
    auto destination = volume("dst", "exfat", "disk1", "usb", false, true, true);
    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;
    request.manual = true;
    request.strategy = "pipeline";
    request.chunk_kib = 2048;
    request.preallocate = true;
    request.allow_fallback = false;
    auto config = turbo::configure_smart(request, input(source, destination));
    check(config.valid, "manual: configuration is valid");
    check(config.mode == "manual", "manual: mode is reported");
    check(config.strategy == "pipeline", "manual: strategy override is kept");
    check(config.chunk_kib == 2048, "manual: chunk override is kept");
    check(config.preallocate, "manual: preallocation override is kept");
    check(!config.buffered_fallback, "manual: fallback override is kept");
    check(config.reason.find("Manual") != std::string::npos,
          "manual: reason states manual configuration");
}

void test_validated_combination_promotes_chunk() {
    auto source = volume("src", "ext4", "sda", "sata", false, true, false);
    auto destination = volume("dst", "exfat", "disk1", "usb", false, true, true);
    auto in = input(source, destination);
    in.profile_loaded = true;
    auto profile = combination(source, destination);
    profile.records.push_back(record("buffered", 100.0, "medium", 1024));
    profile.records.push_back(record("buffered", 130.0, "medium", 2048, true));
    in.profiles.profiles.push_back(profile);

    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;
    auto config = turbo::configure_smart(request, in);
    check(config.profile_status == "matched", "validated: combination profile matched");
    check(config.chunk_evidence, "validated: chunk evidence is adopted");
    check(config.chunk_kib == 2048, "validated: evidence chunk is used");
    check(config.preallocate_evidence && config.preallocate,
          "validated: evidence preallocation is used");
    check(config.reason.find("validated profile") != std::string::npos,
          "validated: reason cites profile evidence");
}

void test_category_mismatch_does_not_promote() {
    auto source = volume("src", "ext4", "sda", "sata", false, true, false);
    auto destination = volume("dst", "exfat", "disk1", "usb", false, true, true);
    auto in = input(source, destination);
    in.profile_loaded = true;
    auto profile = combination(source, destination);
    profile.records.push_back(record("buffered", 100.0, "large", 4096));
    profile.records.push_back(record("buffered", 130.0, "large", 2048, true));
    in.profiles.profiles.push_back(profile);

    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;  // medium
    auto config = turbo::configure_smart(request, in);
    check(config.profile_status == "matched", "category: profile still matches the device");
    check(!config.chunk_evidence, "category: no evidence from another file category");
    check(config.chunk_kib == 1024, "category: candidate chunk is kept");
}

void test_stale_combination_is_invalidated() {
    auto source = volume("src", "ext4", "sda", "sata", false, true, false);
    auto destination = volume("dst", "exfat", "disk1", "usb", false, true, true);
    auto in = input(source, destination);
    in.profile_loaded = true;
    auto profile = combination(source, destination);
    profile.source_fingerprint = "different-source";
    profile.records.push_back(record("buffered", 100.0, "medium", 1024));
    profile.records.push_back(record("buffered", 130.0, "medium", 2048, true));
    in.profiles.profiles.push_back(profile);

    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;
    auto config = turbo::configure_smart(request, in);
    check(config.profile_status == "stale", "stale: combination is reported stale");
    check(!config.chunk_evidence, "stale: evidence is not used");
    check(config.chunk_kib == 1024, "stale: candidate chunk is kept");
}

void test_same_device_and_network_workloads() {
    auto source = volume("src", "ext4", "sda", "sata", false, true, false);
    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;
    auto config = turbo::configure_smart(request, input(source, source, true, true));
    check(config.workload == "same-device", "workload: same physical device");
    check(config.bottleneck == "shared-device", "workload: shared-device bottleneck");

    auto network = volume("net", "smb", "server", "network", false, false, false, true);
    config = turbo::configure_smart(request, input(source, network));
    check(config.workload == "network", "workload: network storage");
    check(config.bottleneck == "network", "workload: network bottleneck");
    check(config.chunk_kib == 1024, "workload: network keeps a small chunk");
}

void test_promotion_scope() {
    auto source = volume("src", "ntfs", "disk0", "sata", false, true, false);
    auto destination = volume("dst", "exfat", "disk1", "usb", false, true, true);
    auto in = input(source, destination);
    in.profile_loaded = true;
    auto profile = combination(source, destination);
    profile.records = {record("buffered", 100, "medium", 1024),
                       record("pipeline", 120, "medium", 2048)};
    in.profiles.profiles.push_back(profile);
    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;
    auto& stored = in.profiles.profiles.front();
    check(turbo::configure_smart(request, in).strategy == "pipeline", "matching strategy");
    for (const std::string mismatch : {"source", "category", "direction", "report", "hash"}) {
        stored = profile;
        if (mismatch == "source") stored.source_fingerprint.clear();
        if (mismatch == "category") stored.records.back().file_category = "large";
        if (mismatch == "direction") stored.records.back().direction = "reverse";
        if (mismatch == "report") stored.records.back().report.clear();
        if (mismatch == "hash") stored.records.back().integrity.clear();
        check(turbo::configure_smart(request, in).strategy == "buffered", mismatch + " evidence rejected");
    }
    check(turbo::classify_device(volume("d", "ntfs", "disk3", "usb", true, true, true))
              == "external_hdd", "removable USB HDD remains rotational");
    check(turbo::classify_device(volume("d", "exfat", "disk3", "usb", false, false, true))
              == "unknown", "removable USB without seek penalty stays unknown");
    check(turbo::classify_device(volume("d", "ntfs", "disk3", "usb", false, false, false))
              == "unknown", "fixed USB without seek penalty remains unknown");

    auto fallback_kind = volume("d", "exfat", "disk3", "usb", false, true, false);
    fallback_kind.removable_known = false;
    fallback_kind.kind = "removable";
    check(turbo::classify_device(fallback_kind) == "usb_flash",
          "removable kind with rotational=false classifies USB flash even when removable_known is false");

    auto fixed_ssd = volume("d", "ntfs", "disk3", "usb", false, true, false);
    fixed_ssd.removable_known = false;
    fixed_ssd.kind = "fixed";
    check(turbo::classify_device(fixed_ssd) == "usb_ssd",
          "fixed kind with rotational=false classifies usb_ssd");
}

void test_incompatible_profiles_never_promote() {
    auto source = volume("src", "ntfs", "disk0", "nvme", false, true, false);
    auto ambiguous_usb = volume("amb", "exfat", "disk1", "usb", false, false, true);
    check(ambiguous_usb.device_class == "unknown",
          "USB with rotational_known=false keeps device_class unknown");
    check(ambiguous_usb.bus == "usb" && ambiguous_usb.removable && ambiguous_usb.removable_known,
          "USB metadata preserved when rotational_known=false");

    turbo::SmartRequest request;
    request.file_size = 64ULL << 20U;
    auto amb_cfg = turbo::configure_smart(request, input(source, ambiguous_usb));
    check(amb_cfg.destination_class == "unknown", "smart: ambiguous USB class stays unknown");
    check(amb_cfg.destination_bus == "usb", "smart: ambiguous USB bus preserved");
    check(amb_cfg.chunk_kib == 1024, "smart: ambiguous USB uses conservative 1 MiB chunk");
    check(amb_cfg.strategy == "buffered", "smart: ambiguous USB uses buffered default");
    bool has_usb_note = false;
    for (const auto& note : amb_cfg.notes) {
        if (note.find("USB rotational state is unknown") != std::string::npos)
            has_usb_note = true;
    }
    check(has_usb_note, "smart: ambiguous USB includes explanatory rotational note");

    auto destination = volume("dst", "exfat", "disk1", "usb", false, true, true);
    check(destination.device_class == "usb_flash", "USB flash with rotational=false classifies as usb_flash");

    auto base_cfg = turbo::configure_smart(request, input(source, destination));
    check(base_cfg.destination_class == "usb_flash", "smart: USB flash destination detected");
    check(base_cfg.chunk_kib == 1024, "smart: conservative 1 MiB chunk for USB flash");
    check(base_cfg.strategy == "buffered", "smart: buffered default for USB flash");

    // Destination-only legacy profile cannot promote smart config.
    auto in = input(source, destination);
    in.profile_loaded = true;
    auto legacy = combination(source, destination);
    legacy.source_fingerprint.clear();
    legacy.records = {record("buffered", 100.0, "medium", 1024),
                      record("direct", 200.0, "medium", 2048, true)};
    in.profiles.profiles.push_back(legacy);
    auto cfg = turbo::configure_smart(request, in);
    check(cfg.profile_status == "stale", "legacy destination-only profile is stale for smart");
    check(cfg.strategy == "buffered" && !cfg.chunk_evidence && cfg.chunk_kib == 1024,
          "legacy destination-only profile cannot promote");

    // Same-device profile cannot promote a cross-device transfer.
    in.profiles.profiles.clear();
    auto wrong_workload = combination(source, destination);
    wrong_workload.workload = "same-device";
    wrong_workload.records = {record("buffered", 100.0, "medium", 1024),
                              record("pipeline", 200.0, "medium", 2048)};
    wrong_workload.records[0].source_class = source.device_class;
    wrong_workload.records[1].source_class = source.device_class;
    wrong_workload.records[0].workload = "same-device";
    wrong_workload.records[1].workload = "same-device";
    in.profiles.profiles.push_back(wrong_workload);
    cfg = turbo::configure_smart(request, in);
    check(cfg.profile_status == "stale", "workload mismatch is stale");
    check(cfg.strategy == "buffered" && !cfg.chunk_evidence,
          "workload mismatch cannot promote");

    // Small files and directories never promote from medium/large records.
    in.profiles.profiles.clear();
    auto valid = combination(source, destination);
    auto r1 = record("buffered", 100.0, "medium", 1024);
    auto r2 = record("pipeline", 200.0, "medium", 2048);
    r1.source_class = r2.source_class = source.device_class;
    valid.records = {r1, r2};
    in.profiles.profiles.push_back(valid);

    turbo::SmartRequest small_req;
    small_req.file_size = 1ULL << 20U;
    cfg = turbo::configure_smart(small_req, in);
    check(cfg.strategy == "buffered" && !cfg.chunk_evidence && cfg.chunk_kib == 1024,
          "small file does not promote medium record");

    turbo::SmartRequest dir_req;
    dir_req.source_is_directory = true;
    cfg = turbo::configure_smart(dir_req, in);
    check(cfg.strategy == "buffered" && !cfg.chunk_evidence,
          "directory transfer does not promote single-file record");

    // Misaligned direct record chunk is rejected.
    in.profiles.profiles.front().records[1] = record("direct", 300.0, "medium", 1);
    in.profiles.profiles.front().records[1].source_class = source.device_class;
    cfg = turbo::configure_smart(request, in);
    check(cfg.strategy == "buffered" && !cfg.chunk_evidence,
          "misaligned direct chunk record is rejected");
}

void test_file_categories() {
    check(turbo::file_size_category(0) == "unknown", "category: zero is unknown");
    check(turbo::file_size_category(1 << 20) == "small", "category: 1 MiB is small");
    check(turbo::file_size_category(64ULL << 20U) == "medium", "category: 64 MiB is medium");
    check(turbo::file_size_category(512ULL << 20U) == "large", "category: 512 MiB is large");
}
}  // namespace

int main() {
    test_classification();
    test_fingerprint_invalidation();
    test_candidate_chunks();
    test_automatic_usb_flash_configuration();
    test_automatic_hdd_and_unknown_configuration();
    test_manual_configuration_is_preserved();
    test_validated_combination_promotes_chunk();
    test_category_mismatch_does_not_promote();
    test_stale_combination_is_invalidated();
    test_same_device_and_network_workloads();
    test_promotion_scope();
    test_incompatible_profiles_never_promote();
    test_file_categories();
    if (failures) {
        std::cerr << failures << " smart check(s) failed\n";
        return 1;
    }
    std::cout << "smart unit checks passed\n";
    return 0;
}
