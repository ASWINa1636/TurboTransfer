// Unified native transfer API. Planning connects the read-only capability
// detector and deterministic selector to real execution; every strategy runs
// through the reliability core so cancellation, resume, verification, flush and
// no-replace publication are never bypassed.
#include "engine.hpp"
#include "batch.hpp"

#include <algorithm>
#include <stdexcept>
#include <system_error>
#include <utility>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace fs = std::filesystem;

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

bool is_reparse_point(const fs::path& path) {
#ifdef _WIN32
    auto attributes = GetFileAttributesW(path.c_str());
    return attributes != INVALID_FILE_ATTRIBUTES &&
           (attributes & FILE_ATTRIBUTE_REPARSE_POINT);
#else
    (void)path;
    return false;
#endif
}

turbo::Strategy parse_strategy(const std::string& name) {
    if (name == "buffered") return turbo::Strategy::buffered;
    if (name == "preallocate") return turbo::Strategy::preallocate;
    if (name == "kernel") return turbo::Strategy::kernel;
    if (name == "async") return turbo::Strategy::async;
    if (name == "pipeline") return turbo::Strategy::pipeline;
    if (name == "direct") return turbo::Strategy::direct;
    throw std::invalid_argument("unknown strategy '" + name + "'");
}

struct TreeSize {
    std::uint64_t bytes{};
    std::uint64_t files{};
    std::string error;
};

TreeSize measure_tree(const fs::path& root, const std::function<bool()>& cancelled) {
    TreeSize size;
    std::error_code error;
    fs::recursive_directory_iterator iterator(root, fs::directory_options::none, error), end;
    if (error) {
        size.error = "read source directory: " + error.message();
        return size;
    }
    while (iterator != end) {
        if (cancelled && cancelled()) {
            size.error = "Planning cancelled";
            return size;
        }
        auto entry = *iterator;
        auto status = fs::symlink_status(entry.path(), error);
        if (error) {
            size.error = "inspect source entry: " + error.message();
            return size;
        }
        if (is_reparse_point(entry.path()) || fs::is_symlink(status)) {
            iterator.disable_recursion_pending();
        } else if (fs::is_regular_file(status)) {
            ++size.files;
            size.bytes += entry.file_size(error);
            if (error) {
                size.error = "inspect source size: " + error.message();
                return size;
            }
        } else if (!fs::is_directory(status)) {
            iterator.disable_recursion_pending();
        }
        iterator.increment(error);
        if (error) {
            size.error = "read source directory: " + error.message();
            return size;
        }
    }
    return size;
}

bool within(const fs::path& child, const fs::path& parent) {
    std::error_code error;
    auto left = fs::weakly_canonical(fs::absolute(child, error), error);
    auto right = fs::weakly_canonical(fs::absolute(parent, error), error);
    if (error) return false;
    auto left_part = left.begin();
    for (auto right_part = right.begin(); right_part != right.end(); ++right_part, ++left_part) {
        if (left_part == left.end() || *left_part != *right_part) return false;
    }
    return true;
}

void append_note(std::string& notes, const std::string& note) {
    if (note.empty()) return;
    if (!notes.empty()) notes += "; ";
    notes += note;
}
}  // namespace

turbo::TransferPlan turbo::plan_transfer(const TransferRequest& request,
                                         const std::function<bool()>& cancelled) {
    TransferPlan plan;
    if (cancelled && cancelled()) {
        plan.valid = false;
        plan.error = "Planning cancelled";
        return plan;
    }
    const bool smart_automatic = request.smart && request.strategy.empty();
    if (request.chunk_kib > 65536 || (!smart_automatic && request.chunk_kib == 0)) {
        plan.valid = false;
        plan.error = "chunk_kib must be between 1 and 65536";
        return plan;
    }
    if (request.strategy.size() && !is_known_strategy(request.strategy)) {
        plan.valid = false;
        plan.error = "unknown strategy '" + request.strategy +
                     "'; expected buffered, preallocate, kernel, async, pipeline or direct";
        return plan;
    }

    std::error_code error;
    auto status = fs::symlink_status(request.source, error);
    if (error || status.type() == fs::file_type::not_found) {
        plan.valid = false;
        plan.error = "source does not exist";
        return plan;
    }
    if (fs::is_symlink(status) || is_reparse_point(request.source)) {
        plan.valid = false;
        plan.error = "source links and reparse points are not followed";
        return plan;
    }
    if (fs::is_regular_file(status)) {
        plan.bytes = fs::file_size(request.source, error);
        plan.files = 1;
        if (error) {
            plan.valid = false;
            plan.error = "cannot read source size: " + error.message();
            return plan;
        }
    } else if (fs::is_directory(status)) {
        plan.source_is_directory = true;
        auto tree = measure_tree(request.source, cancelled);
        if (!tree.error.empty()) {
            plan.valid = false;
            plan.error = tree.error;
            return plan;
        }
        plan.bytes = tree.bytes;
        plan.files = tree.files;
        if (within(request.destination, request.source)) {
            plan.valid = false;
            plan.error = "destination is inside the source tree";
            return plan;
        }
    } else {
        plan.valid = false;
        plan.error = "source is not a regular file or directory";
        return plan;
    }
    std::string dest_error;
    if (!validate_destination_path(request.destination, dest_error)) {
        plan.valid = false;
        plan.error = dest_error;
        return plan;
    }
    auto dst_status = fs::symlink_status(request.destination, error);
    if (dst_status.type() == fs::file_type::symlink || (!error && fs::exists(dst_status))) {
        plan.valid = false;
        plan.error = "destination already exists";
        return plan;
    }
    if (error && !is_not_found_error(error)) {
        plan.valid = false;
        plan.error = "cannot inspect destination: " + error.message();
        return plan;
    }

    SelectionInput input;
    input.capabilities = detect_capabilities(request.source, request.destination);
    if (request.use_profile) {
        auto store = default_profile_store();
        if (store.empty()) {
            input.profile_error = "no profile store path is available";
        } else {
            auto loaded = load_profiles(as_path(store));
            input.profile_loaded = loaded.loaded;
            input.profile_error = loaded.error;
            input.profiles = std::move(loaded.store);
        }
    }

    SelectionRequest selection_request;
    selection_request.override_strategy = request.strategy;
    selection_request.allow_fallback = request.allow_fallback;
    selection_request.file_size = plan.source_is_directory ? 0 : plan.bytes;
    selection_request.use_profile = request.use_profile;

    SmartRequest smart_request;
    smart_request.file_size = selection_request.file_size;
    smart_request.source_is_directory = plan.source_is_directory;
    smart_request.use_profile = request.use_profile;
    smart_request.manual = !request.smart || !request.strategy.empty();
    smart_request.strategy = request.strategy;
    smart_request.chunk_kib = request.chunk_kib;
    smart_request.preallocate = request.preallocate;
    smart_request.allow_fallback = request.allow_fallback;

    if (request.smart) {
        plan.smart_config = configure_smart(smart_request, input);
        if (!plan.smart_config.valid) {
            plan.valid = false;
            plan.error = plan.smart_config.error;
            return plan;
        }
        plan.selection = plan.smart_config.selection;
        plan.strategy = plan.smart_config.strategy;
        plan.level = plan.smart_config.level;
        plan.reason = plan.smart_config.reason;
        plan.profile_status = plan.smart_config.profile_status;
        plan.chunk_kib = plan.smart_config.chunk_kib;
        plan.preallocate = plan.smart_config.preallocate;
        plan.allow_fallback = plan.smart_config.buffered_fallback;
    } else {
        plan.selection = select_strategy(input, selection_request);
        plan.strategy = plan.selection.strategy;
        plan.level = support_level_name(plan.selection.level);
        plan.reason = plan.selection.reason;
        plan.profile_status = plan.selection.profile_status;
        plan.chunk_kib = request.chunk_kib;
        plan.preallocate = request.preallocate;
        plan.allow_fallback = request.allow_fallback;
        // Still expose the smart view so the dashboard can explain the
        // detected combination without silently changing manual settings.
        plan.smart_config = configure_smart(smart_request, input);
    }
    plan.requested = request.strategy;
    plan.overridden = plan.selection.overridden;
    plan.fallback = plan.selection.is_fallback;
    plan.smart = request.smart;
    plan.capabilities = std::move(input.capabilities);
    if (!plan.selection.valid) {
        plan.valid = false;
        plan.error = plan.selection.error;
        return plan;
    }

    if (plan.fallback)
        append_note(plan.notes, "the requested strategy is unavailable; buffered will run");
    if (plan.selection.level == SupportLevel::experimental)
        append_note(plan.notes,
                    "experimental strategy: opt-in and still executed through the reliability "
                    "core (cancellation, resume, flush, no-replace publication and verification "
                    "are unchanged)");
    if (plan.strategy == "direct" || plan.strategy == "async" || plan.strategy == "pipeline") {
        if (plan.source_is_directory)
            append_note(plan.notes,
                        "the strategy is evaluated per file; a file that cannot honour it falls "
                        "back to buffered and the fallback is reported");
    }
    if (request.resume)
        append_note(plan.notes,
                    "resume accepts only a checkpoint whose source identity, destination device "
                    "and source/staging prefixes validate; otherwise the copy restarts");
    if (request.resume && plan.strategy == "direct")
        append_note(plan.notes,
                    "direct resume needs an alignment-sized checkpoint offset and remainder; "
                    "otherwise that file continues buffered and reports the fallback");
    if (!request.verify)
        append_note(plan.notes,
                    "verification is off; success means the data was flushed and published, "
                    "not an independent content comparison");
    if (request.preallocate && plan.strategy != "preallocate")
        append_note(plan.notes,
                    "preallocation was requested in addition to the selected strategy; a "
                    "failure is reported and does not change integrity semantics");
    plan.resume_supported = true;
    return plan;
}

turbo::TransferOutcome turbo::run_transfer(const TransferRequest& request,
                                           const TransferCallbacks& callbacks) {
    auto plan = plan_transfer(request, callbacks.cancelled);
    if (!plan.valid && plan.error == "Planning cancelled") {
        TransferOutcome stopped;
        stopped.cancelled = true;
        return stopped;
    }
    if (!plan.valid) throw std::invalid_argument(plan.error);

    TransferOutcome outcome;
    outcome.strategy_requested = plan.requested.empty() ? "automatic" : plan.requested;
    outcome.strategy_used = plan.strategy;
    outcome.notes = plan.notes;

    if (plan.source_is_directory) {
        BatchOptions options;
        options.verify = request.verify;
        options.resume = request.resume;
        options.strategy = plan.strategy;
        options.allow_fallback = plan.allow_fallback;
        options.preallocate = plan.preallocate;
        options.chunk_kib = plan.chunk_kib;
        options.retries = request.retries;
        options.cancelled = callbacks.cancelled;
        options.discard_partial = callbacks.discard_partial;
        if (callbacks.progress) {
            options.progress = [&](const BatchProgress& progress) {
                TransferProgress update;
                update.phase = progress.phase;
                update.subphase = progress.subphase;
                update.bytes_done = progress.bytes_copied + progress.current_bytes;
                update.bytes_total = plan.bytes;
                update.files_done = progress.files_copied;
                update.files_total = plan.files;
                update.current = progress.current;
                callbacks.progress(update);
            };
        }
        auto result = batch_copy(request.source, request.destination, options);
        outcome.bytes = result.bytes_copied;
        outcome.files = result.files_copied;
        outcome.verified = request.verify && result.error_count == 0 && !result.cancelled &&
                           result.files_verified == result.files_copied;
        outcome.cancelled = result.cancelled;
        outcome.resumed = result.files_resumed > 0;
        outcome.fallback = plan.fallback || result.strategy_fallbacks > 0;
        outcome.errors = result.error_count;
        outcome.write_seconds = result.write_seconds;
        outcome.source_read_seconds = result.source_read_seconds;
        outcome.source_read_max_seconds = result.source_read_max_seconds;
        outcome.source_read_calls = result.source_read_calls;
        outcome.destination_write_seconds = result.destination_write_seconds;
        outcome.destination_write_max_seconds = result.destination_write_max_seconds;
        outcome.destination_write_calls = result.destination_write_calls;
        outcome.kernel_copy_seconds = result.kernel_copy_seconds;
        outcome.kernel_copy_max_seconds = result.kernel_copy_max_seconds;
        outcome.kernel_copy_calls = result.kernel_copy_calls;
        outcome.checkpoint_flush_seconds = result.checkpoint_flush_seconds;
        outcome.checkpoint_save_seconds = result.checkpoint_save_seconds;
        outcome.checkpoint_hash_seconds = result.checkpoint_hash_seconds;
        outcome.final_flush_seconds = result.final_flush_seconds;
        outcome.verify_seconds = result.verify_seconds;
        outcome.publish_seconds = result.publish_seconds;
        outcome.checkpoint_count = result.checkpoint_count;
        if (!result.errors.empty()) outcome.first_error = result.errors.front().message;
        if (!result.strategy_used.empty()) outcome.strategy_used = result.strategy_used;
        if (!result.strategy_note.empty()) append_note(outcome.notes, result.strategy_note);
        return outcome;
    }

    CopyControl control;
    control.cancelled = callbacks.cancelled;
    control.discard_partial = callbacks.discard_partial;
    control.verify = request.verify;
    control.resume = request.resume;
    control.preallocate = plan.preallocate;
    control.retries = request.retries;
    control.chunk_bytes = plan.chunk_kib * 1024;
    control.strategy = parse_strategy(plan.strategy);
    control.allow_fallback = plan.allow_fallback;
    if (callbacks.progress) {
        control.progress = [&](const CopyProgress& progress) {
            TransferProgress update;
            update.phase = progress.phase;
            update.subphase = progress.subphase;
            update.bytes_done = progress.bytes_done;
            update.bytes_total = progress.bytes_total;
            update.files_done = 0;
            update.files_total = 1;
            update.current = request.source;
            callbacks.progress(update);
        };
    }
    try {
        auto copied = copy_reliable(request.source, request.destination, control);
        outcome.bytes = copied.bytes;
        outcome.files = 1;
        outcome.verified = copied.verified;
        outcome.resumed = copied.resumed;
        outcome.resumed_from = copied.resumed_from;
        outcome.fallback = plan.fallback || copied.strategy_fallback;
        outcome.strategy_used = copied.strategy_used;
        outcome.write_seconds = copied.write_seconds;
        outcome.source_read_seconds = copied.source_read_seconds;
        outcome.source_read_max_seconds = copied.source_read_max_seconds;
        outcome.source_read_calls = copied.source_read_calls;
        outcome.destination_write_seconds = copied.destination_write_seconds;
        outcome.destination_write_max_seconds = copied.destination_write_max_seconds;
        outcome.destination_write_calls = copied.destination_write_calls;
        outcome.kernel_copy_seconds = copied.kernel_copy_seconds;
        outcome.kernel_copy_max_seconds = copied.kernel_copy_max_seconds;
        outcome.kernel_copy_calls = copied.kernel_copy_calls;
        outcome.checkpoint_flush_seconds = copied.checkpoint_flush_seconds;
        outcome.checkpoint_save_seconds = copied.checkpoint_save_seconds;
        outcome.checkpoint_hash_seconds = copied.checkpoint_hash_seconds;
        outcome.final_flush_seconds = copied.final_flush_seconds;
        outcome.verify_seconds = copied.verify_seconds;
        outcome.publish_seconds = copied.publish_seconds;
        outcome.checkpoint_count = copied.checkpoint_count;
        if (!copied.strategy_note.empty()) append_note(outcome.notes, copied.strategy_note);
    } catch (const CopyCancelled&) {
        outcome.cancelled = true;
        outcome.files = 0;
    }
    return outcome;
}
