#pragma once

#include "reliable.hpp"

#include <cstdint>
#include <filesystem>
#include <functional>
#include <string>
#include <vector>

namespace turbo {
struct BatchProgress {
    std::uint64_t files_copied{};
    std::uint64_t bytes_copied{};
    std::uint64_t current_bytes{};
    std::uint64_t current_total{};
    CopyPhase phase{CopyPhase::copying};
    std::filesystem::path current;
    std::string subphase;
};

struct BatchOptions {
    // Reserved for bounded scheduling and metadata policy. Sequential by default.
    unsigned workers{1};
    // Exact destination comparison after each file is published.
    bool verify{};
    // Persist per-file checkpoints so an interrupted file can resume safely.
    bool resume{};
    // Storage strategy for every file. Empty means buffered. Every strategy
    // still runs through the reliability core, so cancellation, checkpoints,
    // flush, publication and verification are unchanged.
    std::string strategy;
    // Allow an unsupported strategy to degrade to buffered (reported).
    bool allow_fallback{};
    // Reserve staging space before writing when the platform supports it.
    bool preallocate{};
    // Copy buffer/staging chunk in KiB (1..65536).
    unsigned chunk_kib{4096};
    // Bounded retries for transient failures (max 5).
    unsigned retries{};
    // Returning true stops at the next safe point. Published files remain.
    std::function<bool()> cancelled;
    // Called when a cancellation should discard staging instead of preserving a
    // resumable checkpoint.
    std::function<bool()> discard_partial;
    // Optional per-chunk and per-file progress.
    std::function<void(const BatchProgress&)> progress;
};

struct BatchIssue {
    std::filesystem::path path;
    std::string message;
};

struct BatchResult {
    std::uint64_t files_copied{};
    std::uint64_t files_verified{};
    std::uint64_t files_resumed{};
    std::uint64_t directories_created{};
    std::uint64_t bytes_copied{};
    std::uint64_t files_skipped{};
    std::uint64_t error_count{};
    bool cancelled{};
    std::string strategy_requested;
    std::string strategy_used;
    std::uint64_t strategy_fallbacks{};
    std::string strategy_note;
    double write_seconds{};
    double source_read_seconds{};
    double source_read_max_seconds{};
    std::uint64_t source_read_calls{};
    double destination_write_seconds{};
    double destination_write_max_seconds{};
    std::uint64_t destination_write_calls{};
    double kernel_copy_seconds{};
    double kernel_copy_max_seconds{};
    std::uint64_t kernel_copy_calls{};
    double checkpoint_flush_seconds{};
    double checkpoint_save_seconds{};
    double checkpoint_hash_seconds{};
    double final_flush_seconds{};
    double verify_seconds{};
    double publish_seconds{};
    std::uint64_t checkpoint_count{};
    std::vector<BatchIssue> skipped;
    std::vector<BatchIssue> errors;

    [[nodiscard]] bool ok() const noexcept { return error_count == 0 && !cancelled; }
};

// Copies one regular file to an exact new destination, or copies a directory's
// contents into a new destination directory. Existing destinations are refused.
// Symbolic links and special files are skipped, never followed.
BatchResult batch_copy(const std::filesystem::path& source,
                       const std::filesystem::path& destination,
                       BatchOptions options = {});
}
