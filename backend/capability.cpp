#include "capability.hpp"

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <string_view>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#else
#include <cerrno>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/vfs.h>
#include <sys/sysmacros.h>
#endif

namespace fs = std::filesystem;

namespace turbo {
namespace {
constexpr std::size_t metadata_limit = 4096;

std::uint64_t fnv1a(std::string_view text) {
    std::uint64_t hash = 1469598103934665603ULL;
    for (unsigned char byte : text) {
        hash ^= byte;
        hash *= 1099511628211ULL;
    }
    return hash;
}

bool unknown(const std::string& value) { return value.empty() || value == "unknown"; }

std::string path_text(const fs::path& path) {
#ifdef _WIN32
    // Native wide path to UTF-8 for stable JSON output.
    const auto& wide = path.native();
    if (wide.empty()) return {};
    int size = WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()),
                                   nullptr, 0, nullptr, nullptr);
    if (size <= 0) return {};
    std::string output(static_cast<std::size_t>(size), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()),
                        output.data(), size, nullptr, nullptr);
    return output;
#else
    return path.string();
#endif
}

fs::path nearest_existing(const fs::path& path) {
    std::error_code error;
    auto current = path;
    while (!current.empty() && !fs::exists(current, error)) {
        auto parent = current.parent_path();
        if (parent == current) break;
        current = parent;
    }
    return current;
}

std::string read_metadata(const fs::path& path) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream) return {};
    std::string text(metadata_limit, '\0');
    stream.read(text.data(), static_cast<std::streamsize>(text.size()));
    text.resize(static_cast<std::size_t>(stream.gcount()));
    while (!text.empty() && (text.back() == '\n' || text.back() == '\r')) text.pop_back();
    return text;
}

#ifdef _WIN32
std::string utf8(const std::wstring& text) {
    if (text.empty()) return {};
    int size = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
                                   nullptr, 0, nullptr, nullptr);
    if (size <= 0) return {};
    std::string output(static_cast<std::size_t>(size), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
                        output.data(), size, nullptr, nullptr);
    return output;
}

void read_device_identity(VolumeInfo& volume, const fs::path& probe,
                          const std::wstring& root, const std::wstring& volume_path) {
    // Opening a volume GUID requires elevation here, but the DOS device name
    // works with zero access for fixed/removable drive letters.
    std::wstring device;
    if (root.size() >= 2 && root[1] == L':')
        device = std::wstring(L"\\\\.\\") + root.substr(0, 2);
    HANDLE handle = INVALID_HANDLE_VALUE;
    if (!device.empty())
        handle = CreateFileW(device.c_str(), 0, FILE_SHARE_READ | FILE_SHARE_WRITE,
                             nullptr, OPEN_EXISTING, 0, nullptr);
    if (handle == INVALID_HANDLE_VALUE && !volume_path.empty())
        handle = CreateFileW(volume_path.c_str(), 0,
                             FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr,
                             OPEN_EXISTING, 0, nullptr);
    if (handle != INVALID_HANDLE_VALUE) {
        STORAGE_DEVICE_NUMBER number{};
        DWORD returned = 0;
        if (DeviceIoControl(handle, IOCTL_STORAGE_GET_DEVICE_NUMBER, nullptr, 0,
                            &number, sizeof(number), &returned, nullptr))
            volume.device_id = "disk" + std::to_string(number.DeviceNumber);

        STORAGE_PROPERTY_QUERY query{};
        query.PropertyId = StorageDeviceSeekPenaltyProperty;
        query.QueryType = PropertyStandardQuery;
        DEVICE_SEEK_PENALTY_DESCRIPTOR penalty{};
        if (DeviceIoControl(handle, IOCTL_STORAGE_QUERY_PROPERTY, &query, sizeof(query),
                            &penalty, sizeof(penalty), &returned, nullptr)) {
            volume.rotational = penalty.IncursSeekPenalty != FALSE;
            volume.rotational_known = true;
        }

        // The device descriptor is the reliable source for bus type and
        // removable media. A USB enclosure can contain flash, an SSD or an HDD.
        alignas(STORAGE_DEVICE_DESCRIPTOR) std::array<unsigned char, 4096> buffer{};
        query.PropertyId = StorageDeviceProperty;
        query.QueryType = PropertyStandardQuery;
        if (DeviceIoControl(handle, IOCTL_STORAGE_QUERY_PROPERTY, &query, sizeof(query),
                            buffer.data(), static_cast<DWORD>(buffer.size()), &returned,
                            nullptr) && returned >= sizeof(STORAGE_DEVICE_DESCRIPTOR)) {
            const auto* descriptor =
                reinterpret_cast<const STORAGE_DEVICE_DESCRIPTOR*>(buffer.data());
            volume.removable = descriptor->RemovableMedia != FALSE;
            volume.removable_known = true;
            if (volume.kind == "unknown")
                volume.kind = volume.removable ? "removable" : "fixed";
            switch (descriptor->BusType) {
            case BusTypeUsb: volume.bus = "usb"; break;
            case BusTypeSata: volume.bus = "sata"; break;
            case BusTypeNvme: volume.bus = "nvme"; break;
            case BusTypeVirtual:
            case BusTypeFileBackedVirtual: volume.bus = "virtual"; break;
            default: break;
            }
        }
        CloseHandle(handle);
    }

    HANDLE file = CreateFileW(probe.c_str(), FILE_READ_ATTRIBUTES,
                              FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                              nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, nullptr);
    if (file != INVALID_HANDLE_VALUE) {
        FILE_STORAGE_INFO storage{};
        FILE_ALIGNMENT_INFO alignment{};
        if (GetFileInformationByHandleEx(file, FileStorageInfo, &storage, sizeof(storage))) {
            if (storage.LogicalBytesPerSector) {
                // Match the probe: NO_BUFFERING needs the strictest of the
                // logical sector, physical performance sector and handle alignment.
                unsigned required = storage.LogicalBytesPerSector;
                required = std::max(required, static_cast<unsigned>(
                                                  storage.PhysicalBytesPerSectorForPerformance));
                if (GetFileInformationByHandleEx(file, FileAlignmentInfo, &alignment,
                                                 sizeof(alignment)))
                    required = std::max(required,
                                        static_cast<unsigned>(alignment.AlignmentRequirement + 1));
                volume.alignment_bytes = required;
                volume.direct_io = true;
                volume.direct_io_known = true;
            }
            volume.physical_sector = storage.PhysicalBytesPerSectorForPerformance;
        }
        CloseHandle(file);
    }
}

VolumeInfo inspect(const fs::path& input) {
    VolumeInfo volume;
    std::error_code error;
    auto canonical = fs::weakly_canonical(input, error);
    if (error) {
        canonical = input;
        error.clear();
    }
    volume.path = path_text(canonical);
    volume.path_exists = fs::exists(input, error);
    auto probe = nearest_existing(canonical);
    if (probe.empty()) return volume;

    std::array<wchar_t, 32768> root{};
    if (!GetVolumePathNameW(probe.c_str(), root.data(), static_cast<DWORD>(root.size())))
        return volume;
    volume.mount = utf8(root.data());

    std::array<wchar_t, 32768> guid{};
    std::wstring volume_path;
    if (GetVolumeNameForVolumeMountPointW(root.data(), guid.data(),
                                          static_cast<DWORD>(guid.size()))) {
        volume.volume_id = utf8(guid.data());
        volume_path = guid.data();
    }

    std::array<wchar_t, MAX_PATH + 1> filesystem{};
    DWORD serial = 0, maximum = 0, flags = 0;
    if (GetVolumeInformationW(root.data(), nullptr, 0, &serial, &maximum, &flags,
                              filesystem.data(), static_cast<DWORD>(filesystem.size())))
        volume.filesystem = utf8(filesystem.data());

    ULARGE_INTEGER available{}, total{}, free_total{};
    if (GetDiskFreeSpaceExW(root.data(), &available, &total, &free_total)) {
        volume.free_bytes = available.QuadPart;
        volume.total_bytes = total.QuadPart;
    }
    DWORD sectors_per_cluster = 0, bytes_per_sector = 0, free_clusters = 0, clusters = 0;
    if (GetDiskFreeSpaceW(root.data(), &sectors_per_cluster, &bytes_per_sector,
                          &free_clusters, &clusters))
        volume.logical_sector = bytes_per_sector;

    switch (GetDriveTypeW(root.data())) {
    case DRIVE_REMOVABLE:
        volume.kind = "removable";
        volume.removable = true;
        volume.removable_known = true;
        break;
    case DRIVE_FIXED:
        volume.kind = "fixed";
        volume.removable = false;
        volume.removable_known = true;
        break;
    case DRIVE_REMOTE:
        volume.kind = "network";
        volume.remote = true;
        volume.bus = "network";
        break;
    case DRIVE_RAMDISK:
        volume.kind = "memory";
        break;
    default:
        volume.kind = "unknown";
        break;
    }
    read_device_identity(volume, probe, std::wstring(root.data()), volume_path);
    volume.device_class = classify_device(volume);
    return volume;
}
#else
std::string filesystem_name(unsigned long type) {
    switch (type) {
    case 0xEF53UL: return "ext4";
    case 0x58465342UL: return "xfs";
    case 0x9123683EUL: return "btrfs";
    case 0x4D44UL: return "vfat";
    case 0x2011BAB0UL: return "exfat";
    case 0x5346544EUL: return "ntfs";
    case 0x01021994UL: return "tmpfs";
    case 0x858458F6UL: return "ramfs";
    case 0x6969UL: return "nfs";
    case 0xFF534D42UL: return "cifs";
    case 0xFE534D42UL: return "smb";
    case 0x01021997UL: return "9p";
    case 0x794C7630UL: return "overlayfs";
    case 0x2FC12FC1UL: return "zfs";
    case 0x73636673UL: return "fuse";
    default: return "unknown";
    }
}

bool remote_filesystem(const std::string& name) {
    return name == "nfs" || name == "cifs" || name == "smb" || name == "9p";
}

std::string decode_mount_field(const std::string& field) {
    std::string output;
    output.reserve(field.size());
    for (std::size_t index = 0; index < field.size(); ++index) {
        if (field[index] == '\\' && index + 3 < field.size() &&
            field[index + 1] >= '0' && field[index + 1] <= '7' &&
            field[index + 2] >= '0' && field[index + 2] <= '7' &&
            field[index + 3] >= '0' && field[index + 3] <= '7') {
            output.push_back(static_cast<char>((field[index + 1] - '0') * 64 +
                                               (field[index + 2] - '0') * 8 +
                                               (field[index + 3] - '0')));
            index += 3;
        } else {
            output.push_back(field[index]);
        }
    }
    return output;
}

std::string mount_point(unsigned major_number, unsigned minor_number) {
    std::ifstream stream("/proc/self/mountinfo");
    std::string line;
    while (std::getline(stream, line)) {
        std::istringstream fields(line);
        std::string identifier, parent, device, root, mount;
        if (!(fields >> identifier >> parent >> device >> root >> mount)) continue;
        unsigned candidate_major = 0, candidate_minor = 0;
        if (std::sscanf(device.c_str(), "%u:%u", &candidate_major, &candidate_minor) != 2)
            continue;
        if (candidate_major == major_number && candidate_minor == minor_number)
            return decode_mount_field(mount);
    }
    return {};
}

void read_sysfs_identity(VolumeInfo& volume, unsigned major_number, unsigned minor_number) {
    std::error_code error;
    auto link = fs::path("/sys/dev/block") /
                (std::to_string(major_number) + ":" + std::to_string(minor_number));
    auto resolved = fs::canonical(link, error);
    if (error || resolved.empty()) return;
    auto disk_path = fs::exists(resolved / "partition", error) ? resolved.parent_path() : resolved;
    auto disk = disk_path.filename().string();
    if (disk.empty()) return;
    volume.device_id = disk;

    auto attributes = fs::path("/sys/class/block") / disk;
    auto rotational = read_metadata(attributes / "queue/rotational");
    if (rotational == "0" || rotational == "1") {
        volume.rotational = rotational == "1";
        volume.rotational_known = true;
    }
    auto logical = read_metadata(attributes / "queue/logical_block_size");
    if (!logical.empty()) {
        auto value = std::strtoul(logical.c_str(), nullptr, 10);
        if (value > 0 && value <= 65536) {
            volume.alignment_bytes = static_cast<unsigned>(value);
            volume.logical_sector = static_cast<unsigned>(value);
        }
    }
    auto physical = read_metadata(attributes / "queue/physical_block_size");
    if (!physical.empty()) {
        auto value = std::strtoul(physical.c_str(), nullptr, 10);
        if (value > 0 && value <= 65536) volume.physical_sector = static_cast<unsigned>(value);
    }
    auto removable = read_metadata(attributes / "removable");
    if (removable == "0" || removable == "1") {
        volume.removable = removable == "1";
        volume.removable_known = true;
        if (volume.removable) {
            volume.kind = "removable";
        } else if (volume.kind == "unknown") {
            volume.kind = "fixed";
        }
    }

    // Best-effort transport information. WSL and virtual block devices often
    // expose no physical bus, in which case the class stays unknown.
    auto resolved_text = resolved.string();
    if (disk.rfind("nvme", 0) == 0 || resolved_text.find("/nvme") != std::string::npos) {
        volume.bus = "nvme";
    } else if (resolved_text.find("/usb") != std::string::npos) {
        volume.bus = "usb";
    } else if (resolved_text.find("/ata") != std::string::npos ||
               resolved_text.find("/sata") != std::string::npos) {
        volume.bus = "sata";
    } else if (resolved_text.find("/virtual") != std::string::npos ||
               disk.rfind("vd", 0) == 0) {
        volume.bus = "virtual";
    }
}

VolumeInfo inspect(const fs::path& input) {
    VolumeInfo volume;
    std::error_code error;
    auto canonical = fs::weakly_canonical(input, error);
    if (error) {
        canonical = input;
        error.clear();
    }
    volume.path = path_text(canonical);
    volume.path_exists = fs::exists(input, error);
    auto probe = nearest_existing(canonical);
    if (probe.empty()) return volume;

    struct stat status {};
    if (::stat(probe.c_str(), &status) != 0) return volume;
    unsigned major_number = major(status.st_dev);
    unsigned minor_number = minor(status.st_dev);
    volume.volume_id = std::to_string(major_number) + ":" + std::to_string(minor_number);
    volume.mount = mount_point(major_number, minor_number);

    struct statvfs space {};
    if (::statvfs(probe.c_str(), &space) == 0) {
        volume.total_bytes = static_cast<std::uint64_t>(space.f_blocks) * space.f_frsize;
        volume.free_bytes = static_cast<std::uint64_t>(space.f_bavail) * space.f_frsize;
    }
    struct statfs type {};
    if (::statfs(probe.c_str(), &type) == 0)
        volume.filesystem = filesystem_name(static_cast<unsigned long>(type.f_type));

    read_sysfs_identity(volume, major_number, minor_number);
    if (volume.filesystem == "tmpfs" || volume.filesystem == "ramfs") {
        volume.kind = "memory";
        volume.direct_io = false;
        volume.direct_io_known = true;
        volume.alignment_bytes = 0;
    } else if (remote_filesystem(volume.filesystem)) {
        volume.kind = "network";
        volume.remote = true;
        volume.bus = "network";
        volume.direct_io_known = false;
    } else if (volume.filesystem == "unknown" || volume.filesystem == "overlayfs" ||
               volume.filesystem == "fuse") {
        // The backing device cannot be verified through sysfs here.
        volume.direct_io_known = false;
    } else if (volume.alignment_bytes) {
        volume.direct_io = true;
        volume.direct_io_known = true;
    }
    volume.device_class = classify_device(volume);
    return volume;
}
#endif
}  // namespace

const char* device_class_label(std::string_view device_class) {
    if (device_class == "usb_flash") return "USB flash storage";
    if (device_class == "usb_ssd") return "USB SSD";
    if (device_class == "external_hdd") return "External HDD";
    if (device_class == "internal_hdd") return "Internal HDD";
    if (device_class == "sata_ssd") return "SATA SSD";
    if (device_class == "nvme_ssd") return "NVMe SSD";
    if (device_class == "network") return "Network storage";
    return "Unknown storage";
}

std::string classify_device(const VolumeInfo& volume) {
    if (volume.remote || volume.kind == "network" || volume.bus == "network") return "network";
    if (volume.kind == "memory") return "unknown";
    if (volume.bus == "usb") {
        // Seek penalty separates a USB hard disk from solid-state USB storage,
        // and removable media separates USB flash from a USB SSD. When
        // rotational status is unknown (a USB bridge/enclosure/reader may omit
        // it), keep device_class unknown instead of assuming flash.
        if (!volume.rotational_known) return "unknown";
        if (volume.rotational) return "external_hdd";
        const bool removable_known =
            volume.removable_known || volume.kind == "removable" || volume.kind == "fixed";
        const bool is_removable =
            volume.removable_known ? volume.removable : (volume.kind == "removable");
        if (!removable_known) return "unknown";
        return is_removable ? "usb_flash" : "usb_ssd";
    }
    if (volume.bus == "nvme") {
        if (volume.rotational_known && volume.rotational) return "unknown";
        return "nvme_ssd";
    }
    if (volume.bus == "sata") {
        if (!volume.rotational_known) return "unknown";
        return volume.rotational ? "internal_hdd" : "sata_ssd";
    }
    return "unknown";
}

CapabilityReport detect_capabilities(const fs::path& source, const fs::path& destination) {
    CapabilityReport report;
    report.source = inspect(source);
    report.destination = inspect(destination);
    report.same_volume = !unknown(report.source.volume_id) &&
                         report.source.volume_id == report.destination.volume_id;
    report.same_device_known = !unknown(report.source.device_id) &&
                               !unknown(report.destination.device_id);
    report.same_device = report.same_device_known &&
                         report.source.device_id == report.destination.device_id;
    if (unknown(report.source.volume_id))
        report.notes.push_back("source volume identity unknown; profiles are unavailable for it");
    if (unknown(report.destination.volume_id))
        report.notes.push_back("destination volume identity unknown; profiles are disabled");
    if (report.same_volume)
        report.notes.push_back("source and destination are on the same volume; cache effects apply");
    if (report.same_device && !report.same_volume)
        report.notes.push_back("source and destination share a physical device");
    if (!report.destination.direct_io_known)
        report.notes.push_back("direct I/O support is unknown for the destination; buffered fallback applies");
    if (report.source.bus == "usb" && !report.source.rotational_known)
        report.notes.push_back(
            "source USB rotational state is unknown so flash vs HDD cannot be distinguished");
    if (report.destination.bus == "usb" && !report.destination.rotational_known)
        report.notes.push_back(
            "destination USB rotational state is unknown so flash vs HDD cannot be distinguished");
    return report;
}

VolumeInfo inspect_volume(const fs::path& path) { return inspect(path); }

std::string capability_fingerprint(const VolumeInfo& volume) {
    std::string canonical = "capability-v2|";
    canonical += volume.volume_id + "|" + volume.filesystem + "|" + volume.device_id + "|";
    canonical += volume.bus + "|" + volume.device_class + "|";
    canonical += std::to_string(volume.alignment_bytes) + "|";
    canonical += volume.direct_io ? "1|" : "0|";
    canonical += volume.remote ? "1|" : "0|";
    canonical += volume.rotational_known ? (volume.rotational ? "1|" : "0|") : "?|";
    canonical += volume.removable_known ? (volume.removable ? "1" : "0") : "?";
    std::array<char, 17> text{};
    std::snprintf(text.data(), text.size(), "%016llx",
                  static_cast<unsigned long long>(fnv1a(canonical)));
    return text.data();
}
}  // namespace turbo
