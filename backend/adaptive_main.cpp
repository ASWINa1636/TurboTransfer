// Read-only capability detection and deterministic strategy planning.
// Nothing here writes payload data or runs a benchmark. The only write is the
// explicit `profile record` command, which persists a caller-supplied result.
#include "capability.hpp"
#include "profile.hpp"
#include "selector.hpp"
#include "smart.hpp"

#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <iostream>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace fs = std::filesystem;

namespace {
std::string json_text(std::string_view value) {
    std::string output = "\"";
    for (unsigned char byte : value) {
        switch (byte) {
        case '"': output += "\\\""; break;
        case '\\': output += "\\\\"; break;
        case '\n': output += "\\n"; break;
        case '\r': output += "\\r"; break;
        case '\t': output += "\\t"; break;
        default:
            if (byte < 0x20) {
                char escape[8];
                std::snprintf(escape, sizeof(escape), "\\u%04x", byte);
                output += escape;
            } else {
                output += static_cast<char>(byte);
            }
        }
    }
    output += '"';
    return output;
}

std::string text(const fs::path& path) {
    auto utf8 = path.u8string();
    return std::string(reinterpret_cast<const char*>(utf8.data()), utf8.size());
}

fs::path as_path(const std::string& value) {
#ifdef _WIN32
    return fs::path(std::u8string(value.begin(), value.end()));
#else
    return fs::path(value);
#endif
}

std::string utc_now() {
    auto now = std::chrono::system_clock::now();
    std::time_t seconds = std::chrono::system_clock::to_time_t(now);
    std::tm parts{};
#ifdef _WIN32
    gmtime_s(&parts, &seconds);
#else
    gmtime_r(&seconds, &parts);
#endif
    char buffer[32];
    std::strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &parts);
    return buffer;
}

void write_volume(std::ostream& out, const turbo::VolumeInfo& volume) {
    out << "{\"path\":" << json_text(volume.path)
        << ",\"mount\":" << json_text(volume.mount)
        << ",\"filesystem\":" << json_text(volume.filesystem)
        << ",\"volume_id\":" << json_text(volume.volume_id)
        << ",\"device_id\":" << json_text(volume.device_id)
        << ",\"bus\":" << json_text(volume.bus)
        << ",\"device_class\":" << json_text(volume.device_class)
        << ",\"kind\":" << json_text(volume.kind)
        << ",\"path_exists\":" << (volume.path_exists ? "true" : "false")
        << ",\"remote\":" << (volume.remote ? "true" : "false")
        << ",\"rotational\":" << (volume.rotational ? "true" : "false")
        << ",\"rotational_known\":" << (volume.rotational_known ? "true" : "false")
        << ",\"removable\":" << (volume.removable ? "true" : "false")
        << ",\"removable_known\":" << (volume.removable_known ? "true" : "false")
        << ",\"free_bytes\":" << volume.free_bytes
        << ",\"total_bytes\":" << volume.total_bytes
        << ",\"logical_sector\":" << volume.logical_sector
        << ",\"physical_sector\":" << volume.physical_sector
        << ",\"alignment_bytes\":" << volume.alignment_bytes
        << ",\"direct_io\":" << (volume.direct_io ? "true" : "false")
        << ",\"direct_io_known\":" << (volume.direct_io_known ? "true" : "false")
        << '}';
}

void write_capabilities(std::ostream& out, const turbo::CapabilityReport& report) {
    out << "{\"schema\":" << report.schema << ",\"source\":";
    write_volume(out, report.source);
    out << ",\"destination\":";
    write_volume(out, report.destination);
    out << ",\"same_volume\":" << (report.same_volume ? "true" : "false")
        << ",\"same_device\":" << (report.same_device ? "true" : "false")
        << ",\"same_device_known\":" << (report.same_device_known ? "true" : "false")
        << ",\"notes\":[";
    for (std::size_t index = 0; index < report.notes.size(); ++index) {
        if (index) out << ',';
        out << json_text(report.notes[index]);
    }
    out << "]}";
}

void write_selection(std::ostream& out, const turbo::Selection& selection) {
    out << "{\"valid\":" << (selection.valid ? "true" : "false")
        << ",\"strategy\":" << json_text(selection.strategy)
        << ",\"level\":" << json_text(turbo::support_level_name(selection.level))
        << ",\"overridden\":" << (selection.overridden ? "true" : "false")
        << ",\"is_fallback\":" << (selection.is_fallback ? "true" : "false")
        << ",\"reason\":" << json_text(selection.reason)
        << ",\"error\":" << json_text(selection.error)
        << ",\"profile_status\":" << json_text(selection.profile_status)
        << ",\"profile_error\":" << json_text(selection.profile_error)
        << ",\"candidates\":[";
    for (std::size_t index = 0; index < selection.candidates.size(); ++index) {
        const auto& candidate = selection.candidates[index];
        if (index) out << ',';
        out << "{\"strategy\":" << json_text(candidate.strategy)
            << ",\"level\":" << json_text(turbo::support_level_name(candidate.level))
            << ",\"capability_ok\":" << (candidate.capability_ok ? "true" : "false")
            << ",\"profile_validated\":" << (candidate.profile_validated ? "true" : "false")
            << ",\"reason\":" << json_text(candidate.reason) << '}';
    }
    out << "]}";
}

void write_profile(std::ostream& out, const turbo::DeviceProfile& profile) {
    out << "{\"volume_id\":" << json_text(profile.volume_id)
        << ",\"filesystem\":" << json_text(profile.filesystem)
        << ",\"device_id\":" << json_text(profile.device_id)
        << ",\"fingerprint\":" << json_text(profile.fingerprint)
        << ",\"source_fingerprint\":" << json_text(profile.source_fingerprint)
        << ",\"source_class\":" << json_text(profile.source_class)
        << ",\"destination_class\":" << json_text(profile.destination_class)
        << ",\"workload\":" << json_text(profile.workload)
        << ",\"recorded\":" << json_text(profile.recorded) << ",\"records\":[";
    for (std::size_t index = 0; index < profile.records.size(); ++index) {
        const auto& record = profile.records[index];
        if (index) out << ',';
        out << "{\"strategy\":" << json_text(record.strategy)
            << ",\"mib_s\":" << record.mib_s
            << ",\"bytes\":" << record.bytes
            << ",\"runs\":" << record.runs
            << ",\"checksum_verified\":" << (record.checksum_verified ? "true" : "false")
            << ",\"flush_included\":" << (record.flush_included ? "true" : "false")
            << ",\"file_category\":" << json_text(record.file_category)
            << ",\"direction\":" << json_text(record.direction)
            << ",\"chunk_kib\":" << record.chunk_kib
            << ",\"preallocate\":" << (record.preallocate ? "true" : "false")
            << ",\"cpu_seconds\":";
        if (record.cpu_seconds >= 0) out << record.cpu_seconds;
        else out << "null";
        out << ",\"peak_memory_mib\":";
        if (record.peak_memory_mib >= 0) out << record.peak_memory_mib;
        else out << "null";
        out << ",\"integrity\":" << json_text(record.integrity)
            << ",\"report\":" << json_text(record.report)
            << ",\"recorded\":" << json_text(record.recorded) << '}';
    }
    out << "]}";
}

[[noreturn]] void usage() {
    std::cerr
        << "Usage:\n"
        << "  turboadapt detect SOURCE [DESTINATION]\n"
        << "  turboadapt plan SOURCE DESTINATION [--override NAME] [--allow-fallback]\n"
        << "                 [--file-size BYTES] [--store PATH] [--no-profile]\n"
        << "  turboadapt profile show [--store PATH]\n"
        << "  turboadapt profile record DESTINATION --strategy NAME --mib-s VALUE\n"
        << "                 --bytes N --runs N [--checksum] [--flush] [--report PATH]\n"
        << "                 [--source PATH --chunk-kib N] [--preallocate] [--integrity METHOD]\n"
        << "                 [--cpu-seconds N] [--peak-memory-mib N] [--store PATH]\n"
        << "Strategies: buffered, preallocate, kernel, async, pipeline, direct\n";
    std::exit(2);
}

bool parse_u64(const std::string& value, std::uint64_t& out) {
    if (value.empty()) return false;
    auto end = value.data() + value.size();
    auto [position, error] = std::from_chars(value.data(), end, out);
    return error == std::errc{} && position == end;
}

bool parse_double(const std::string& value, double& out) {
    if (value.empty()) return false;
    char* end = nullptr;
    out = std::strtod(value.c_str(), &end);
    return end == value.c_str() + value.size() && std::isfinite(out) && out > 0;
}

struct Options {
    std::vector<std::string> positional;
    std::optional<std::string> override_strategy;
    std::optional<std::string> store;
    std::optional<std::uint64_t> file_size;
    bool allow_fallback{};
    bool use_profile{true};
};

Options parse_options(int argc, char** argv, int first) {
    Options options;
    for (int index = first; index < argc; ++index) {
        std::string argument = argv[index];
        auto value = [&](const char* name) {
            if (index + 1 >= argc) {
                std::cerr << name << " requires a value\n";
                std::exit(2);
            }
            return std::string(argv[++index]);
        };
        if (argument == "--override") options.override_strategy = value("--override");
        else if (argument == "--store") options.store = value("--store");
        else if (argument == "--file-size") {
            std::uint64_t size = 0;
            if (!parse_u64(value("--file-size"), size)) {
                std::cerr << "--file-size expects a non-negative integer\n";
                std::exit(2);
            }
            options.file_size = size;
        } else if (argument == "--allow-fallback") options.allow_fallback = true;
        else if (argument == "--no-profile") options.use_profile = false;
        else if (argument.rfind("--", 0) == 0) {
            std::cerr << "Unknown option " << argument << '\n';
            std::exit(2);
        } else {
            options.positional.push_back(argument);
        }
    }
    return options;
}

fs::path store_path(const Options& options) {
    if (options.store) return as_path(*options.store);
    auto fallback = turbo::default_profile_store();
    return fallback.empty() ? fs::path{} : as_path(fallback);
}

int command_detect(int argc, char** argv) {
    auto options = parse_options(argc, argv, 2);
    if (options.positional.empty() || options.positional.size() > 2) usage();
    auto source = as_path(options.positional[0]);
    auto destination = options.positional.size() == 2 ? as_path(options.positional[1]) : source;
    auto report = turbo::detect_capabilities(source, destination);
    std::cout << "{\"schema\":1,\"capabilities\":";
    write_capabilities(std::cout, report);
    std::cout << "}\n";
    return 0;
}

int command_plan(int argc, char** argv) {
    auto options = parse_options(argc, argv, 2);
    if (options.positional.size() != 2) usage();
    auto source = as_path(options.positional[0]);
    auto destination = as_path(options.positional[1]);

    turbo::SelectionInput input;
    input.capabilities = turbo::detect_capabilities(source, destination);

    auto file = store_path(options);
    if (options.use_profile) {
        if (file.empty()) {
            input.profile_error = "no profile store path is available";
        } else {
            auto loaded = turbo::load_profiles(file);
            input.profile_loaded = loaded.loaded;
            input.profile_error = loaded.error;
            input.profiles = std::move(loaded.store);
        }
    }

    turbo::SelectionRequest request;
    request.override_strategy = options.override_strategy.value_or("");
    request.allow_fallback = options.allow_fallback;
    request.file_size = options.file_size.value_or(0);
    request.use_profile = options.use_profile;
    auto selection = turbo::select_strategy(input, request);

    std::cout << "{\"schema\":1,\"capabilities\":";
    write_capabilities(std::cout, input.capabilities);
    std::cout << ",\"profile\":{\"store\":" << json_text(options.use_profile ? text(file) : "")
              << ",\"status\":" << json_text(selection.profile_status)
              << ",\"error\":" << json_text(selection.profile_error)
              << ",\"loaded\":" << (input.profile_loaded ? "true" : "false")
              << ",\"version\":" << input.profiles.version
              << ",\"profiles\":" << input.profiles.profiles.size() << '}'
              << ",\"selection\":";
    write_selection(std::cout, selection);
    std::cout << "}\n";
    if (!selection.valid) std::cerr << selection.error << '\n';
    return selection.valid ? 0 : 3;
}

int command_profile(int argc, char** argv) {
    if (argc < 3) usage();
    std::string verb = argv[2];
    if (verb == "show") {
        auto options = parse_options(argc, argv, 3);
        if (!options.positional.empty()) usage();
        auto file = store_path(options);
        if (file.empty()) {
            std::cout << "{\"schema\":1,\"store\":\"\",\"error\":\"no profile store path is available\"}\n";
            return 1;
        }
        auto loaded = turbo::load_profiles(file);
        std::cout << "{\"schema\":1,\"store\":" << json_text(text(file))
                  << ",\"version\":" << loaded.store.version
                  << ",\"loaded\":" << (loaded.loaded ? "true" : "false")
                  << ",\"error\":" << json_text(loaded.error) << ",\"profiles\":[";
        for (std::size_t index = 0; index < loaded.store.profiles.size(); ++index) {
            if (index) std::cout << ',';
            write_profile(std::cout, loaded.store.profiles[index]);
        }
        std::cout << "]}\n";
        return loaded.error.empty() ? 0 : 1;
    }
    if (verb != "record") usage();

    std::optional<std::string> strategy, report, source;
    turbo::StrategyRecord entry;
    std::optional<double> mib_s;
    std::optional<std::uint64_t> bytes;
    std::optional<std::uint64_t> runs;
    bool checksum = false, flush = false;
    Options options;
    for (int index = 3; index < argc; ++index) {
        std::string argument = argv[index];
        auto value = [&](const char* name) {
            if (index + 1 >= argc) {
                std::cerr << name << " requires a value\n";
                std::exit(2);
            }
            return std::string(argv[++index]);
        };
        if (argument == "--strategy") strategy = value("--strategy");
        else if (argument == "--mib-s") {
            double parsed = 0;
            if (!parse_double(value("--mib-s"), parsed)) {
                std::cerr << "--mib-s expects a positive finite number\n";
                return 2;
            }
            mib_s = parsed;
        } else if (argument == "--bytes") {
            std::uint64_t parsed = 0;
            if (!parse_u64(value("--bytes"), parsed) || parsed == 0) {
                std::cerr << "--bytes expects a positive integer\n";
                return 2;
            }
            bytes = parsed;
        } else if (argument == "--runs") {
            std::uint64_t parsed = 0;
            if (!parse_u64(value("--runs"), parsed) || parsed == 0 || parsed > 1000000) {
                std::cerr << "--runs expects a positive integer\n";
                return 2;
            }
            runs = parsed;
        } else if (argument == "--source") source = value("--source");
        else if (argument == "--chunk-kib") {
            std::uint64_t chunk = 0;
            if (!parse_u64(value("--chunk-kib"), chunk) || chunk < 1 || chunk > 65536)
                return 2;
            entry.chunk_kib = static_cast<unsigned>(chunk);
        } else if (argument == "--preallocate") entry.preallocate = true;
        else if (argument == "--integrity") entry.integrity = value("--integrity");
        else if (argument == "--cpu-seconds" || argument == "--peak-memory-mib") {
            auto& metric = argument == "--cpu-seconds" ? entry.cpu_seconds : entry.peak_memory_mib;
            auto raw = value(argument.c_str());
            if (raw == "0") metric = 0.0;
            else if (!parse_double(raw, metric)) return 2;
        } else if (argument == "--report") report = value("--report");
        else if (argument == "--checksum") checksum = true;
        else if (argument == "--flush") flush = true;
        else if (argument == "--store") options.store = value("--store");
        else if (argument.rfind("--", 0) == 0) {
            std::cerr << "Unknown option " << argument << '\n';
            return 2;
        } else {
            options.positional.push_back(argument);
        }
    }
    if (options.positional.size() != 1) usage();
    if (!strategy || !mib_s || !bytes || !runs) {
        std::cerr << "profile record requires --strategy, --mib-s, --bytes and --runs\n";
        return 2;
    }
    if (!turbo::is_known_strategy(*strategy)) {
        std::cerr << "Unknown strategy '" << *strategy
                  << "'; expected buffered, preallocate, kernel, async, pipeline or direct\n";
        return 2;
    }
    auto file = store_path(options);
    if (file.empty()) {
        std::cerr << "No profile store path is available\n";
        return 1;
    }
    auto destination = as_path(options.positional[0]);
    auto report_caps = turbo::detect_capabilities(source ? as_path(*source) : destination, destination);
    const auto& volume = report_caps.destination;
    if (volume.volume_id == "unknown" || volume.volume_id.empty()) {
        std::cerr << "Cannot profile an unknown destination volume\n";
        return 1;
    }

    auto loaded = turbo::load_profiles(file);
    if (!loaded.error.empty()) {
        std::cerr << "Refusing to overwrite an unusable profile store: " << loaded.error << '\n';
        return 1;
    }
    auto& store = loaded.store;
    auto fingerprint = turbo::capability_fingerprint(volume);
    std::string source_fingerprint;
    if (source) {
        if (report_caps.source.volume_id == "unknown" || report_caps.source.volume_id.empty()
            || !entry.chunk_kib) {
            std::cerr << "A combination record requires a known source and measured chunk size\n";
            return 2;
        }
        source_fingerprint = turbo::capability_fingerprint(report_caps.source);
        entry.source_class = report_caps.source.device_class;
        entry.destination_class = volume.device_class;
        entry.workload = report_caps.source.remote || volume.remote ? "network" :
                         !report_caps.same_device_known ? "unknown" :
                         report_caps.same_device ? "same-device" : "cross-device";
        entry.file_category = turbo::file_size_category(*bytes);
    }
    turbo::DeviceProfile* profile = nullptr;
    for (auto& item : store.profiles)
        if (item.fingerprint == fingerprint && item.source_fingerprint == source_fingerprint &&
            item.workload == entry.workload) profile = &item;
    if (!profile) {
        store.profiles.push_back({});
        profile = &store.profiles.back();
        profile->fingerprint = fingerprint;
    }
    profile->volume_id = volume.volume_id;
    profile->filesystem = volume.filesystem;
    profile->device_id = volume.device_id;
    profile->recorded = utc_now();

    profile->source_fingerprint = source_fingerprint;
    profile->source_device_id = source ? report_caps.source.device_id : "";
    profile->source_class = entry.source_class;
    profile->destination_class = entry.destination_class;
    profile->workload = entry.workload;
    entry.strategy = *strategy;
    entry.mib_s = *mib_s;
    entry.bytes = *bytes;
    entry.runs = static_cast<unsigned>(*runs);
    entry.checksum_verified = checksum;
    entry.flush_included = flush;
    entry.report = report.value_or("");
    entry.recorded = profile->recorded;
    bool replaced = false;
    for (auto& item : profile->records) {
        if (item.strategy == entry.strategy && item.file_category == entry.file_category &&
            item.chunk_kib == entry.chunk_kib && item.preallocate == entry.preallocate) {
            item = entry;
            replaced = true;
        }
    }
    if (!replaced) profile->records.push_back(entry);

    std::string error;
    if (!turbo::save_profiles(file, store, error)) {
        std::cerr << error << '\n';
        return 1;
    }
    std::cout << "{\"schema\":1,\"store\":" << json_text(text(file))
              << ",\"saved\":true,\"updated\":" << (replaced ? "true" : "false")
              << ",\"profile\":";
    write_profile(std::cout, *profile);
    std::cout << "}\n";
    return 0;
}
}  // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t** argv) {
#else
int main(int argc, char** argv) {
#endif
    if (argc < 2) usage();
#ifdef _WIN32
    std::vector<std::string> arguments;
    for (int index = 0; index < argc; ++index) {
        auto utf8 = fs::path(argv[index]).u8string();
        arguments.emplace_back(reinterpret_cast<const char*>(utf8.data()), utf8.size());
    }
    std::vector<char*> pointers;
    for (auto& item : arguments) pointers.push_back(item.data());
    pointers.push_back(nullptr);
    int count = static_cast<int>(arguments.size());
    char** values = pointers.data();
#else
    int count = argc;
    char** values = argv;
#endif
    std::string command = values[1];
    try {
        if (command == "detect") return command_detect(count, values);
        if (command == "plan") return command_plan(count, values);
        if (command == "profile") return command_profile(count, values);
    } catch (const std::exception& error) {
        std::cerr << "turboadapt failed: " << error.what() << '\n';
        return 1;
    }
    usage();
}
