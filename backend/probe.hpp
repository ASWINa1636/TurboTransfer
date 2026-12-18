#pragma once
#include <cstdint>
#include <filesystem>

namespace turbo {
enum class Strategy { buffered, preallocate, kernel, async, pipeline, direct };
using Cancelled = bool (*)() noexcept;
struct Latency {
    std::uint64_t calls{}, total_ns{}, max_ns{};
};
struct ProbeResult {
    std::uintmax_t bytes{};
    Latency reads, writes;
    std::uint64_t flush_ns{};
    std::uint64_t allocation_ns{}, native_ns{}, native_bytes{}, native_calls{};
    unsigned fallback_code{};
    bool preallocated{};
    std::uint64_t completion_wait_ns{}, async_completions{}, peak_outstanding_bytes{};
    std::uint64_t reader_wait_ns{}, writer_wait_ns{};
    std::uint64_t direct_bytes{};
    unsigned alignment_bytes{};
};
ProbeResult probe(const std::filesystem::path& source, const std::filesystem::path& destination,
                  unsigned chunk_kib, bool timed, Strategy strategy, Cancelled cancelled = nullptr);
}
