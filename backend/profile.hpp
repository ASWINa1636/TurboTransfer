#pragma once

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace turbo {
constexpr int profile_schema_version = 2;

// One measured strategy result. A record is only usable for automatic
// selection when it has repeated, checksum-verified, flush-inclusive evidence.
// The combination fields let a profile describe one source/destination pair,
// workload, direction and file-size category rather than a bare strategy name.
struct StrategyRecord {
    std::string strategy;
    double mib_s{};
    std::uint64_t bytes{};
    unsigned runs{};
    bool checksum_verified{};
    bool flush_included{};
    std::string source_class;
    std::string destination_class;
    std::string workload;       // same-device or cross-device
    std::string direction{"source-to-destination"};
    std::string file_category;  // small, medium or large
    unsigned chunk_kib{};
    bool preallocate{};
    double cpu_seconds{-1.0};
    double peak_memory_mib{-1.0};
    std::string integrity;      // e.g. sha256, empty when unreported
    std::string report;
    std::string recorded;
};

struct DeviceProfile {
    std::string volume_id;
    std::string filesystem;
    std::string device_id;
    // Destination fingerprint remains the primary key used by the selector.
    std::string fingerprint;
    // Optional source side and workload make a profile a validated combination.
    std::string source_fingerprint;
    std::string source_device_id;
    std::string source_class;
    std::string destination_class;
    std::string workload;
    std::string recorded;
    std::vector<StrategyRecord> records;
};

struct ProfileStore {
    int version{profile_schema_version};
    std::vector<DeviceProfile> profiles;
};

struct ProfileLoad {
    ProfileStore store;
    bool loaded{};
    std::string error;  // Non-empty means the store exists but cannot be trusted.
};

// A missing store is not an error: loaded=false, error empty. Oversized,
// malformed or differently versioned stores are rejected without use.
ProfileLoad load_profiles(const std::filesystem::path& file,
                          std::size_t byte_limit = 1U << 20U);

// Writes the whole store. Returns false and fills error on failure.
bool save_profiles(const std::filesystem::path& file, const ProfileStore& store,
                   std::string& error);

const DeviceProfile* find_profile(const ProfileStore& store, const std::string& fingerprint);

// Per-user default location; no directory is created until a record is saved.
std::string default_profile_store();
}
