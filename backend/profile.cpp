#include "profile.hpp"

#include <cerrno>
#include <charconv>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <memory>
#include <sstream>
#include <string_view>
#include <system_error>

namespace fs = std::filesystem;

namespace turbo {
namespace {
std::string trim(std::string line) {
    while (!line.empty() && (line.back() == '\r' || line.back() == '\n' || line.back() == ' '))
        line.pop_back();
    std::size_t start = 0;
    while (start < line.size() && line[start] == ' ') ++start;
    return line.substr(start);
}

bool parse_bool(const std::string& value, bool& out) {
    if (value == "1" || value == "true") {
        out = true;
        return true;
    }
    if (value == "0" || value == "false") {
        out = false;
        return true;
    }
    return false;
}

bool parse_unsigned(const std::string& value, std::uint64_t& out) {
    if (value.empty()) return false;
    auto end = value.data() + value.size();
    auto [position, error] = std::from_chars(value.data(), end, out);
    return error == std::errc{} && position == end;
}

bool parse_double(const std::string& value, double& out) {
    if (value.empty()) return false;
    char* end = nullptr;
    errno = 0;
    double parsed = std::strtod(value.c_str(), &end);
    if (errno != 0 || end != value.c_str() + value.size() || !std::isfinite(parsed) ||
        parsed < 0)
        return false;
    out = parsed;
    return true;
}

struct Parser {
    ProfileStore store;
    std::unique_ptr<DeviceProfile> profile;
    std::unique_ptr<StrategyRecord> record;
    std::string error;

    void fail(std::string message) {
        if (error.empty()) error = std::move(message);
    }

    void apply(const std::string& key, const std::string& value) {
        if (record) {
            if (key == "strategy") record->strategy = value;
            else if (key == "mib_s") {
                if (!parse_double(value, record->mib_s)) fail("invalid mib_s value");
            } else if (key == "bytes") {
                std::uint64_t parsed = 0;
                if (!parse_unsigned(value, parsed)) fail("invalid bytes value");
                else record->bytes = parsed;
            } else if (key == "runs") {
                std::uint64_t parsed = 0;
                if (!parse_unsigned(value, parsed) || parsed > 1000000) fail("invalid runs value");
                else record->runs = static_cast<unsigned>(parsed);
            } else if (key == "checksum") {
                if (!parse_bool(value, record->checksum_verified)) fail("invalid checksum value");
            } else if (key == "flush") {
                if (!parse_bool(value, record->flush_included)) fail("invalid flush value");
            } else if (key == "source_class") record->source_class = value;
            else if (key == "destination_class") record->destination_class = value;
            else if (key == "workload") record->workload = value;
            else if (key == "direction") record->direction = value;
            else if (key == "file_category") record->file_category = value;
            else if (key == "chunk_kib") {
                std::uint64_t parsed = 0;
                if (!parse_unsigned(value, parsed) || parsed > 65536) fail("invalid chunk_kib value");
                else record->chunk_kib = static_cast<unsigned>(parsed);
            } else if (key == "preallocate") {
                if (!parse_bool(value, record->preallocate)) fail("invalid preallocate value");
            } else if (key == "cpu_seconds") {
                if (!parse_double(value, record->cpu_seconds)) fail("invalid cpu_seconds value");
            } else if (key == "peak_memory_mib") {
                if (!parse_double(value, record->peak_memory_mib))
                    fail("invalid peak_memory_mib value");
            } else if (key == "integrity") record->integrity = value;
            else if (key == "report") record->report = value;
            else if (key == "recorded") record->recorded = value;
            else fail("unknown record field '" + key + "'");
            return;
        }
        if (!profile) {
            fail("field outside a profile section");
            return;
        }
        if (key == "volume_id") profile->volume_id = value;
        else if (key == "filesystem") profile->filesystem = value;
        else if (key == "device_id") profile->device_id = value;
        else if (key == "fingerprint") profile->fingerprint = value;
        else if (key == "source_fingerprint") profile->source_fingerprint = value;
        else if (key == "source_device_id") profile->source_device_id = value;
        else if (key == "source_class") profile->source_class = value;
        else if (key == "destination_class") profile->destination_class = value;
        else if (key == "workload") profile->workload = value;
        else if (key == "recorded") profile->recorded = value;
        else fail("unknown profile field '" + key + "'");
    }

    void finish_record() {
        if (!record) return;
        if (record->strategy.empty()) fail("record is missing a strategy");
        if (profile) profile->records.push_back(std::move(*record));
        record.reset();
    }

    void finish_profile() {
        if (!profile) return;
        finish_record();
        if (profile->fingerprint.empty()) fail("profile is missing a fingerprint");
        for (const auto& existing : store.profiles)
            if (!existing.fingerprint.empty() && existing.fingerprint == profile->fingerprint &&
                existing.source_fingerprint == profile->source_fingerprint && existing.workload == profile->workload)
                fail("duplicate profile fingerprint '" + profile->fingerprint + "'");
        store.profiles.push_back(std::move(*profile));
        profile.reset();
    }
};
}  // namespace

ProfileLoad load_profiles(const fs::path& file, std::size_t byte_limit) {
    ProfileLoad result;
    std::error_code error;
    if (!fs::exists(file, error)) return result;
    if (!fs::is_regular_file(file, error)) {
        result.error = "profile store is not a regular file";
        return result;
    }
    auto size = fs::file_size(file, error);
    if (error) {
        result.error = "cannot determine profile store size";
        return result;
    }
    if (size > byte_limit) {
        result.error = "profile store exceeds the " + std::to_string(byte_limit) + " byte limit";
        return result;
    }
    std::ifstream stream(file, std::ios::binary);
    if (!stream) {
        result.error = "cannot open profile store";
        return result;
    }
    std::string text(static_cast<std::size_t>(size), '\0');
    stream.read(text.data(), static_cast<std::streamsize>(text.size()));
    if (!stream) {
        result.error = "cannot read profile store";
        return result;
    }

    Parser parser;
    std::istringstream lines(text);
    std::string raw;
    bool header = false;
    while (std::getline(lines, raw)) {
        auto line = trim(std::move(raw));
        if (line.empty() || line[0] == '#') continue;
        if (!header) {
            constexpr std::string_view prefix = "turbo-profile-version=";
            if (line.compare(0, prefix.size(), prefix.data(), prefix.size()) != 0) {
                result.error = "missing turbo-profile-version header";
                return result;
            }
            std::uint64_t version = 0;
            if (!parse_unsigned(line.substr(prefix.size()), version)) {
                result.error = "invalid profile version";
                return result;
            }
            if (version != static_cast<std::uint64_t>(profile_schema_version)) {
                result.error = "unsupported profile version " + std::to_string(version);
                return result;
            }
            result.store.version = profile_schema_version;
            header = true;
            continue;
        }
        if (line == "[profile]") {
            parser.finish_record();
            parser.finish_profile();
            if (parser.error.empty()) parser.profile = std::make_unique<DeviceProfile>();
            continue;
        }
        if (line == "[record]") {
            parser.finish_record();
            if (!parser.profile) {
                result.error = "record outside a profile section";
                return result;
            }
            if (parser.error.empty()) parser.record = std::make_unique<StrategyRecord>();
            continue;
        }
        auto separator = line.find('=');
        if (separator == std::string::npos) {
            result.error = "malformed profile line '" + line.substr(0, 40) + "'";
            return result;
        }
        parser.apply(line.substr(0, separator), line.substr(separator + 1));
        if (!parser.error.empty()) break;
    }
    parser.finish_record();
    parser.finish_profile();
    if (parser.error.empty() && !header)
        parser.error = "missing turbo-profile-version header";
    if (!parser.error.empty()) {
        result.error = std::move(parser.error);
        return result;
    }
    result.store = std::move(parser.store);
    result.loaded = true;
    return result;
}

bool save_profiles(const fs::path& file, const ProfileStore& store, std::string& error) {
    std::error_code ignored;
    if (file.has_parent_path()) fs::create_directories(file.parent_path(), ignored);
    std::ostringstream text;
    text << "turbo-profile-version=" << profile_schema_version << '\n';
    text << std::setprecision(6) << std::fixed;
    for (const auto& profile : store.profiles) {
        text << "[profile]\n";
        text << "volume_id=" << profile.volume_id << '\n';
        text << "filesystem=" << profile.filesystem << '\n';
        text << "device_id=" << profile.device_id << '\n';
        text << "fingerprint=" << profile.fingerprint << '\n';
        text << "source_fingerprint=" << profile.source_fingerprint << '\n';
        text << "source_device_id=" << profile.source_device_id << '\n';
        text << "source_class=" << profile.source_class << '\n';
        text << "destination_class=" << profile.destination_class << '\n';
        text << "workload=" << profile.workload << '\n';
        text << "recorded=" << profile.recorded << '\n';
        for (const auto& record : profile.records) {
            text << "[record]\n";
            text << "strategy=" << record.strategy << '\n';
            text << "mib_s=" << record.mib_s << '\n';
            text << "bytes=" << record.bytes << '\n';
            text << "runs=" << record.runs << '\n';
            text << "checksum=" << (record.checksum_verified ? 1 : 0) << '\n';
            text << "flush=" << (record.flush_included ? 1 : 0) << '\n';
            text << "source_class=" << record.source_class << '\n';
            text << "destination_class=" << record.destination_class << '\n';
            text << "workload=" << record.workload << '\n';
            text << "direction=" << record.direction << '\n';
            text << "file_category=" << record.file_category << '\n';
            text << "chunk_kib=" << record.chunk_kib << '\n';
            text << "preallocate=" << (record.preallocate ? 1 : 0) << '\n';
            if (record.cpu_seconds >= 0) text << "cpu_seconds=" << record.cpu_seconds << '\n';
            if (record.peak_memory_mib >= 0)
                text << "peak_memory_mib=" << record.peak_memory_mib << '\n';
            text << "integrity=" << record.integrity << '\n';
            text << "report=" << record.report << '\n';
            text << "recorded=" << record.recorded << '\n';
        }
    }
    std::ofstream stream(file, std::ios::binary | std::ios::trunc);
    if (!stream || !(stream << text.str()) || !stream.flush()) {
        error = "cannot write profile store";
        return false;
    }
    return true;
}

const DeviceProfile* find_profile(const ProfileStore& store, const std::string& fingerprint) {
    for (const auto& profile : store.profiles)
        if (profile.fingerprint == fingerprint && profile.source_fingerprint.empty()) return &profile;
    return nullptr;
}

std::string default_profile_store() {
#ifdef _WIN32
    const char* base = std::getenv("LOCALAPPDATA");
    if (!base || !*base) return {};
    return (fs::path(base) / "TurboTransfer" / "profiles.v1").string();
#else
    const char* base = std::getenv("XDG_CONFIG_HOME");
    if (base && *base) return (fs::path(base) / "turbotransfer" / "profiles.v1").string();
    const char* home = std::getenv("HOME");
    if (!home || !*home) return {};
    return (fs::path(home) / ".config" / "turbotransfer" / "profiles.v1").string();
#endif
}
}  // namespace turbo
