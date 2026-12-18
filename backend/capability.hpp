#pragma once

#include <cstdint>
#include <filesystem>
#include <string>
#include <string_view>
#include <vector>

namespace turbo {
// Read-only description of one endpoint of a transfer. Detection never writes
// payload data and never runs a timed benchmark.
struct VolumeInfo {
    std::string path;          // Canonical path as inspected.
    std::string mount;         // Volume root or mount point; "unknown" if not found.
    std::string filesystem;    // Platform filesystem name; "unknown" if not found.
    std::string volume_id;     // Volume GUID, or major:minor on POSIX.
    std::string device_id;     // Physical device identity; "unknown" if undetectable.
    std::string kind{"unknown"};  // fixed, removable, network, memory, unknown.
    // Connection bus when the platform reports it: usb, sata, nvme, network,
    // virtual, unknown. A USB connection alone never means flash storage.
    std::string bus{"unknown"};
    // Derived storage class: usb_flash, usb_ssd, external_hdd, internal_hdd,
    // sata_ssd, nvme_ssd, network or unknown. Unknown hardware stays unknown.
    std::string device_class{"unknown"};
    bool path_exists{};
    bool remote{};
    bool rotational{};
    bool rotational_known{};
    bool removable{};
    bool removable_known{};
    std::uint64_t free_bytes{};
    std::uint64_t total_bytes{};
    unsigned logical_sector{};
    unsigned physical_sector{};
    unsigned alignment_bytes{};  // Direct-I/O requirement; 0 means unknown.
    bool direct_io{};
    bool direct_io_known{};
};

// Human-readable label for a device class. Unknown values stay "Unknown".
const char* device_class_label(std::string_view device_class);

// Pure classifier over already-read metadata. Exposed so tests can cover
// USB flash, USB HDD/SSD, SATA, NVMe, network and unknown combinations without
// touching real hardware.
std::string classify_device(const VolumeInfo& volume);

struct CapabilityReport {
    unsigned schema{1};
    VolumeInfo source;
    VolumeInfo destination;
    bool same_volume{};
    bool same_device{};
    bool same_device_known{};
    std::vector<std::string> notes;
};

// Inspects both paths. Existing ancestors are used when a destination does not
// exist yet. All operations are metadata reads; nothing is created or written.
CapabilityReport detect_capabilities(const std::filesystem::path& source,
                                     const std::filesystem::path& destination);

// Inspects one endpoint. Used when only the source or destination is chosen.
VolumeInfo inspect_volume(const std::filesystem::path& path);

// Stable hash of the capability fields that invalidate a device profile.
std::string capability_fingerprint(const VolumeInfo& volume);
}
