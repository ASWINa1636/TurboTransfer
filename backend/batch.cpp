// Native batch/folder transfer. V1 in transfer.cpp remains the frozen reference.
#include "batch.hpp"
#include "reliable.hpp"

#include <algorithm>
#include <cwctype>
#include <exception>
#include <stdexcept>
#include <system_error>
#include <utility>

#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#endif

namespace fs = std::filesystem;
namespace {
constexpr std::size_t issue_limit = 100;

turbo::Strategy parse_strategy(const std::string& name) {
    if (name.empty() || name == "buffered") return turbo::Strategy::buffered;
    if (name == "preallocate") return turbo::Strategy::preallocate;
    if (name == "kernel") return turbo::Strategy::kernel;
    if (name == "async") return turbo::Strategy::async;
    if (name == "pipeline") return turbo::Strategy::pipeline;
    if (name == "direct") return turbo::Strategy::direct;
    throw std::invalid_argument("unknown strategy '" + name + "'");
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

bool component_equal(const fs::path& left, const fs::path& right) {
#ifdef _WIN32
    auto lower = [](const fs::path& value) {
        auto text = value.native();
        std::transform(text.begin(), text.end(), text.begin(),
                       [](wchar_t c) { return static_cast<wchar_t>(std::towlower(c)); });
        return text;
    };
    return lower(left) == lower(right);
#else
    return left == right;
#endif
}

fs::path normalized(const fs::path& path) {
    std::error_code ignored;
    auto absolute = fs::absolute(path, ignored);
    if (ignored) absolute = path;
    auto canonical = fs::weakly_canonical(absolute, ignored);
    return ignored ? absolute.lexically_normal() : canonical;
}

// True when child is parent or lies below it, using resolved existing prefixes.
bool is_within(const fs::path& child, const fs::path& parent) {
    auto child_path = normalized(child);
    auto parent_path = normalized(parent);
    auto child_part = child_path.begin();
    for (auto parent_part = parent_path.begin(); parent_part != parent_path.end();
         ++parent_part, ++child_part) {
        if (child_part == child_path.end() || !component_equal(*child_part, *parent_part))
            return false;
    }
    return true;
}

void record_skip(turbo::BatchResult& result, const fs::path& path, std::string message) {
    ++result.files_skipped;
    if (result.skipped.size() < issue_limit)
        result.skipped.push_back({path, std::move(message)});
}

void record_error(turbo::BatchResult& result, const fs::path& path, std::string message) {
    ++result.error_count;
    if (result.errors.size() < issue_limit)
        result.errors.push_back({path, std::move(message)});
}

void refuse_existing(const fs::path& destination) {
    std::string dest_error;
    if (!turbo::validate_destination_path(destination, dest_error))
        throw std::invalid_argument(dest_error);
    std::error_code error;
    auto status = fs::symlink_status(destination, error);
    if (status.type() == fs::file_type::symlink || (!error && fs::exists(status)))
        throw fs::filesystem_error("Destination already exists", destination,
                                   std::make_error_code(std::errc::file_exists));
    if (error && !turbo::is_not_found_error(error))
        throw fs::filesystem_error("Inspect destination", destination, error);
}

void create_directory(const fs::path& path, turbo::BatchResult& result) {
    std::error_code error;
    if (!fs::create_directory(path, error) || error) {
        throw fs::filesystem_error("Create destination directory", path,
                                   error ? error : std::make_error_code(std::errc::file_exists));
    }
    ++result.directories_created;
}

struct Directory {
    fs::path source;
    fs::path destination;
};

void copy_one(const fs::path& source, const fs::path& destination, turbo::BatchOptions& options,
              turbo::BatchResult& result) {
    turbo::CopyControl control;
    control.cancelled = options.cancelled;
    control.discard_partial = options.discard_partial;
    control.verify = options.verify;
    control.resume = options.resume;
    control.retries = options.retries;
    control.strategy = parse_strategy(options.strategy);
    control.allow_fallback = options.allow_fallback;
    control.chunk_bytes = options.chunk_kib * 1024;
    control.preallocate = options.preallocate;
    if (options.progress) {
        control.progress = [&options, &result, source](const turbo::CopyProgress& progress) {
            options.progress({result.files_copied, result.bytes_copied, progress.bytes_done,
                              progress.bytes_total, progress.phase, source, progress.subphase});
        };
    }
    auto outcome = turbo::copy_reliable(source, destination, control);
    result.bytes_copied += outcome.bytes;
    result.write_seconds += outcome.write_seconds;
    result.source_read_seconds += outcome.source_read_seconds;
    result.source_read_max_seconds = std::max(result.source_read_max_seconds, outcome.source_read_max_seconds);
    result.source_read_calls += outcome.source_read_calls;
    result.destination_write_seconds += outcome.destination_write_seconds;
    result.destination_write_max_seconds = std::max(result.destination_write_max_seconds, outcome.destination_write_max_seconds);
    result.destination_write_calls += outcome.destination_write_calls;
    result.kernel_copy_seconds += outcome.kernel_copy_seconds;
    result.kernel_copy_max_seconds = std::max(result.kernel_copy_max_seconds, outcome.kernel_copy_max_seconds);
    result.kernel_copy_calls += outcome.kernel_copy_calls;
    result.checkpoint_flush_seconds += outcome.checkpoint_flush_seconds;
    result.checkpoint_save_seconds += outcome.checkpoint_save_seconds;
    result.checkpoint_hash_seconds += outcome.checkpoint_hash_seconds;
    result.final_flush_seconds += outcome.final_flush_seconds;
    result.verify_seconds += outcome.verify_seconds;
    result.publish_seconds += outcome.publish_seconds;
    result.checkpoint_count += outcome.checkpoint_count;
    if (outcome.verified) ++result.files_verified;
    if (outcome.resumed) ++result.files_resumed;
    if (result.strategy_used.empty()) result.strategy_used = outcome.strategy_used;
    if (outcome.strategy_fallback) {
        ++result.strategy_fallbacks;
        if (result.strategy_note.empty()) result.strategy_note = outcome.strategy_note;
    }
    ++result.files_copied;
}

void copy_directory_contents(const fs::path& source, const fs::path& destination,
                             turbo::BatchResult& result, turbo::BatchOptions& options) {
    std::vector<Directory> pending{{source, destination}};
    while (!pending.empty()) {
        auto current = std::move(pending.back());
        pending.pop_back();

        std::error_code error;
        fs::directory_iterator iterator(current.source, fs::directory_options::none, error);
        if (error) {
            record_error(result, current.source, "Read source directory: " + error.message());
            continue;
        }
        std::vector<fs::directory_entry> entries;
        for (; iterator != fs::directory_iterator(); iterator.increment(error)) {
            if (error) {
                record_error(result, current.source, "Read source directory: " + error.message());
                break;
            }
            entries.push_back(*iterator);
        }
        std::sort(entries.begin(), entries.end(), [](const auto& left, const auto& right) {
            return left.path().filename().native() < right.path().filename().native();
        });

        std::vector<Directory> children;
        for (const auto& entry : entries) {
            if (options.cancelled && options.cancelled()) {
                result.cancelled = true;
                return;
            }
            auto source_entry = entry.path();
            auto destination_entry = current.destination / source_entry.filename();
            auto status = fs::symlink_status(source_entry, error);
            if (error) {
                record_error(result, source_entry, "Inspect source entry: " + error.message());
                error.clear();
                continue;
            }
            if (is_reparse_point(source_entry)) {
                record_skip(result, source_entry, "reparse point");
                continue;
            }
            if (fs::is_symlink(status)) {
                record_skip(result, source_entry, "symbolic link");
                continue;
            }
            if (fs::is_directory(status)) {
                std::error_code create_error;
                if (!fs::create_directory(destination_entry, create_error) || create_error) {
                    record_error(result, destination_entry,
                                 "Create destination directory: " +
                                     (create_error ? create_error.message() : "already exists"));
                    continue;
                }
                ++result.directories_created;
                children.push_back({source_entry, destination_entry});
                continue;
            }
            if (!fs::is_regular_file(status)) {
                record_skip(result, source_entry, "unsupported file type");
                continue;
            }
            try {
                copy_one(source_entry, destination_entry, options, result);
            } catch (const turbo::CopyCancelled&) {
                result.cancelled = true;
                return;
            } catch (const std::exception& failure) {
                record_error(result, source_entry, failure.what());
            }
        }
        // Push in reverse so entries are visited in sorted order.
        for (auto child = children.rbegin(); child != children.rend(); ++child)
            pending.push_back(std::move(*child));
    }
}
}

turbo::BatchResult turbo::batch_copy(const fs::path& source, const fs::path& destination,
                                    BatchOptions options) {
    if (options.workers != 1)
        throw std::invalid_argument("Only sequential batch copying is implemented");
    if (!options.chunk_kib || options.chunk_kib > 65536)
        throw std::invalid_argument("chunk_kib must be between 1 and 65536");
    parse_strategy(options.strategy);
    BatchResult result;
    result.strategy_requested = options.strategy.empty() ? "buffered" : options.strategy;
    std::error_code error;
    auto status = fs::symlink_status(source, error);
    if (error || status.type() == fs::file_type::not_found)
        throw fs::filesystem_error("Source does not exist", source,
                                   error ? error : std::make_error_code(std::errc::no_such_file_or_directory));
    if (fs::is_symlink(status) || is_reparse_point(source))
        throw fs::filesystem_error("Source link or reparse point is not followed", source,
                                   std::make_error_code(std::errc::operation_not_supported));
    refuse_existing(destination);

    if (fs::is_regular_file(status)) {
        try {
            copy_one(source, destination, options, result);
        } catch (const turbo::CopyCancelled&) {
            result.cancelled = true;
            return result;
        }
        return result;
    }
    if (!fs::is_directory(status))
        throw fs::filesystem_error("Source is not a regular file or directory", source,
                                   std::make_error_code(std::errc::operation_not_supported));
    if (is_within(destination, source))
        throw fs::filesystem_error("Destination is inside the source tree", destination,
                                   std::make_error_code(std::errc::invalid_argument));

    create_directory(destination, result);
    copy_directory_contents(source, destination, result, options);
    return result;
}
