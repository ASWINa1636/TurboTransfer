#include "batch.hpp"
#include "reliable.hpp"

#include <algorithm>
#include <cstdint>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <string>
#include <thread>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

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
#ifdef _WIN32
    auto attrs = GetFileAttributesW(path.c_str());
    const bool was_hidden =
        attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_HIDDEN) != 0;
    if (was_hidden) SetFileAttributesW(path.c_str(), attrs & ~static_cast<DWORD>(FILE_ATTRIBUTE_HIDDEN));
#endif
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    out.write(data.data(), static_cast<std::streamsize>(data.size()));
    out.close();
#ifdef _WIN32
    if (was_hidden) SetFileAttributesW(path.c_str(), attrs);
#endif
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
                (".turbo-reliable-" + std::to_string(random()) + "-" + std::to_string(counter++));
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

std::size_t count_suffix(const fs::path& folder, const std::string& suffix) {
    std::size_t count = 0;
    for (const auto& entry : fs::directory_iterator(folder)) {
        auto name = entry.path().filename().string();
        if (name.find(".turbotransfer-") == 0 && name.size() > suffix.size() &&
            name.compare(name.size() - suffix.size(), suffix.size(), suffix) == 0)
            ++count;
    }
    return count;
}

fs::path first_with_suffix(const fs::path& folder, const std::string& suffix) {
    for (const auto& entry : fs::directory_iterator(folder)) {
        auto name = entry.path().filename().string();
        if (name.find(".turbotransfer-") == 0 && name.size() > suffix.size() &&
            name.compare(name.size() - suffix.size(), suffix.size(), suffix) == 0)
            return entry.path();
    }
    return {};
}

void test_basic_copy_and_verify() {
    auto folder = fresh_directory();
    for (auto size : {std::uintmax_t{0}, std::uintmax_t{1},
                      std::uintmax_t{4} * 1024 * 1024, std::uintmax_t{4} * 1024 * 1024 + 7}) {
        auto source = folder / ("source-" + std::to_string(size));
        auto destination = folder / ("destination-" + std::to_string(size));
        auto data = payload(size, 'A');
        write_file(source, data);
        turbo::CopyControl control;
        control.verify = true;
        std::vector<turbo::CopyPhase> phases;
        std::uint64_t last_done = 0;
        bool monotonic = true;
        control.progress = [&](const turbo::CopyProgress& progress) {
            if (progress.bytes_done < last_done) monotonic = false;
            last_done = progress.bytes_done;
            if (phases.empty() || phases.back() != progress.phase)
                phases.push_back(progress.phase);
        };
        auto outcome = turbo::copy_reliable(source, destination, control);
        check(outcome.bytes == size, "basic: byte count matches");
        check(outcome.verified, "basic: verification reported");
        check(read_file(destination) == data, "basic: content matches");
        check(monotonic, "basic: progress never regresses");
        check(!phases.empty() && phases.front() == turbo::CopyPhase::copying,
              "basic: copying is the first phase");
        check(phases.back() == turbo::CopyPhase::verified, "basic: verified is the last phase");
        check(staging_count(folder) == 0, "basic: no staging file survives");
        fs::remove(source);
        fs::remove(destination);
    }
    fs::remove_all(folder);
}

void test_refuses_existing_destination() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(1024, 'x'));
    write_file(destination, "original");
    bool refused = false;
    try {
        turbo::copy_reliable(source, destination);
    } catch (const fs::filesystem_error&) {
        refused = true;
    }
    check(refused, "existing destination: refused");
    check(read_file(destination) == "original", "existing destination: original is untouched");
    check(staging_count(folder) == 0, "existing destination: no staging file");
    fs::remove_all(folder);
}

void test_cancellation_cleans_staging() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(12 * 1024 * 1024, 'b'));
    turbo::CopyControl control;
    std::uint64_t seen = 0;
    control.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    control.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    bool cancelled = false;
    try {
        turbo::copy_reliable(source, destination, control);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(cancelled, "cancel: CopyCancelled is reported");
    check(!fs::exists(destination), "cancel: destination is not published");
    check(staging_count(folder) == 0, "cancel: staging is removed");
    fs::remove_all(folder);
}

void test_verify_mismatch_and_cancel() {
    auto folder = fresh_directory();
    auto left = folder / "left";
    auto right = folder / "right";
    write_file(left, payload(8192, 'a'));
    write_file(right, payload(8192, 'a'));
    check(turbo::verify_equal(left, right) == 8192, "verify: equal files compare fully");

    write_file(right, payload(8192, 'b'));
    bool mismatch = false;
    try {
        turbo::verify_equal(left, right);
    } catch (const turbo::CopyVerificationError&) {
        mismatch = true;
    }
    check(mismatch, "verify: content mismatch is reported");

    write_file(right, payload(4096, 'a'));
    bool short_file = false;
    try {
        turbo::verify_equal(left, right);
    } catch (const turbo::CopyVerificationError&) {
        short_file = true;
    }
    check(short_file, "verify: size mismatch is reported");

    write_file(right, payload(8192, 'a'));
    bool cancelled = false;
    try {
        turbo::verify_equal(left, right, [] { return true; });
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(cancelled, "verify: cancellation is reported");
    fs::remove_all(folder);
}

void test_verification_failure_removes_new_destination() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(4096, 'a'));
    turbo::CopyControl control;
    control.verify = true;
    bool flag = false;
    control.progress = [&](const turbo::CopyProgress& progress) {
        if (progress.phase == turbo::CopyPhase::verifying) flag = true;
    };
    control.cancelled = [&] { return flag; };
    bool cancelled = false;
    try {
        turbo::copy_reliable(source, destination, control);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(cancelled, "verify cancel: reported");
    check(!fs::exists(destination), "verify cancel: new destination is removed");
    check(staging_count(folder) == 0, "verify cancel: no staging file");
    fs::remove_all(folder);
}

void test_batch_verify_and_tree() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source / "a.txt", payload(1000, 'a'));
    write_file(source / "nested" / "b.bin", payload(3 * 1024 * 1024, 'b'));
    write_file(source / "empty.txt", "");
    turbo::BatchOptions options;
    options.verify = true;
    auto result = turbo::batch_copy(source, destination, options);
    check(result.ok(), "batch: success");
    check(result.files_copied == 3, "batch: three files copied");
    check(result.files_verified == 3, "batch: three files verified");
    check(read_file(destination / "a.txt") == read_file(source / "a.txt"),
          "batch: content matches");
    check(read_file(destination / "nested" / "b.bin") == read_file(source / "nested" / "b.bin"),
          "batch: nested content matches");

    turbo::BatchResult second;
    bool refused = false;
    try {
        second = turbo::batch_copy(source, destination, options);
    } catch (const fs::filesystem_error&) {
        refused = true;
    }
    check(refused, "batch: existing destination is refused");
    (void)second;
    fs::remove_all(folder);
}

void test_batch_cancellation_keeps_published_files() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    for (int index = 0; index < 6; ++index)
        write_file(source / ("file-" + std::to_string(index)), payload(2 * 1024 * 1024, 'c'));
    turbo::BatchOptions options;
    options.verify = true;
    // Cancel once the second file is durably published. Progress reports the
    // count of completed files, so this trips when the third file starts.
    std::uint64_t completed = 0;
    options.progress = [&](const turbo::BatchProgress& progress) {
        completed = progress.files_copied;
    };
    options.cancelled = [&] { return completed >= 2; };
    auto result = turbo::batch_copy(source, destination, options);
    check(result.cancelled, "batch cancel: reported");
    check(!result.ok(), "batch cancel: not ok");
    check(staging_count(destination) == 0, "batch cancel: no staging in destination");
    check(fs::exists(destination / "file-0"), "batch cancel: first file remains published");
    check(result.files_verified == 2, "batch cancel: published files were verified");
    fs::remove_all(folder);
}
void test_resume_after_cancel() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(12 * 1024 * 1024, 'r');
    write_file(source, data);

    turbo::CopyControl first;
    first.resume = true;
    first.checkpoint_interval = 4 * 1024 * 1024;
    std::uint64_t seen = 0;
    first.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    first.cancelled = [&] { return seen >= 8 * 1024 * 1024; };
    bool cancelled = false;
    try {
        turbo::copy_reliable(source, destination, first);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(cancelled, "resume: first pass was cancelled");
    check(!fs::exists(destination), "resume: destination is not published");
    check(count_suffix(folder, ".part") == 1, "resume: staging is kept");
    check(count_suffix(folder, ".state") == 1, "resume: checkpoint is kept");

    auto status = turbo::inspect_checkpoint(source, destination);
    check(status.present && status.usable, "resume: checkpoint inspects as usable");
    check(status.offset >= 8 * 1024 * 1024, "resume: durable offset was recorded");
    check(status.offset < data.size(), "resume: checkpoint is partial");

    turbo::CopyControl second;
    second.resume = true;
    second.verify = true;
    second.checkpoint_interval = 4 * 1024 * 1024;
    auto outcome = turbo::copy_reliable(source, destination, second);
    check(outcome.resumed, "resume: second pass resumed");
    check(outcome.resumed_from == status.offset, "resume: resumed from the recorded offset");
    check(read_file(destination) == data, "resume: final content matches");
    check(staging_count(folder) == 0, "resume: staging and checkpoint are removed");
    fs::remove_all(folder);
}

void test_discard_checkpoint() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(8 * 1024 * 1024, 'v'));
    write_file(folder / "other", payload(8 * 1024 * 1024, 'w'));

    turbo::CopyControl first;
    first.resume = true;
    first.checkpoint_interval = 4 * 1024 * 1024;
    std::uint64_t seen = 0;
    first.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    first.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    bool cancelled = false;
    try {
        turbo::copy_reliable(source, destination, first);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(cancelled, "discard-checkpoint: first pass was cancelled");
    check(turbo::inspect_checkpoint(source, destination).present,
          "discard-checkpoint: checkpoint exists");
    check(!turbo::discard_checkpoint(folder / "other", destination),
          "discard-checkpoint: wrong source is refused");
    check(turbo::inspect_checkpoint(source, destination).present,
          "discard-checkpoint: refused call leaves the checkpoint intact");
    auto unrelated = folder / "other-source";
    write_file(unrelated, "separate transfer");
    turbo::CopyControl contender;
    contender.resume = true;
    bool refused = false;
    try {
        turbo::copy_reliable(unrelated, destination, contender);
    } catch (const std::exception&) {
        refused = true;
    }
    check(refused && turbo::inspect_checkpoint(source, destination).usable,
          "another source cannot take over a paused destination");
    check(turbo::discard_checkpoint(source, destination),
          "discard-checkpoint: matching checkpoint removed");
    check(!turbo::inspect_checkpoint(source, destination).present,
          "discard-checkpoint: checkpoint no longer present");
    check(staging_count(folder) == 0, "discard-checkpoint: staging removed");
    check(!fs::exists(destination), "discard-checkpoint: destination never published");
    fs::remove_all(folder);
}

void test_resume_rejects_changed_source() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(8 * 1024 * 1024, 's'));
    turbo::CopyControl first;
    first.resume = true;
    first.checkpoint_interval = 4 * 1024 * 1024;
    std::uint64_t seen = 0;
    first.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    first.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    try {
        turbo::copy_reliable(source, destination, first);
    } catch (const turbo::CopyCancelled&) {
    }
    auto replacement = payload(8 * 1024 * 1024, 'T');
    write_file(source, replacement);
    auto status = turbo::inspect_checkpoint(source, destination);
    check(status.present && !status.usable, "resume: changed source is rejected");
    check(status.reason.find("changed") != std::string::npos,
          "resume: changed source is explained");

    turbo::CopyControl second;
    second.resume = true;
    auto outcome = turbo::copy_reliable(source, destination, second);
    check(!outcome.resumed, "resume: changed source restarts from zero");
    check(outcome.resumed_from == 0, "resume: restarted offset is zero");
    check(read_file(destination) == replacement, "resume: restarted content matches");
    check(staging_count(folder) == 0, "resume: stale staging is cleaned");
    fs::remove_all(folder);
}

void test_resume_rejects_tampered_checkpoint() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(8 * 1024 * 1024, 'u'));
    turbo::CopyControl first;
    first.resume = true;
    first.checkpoint_interval = 4 * 1024 * 1024;
    std::uint64_t seen = 0;
    first.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    first.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    try {
        turbo::copy_reliable(source, destination, first);
    } catch (const turbo::CopyCancelled&) {
    }

    auto state = first_with_suffix(folder, ".state");
    check(!state.empty(), "tamper: checkpoint exists");
    std::string text = read_file(state);
    auto position = text.find("offset=");
    if (position != std::string::npos) {
        auto line_end = text.find('\n', position);
        text.replace(position, line_end - position, "offset=999999999");
    }
    write_file(state, text);
    auto status = turbo::inspect_checkpoint(source, destination);
    check(status.present && !status.usable, "tamper: oversized offset is rejected");
    turbo::CopyControl second;
    second.resume = true;
    second.verify = true;
    auto outcome = turbo::copy_reliable(source, destination, second);
    check(!outcome.resumed, "tamper: copy restarts instead of appending");
    check(read_file(destination) == payload(8 * 1024 * 1024, 'u'),
          "tamper: restarted content matches");
    fs::remove_all(folder);
}

void test_resume_rejects_tampered_prefix() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(8 * 1024 * 1024, 'v'));
    turbo::CopyControl first;
    first.resume = true;
    first.checkpoint_interval = 4 * 1024 * 1024;
    std::uint64_t seen = 0;
    first.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    first.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    try {
        turbo::copy_reliable(source, destination, first);
    } catch (const turbo::CopyCancelled&) {
    }

    auto part = first_with_suffix(folder, ".part");
    {
        std::fstream file(part, std::ios::binary | std::ios::in | std::ios::out);
        file.seekp(0);
        file.put('Z');
    }
    auto status = turbo::inspect_checkpoint(source, destination);
    check(status.present && !status.usable, "prefix: corrupted prefix is rejected");
    check(status.reason.find("prefix") != std::string::npos,
          "prefix: corruption is explained");
    turbo::CopyControl second;
    second.resume = true;
    second.verify = true;
    auto outcome = turbo::copy_reliable(source, destination, second);
    check(!outcome.resumed, "prefix: copy restarts");
    check(read_file(destination) == payload(8 * 1024 * 1024, 'v'),
          "prefix: restarted content matches");
    fs::remove_all(folder);
}

void test_strategy_copies() {
    auto folder = fresh_directory();
    const std::pair<turbo::Strategy, const char*> names[] = {
        {turbo::Strategy::buffered, "buffered"},
        {turbo::Strategy::preallocate, "preallocate"},
        {turbo::Strategy::kernel, "kernel"},
        {turbo::Strategy::async, "async"},
        {turbo::Strategy::pipeline, "pipeline"},
        {turbo::Strategy::direct, "direct"}};
    auto data = payload(12 * 1024 * 1024 + 8192, 'm');
    write_file(folder / "source", data);
    for (const auto& item : names) {
        auto destination = folder / ("destination-" + std::string(item.second));
        turbo::CopyControl control;
        control.strategy = item.first;
        control.verify = true;
        control.chunk_bytes = 1024 * 1024;
        auto outcome = turbo::copy_reliable(folder / "source", destination, control);
        check(outcome.verified, std::string("strategy ") + item.second + ": verified");
        check(outcome.strategy_used == item.second ||
                  (outcome.strategy_fallback && outcome.strategy_used == "buffered"),
              std::string("strategy ") + item.second + ": reports the actual strategy");
        if (outcome.strategy_fallback)
            check(!outcome.strategy_note.empty(),
                  std::string("strategy ") + item.second + ": fallback is explained");
        check(read_file(destination) == data,
              std::string("strategy ") + item.second + ": content matches");
        fs::remove(destination);
    }
    check(staging_count(folder) == 0, "strategy: no staging file survives");
    fs::remove_all(folder);
}

void test_unaligned_direct_reports_fallback() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    // A direct-I/O write must be alignment sized. This odd length cannot be
    // transferred direct, so the copy must fall back and say so.
    auto data = payload(1024 * 1024 + 3, 'd');
    write_file(source, data);
    turbo::CopyControl control;
    control.strategy = turbo::Strategy::direct;
    control.verify = true;
    auto outcome = turbo::copy_reliable(source, destination, control);
    check(outcome.verified, "direct fallback: verified");
    check(outcome.strategy_fallback, "direct fallback: reported");
    check(outcome.strategy_used == "buffered", "direct fallback: reported buffered");
    check(outcome.strategy_note.find("direct") != std::string::npos,
          "direct fallback: reason mentions direct I/O");
    check(read_file(destination) == data, "direct fallback: content matches");
    check(staging_count(folder) == 0, "direct fallback: no staging file");
    fs::remove_all(folder);
}

void test_unaligned_direct_without_fallback_fails_cleanly() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(1024 * 1024 + 3, 'f'));
    turbo::CopyControl control;
    control.strategy = turbo::Strategy::direct;
    control.allow_fallback = false;
    control.verify = true;
    bool refused = false;
    try {
        turbo::copy_reliable(source, destination, control);
    } catch (const std::runtime_error& error) {
        refused = std::string(error.what()).find("fallback is not allowed") !=
                  std::string::npos;
    }
    check(refused, "direct no-fallback: refused with a reason");
    check(!fs::exists(destination), "direct no-fallback: nothing published");
    check(staging_count(folder) == 0, "direct no-fallback: no staging file");
    fs::remove_all(folder);
}

void test_kernel_resume_after_cancel() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(12 * 1024 * 1024, 'k');
    write_file(source, data);
    turbo::CopyControl first;
    first.strategy = turbo::Strategy::kernel;
    first.resume = true;
    first.checkpoint_interval = 4 * 1024 * 1024;
    first.chunk_bytes = 1024 * 1024;
    std::uint64_t seen = 0;
    first.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    first.cancelled = [&] { return seen >= 8 * 1024 * 1024; };
    bool cancelled = false;
    try {
        turbo::copy_reliable(source, destination, first);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(cancelled, "kernel resume: first pass cancelled");
    check(count_suffix(folder, ".state") == 1, "kernel resume: checkpoint kept");
    turbo::CopyControl second;
    second.strategy = turbo::Strategy::kernel;
    second.resume = true;
    second.verify = true;
    second.chunk_bytes = 1024 * 1024;
    auto outcome = turbo::copy_reliable(source, destination, second);
    check(outcome.resumed, "kernel resume: resumed");
    check(outcome.verified, "kernel resume: verified");
    check(read_file(destination) == data, "kernel resume: content matches");
    check(staging_count(folder) == 0, "kernel resume: staging removed");
    fs::remove_all(folder);
}

void test_pipeline_resume_after_cancel() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(12 * 1024 * 1024, 'p');
    write_file(source, data);
    turbo::CopyControl first;
    first.strategy = turbo::Strategy::pipeline;
    first.resume = true;
    first.checkpoint_interval = 4 * 1024 * 1024;
    first.chunk_bytes = 1024 * 1024;
    std::uint64_t seen = 0;
    first.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    first.cancelled = [&] { return seen >= 8 * 1024 * 1024; };
    try {
        turbo::copy_reliable(source, destination, first);
    } catch (const turbo::CopyCancelled&) {
    }
    turbo::CopyControl second;
    second.strategy = turbo::Strategy::pipeline;
    second.resume = true;
    second.verify = true;
    second.chunk_bytes = 1024 * 1024;
    auto outcome = turbo::copy_reliable(source, destination, second);
    check(outcome.resumed, "pipeline resume: resumed");
    check(outcome.verified, "pipeline resume: verified");
    check(read_file(destination) == data, "pipeline resume: content matches");
    fs::remove_all(folder);
}

void test_discard_partial_on_cancel() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(8 * 1024 * 1024, 'h'));
    turbo::CopyControl control;
    control.strategy = turbo::Strategy::pipeline;
    control.resume = true;
    control.checkpoint_interval = 4 * 1024 * 1024;
    std::uint64_t seen = 0;
    control.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    control.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    control.discard_partial = [] { return true; };
    bool cancelled = false;
    try {
        turbo::copy_reliable(source, destination, control);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(cancelled, "discard: cancellation reported");
    check(staging_count(folder) == 0, "discard: staging and checkpoint removed on request");
    fs::remove_all(folder);
}

void test_collision_race() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(2 * 1024 * 1024, 'w');
    write_file(source, data);
    std::atomic<int> successes{0};
    std::atomic<int> refusals{0};
    auto attempt = [&] {
        try {
            turbo::copy_reliable(source, destination);
            ++successes;
        } catch (const std::exception&) {
            ++refusals;
        }
    };
    std::thread left(attempt);
    std::thread right(attempt);
    left.join();
    right.join();
    check(successes == 1, "collision: exactly one copy publishes");
    check(refusals == 1, "collision: the other copy is refused");
    check(read_file(destination) == data, "collision: winner content is correct");
    check(staging_count(folder) == 0, "collision: no staging file survives");
    fs::remove_all(folder);
}

#ifndef _WIN32
void test_source_growth_is_detected() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(8 * 1024 * 1024, 'g'));
    bool grown = false;
    turbo::CopyControl control;
    control.progress = [&](const turbo::CopyProgress& progress) {
        if (!grown && progress.bytes_done >= 4 * 1024 * 1024) {
            grown = true;
            std::ofstream append(source, std::ios::binary | std::ios::app);
            append << "extra";
        }
    };
    bool detected = false;
    try {
        turbo::copy_reliable(source, destination, control);
    } catch (const std::runtime_error& error) {
        detected = std::string(error.what()).find("grew") != std::string::npos;
    }
    check(detected, "growth: source growth is detected");
    check(!fs::exists(destination), "growth: destination is not published");
    check(staging_count(folder) == 0, "growth: staging is removed");
    fs::remove_all(folder);
}
#endif

void test_active_destination_is_reserved() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(16384));
    turbo::CopyControl control;
    control.resume = control.verify = true;
    bool attempted = false;
    control.progress = [&](const turbo::CopyProgress& progress) {
        if (attempted || progress.phase != turbo::CopyPhase::copying) return;
        attempted = true;
        check(turbo::cleanup_orphans(folder, 0) == 0, "cleanup leaves active staging alone");
        bool refused = false;
        try {
            turbo::copy_reliable(source, destination, {});
        } catch (const std::exception&) {
            refused = true;
        }
        check(refused, "a competing writer cannot acquire the active destination");
    };
    auto result = turbo::copy_reliable(source, destination, control);
    check(attempted && result.verified, "owner finishes after concurrent maintenance");
    fs::remove_all(folder);
}

void test_orphan_cleanup() {
    auto folder = fresh_directory();
    write_file(folder / ".turbotransfer-old.part", "old");
    write_file(folder / ".turbotransfer-fresh.part", "fresh");
    write_file(folder / "notes.txt", "unrelated");
    auto old = fs::file_time_type::clock::now() - std::chrono::hours(48);
    fs::last_write_time(folder / ".turbotransfer-old.part", old);
    fs::last_write_time(folder / "notes.txt", old);

    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(8 * 1024 * 1024, 'o'));
    turbo::CopyControl control;
    control.resume = true;
    control.checkpoint_interval = 4 * 1024 * 1024;
    std::uint64_t seen = 0;
    control.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    control.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    try {
        turbo::copy_reliable(source, destination, control);
    } catch (const turbo::CopyCancelled&) {
    }
    check(count_suffix(folder, ".state") == 1, "orphans: a live session exists");

    auto part = first_with_suffix(folder, ".state.tmp");  // no temporary state should remain
    check(part.empty(), "orphans: no pending state write");
    auto removed = turbo::cleanup_orphans(folder, 3600);
    check(removed == 0, "orphans: no unowned legacy staging is removed");
    check(fs::exists(folder / ".turbotransfer-old.part"), "orphans: unclaimed legacy part is preserved");
    check(fs::exists(folder / ".turbotransfer-fresh.part"), "orphans: fresh staging is kept");
    check(fs::exists(folder / "notes.txt"), "orphans: unrelated files are kept");
    check(count_suffix(folder, ".part") == 3, "orphans: live session is kept");
    check(count_suffix(folder, ".state") == 1, "orphans: live checkpoint is kept");

    // Make the live checkpoint look old: it must still be preserved while its
    // staging file exists.
    auto live_state = first_with_suffix(folder, ".state");
    fs::last_write_time(live_state, old);
    check(turbo::cleanup_orphans(folder, 3600) == 0,
          "orphans: old checkpoint with existing staging is preserved");
    check(fs::exists(live_state), "orphans: valid checkpoint still exists");

    // Remove the referenced staging file: now the old abandoned checkpoint is
    // eligible for cleanup, while unclaimed V1/probe .part files stay untouched.
    check(turbo::discard_checkpoint(source, destination), "orphans: discard clears live session");
    write_file(live_state,
               "turbo-checkpoint-version=1\nsource=x\ndestination=" +
                   destination.string() +
                   "\nstaging=.turbotransfer-gone.part\nsource_size=1\nsource_mtime=1\n"
                   "source_file_id=1\nsource_volume=1\ndestination_device=1\n"
                   "offset=0\nprefix_hash=0000000000000000\nchunk=1024\n");
    fs::last_write_time(live_state, old);
    check(turbo::cleanup_orphans(folder, 3600) == 1,
          "orphans: abandoned checkpoint without staging is removed");
    check(!fs::exists(live_state), "orphans: abandoned checkpoint gone");
    check(fs::exists(folder / ".turbotransfer-old.part"),
          "orphans: unclaimed V1/probe staging still preserved");
    fs::remove_all(folder);
}

void test_competing_sources_and_non_resume_preserve_checkpoint() {
    auto folder = fresh_directory();
    auto source_a = folder / "source_a";
    auto source_b = folder / "source_b";
    auto destination = folder / "destination";
    auto data_a = payload(8 * 1024 * 1024, 'a');
    write_file(source_a, data_a);
    write_file(source_b, payload(4 * 1024 * 1024, 'b'));

    turbo::CopyControl first;
    first.resume = true;
    first.checkpoint_interval = 4 * 1024 * 1024;
    std::uint64_t seen = 0;
    first.progress = [&](const turbo::CopyProgress& progress) { seen = progress.bytes_done; };
    first.cancelled = [&] { return seen >= 4 * 1024 * 1024; };
    try {
        turbo::copy_reliable(source_a, destination, first);
    } catch (const turbo::CopyCancelled&) {
    }
    check(turbo::inspect_checkpoint(source_a, destination).usable,
          "competing: initial checkpoint usable");

    bool refused_non_resume = false;
    try {
        turbo::copy_reliable(source_b, destination, {});
    } catch (const std::exception&) {
        refused_non_resume = true;
    }
    check(refused_non_resume && turbo::inspect_checkpoint(source_a, destination).usable,
          "competing: non-resume copy from another source cannot overwrite checkpoint");

    bool refused_same_non_resume = false;
    try {
        turbo::copy_reliable(source_a, destination, {});
    } catch (const std::exception&) {
        refused_same_non_resume = true;
    }
    check(refused_same_non_resume && turbo::inspect_checkpoint(source_a, destination).usable,
          "competing: non-resume copy from same source preserves paused checkpoint");

    turbo::CopyControl resume_a;
    resume_a.resume = true;
    resume_a.verify = true;
    auto outcome = turbo::copy_reliable(source_a, destination, resume_a);
    check(outcome.resumed && outcome.verified, "competing: original owner resumes and verifies");
    check(read_file(destination) == data_a, "competing: published content matches source A");
    fs::remove_all(folder);
}

void test_lock_released_on_cancel_and_exception() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(4096 + 13, 'l');
    write_file(source, data);

    // 1. Cancel without resume must release destination lock.
    turbo::CopyControl cancel_control;
    cancel_control.cancelled = [] { return true; };
    bool cancelled = false;
    try {
        turbo::copy_reliable(source, destination, cancel_control);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(cancelled, "lock-release: cancelled");
    check(first_with_suffix(folder, ".lock").empty(), "lock-release: no lock left after cancel");

    // 2. Strategy failure without fallback must release destination lock.
    turbo::CopyControl direct_fail;
    direct_fail.strategy = turbo::Strategy::direct;
    direct_fail.allow_fallback = false;
    bool failed = false;
    try {
        turbo::copy_reliable(source, destination, direct_fail);
    } catch (const std::exception&) {
        failed = true;
    }
    check(failed, "lock-release: unaligned direct failed cleanly");
    check(first_with_suffix(folder, ".lock").empty(), "lock-release: no lock left after exception");

    // 3. Subsequent copy acquires lock and succeeds.
    turbo::CopyControl ok;
    ok.verify = true;
    auto outcome = turbo::copy_reliable(source, destination, ok);
    check(outcome.verified && read_file(destination) == data,
          "lock-release: subsequent copy acquires lock and succeeds");
    check(first_with_suffix(folder, ".lock").empty(), "lock-release: no lock left after success");

#ifndef _WIN32
    // 4. Stale lock with TurboTransfer marker and no active flock can be recovered.
    auto destination2 = folder / "destination2";
    auto source2 = folder / "source2";
    write_file(source2, payload(128 * 1024, 'k'));
    // Pause after saving a checkpoint so a real .state prefix exists, then
    // discard the checkpoint and plant a stale lock file.
    std::uint64_t seen2 = 0;
    turbo::CopyControl pause_ctrl;
    pause_ctrl.resume = true;
    pause_ctrl.chunk_bytes = 64 * 1024;
    pause_ctrl.checkpoint_interval = 64 * 1024;
    pause_ctrl.progress = [&](const turbo::CopyProgress& progress) { seen2 = progress.bytes_done; };
    pause_ctrl.cancelled = [&] { return seen2 >= 64 * 1024; };
    try {
        turbo::copy_reliable(source2, destination2, pause_ctrl);
    } catch (const turbo::CopyCancelled&) {
    }
    auto state_file = first_with_suffix(folder, ".state");
    check(!state_file.empty(), "stale-lock: located state path");
    if (!state_file.empty()) {
        check(turbo::discard_checkpoint(source2, destination2),
              "stale-lock: discarded pause checkpoint");
        auto lock_file = state_file;
        lock_file += ".lock";
        {
            std::ofstream out(lock_file, std::ios::binary | std::ios::trunc);
            static constexpr char marker[] = "TurboTransfer destination lock v1";
            out.write(marker, sizeof(marker));
        }
        auto recovered = turbo::copy_reliable(source2, destination2, ok);
        check(recovered.verified && !fs::exists(lock_file),
              "stale-lock: recovered unlocked TurboTransfer lock and cleaned up");
    }

    // 5. Foreign/corrupt lock file is never deleted or overwritten.
    auto destination3 = folder / "destination3";
    seen2 = 0;
    try {
        turbo::copy_reliable(source2, destination3, pause_ctrl);
    } catch (const turbo::CopyCancelled&) {
    }
    auto state3 = first_with_suffix(folder, ".state");
    check(!state3.empty(), "stale-lock: located third state path");
    if (!state3.empty()) {
        check(turbo::discard_checkpoint(source2, destination3),
              "stale-lock: discarded third pause checkpoint");
        auto lock3 = state3;
        lock3 += ".lock";
        write_file(lock3, "foreign-lock");
        bool foreign_refused = false;
        try {
            turbo::copy_reliable(source2, destination3, ok);
        } catch (const std::exception&) {
            foreign_refused = true;
        }
        check(foreign_refused && read_file(lock3) == "foreign-lock",
              "stale-lock: foreign lock is preserved and blocks acquisition");
    }
#endif
    fs::remove_all(folder);
}

void test_cancel_during_flushing_never_publishes() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(64 * 1024, 'q');
    write_file(source, data);

    // 1. Cancel during flushing without resume: must clean staging and not publish.
    turbo::CopyControl no_resume;
    bool saw_flushing = false;
    no_resume.progress = [&](const turbo::CopyProgress& progress) {
        if (progress.phase == turbo::CopyPhase::flushing) saw_flushing = true;
    };
    no_resume.cancelled = [&] { return saw_flushing; };
    bool cancelled = false;
    try {
        turbo::copy_reliable(source, destination, no_resume);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(saw_flushing && cancelled, "flush-cancel: cancelled during flushing");
    check(!fs::exists(destination), "flush-cancel: destination not published");
    check(staging_count(folder) == 0, "flush-cancel: staging cleaned");

    // 2. Cancel during flushing with resume: preserves checkpoint and resumes cleanly.
    turbo::CopyControl with_resume;
    with_resume.resume = true;
    saw_flushing = false;
    with_resume.progress = [&](const turbo::CopyProgress& progress) {
        if (progress.phase == turbo::CopyPhase::flushing) saw_flushing = true;
    };
    with_resume.cancelled = [&] { return saw_flushing; };
    cancelled = false;
    try {
        turbo::copy_reliable(source, destination, with_resume);
    } catch (const turbo::CopyCancelled&) {
        cancelled = true;
    }
    check(saw_flushing && cancelled, "flush-cancel-resume: cancelled during flushing");
    check(!fs::exists(destination), "flush-cancel-resume: destination not published yet");
    auto status = turbo::inspect_checkpoint(source, destination);
    check(status.present && status.usable && status.offset == data.size(),
          "flush-cancel-resume: durable checkpoint saved");

    turbo::CopyControl finish;
    finish.resume = true;
    finish.verify = true;
    auto outcome = turbo::copy_reliable(source, destination, finish);
    check(outcome.resumed && outcome.verified, "flush-cancel-resume: resumed and verified");
    check(read_file(destination) == data, "flush-cancel-resume: content matches");
    check(staging_count(folder) == 0, "flush-cancel-resume: no staging survives");
    fs::remove_all(folder);
}

void test_concurrent_cleanup_with_active_writer() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto legacy = folder / ".turbotransfer-legacy-v1.part";
    auto data = payload(8 * 1024 * 1024 + 17, 'c');
    write_file(source, data);
    write_file(legacy, "legacy-v1-payload");
    auto old = fs::file_time_type::clock::now() - std::chrono::hours(72);
    fs::last_write_time(legacy, old);

    std::atomic<bool> stop{false};
    std::atomic<std::uint64_t> removed_total{0};
    std::thread cleaner([&] {
        while (!stop.load()) {
            removed_total.fetch_add(turbo::cleanup_orphans(folder, 0));
            std::this_thread::yield();
        }
    });

    turbo::CopyControl control;
    control.resume = true;
    control.verify = true;
    control.chunk_bytes = 512 * 1024;
    control.checkpoint_interval = 1024 * 1024;
    auto outcome = turbo::copy_reliable(source, destination, control);
    stop.store(true);
    cleaner.join();

    check(outcome.verified, "concurrent-cleanup: active writer succeeded and verified");
    check(read_file(destination) == data, "concurrent-cleanup: destination content matches");
    check(removed_total.load() == 0, "concurrent-cleanup: nothing removed during active copy");
    check(fs::exists(legacy) && read_file(legacy) == "legacy-v1-payload",
          "concurrent-cleanup: unclaimed legacy V1 staging preserved");
    fs::remove_all(folder);
}

void test_corrupt_checkpoint_refused_safely() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    write_file(source, payload(256 * 1024, 'x'));

    turbo::CopyControl pause_ctrl;
    pause_ctrl.resume = true;
    pause_ctrl.chunk_bytes = 64 * 1024;
    pause_ctrl.checkpoint_interval = 64 * 1024;
    std::uint64_t seen = 0;
    pause_ctrl.progress = [&](const turbo::CopyProgress& p) { seen = p.bytes_done; };
    pause_ctrl.cancelled = [&] { return seen >= 64 * 1024; };
    try {
        turbo::copy_reliable(source, destination, pause_ctrl);
    } catch (const turbo::CopyCancelled&) {
    }
    auto state = first_with_suffix(folder, ".state");
    check(!state.empty(), "corrupt-cp: state exists");
    write_file(state, "turbo-checkpoint-version=99\ncorrupt\n");

    auto status = turbo::inspect_checkpoint(source, destination);
    check(status.present && !status.usable, "corrupt-cp: inspect rejects bad version");
    bool refused = false;
    try {
        turbo::CopyControl resume_ctrl;
        resume_ctrl.resume = true;
        turbo::copy_reliable(source, destination, resume_ctrl);
    } catch (const std::exception&) {
        refused = true;
    }
    check(refused, "corrupt-cp: unparseable checkpoint reserves destination safely");
    check(!fs::exists(destination), "corrupt-cp: destination never published");
    check(fs::exists(state), "corrupt-cp: unreadable state not silently destroyed");
    fs::remove_all(folder);
}

void test_hidden_staging_and_visible_published_and_timing() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    auto destination = folder / "destination";
    auto data = payload(3 * 1024 * 1024 + 9, 'h');
    write_file(source, data);

    turbo::CopyControl control;
    control.resume = true;
    control.verify = true;
    control.chunk_bytes = 512 * 1024;
    control.checkpoint_interval = 1024 * 1024;
    std::vector<std::string> subphases;
    bool checked_hidden = false;
    control.progress = [&](const turbo::CopyProgress& progress) {
        if (!progress.subphase.empty() &&
            (subphases.empty() || subphases.back() != progress.subphase))
            subphases.push_back(progress.subphase);
#ifdef _WIN32
        if (!checked_hidden && progress.subphase == "saving_checkpoint") {
            checked_hidden = true;
            for (const auto& entry : fs::directory_iterator(folder)) {
                auto name = entry.path().filename().string();
                if (name.find(".turbotransfer-") == 0) {
                    auto attrs = GetFileAttributesW(entry.path().c_str());
                    check(attrs != INVALID_FILE_ATTRIBUTES && (attrs & FILE_ATTRIBUTE_HIDDEN),
                          "hidden-temp: staging/state/lock files carry FILE_ATTRIBUTE_HIDDEN");
                }
            }
        }
#endif
    };
    auto outcome = turbo::copy_reliable(source, destination, control);
    check(outcome.verified, "timing: copy verified");
    check(outcome.checkpoint_count >= 2, "timing: checkpoints counted");
    check(outcome.write_seconds >= 0.0 && outcome.final_flush_seconds >= 0.0 &&
              outcome.publish_seconds >= 0.0 && outcome.verify_seconds >= 0.0 &&
              outcome.checkpoint_flush_seconds >= 0.0 && outcome.checkpoint_save_seconds >= 0.0 &&
              outcome.checkpoint_hash_seconds >= 0.0,
          "timing: all timing counters populated and non-negative");
    check(std::find(subphases.begin(), subphases.end(), "flushing_checkpoint") != subphases.end(),
          "subphases: flushing_checkpoint emitted");
    check(std::find(subphases.begin(), subphases.end(), "saving_checkpoint") != subphases.end(),
          "subphases: saving_checkpoint emitted");
#ifdef _WIN32
    check(checked_hidden, "hidden-temp: inspected active temp files");
    auto pub_attrs = GetFileAttributesW(destination.c_str());
    check(pub_attrs != INVALID_FILE_ATTRIBUTES && !(pub_attrs & FILE_ATTRIBUTE_HIDDEN),
          "hidden-temp: published destination is always visible");
#endif
    fs::remove_all(folder);
}

void test_invalid_destination_names_rejected() {
    auto folder = fresh_directory();
    auto source = folder / "source";
    write_file(source, "payload");
    std::string err;
    check(!turbo::validate_destination_path("", err), "dest-validate: empty rejected");
    check(!turbo::validate_destination_path(folder / ".", err), "dest-validate: dot rejected");
#ifdef _WIN32
    for (const char* bad : {"CON", "con.txt", "PRN", "AUX", "NUL", "COM1", "com9.log", "LPT1",
                            "lpt9", "bad:name", "a*b", "a?b", "a\"b", "a<b", "a>b", "a|b",
                            "trail.", "trail "}) {
        check(!turbo::validate_destination_path(folder / bad, err),
              std::string("dest-validate: rejected ") + bad);
        bool threw = false;
        try {
            turbo::copy_reliable(source, folder / bad);
        } catch (const std::invalid_argument&) {
            threw = true;
        }
        check(threw, std::string("copy_reliable: rejected ") + bad);
    }
#endif
    fs::remove_all(folder);
}
}  // namespace

int main() {
#ifdef _WIN32
    // Report CRT failures on stderr instead of blocking on a message box.
#ifdef _MSC_VER
    _set_error_mode(_OUT_TO_STDERR);
    _set_abort_behavior(0, _WRITE_ABORT_MSG);
#endif
#endif
    auto run = [](const char* name, void (*test)()) {
        if (std::getenv("TURBO_TEST_TRACE")) std::cerr << "test " << name << '\n';
        try {
            test();
        } catch (const std::exception& error) {
            ++failures;
            std::cerr << "FAIL: unexpected exception in " << name << ": " << error.what()
                      << '\n';
        }
    };
    run("basic", test_basic_copy_and_verify);
    run("existing", test_refuses_existing_destination);
    run("cancel", test_cancellation_cleans_staging);
    run("verify", test_verify_mismatch_and_cancel);
    run("verify-cancel", test_verification_failure_removes_new_destination);
    run("batch", test_batch_verify_and_tree);
    run("batch-cancel", test_batch_cancellation_keeps_published_files);
    run("resume", test_resume_after_cancel);
    run("discard-checkpoint", test_discard_checkpoint);
    run("changed-source", test_resume_rejects_changed_source);
    run("tamper-offset", test_resume_rejects_tampered_checkpoint);
    run("tamper-prefix", test_resume_rejects_tampered_prefix);
    run("strategies", test_strategy_copies);
    run("direct-fallback", test_unaligned_direct_reports_fallback);
    run("direct-no-fallback", test_unaligned_direct_without_fallback_fails_cleanly);
    run("kernel-resume", test_kernel_resume_after_cancel);
    run("pipeline-resume", test_pipeline_resume_after_cancel);
    run("discard-partial", test_discard_partial_on_cancel);
    run("collision", test_collision_race);
#ifndef _WIN32
    run("growth", test_source_growth_is_detected);
#endif
    run("active-owner", test_active_destination_is_reserved);
    run("orphans", test_orphan_cleanup);
    run("competing-sources", test_competing_sources_and_non_resume_preserve_checkpoint);
    run("lock-release", test_lock_released_on_cancel_and_exception);
    run("flush-cancel", test_cancel_during_flushing_never_publishes);
    run("concurrent-cleanup", test_concurrent_cleanup_with_active_writer);
    run("corrupt-cp", test_corrupt_checkpoint_refused_safely);
    run("hidden-and-timing", test_hidden_staging_and_visible_published_and_timing);
    run("invalid-dest-names", test_invalid_destination_names_rejected);
    if (failures) {
        std::cerr << failures << " reliable check(s) failed\n";
        return 1;
    }
    std::cout << "reliable unit checks passed\n";
    return 0;
}
