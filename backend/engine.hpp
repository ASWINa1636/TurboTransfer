#pragma once

#include "capability.hpp"
#include "profile.hpp"
#include "reliable.hpp"
#include "selector.hpp"
#include "smart.hpp"

#include <cstdint>
#include <filesystem>
#include <functional>
#include <string>

namespace turbo {
// One request drives both planning and execution. Every strategy runs through
// the reliability core, so cancellation, checkpoints, flush, no-replace
// publication and optional verification are never bypassed.
struct TransferRequest {
    std::filesystem::path source;
    std::filesystem::path destination;
    // Empty selects automatically. Unknown names are rejected.
    std::string strategy;
    // Allow an unsupported override to degrade to buffered (reported).
    bool allow_fallback{};
    bool use_profile{true};
    bool verify{};
    bool resume{};
    bool preallocate{};
    unsigned retries{};
    unsigned chunk_kib{4096};
    // Apply the smart device configuration when strategy is empty. The
    // effective chunk size and preallocation setting then come from the
    // detected source/destination combination and validated profiles.
    bool smart{};
};

struct TransferPlan {
    bool valid{true};
    std::string error;
    std::string requested;  // Empty for automatic.
    std::string strategy;
    std::string level;  // supported, experimental, validated, unsupported.
    bool overridden{};
    bool fallback{};
    std::string reason;
    std::string profile_status;
    // Combination notes: experimental opt-in, per-file fallback, resume
    // alignment and verification-off behavior.
    std::string notes;
    std::uint64_t bytes{};
    std::uint64_t files{};
    bool source_is_directory{};
    bool resume_supported{true};
    // Effective execution settings, including smart configuration when used.
    unsigned chunk_kib{4096};
    bool preallocate{};
    bool allow_fallback{};
    bool smart{};
    SmartConfig smart_config;
    CapabilityReport capabilities;
    Selection selection;
};

struct TransferProgress {
    CopyPhase phase{CopyPhase::copying};
    std::uint64_t bytes_done{};
    std::uint64_t bytes_total{};
    std::uint64_t files_done{};
    std::uint64_t files_total{};
    std::filesystem::path current;
    std::string subphase;
};

struct TransferOutcome {
    std::uint64_t bytes{};
    std::uint64_t files{};
    bool verified{};
    bool cancelled{};
    bool resumed{};
    std::uint64_t resumed_from{};
    bool fallback{};
    std::uint64_t errors{};
    std::string first_error;
    std::string strategy_requested;
    std::string strategy_used;
    std::string notes;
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
};

struct TransferCallbacks {
    // Returning true stops at the next safe point. With resume enabled the
    // confirmed checkpoint is kept; discard_partial requests its removal.
    std::function<bool()> cancelled;
    std::function<bool()> discard_partial;
    std::function<void(const TransferProgress&)> progress;
};

// Reads capabilities, loads the profile store and returns the executable
// strategy plus explicit notes about unsupported combinations. No payload
// data is written and no benchmark runs.
TransferPlan plan_transfer(const TransferRequest& request, const std::function<bool()>& cancelled = {});

// Plans, validates and executes the transfer. Single files use copy_reliable
// directly; directories use sequential batch_copy. Both paths share the
// selected strategy and all safety behavior.
TransferOutcome run_transfer(const TransferRequest& request,
                             const TransferCallbacks& callbacks = {});
}  // namespace turbo
