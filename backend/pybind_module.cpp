// Optional pybind11 bridge. Python orchestrates the transfer and receives
// bounded progress notifications; all payload bytes move inside the native
// engine with the GIL released.
#include "engine.hpp"

#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <chrono>
#include <filesystem>
#include <optional>
#include <string>

namespace py = pybind11;
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;

namespace {
fs::path as_path(const std::string& value) {
#ifdef _WIN32
    return fs::path(std::u8string(value.begin(), value.end()));
#else
    return fs::path(value);
#endif
}

std::string text(const fs::path& path) {
    auto utf8 = path.u8string();
    return std::string(reinterpret_cast<const char*>(utf8.data()), utf8.size());
}

py::dict volume_dict(const turbo::VolumeInfo& item) {
    py::dict out;
    out["path"] = item.path;
    out["mount"] = item.mount;
    out["filesystem"] = item.filesystem;
    out["volume_id"] = item.volume_id;
    out["device_id"] = item.device_id;
    out["kind"] = item.kind;
    out["bus"] = item.bus;
    out["device_class"] = item.device_class;
    out["device_class_label"] = turbo::device_class_label(item.device_class);
    out["path_exists"] = item.path_exists;
    out["remote"] = item.remote;
    out["rotational"] = item.rotational;
    out["rotational_known"] = item.rotational_known;
    out["removable"] = item.removable;
    out["removable_known"] = item.removable_known;
    out["free_bytes"] = item.free_bytes;
    out["total_bytes"] = item.total_bytes;
    out["logical_sector"] = item.logical_sector;
    out["physical_sector"] = item.physical_sector;
    out["alignment_bytes"] = item.alignment_bytes;
    out["direct_io"] = item.direct_io;
    out["direct_io_known"] = item.direct_io_known;
    return out;
}

py::dict capabilities_dict(const turbo::CapabilityReport& report) {
    py::dict out;
    out["source"] = volume_dict(report.source);
    out["destination"] = volume_dict(report.destination);
    out["same_volume"] = report.same_volume;
    out["same_device"] = report.same_device;
    out["same_device_known"] = report.same_device_known;
    out["notes"] = report.notes;
    return out;
}

py::dict smart_dict(const turbo::SmartConfig& config) {
    py::dict out;
    out["valid"] = config.valid;
    out["error"] = config.error;
    out["source_class"] = config.source_class;
    out["source_class_label"] = turbo::device_class_label(config.source_class);
    out["destination_class"] = config.destination_class;
    out["destination_class_label"] = turbo::device_class_label(config.destination_class);
    out["source_bus"] = config.source_bus;
    out["destination_bus"] = config.destination_bus;
    out["source_filesystem"] = config.source_filesystem;
    out["destination_filesystem"] = config.destination_filesystem;
    out["workload"] = config.workload;
    out["bottleneck"] = config.bottleneck;
    out["mode"] = config.mode;
    out["strategy"] = config.strategy;
    out["level"] = config.level;
    out["chunk_kib"] = config.chunk_kib;
    out["preallocate"] = config.preallocate;
    out["buffered_fallback"] = config.buffered_fallback;
    out["chunk_evidence"] = config.chunk_evidence;
    out["preallocate_evidence"] = config.preallocate_evidence;
    out["profile_status"] = config.profile_status;
    out["profile_error"] = config.profile_error;
    out["reason"] = config.reason;
    out["notes"] = config.notes;
    return out;
}

py::dict selection_dict(const turbo::Selection& selection) {
    py::dict out;
    out["valid"] = selection.valid;
    out["error"] = selection.error;
    out["strategy"] = selection.strategy;
    out["level"] = turbo::support_level_name(selection.level);
    out["overridden"] = selection.overridden;
    out["is_fallback"] = selection.is_fallback;
    out["reason"] = selection.reason;
    out["profile_status"] = selection.profile_status;
    out["profile_error"] = selection.profile_error;
    py::list candidates;
    for (const auto& candidate : selection.candidates) {
        py::dict item;
        item["strategy"] = candidate.strategy;
        item["level"] = turbo::support_level_name(candidate.level);
        item["capability_ok"] = candidate.capability_ok;
        item["profile_validated"] = candidate.profile_validated;
        item["reason"] = candidate.reason;
        candidates.append(item);
    }
    out["candidates"] = candidates;
    return out;
}

py::dict plan_dict(const turbo::TransferPlan& plan) {
    py::dict out;
    out["valid"] = plan.valid;
    out["error"] = plan.error;
    out["requested"] = plan.requested;
    out["strategy"] = plan.strategy;
    out["level"] = plan.level;
    out["overridden"] = plan.overridden;
    out["fallback"] = plan.fallback;
    out["reason"] = plan.reason;
    out["profile_status"] = plan.profile_status;
    out["notes"] = plan.notes;
    out["bytes"] = plan.bytes;
    out["files"] = plan.files;
    out["source_is_directory"] = plan.source_is_directory;
    out["resume_supported"] = plan.resume_supported;
    out["chunk_kib"] = plan.chunk_kib;
    out["preallocate"] = plan.preallocate;
    out["allow_fallback"] = plan.allow_fallback;
    out["smart"] = plan.smart;
    out["smart_config"] = smart_dict(plan.smart_config);
    out["capabilities"] = capabilities_dict(plan.capabilities);
    out["selection"] = selection_dict(plan.selection);
    return out;
}

py::dict outcome_dict(const turbo::TransferOutcome& outcome) {
    py::dict out;
    out["bytes"] = outcome.bytes;
    out["files"] = outcome.files;
    out["verified"] = outcome.verified;
    out["cancelled"] = outcome.cancelled;
    out["resumed"] = outcome.resumed;
    out["resumed_from"] = outcome.resumed_from;
    out["fallback"] = outcome.fallback;
    out["errors"] = outcome.errors;
    out["first_error"] = outcome.first_error;
    out["strategy_requested"] = outcome.strategy_requested;
    out["strategy_used"] = outcome.strategy_used;
    out["notes"] = outcome.notes;
    out["write_seconds"] = outcome.write_seconds;
    out["source_read_seconds"] = outcome.source_read_seconds;
    out["source_read_max_seconds"] = outcome.source_read_max_seconds;
    out["source_read_calls"] = outcome.source_read_calls;
    out["destination_write_seconds"] = outcome.destination_write_seconds;
    out["destination_write_max_seconds"] = outcome.destination_write_max_seconds;
    out["destination_write_calls"] = outcome.destination_write_calls;
    out["kernel_copy_seconds"] = outcome.kernel_copy_seconds;
    out["kernel_copy_max_seconds"] = outcome.kernel_copy_max_seconds;
    out["kernel_copy_calls"] = outcome.kernel_copy_calls;
    out["checkpoint_flush_seconds"] = outcome.checkpoint_flush_seconds;
    out["checkpoint_save_seconds"] = outcome.checkpoint_save_seconds;
    out["checkpoint_hash_seconds"] = outcome.checkpoint_hash_seconds;
    out["final_flush_seconds"] = outcome.final_flush_seconds;
    out["verify_seconds"] = outcome.verify_seconds;
    out["publish_seconds"] = outcome.publish_seconds;
    out["checkpoint_count"] = outcome.checkpoint_count;
    return out;
}

py::dict progress_dict(const turbo::TransferProgress& progress) {
    static const char* names[] = {"copying", "flushing", "publishing", "verifying", "verified"};
    const char* phase_name = names[static_cast<int>(progress.phase)];
    py::dict out;
    out["phase"] = phase_name;
    out["subphase"] = progress.subphase.empty() ? std::string(phase_name) : progress.subphase;
    out["bytes_done"] = progress.bytes_done;
    out["bytes_total"] = progress.bytes_total;
    out["files_done"] = progress.files_done;
    out["files_total"] = progress.files_total;
    out["current"] = text(progress.current);
    return out;
}

turbo::TransferRequest make_request(const std::string& source, const std::string& destination,
                                    const std::string& strategy, bool allow_fallback,
                                    bool use_profile, bool verify, bool resume,
                                    bool preallocate, unsigned retries, unsigned chunk_kib,
                                    bool smart = false) {
    turbo::TransferRequest request;
    request.source = as_path(source);
    request.destination = as_path(destination);
    request.strategy = strategy;
    request.allow_fallback = allow_fallback;
    request.use_profile = use_profile;
    request.verify = verify;
    request.resume = resume;
    request.preallocate = preallocate;
    request.retries = retries;
    request.chunk_kib = chunk_kib;
    request.smart = smart;
    return request;
}

// At most one Python cancellation query per 20 ms. The native copy checks much
// more often; a throttled Python call keeps the payload path independent of
// interpreter latency while still reacting promptly. The py::object is owned by
// the binding call and outlives the GIL-released run, so the callback holds a
// reference: copies of this std::function are destroyed without the GIL and
// must not own Python objects.
std::function<bool()> cancellation_bridge(const py::object& cancelled, Clock::time_point& last) {
    if (cancelled.is_none()) return {};
    return [&cancelled, &last] {
        auto now = Clock::now();
        if (now - last < std::chrono::milliseconds(20)) return false;
        last = now;
        py::gil_scoped_acquire acquire;
        return cancelled().cast<bool>();
    };
}
}  // namespace

PYBIND11_MODULE(turbotransfer, module) {
    module.doc() =
        "TurboTransfer native engine. Payload data stays in C++; Python only sends "
        "requests and receives bounded progress events.";
    // The GUI checks this before invoking plan() so an older extension fails
    // with an actionable module-path diagnostic instead of a pybind TypeError.
    module.attr("API_VERSION") = 2;

    py::register_exception<turbo::CopyCancelled>(module, "CancelledError");
    py::register_exception<turbo::CopyVerificationError>(module, "VerificationError");

    module.attr("STRATEGIES") =
        py::make_tuple("buffered", "preallocate", "kernel", "async", "pipeline", "direct");
    module.attr("PHASES") =
        py::make_tuple("copying", "flushing", "publishing", "verifying", "verified");
    module.attr("SUBPHASES") =
        py::make_tuple("copying", "flushing_checkpoint", "saving_checkpoint", "flushing",
                       "publishing", "verifying", "verified");
    module.attr("DEVICE_CLASSES") =
        py::make_tuple("usb_flash", "usb_ssd", "external_hdd", "internal_hdd", "sata_ssd",
                       "nvme_ssd", "network", "unknown");

    module.def(
        "detect_volume",
        [](const std::string& path) {
            turbo::VolumeInfo volume;
            {
                py::gil_scoped_release release;
                volume = turbo::inspect_volume(as_path(path));
            }
            return volume_dict(volume);
        },
        py::arg("path"));

    module.def(
        "detect_capabilities",
        [](const std::string& source, const std::string& destination) {
            turbo::CapabilityReport report;
            {
                py::gil_scoped_release release;
                report = turbo::detect_capabilities(as_path(source), as_path(destination));
            }
            return capabilities_dict(report);
        },
        py::arg("source"), py::arg("destination"));

    module.def(
        "smart_configure",
        [](const std::string& source, const std::string& destination,
           const std::string& strategy, unsigned chunk_kib, bool preallocate,
           bool manual, bool allow_fallback, bool use_profile) {
            turbo::TransferPlan plan;
            {
                py::gil_scoped_release release;
                auto request = make_request(source, destination, manual ? strategy : "",
                                            allow_fallback, use_profile, false, false,
                                            preallocate, 0, manual ? chunk_kib : 0,
                                            !manual);
                plan = turbo::plan_transfer(request);
            }
            py::dict out = smart_dict(plan.smart_config);
            out["valid"] = plan.smart_config.valid && plan.valid;
            out["error"] = plan.valid ? plan.smart_config.error : plan.error;
            return out;
        },
        py::arg("source"), py::arg("destination"), py::arg("strategy") = "",
        py::arg("chunk_kib") = 0, py::arg("preallocate") = false, py::arg("manual") = false,
        py::arg("allow_fallback") = true, py::arg("use_profile") = true);

    module.def(
        "plan",
        [](const std::string& source, const std::string& destination,
           const std::string& strategy, bool allow_fallback, bool use_profile, bool smart,
           unsigned chunk_kib, bool preallocate, const py::object& cancelled) {
            turbo::TransferPlan plan;
            Clock::time_point last{};
            auto check = cancellation_bridge(cancelled, last);
            {
                py::gil_scoped_release release;
                const bool automatic = smart && strategy.empty();
                plan = turbo::plan_transfer(make_request(source, destination, strategy,
                                                         allow_fallback, use_profile, false,
                                                         false, preallocate, 0,
                                                         automatic ? 0 : chunk_kib, smart), check);
            }
            return plan_dict(plan);
        },
        py::arg("source"), py::arg("destination"), py::arg("strategy") = "",
        py::arg("allow_fallback") = false, py::arg("use_profile") = true,
        py::arg("smart") = false, py::arg("chunk_kib") = 4096,
        py::arg("preallocate") = false, py::arg("cancelled") = py::none());

    module.def(
        "copy",
        [](const std::string& source, const std::string& destination,
           const std::string& strategy, bool allow_fallback, bool use_profile, bool verify,
           bool resume, bool preallocate, unsigned retries, unsigned chunk_kib,
           const py::object& progress, const py::object& cancelled,
           const py::object& discard_partial, bool smart) {
            auto request = make_request(source, destination, strategy, allow_fallback,
                                        use_profile, verify, resume, preallocate, retries,
                                        chunk_kib, smart);
            auto last_cancel = Clock::now();
            auto last_emit = Clock::now();
            std::optional<turbo::CopyPhase> last_phase;
            std::string last_subphase;
            turbo::TransferCallbacks callbacks;
            callbacks.cancelled = cancellation_bridge(cancelled, last_cancel);
            if (!discard_partial.is_none()) {
                // Hold a reference: the callback is copied into the native
                // control structure and destroyed while the GIL is released.
                callbacks.discard_partial = [&discard_partial] {
                    py::gil_scoped_acquire acquire;
                    return discard_partial().cast<bool>();
                };
            }
            if (!progress.is_none()) {
                callbacks.progress = [progress, &last_emit, &last_phase, &last_subphase](
                                         const turbo::TransferProgress& update) {
                    auto now = Clock::now();
                    const bool boundary =
                        update.phase != last_phase || update.subphase != last_subphase;
                    const bool final = update.phase == turbo::CopyPhase::verified;
                    if (!boundary && !final && now - last_emit < std::chrono::milliseconds(50))
                        return;
                    last_emit = now;
                    last_phase = update.phase;
                    last_subphase = update.subphase;
                    py::gil_scoped_acquire acquire;
                    progress(progress_dict(update));
                };
            }
            turbo::TransferOutcome outcome;
            {
                py::gil_scoped_release release;
                outcome = turbo::run_transfer(request, callbacks);
            }
            return outcome_dict(outcome);
        },
        py::arg("source"), py::arg("destination"), py::arg("strategy") = "",
        py::arg("allow_fallback") = false, py::arg("use_profile") = true, py::arg("verify") = false,
        py::arg("resume") = false, py::arg("preallocate") = false, py::arg("retries") = 0,
        py::arg("chunk_kib") = 4096, py::arg("progress") = py::none(),
        py::arg("cancelled") = py::none(), py::arg("discard_partial") = py::none(),
        py::arg("smart") = false);

    module.def(
        "inspect_checkpoint",
        [](const std::string& source, const std::string& destination) {
            turbo::CheckpointStatus status;
            {
                py::gil_scoped_release release;
                status = turbo::inspect_checkpoint(as_path(source), as_path(destination));
            }
            py::dict out;
            out["present"] = status.present;
            out["usable"] = status.usable;
            out["offset"] = status.offset;
            out["reason"] = status.reason;
            return out;
        },
        py::arg("source"), py::arg("destination"));

    module.def(
        "discard_checkpoint",
        [](const std::string& source, const std::string& destination) {
            bool removed = false;
            {
                py::gil_scoped_release release;
                removed = turbo::discard_checkpoint(as_path(source), as_path(destination));
            }
            return removed;
        },
        py::arg("source"), py::arg("destination"));

    module.def(
        "cleanup_orphans",
        [](const std::string& folder, std::uint64_t minimum_age_seconds) {            std::uint64_t removed = 0;
            {
                py::gil_scoped_release release;
                removed = turbo::cleanup_orphans(as_path(folder), minimum_age_seconds);
            }
            return removed;
        },
        py::arg("folder"), py::arg("minimum_age_seconds") = 86400);

    module.def(
        "verify",
        [](const std::string& source, const std::string& destination,
           const py::object& cancelled) {
            auto last = Clock::now();
            auto check = cancellation_bridge(cancelled, last);
            std::uint64_t bytes = 0;
            {
                py::gil_scoped_release release;
                bytes = turbo::verify_equal(as_path(source), as_path(destination), check);
            }
            return bytes;
        },
        py::arg("source"), py::arg("destination"), py::arg("cancelled") = py::none());
}
