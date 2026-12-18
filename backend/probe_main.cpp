#include "probe.hpp"
#include <charconv>
#include <atomic>
#include <csignal>
#include <iostream>
#include <string>

namespace {
std::atomic_bool interrupted{};
static_assert(std::atomic_bool::is_always_lock_free);
void interrupt(int) { interrupted.store(true, std::memory_order_relaxed); }
bool cancelled() noexcept { return interrupted.load(std::memory_order_relaxed); }
}

#ifdef _WIN32
int wmain(int argc, wchar_t** argv) {
#else
int main(int argc, char** argv) {
#endif
    if (argc != 6 && argc != 5 && argc != 3) {
        std::cerr << "Usage: turboprobe SOURCE NEW_DESTINATION [CHUNK_KIB plain|timed [buffered|preallocate|kernel|async|pipeline|direct]]\n";
        return 2;
    }
    try {
        unsigned kib = 4096;
        bool timed = true;
        if (argc >= 5) {
            auto size = std::filesystem::path(argv[3]).string();
            auto mode = std::filesystem::path(argv[4]).string();
            auto end = size.data() + size.size();
            auto [pos, ec] = std::from_chars(size.data(), end, kib);
            if (ec != std::errc{} || pos != end || !kib || kib > 65536 ||
                (mode != "plain" && mode != "timed")) {
                std::cerr << "Expected chunk size 1..65536 KiB and mode plain or timed\n";
                return 2;
            }
            timed = mode == "timed";
        }
        auto name = argc == 6 ? std::filesystem::path(argv[5]).string() : "buffered";
        auto strategy = turbo::Strategy::buffered;
        if (name == "preallocate") strategy = turbo::Strategy::preallocate;
        else if (name == "kernel") strategy = turbo::Strategy::kernel;
        else if (name == "async") strategy = turbo::Strategy::async;
        else if (name == "pipeline") strategy = turbo::Strategy::pipeline;
        else if (name == "direct") strategy = turbo::Strategy::direct;
        else if (name != "buffered") {
            std::cerr << "Unknown storage strategy\n";
            return 2;
        }
        bool interruptible = strategy == turbo::Strategy::async || strategy == turbo::Strategy::pipeline;
        if (interruptible && std::signal(SIGINT, interrupt) == SIG_ERR)
            throw std::runtime_error("Cannot install interrupt handler");
        auto r = turbo::probe(argv[1], argv[2], kib, timed, strategy,
                              interruptible ? cancelled : nullptr);
        std::cout << "{\"bytes\":" << r.bytes << ",\"chunk_kib\":" << kib
                  << ",\"strategy\":\"" << name << "\",\"preallocated\":" << std::boolalpha << r.preallocated
                  << ",\"fallback_code\":" << r.fallback_code << ",\"native_bytes\":" << r.native_bytes
                  << ",\"buffered_bytes\":" << r.bytes - r.native_bytes - r.direct_bytes
                  << ",\"native_calls\":" << r.native_calls;
        if (timed) {
            if (strategy == turbo::Strategy::async)
                std::cout << ",\"completion_wait_ns\":" << r.completion_wait_ns
                          << ",\"async_completions\":" << r.async_completions
                          << ",\"peak_outstanding_bytes\":" << r.peak_outstanding_bytes;
            std::cout << ",\"allocation_ns\":" << r.allocation_ns << ",\"native_ns\":" << r.native_ns
                      << ",\"read_calls\":" << r.reads.calls << ",\"read_ns\":" << r.reads.total_ns
                      << ",\"read_max_ns\":" << r.reads.max_ns << ",\"write_calls\":" << r.writes.calls
                      << ",\"write_ns\":" << r.writes.total_ns << ",\"write_max_ns\":" << r.writes.max_ns
                      << ",\"flush_ns\":" << r.flush_ns;
            if (strategy == turbo::Strategy::pipeline)
                std::cout << ",\"queue_starvation_ns\":" << r.writer_wait_ns
                          << ",\"reader_backpressure_ns\":" << r.reader_wait_ns;
            else std::cout << ",\"queue_starvation_ns\":null";
            if (strategy == turbo::Strategy::direct)
                std::cout << ",\"direct_bytes\":" << r.direct_bytes
                          << ",\"alignment_bytes\":" << r.alignment_bytes;
        }
        std::cout << "}\n";
    } catch (const std::exception& e) {
        std::cerr << "Transfer failed: " << e.what() << '\n';
        return 1;
    }
}
