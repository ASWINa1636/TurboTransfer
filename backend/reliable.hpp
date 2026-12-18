#pragma once

#include "probe.hpp"

#include <cstdint>
#include <filesystem>
#include <functional>
#include <stdexcept>
#include <string>

namespace turbo {
// Thrown when a caller cancels. With resume enabled the staging file and its
// checkpoint are kept for a later resume; otherwise staging is removed. The
// destination is never published unless the copy completes.
struct CopyCancelled : std::runtime_error {
    CopyCancelled() : std::runtime_error("Transfer cancelled") {}
};

struct CopyVerificationError : std::runtime_error {
    using std::runtime_error::runtime_error;
};

enum class CopyPhase { copying, flushing, publishing, verifying, verified };

struct CopyProgress {
    std::uint64_t bytes_done{};
    std::uint64_t bytes_total{};
    CopyPhase phase{CopyPhase::copying};
    std::string subphase;
};

struct CopyControl {
    // Called between bounded operations. Returning true aborts safely.
    std::function<bool()> cancelled;
    // Called when a cancellation should discard staging instead of preserving a
    // resumable checkpoint. Only consulted with resume enabled.
    std::function<bool()> discard_partial;
    // Called after each chunk and at phase changes; may be empty.
    std::function<void(const CopyProgress&)> progress;
    // Exact byte comparison after publication; removes the new destination on
    // mismatch or cancellation during verification.
    bool verify{};
    // Persist a versioned checkpoint and resume only from a validated staging
    // prefix. Never appends to a partial file that cannot be validated.
    bool resume{};
    // Reserve staging space before writing. A failure degrades to buffered and
    // is reported; it never changes integrity or publication semantics.
    bool preallocate{};
    // Storage strategy executed inside this reliability path. Cancellation,
    // checkpoints, flush, publication and verification are shared by every
    // strategy. If the platform cannot honour the requested strategy, the copy
    // continues buffered and the outcome reports the actual strategy.
    Strategy strategy{Strategy::buffered};
    // When false, a strategy that cannot be honoured aborts instead of running
    // buffered. Publication never happens on an unpermitted fallback.
    bool allow_fallback{true};
    // Copy buffer/staging chunk. 1 KiB .. 64 MiB.
    unsigned chunk_bytes{4U * 1024U * 1024U};
    // Checkpoint every N successfully written bytes (resume only). Must be > 0.
    std::uint64_t checkpoint_interval{64ULL << 20U};
    // Bounded retries for transient open/read/write/flush failures (max 5).
    unsigned retries{};
};

struct CopyOutcome {
    std::uint64_t bytes{};
    bool verified{};
    bool resumed{};
    std::uint64_t resumed_from{};
    bool preallocated{};
    std::string preallocate_error;
    // Strategy actually used after any capability fallback.
    std::string strategy_used{"buffered"};
    bool strategy_fallback{};
    std::string strategy_note;
    double write_seconds{};
    // Native call latency; write calls include bounded retries or async completion.
    double source_read_seconds{};
    double source_read_max_seconds{};
    std::uint64_t source_read_calls{};
    double destination_write_seconds{};
    double destination_write_max_seconds{};
    std::uint64_t destination_write_calls{};
    // Kernel copy is opaque to user space; measured separately from ReadFile/WriteFile.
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
};

// Result of inspecting a saved checkpoint without copying anything.
struct CheckpointStatus {
    bool present{};
    bool usable{};
    std::uint64_t offset{};
    std::string reason;
};

// Validates platform destination filename rules (e.g., Windows reserved names
// and forbidden characters) without touching the filesystem.
bool validate_destination_path(const std::filesystem::path& destination, std::string& error);
bool is_not_found_error(const std::error_code& error);

// Copies one regular file to an exact new destination with the same staging,
// flush, checked close and no-replace publication as V1, plus optional
// cancellation, progress, exact verification, bounded retries and resumable
// checkpoints. Never overwrites.
CopyOutcome copy_reliable(const std::filesystem::path& source,
                          const std::filesystem::path& destination,
                          const CopyControl& control = {});

// Exact streaming comparison. Returns the byte count; throws
// CopyVerificationError on a size or content mismatch, and CopyCancelled when
// the optional callback returns true.
std::uint64_t verify_equal(const std::filesystem::path& source,
                           const std::filesystem::path& destination,
                           const std::function<bool()>& cancelled = {});

// Parses and validates a checkpoint against the current source and destination
// without writing, copying or deleting anything.
CheckpointStatus inspect_checkpoint(const std::filesystem::path& source,
                                    const std::filesystem::path& destination);

// Deletes the staging file and checkpoint that belong to this exact source and
// destination after checking the recorded identity fields. Returns false when
// no matching checkpoint exists or it cannot be read. Never touches an
// unrelated checkpoint or any published destination.
bool discard_checkpoint(const std::filesystem::path& source,
                        const std::filesystem::path& destination);

// Deletes only old staging files that no checkpoint references and checkpoints
// whose staging file is gone. Files not named `.turbotransfer-*` are never
// touched. Returns the number of removed files.
std::uint64_t cleanup_orphans(const std::filesystem::path& folder,
                              std::uint64_t minimum_age_seconds = 86400);
}
