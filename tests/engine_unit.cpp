#include "engine.hpp"

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdlib>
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

std::string payload(std::uintmax_t size, char seed = 'a') {
    std::string data(static_cast<std::size_t>(size), seed);
    for (std::size_t index = 0; index < data.size(); ++index)
        data[index] = static_cast<char>(seed + (index % 23));
    return data;
}

void write_file(const fs::path& path, const std::string& data) {
    fs::create_directories(path.parent_path());
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    out.write(data.data(), static_cast<std::streamsize>(data.size()));
    out.close();
    if (!out) throw std::runtime_error("fixture write failed");
}

std::string read_file(const fs::path& path) {
    std::ifstream in(path, std::ios::binary);
    return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
}

fs::path fresh_directory() {
    static int counter = 0;
    std::random_device random;
    auto path = fs::temp_directory_path() /
                (".turbo-engine-" + std::to_string(random()) + "-" + std::to_string(counter++));
    fs::create_directories(path);
    return path;
}

std::size_t staging_count(const fs::path& folder) {
    std::size_t count = 0;
    std::error_code ignored;
    for (fs::recursive_directory_iterator entry(folder, ignored), end; entry != end;
         entry.increment(ignored)) {
        if (ignored) break;
        if (entry->path().filename().string().find(".turbotransfer-") == 0) ++count;
    }
    return count;
}

void test_plan_auto_defaults_to_buffered() {
    auto folder = fresh_directory();
    write_file(folder / "source", payload(4096));
    turbo::TransferRequest request;
    request.source = folder / "source";
    request.destination = folder / "destination";
    auto plan = turbo::plan_transfer(request);
    check(plan.valid, "plan auto: valid");
    check(plan.strategy == "buffered", "plan auto: buffered default");
    check(plan.level == "supported", "plan auto: supported level");
    check(plan.notes.find("verification is off") != std::string::npos,
          "plan auto: verification-off note is explicit");
    check(plan.files == 1 && plan.bytes == 4096, "plan auto: size is reported");
    check(plan.capabilities.destination.path_exists ||
              plan.capabilities.destination.volume_id != "unknown",
          "plan auto: capabilities were detected");
    fs::remove_all(folder);
}

void test_plan_rejects_unknown_strategy() {
    auto folder = fresh_directory();
    write_file(folder / "source", "x");
    turbo::TransferRequest request;
    request.source = folder / "source";
    request.destination = folder / "destination";
    request.strategy = "teleport";
    auto plan = turbo::plan_transfer(request);
    check(!plan.valid, "plan unknown: invalid");
    check(plan.error.find("unknown strategy") != std::string::npos,
          "plan unknown: error names the problem");
    fs::remove_all(folder);
}

void test_plan_rejects_existing_destination() {
    auto folder = fresh_directory();
    write_file(folder / "source", "x");
    write_file(folder / "destination", "keep");
    turbo::TransferRequest request;
    request.source = folder / "source";
    request.destination = folder / "destination";
    auto plan = turbo::plan_transfer(request);
    check(!plan.valid, "plan existing: invalid");
    check(plan.error.find("already exists") != std::string::npos,
          "plan existing: explained");
    check(read_file(folder / "destination") == "keep", "plan existing: untouched");
    fs::remove_all(folder);
}

void test_plan_experimental_and_fallback_notes() {
    auto folder = fresh_directory();
    write_file(folder / "source", payload(1024 * 1024));
    turbo::TransferRequest request;
    request.source = folder / "source";
    request.destination = folder / "destination";
    request.strategy = "pipeline";
    auto plan = turbo::plan_transfer(request);
    check(plan.valid, "plan pipeline: valid");
    check(plan.strategy == "pipeline", "plan pipeline: honoured");
    check(plan.notes.find("experimental") != std::string::npos,
          "plan pipeline: experimental opt-in is explicit");

    request.strategy = "direct";
    request.allow_fallback = true;
    auto direct = turbo::plan_transfer(request);
    check(direct.valid, "plan direct fallback: valid");
    if (direct.fallback)
        check(direct.notes.find("buffered will run") != std::string::npos,
              "plan direct fallback: fallback is explicit");
    fs::remove_all(folder);
}

void test_single_file_verify_and_lifecycle() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(12 * 1024 * 1024 + 9);
    write_file(source, data);
    turbo::TransferRequest request;
    request.source = source;
    request.destination = destination;
    request.verify = true;
    std::uint64_t last = 0;
    bool monotonic = true;
    bool saw_verified = false;
    turbo::TransferCallbacks callbacks;
    callbacks.progress = [&](const turbo::TransferProgress& progress) {
        if (progress.bytes_done < last) monotonic = false;
        last = progress.bytes_done;
        if (progress.phase == turbo::CopyPhase::verified) saw_verified = true;
    };
    auto outcome = turbo::run_transfer(request, callbacks);
    check(outcome.bytes == data.size(), "engine single: byte count");
    check(outcome.files == 1, "engine single: one file");
    check(outcome.verified, "engine single: verified");
    check(!outcome.cancelled, "engine single: not cancelled");
    check(outcome.strategy_used == "buffered", "engine single: actual strategy");
    check(read_file(destination) == data, "engine single: content matches");
    check(monotonic, "engine single: progress never regresses");
    check(saw_verified, "engine single: verified phase is reported");
    check(staging_count(folder) == 0, "engine single: no staging survives");
    fs::remove_all(folder);
}

void test_tree_plan_and_verify() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    write_file(source / "a.txt", payload(1000, 'a'));
    write_file(source / "nested" / "b.bin", payload(3 * 1024 * 1024, 'b'));
    write_file(source / "empty.txt", "");
    turbo::TransferRequest request;
    request.source = source;
    request.destination = folder / "destination";
    request.verify = true;
    auto plan = turbo::plan_transfer(request);
    check(plan.valid, "engine tree: plan valid");
    check(plan.source_is_directory, "engine tree: directory detected");
    check(plan.files == 3, "engine tree: three files counted");
    check(plan.bytes == 3 * 1024 * 1024 + 1000, "engine tree: bytes counted");

    bool saw_verification = false;
    turbo::TransferCallbacks callbacks;
    callbacks.progress = [&](const turbo::TransferProgress& progress) {
        if (progress.phase == turbo::CopyPhase::verifying ||
            progress.phase == turbo::CopyPhase::verified)
            saw_verification = true;
    };
    auto outcome = turbo::run_transfer(request, callbacks);
    check(outcome.files == 3, "engine tree: three files copied");
    check(outcome.verified, "engine tree: verified");
    check(saw_verification, "engine tree: verification phase is reported");
    check(read_file(folder / "destination" / "nested" / "b.bin") ==
              read_file(source / "nested" / "b.bin"),
          "engine tree: nested content matches");
    check(staging_count(folder / "destination") == 0, "engine tree: no staging survives");
    fs::remove_all(folder);
}

void test_cancellation_reports_and_cleans() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(12 * 1024 * 1024, 'c'));
    turbo::TransferRequest request;
    request.source = source;
    request.destination = destination;
    std::uint64_t seen = 0;
    turbo::TransferCallbacks callbacks;
    callbacks.progress = [&](const turbo::TransferProgress& progress) { seen = progress.bytes_done; };
    callbacks.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    auto outcome = turbo::run_transfer(request, callbacks);
    check(outcome.cancelled, "engine cancel: reported");
    check(!fs::exists(destination), "engine cancel: not published");
    check(staging_count(folder) == 0, "engine cancel: staging removed");
    fs::remove_all(folder);
}

void test_tree_cancel_with_discard() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    write_file(source / "single.bin", payload(12 * 1024 * 1024, 'x'));
    auto destination = folder / "destination";
    turbo::TransferRequest request;
    request.source = source;
    request.destination = destination;
    request.resume = true;
    request.chunk_kib = 64;
    std::uint64_t seen = 0;
    turbo::TransferCallbacks callbacks;
    callbacks.progress = [&](const turbo::TransferProgress& progress) {
        seen = progress.bytes_done;
    };
    callbacks.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    callbacks.discard_partial = [] { return true; };
    auto outcome = turbo::run_transfer(request, callbacks);
    check(outcome.cancelled, "engine tree cancel: reported");
    check(!fs::exists(destination / "single.bin"), "engine tree cancel: not published");
    check(staging_count(folder) == 0, "engine tree cancel: staging discarded");
    fs::remove_all(folder);
}

void test_tree_strategy_fallback_is_reported() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    write_file(source / "odd.bin", payload(1024 * 1024 + 3, 'd'));
    turbo::TransferRequest request;
    request.source = source;
    request.destination = folder / "destination";
    request.strategy = "direct";
    request.allow_fallback = true;
    request.verify = true;
    auto outcome = turbo::run_transfer(request);
    check(outcome.files == 1, "engine tree fallback: copied");
    check(outcome.verified, "engine tree fallback: verified");
    check(outcome.fallback, "engine tree fallback: reported");
    check(outcome.notes.find("direct") != std::string::npos,
          "engine tree fallback: note names the strategy");
    fs::remove_all(folder);
}
}  // namespace

void test_smart_plan_adopts_effective_settings() {
    auto folder = fresh_directory();
    write_file(folder / "source", payload(1 << 20));
    turbo::TransferRequest request;
    request.source = folder / "source";
    request.destination = folder / "destination";
    request.smart = true;
    request.chunk_kib = 0;  // automatic
    auto plan = turbo::plan_transfer(request);
    check(plan.valid, "smart plan: valid");
    check(plan.smart, "smart plan: flag is reported");
    check(plan.smart_config.valid, "smart plan: configuration is present");
    check(plan.chunk_kib >= 1 && plan.chunk_kib <= 65536, "smart plan: chunk is bounded");
    check(plan.chunk_kib == plan.smart_config.chunk_kib,
          "smart plan: effective chunk matches the configuration");
    check(plan.preallocate == plan.smart_config.preallocate,
          "smart plan: preallocation matches the configuration");
    check(plan.strategy == plan.smart_config.strategy, "smart plan: strategy matches");
    check(plan.notes.find("verification is off") != std::string::npos,
          "smart plan: verification note is preserved");

    auto copied = turbo::run_transfer(request);
    check(copied.bytes == (1 << 20), "smart plan: copy completed");
    check(read_file(folder / "destination") == read_file(folder / "source"),
          "smart plan: content matches");
    fs::remove_all(folder);
}

void test_smart_manual_override_is_reported() {
    auto folder = fresh_directory();
    write_file(folder / "source", payload(1 << 20));
    turbo::TransferRequest request;
    request.source = folder / "source";
    request.destination = folder / "destination";
    request.smart = true;
    request.strategy = "buffered";
    request.chunk_kib = 1024;
    auto plan = turbo::plan_transfer(request);
    check(plan.valid, "smart manual: valid");
    check(plan.smart_config.mode == "manual", "smart manual: mode is reported");
    check(plan.chunk_kib == 1024, "smart manual: chunk override is preserved");
    check(plan.reason.find("Manual") != std::string::npos,
          "smart manual: reason states manual configuration");
    fs::remove_all(folder);
}

void test_smart_resume_preserves_effective_config() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(12 * 1024 * 1024 + 513, 'r');
    write_file(source, data);

    turbo::TransferRequest request;
    request.source = source;
    request.destination = destination;
    request.smart = true;
    request.resume = true;
    request.verify = true;
    request.chunk_kib = 0;

    auto planned = turbo::plan_transfer(request);
    check(planned.valid && planned.smart, "smart resume: plan valid");
    check(planned.chunk_kib >= 1 && planned.chunk_kib <= 65536,
          "smart resume: bounded effective chunk");

    std::uint64_t seen = 0;
    turbo::TransferCallbacks callbacks;
    callbacks.progress = [&](const turbo::TransferProgress& progress) { seen = progress.bytes_done; };
    callbacks.cancelled = [&] { return seen >= planned.chunk_kib * 1024ULL; };

    auto first = turbo::run_transfer(request, callbacks);
    check(first.cancelled, "smart resume: paused transfer cancelled cleanly");
    check(!fs::exists(destination), "smart resume: destination not published while paused");

    auto status = turbo::inspect_checkpoint(source, destination);
    check(status.present && status.usable && status.offset > 0,
          "smart resume: usable checkpoint preserved");

    // Resume using the effective settings locked from the initial plan.
    turbo::TransferRequest resume_request = request;
    resume_request.smart = false;
    resume_request.use_profile = false;
    resume_request.strategy = planned.strategy;
    resume_request.chunk_kib = planned.chunk_kib;
    resume_request.preallocate = planned.preallocate;
    resume_request.allow_fallback = planned.allow_fallback;

    auto second = turbo::run_transfer(resume_request);
    check(second.resumed, "smart resume: resumed from checkpoint");
    check(second.verified, "smart resume: verified");
    check(second.strategy_used == planned.strategy, "smart resume: effective strategy preserved");
    check(read_file(destination) == data, "smart resume: content matches");
    check(staging_count(folder) == 0, "smart resume: staging cleaned up");
    fs::remove_all(folder);
}

void test_smart_manual_fallback_gate() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(4096 + 13, 'f'));

    turbo::TransferRequest strict;
    strict.source = source;
    strict.destination = destination;
    strict.smart = true;
    strict.strategy = "direct";
    strict.chunk_kib = 1024;
    strict.allow_fallback = false;
    auto strict_plan = turbo::plan_transfer(strict);
    if (!strict_plan.capabilities.destination.direct_io_known ||
        !strict_plan.capabilities.destination.direct_io ||
        strict_plan.capabilities.destination.alignment_bytes > 1) {
        check(!strict_plan.valid, "smart manual no-fallback: unaligned direct rejected");
    }

    turbo::TransferRequest permissive = strict;
    permissive.allow_fallback = true;
    permissive.verify = true;
    auto plan = turbo::plan_transfer(permissive);
    check(plan.valid, "smart manual fallback: plan valid");
    auto outcome = turbo::run_transfer(permissive);
    check(outcome.verified, "smart manual fallback: copy verified");
    check(read_file(destination) == read_file(source), "smart manual fallback: content matches");
    fs::remove_all(folder);
}

void test_plan_rejects_invalid_windows_destination_names() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    write_file(source, "payload");
#ifdef _WIN32
    for (const char* bad : {"CON", "NUL", "COM1.txt", "bad:name", "trail.", "trail "}) {
        turbo::TransferRequest req;
        req.source = source;
        req.destination = folder / bad;
        auto plan = turbo::plan_transfer(req);
        check(!plan.valid && !plan.error.empty(),
              std::string("plan invalid win name rejected: ") + bad);
    }
#else
    (void)source;
#endif
    fs::remove_all(folder);
}

void test_engine_subphases_and_timing_counters() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(2 * 1024 * 1024, 't'));
    turbo::TransferRequest req;
    req.source = source;
    req.destination = destination;
    req.verify = true;
    req.resume = true;
    req.chunk_kib = 512;
    std::vector<std::string> subphases;
    turbo::TransferCallbacks cb;
    cb.progress = [&](const turbo::TransferProgress& p) {
        if (!p.subphase.empty() && (subphases.empty() || subphases.back() != p.subphase))
            subphases.push_back(p.subphase);
    };
    auto out = turbo::run_transfer(req, cb);
    check(out.verified, "engine timing: verified");
    check(out.checkpoint_count >= 1, "engine timing: checkpoint counted");
    check(out.write_seconds >= 0.0 && out.final_flush_seconds >= 0.0 &&
              out.verify_seconds >= 0.0 && out.publish_seconds >= 0.0,
          "engine timing: counters populated");
    check(std::find(subphases.begin(), subphases.end(), "verifying") != subphases.end(),
          "engine timing: verifying subphase reported");
    fs::remove_all(folder);
}

int main() {
#ifdef _WIN32
#ifdef _MSC_VER
    _set_error_mode(_OUT_TO_STDERR);
    _set_abort_behavior(0, _WRITE_ABORT_MSG);
#endif
#endif
    auto run = [](const char* name, void (*test)()) {
        try {
            test();
        } catch (const std::exception& error) {
            ++failures;
            std::cerr << "FAIL: unexpected exception in " << name << ": " << error.what()
                      << '\n';
        }
    };
    run("plan-auto", test_plan_auto_defaults_to_buffered);
    run("plan-unknown", test_plan_rejects_unknown_strategy);
    run("plan-existing", test_plan_rejects_existing_destination);
    run("plan-notes", test_plan_experimental_and_fallback_notes);
    run("single", test_single_file_verify_and_lifecycle);
    run("tree", test_tree_plan_and_verify);
    run("cancel", test_cancellation_reports_and_cleans);
    run("tree-cancel", test_tree_cancel_with_discard);
    run("tree-fallback", test_tree_strategy_fallback_is_reported);
    run("smart", test_smart_plan_adopts_effective_settings);
    run("smart-manual", test_smart_manual_override_is_reported);
    run("smart-resume", test_smart_resume_preserves_effective_config);
    run("smart-manual-fallback", test_smart_manual_fallback_gate);
    run("invalid-win-dest", test_plan_rejects_invalid_windows_destination_names);
    run("engine-timing", test_engine_subphases_and_timing_counters);
    if (failures) {
        std::cerr << failures << " engine check(s) failed\n";
        return 1;
    }
    std::cout << "engine unit checks passed\n";
    return 0;
}
