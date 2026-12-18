#pragma once

#include <array>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <exception>
#include <memory>
#include <mutex>
#include <thread>

namespace turbo::detail {
// Both stages visit slots in the same order. A slot stays full until its write completes.
template<bool Timed, class Read, class Write>
void pipeline(unsigned capacity, Read read, Write write,
              std::uint64_t& reader_wait, std::uint64_t& writer_wait) {
    struct Slot {
        std::unique_ptr<char[]> data;
        unsigned count{};
    };
    std::array<Slot, 2> slots;
    for (auto& slot : slots) slot.data = std::make_unique_for_overwrite<char[]>(capacity);
    std::mutex mutex;
    std::condition_variable changed;
    bool stopped = false, eof = false;
    std::exception_ptr error;
    auto wait = [&](auto& lock, auto predicate, auto& ns) {
        if (predicate()) return;
        if constexpr (Timed) {
            auto start = std::chrono::steady_clock::now();
            changed.wait(lock, predicate);
            ns += std::chrono::duration_cast<std::chrono::nanoseconds>(
                      std::chrono::steady_clock::now() - start).count();
        } else {
            changed.wait(lock, predicate);
        }
    };
    std::jthread reader([&] {
        try {
            for (unsigned index = 0;; index ^= 1) {
                auto& slot = slots[index];
                std::unique_lock lock(mutex);
                wait(lock, [&] { return stopped || slot.count == 0; }, reader_wait);
                if (stopped) return;
                lock.unlock();
                unsigned count = read(slot.data.get());
                lock.lock();
                slot.count = count;
                eof = count == 0;
                lock.unlock();
                changed.notify_one();
                if (!count) return;
            }
        } catch (...) {
            std::lock_guard lock(mutex);
            error = std::current_exception();
            changed.notify_one();
        }
    });
    try {
        for (unsigned index = 0;; index ^= 1) {
            auto& slot = slots[index];
            std::unique_lock lock(mutex);
            wait(lock, [&] { return slot.count || eof || error; }, writer_wait);
            if (error) std::rethrow_exception(error);
            if (!slot.count) break;
            unsigned count = slot.count;
            lock.unlock();
            write(slot.data.get(), count);
            lock.lock();
            slot.count = 0;
            lock.unlock();
            changed.notify_one();
        }
    } catch (...) {
        std::lock_guard lock(mutex);
        stopped = true;
        changed.notify_one();
        throw;
    }
} // reader joins before the two buffers or synchronization objects are destroyed
}
