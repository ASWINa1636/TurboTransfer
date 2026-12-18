// Experimental implementation. The V1 reference in transfer.cpp is frozen.
#include "probe.hpp"
#include "pipeline.hpp"

#include <algorithm>
#include <bit>
#include <chrono>
#include <memory>
#include <random>
#include <stdexcept>
#include <string>
#include <system_error>
#include <utility>

#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#include <winternl.h>
#else
#include <cerrno>
#include <aio.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <sys/sendfile.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif

namespace fs = std::filesystem;
namespace {

// No payload has been written when this exception permits a buffered restart.
struct ModeUnavailable { unsigned code; };
#ifdef _WIN32
using Handle = HANDLE;
const Handle invalid = INVALID_HANDLE_VALUE;
[[noreturn]] void fail(const char* operation) {
    throw std::system_error(static_cast<int>(GetLastError()), std::system_category(), operation);
}
Handle open_file(const fs::path& path, bool output, turbo::Strategy strategy) {
    bool async = strategy == turbo::Strategy::async;
    bool direct = strategy == turbo::Strategy::direct;
    auto file = CreateFileW(path.c_str(), output ? GENERIC_WRITE : GENERIC_READ,
                            output ? 0 : FILE_SHARE_READ, nullptr,
                            output ? CREATE_NEW : OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL | FILE_FLAG_SEQUENTIAL_SCAN |
                            (async ? FILE_FLAG_OVERLAPPED : 0) | (direct ? FILE_FLAG_NO_BUFFERING : 0), nullptr);
    if (file == invalid) {
        auto error = GetLastError();
        if ((async || direct) && (error == ERROR_NOT_SUPPORTED || error == ERROR_INVALID_FUNCTION ||
                                 error == ERROR_INVALID_PARAMETER)) throw ModeUnavailable{error};
        throw std::system_error(error, std::system_category(), output ? "Create staging file" : "Open source");
    }
    return file;
}
std::uintmax_t source_size(Handle file) {
    if (GetFileType(file) != FILE_TYPE_DISK) throw std::runtime_error("Expected a regular file");
    LARGE_INTEGER size;
    if (!GetFileSizeEx(file, &size)) fail("Get source size");
    return static_cast<std::uintmax_t>(size.QuadPart);
}
unsigned read_chunk(Handle file, char* data, unsigned capacity) {
    DWORD count;
    if (!ReadFile(file, data, capacity, &count, nullptr)) fail("Read source");
    return count;
}
unsigned write_some(Handle file, const char* data, unsigned size) {
    DWORD count;
    if (!WriteFile(file, data, size, &count, nullptr)) fail("Write destination");
    return count;
}
void flush(Handle file) {
    if (!FlushFileBuffers(file)) fail("Flush destination");
}
unsigned optional_error(DWORD error, const char* operation) {
    if (error == ERROR_NOT_SUPPORTED || error == ERROR_INVALID_FUNCTION ||
        error == ERROR_CALL_NOT_IMPLEMENTED || error == ERROR_NOT_SAME_DEVICE ||
        error == ERROR_INVALID_PARAMETER) return error;
    throw std::system_error(static_cast<int>(error), std::system_category(), operation);
}
unsigned reserve_space(Handle file, std::uintmax_t bytes) {
    FILE_ALLOCATION_INFO info{};
    info.AllocationSize.QuadPart = static_cast<LONGLONG>(bytes);
    if (SetFileInformationByHandle(file, FileAllocationInfo, &info, sizeof(info))) return 0;
    return optional_error(GetLastError(), "Reserve staging space");
}
constexpr unsigned unsuitable_alignment = ERROR_INVALID_PARAMETER;
unsigned direct_alignment(Handle file) {
    FILE_STORAGE_INFO storage{};
    FILE_ALIGNMENT_INFO device{};
    if (!GetFileInformationByHandleEx(file, FileStorageInfo, &storage, sizeof(storage)) ||
        !GetFileInformationByHandleEx(file, FileAlignmentInfo, &device, sizeof(device)))
        throw ModeUnavailable{optional_error(GetLastError(), "Query direct alignment")};
    if (!storage.LogicalBytesPerSector) throw ModeUnavailable{unsuitable_alignment};
    return std::max({storage.LogicalBytesPerSector, storage.PhysicalBytesPerSectorForPerformance,
                     device.AlignmentRequirement + 1});
}
void seek_to(Handle file, std::uintmax_t offset) {
    LARGE_INTEGER pos{};
    pos.QuadPart = static_cast<LONGLONG>(offset);
    if (!SetFilePointerEx(file, pos, nullptr, FILE_BEGIN)) fail("Seek for buffered fallback");
}
unsigned native_chunk(Handle input, Handle output, std::uintmax_t copied, unsigned count,
                      unsigned& fallback) {
    using CopyChunk = NTSTATUS (NTAPI*)(HANDLE, HANDLE, HANDLE, PIO_STATUS_BLOCK, ULONG,
                                        PLARGE_INTEGER, PLARGE_INTEGER, PULONG, PULONG, ULONG);
    static auto copy = reinterpret_cast<CopyChunk>(
        GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "NtCopyFileChunk"));
    if (!copy) {
        fallback = ERROR_CALL_NOT_IMPLEMENTED;
        return 0;
    }
    LARGE_INTEGER src{}, dst{};
    src.QuadPart = dst.QuadPart = static_cast<LONGLONG>(copied);
    IO_STATUS_BLOCK io{};
    auto status = copy(input, output, nullptr, &io, count, &src, &dst, nullptr, nullptr, 0);
    if (status == 0x103L) { // STATUS_PENDING. Both handles are synchronous and exclusively owned here.
        if (WaitForSingleObject(output, INFINITE) != WAIT_OBJECT_0) fail("Wait for native copy");
        status = io.Status;
    }
    if (status < 0) {
        fallback = optional_error(RtlNtStatusToDosError(status), "NtCopyFileChunk");
        return 0;
    }
    if (io.Information > count) throw std::runtime_error("Invalid native copy count");
    return static_cast<unsigned>(io.Information);
}
bool close_file(Handle file) { return CloseHandle(file) != 0; }
void publish(const fs::path& temp, const fs::path& destination) {
    if (!MoveFileExW(temp.c_str(), destination.c_str(), MOVEFILE_WRITE_THROUGH))
        fail("Publish destination without replacement");
}
#else
using Handle = int;
constexpr Handle invalid = -1;
[[noreturn]] void fail(const char* operation) {
    throw std::system_error(errno, std::generic_category(), operation);
}
Handle open_file(const fs::path& path, bool output, turbo::Strategy strategy) {
    int flags = output ? O_WRONLY | O_CREAT | O_EXCL : O_RDONLY | O_NONBLOCK;
    bool direct = strategy == turbo::Strategy::direct;
    auto file = ::open(path.c_str(), flags | O_CLOEXEC | (direct ? O_DIRECT : 0), 0600);
    if (file == invalid && direct && (errno == EINVAL || errno == EOPNOTSUPP))
        throw ModeUnavailable{static_cast<unsigned>(errno)};
    if (file == invalid) fail(output ? "Create staging file" : "Open source");
    return file;
}
std::uintmax_t source_size(Handle file) {
    struct stat info{};
    if (::fstat(file, &info) < 0) fail("Inspect source");
    if (!S_ISREG(info.st_mode)) throw std::runtime_error("Expected a regular file");
    return static_cast<std::uintmax_t>(info.st_size);
}
unsigned read_chunk(Handle file, char* data, unsigned capacity) {
    ssize_t n;
    do { n = ::read(file, data, capacity); } while (n < 0 && errno == EINTR);
    if (n < 0) fail("Read source");
    return static_cast<unsigned>(n);
}
unsigned write_some(Handle file, const char* data, unsigned size) {
    ssize_t n;
    do { n = ::write(file, data, size); } while (n < 0 && errno == EINTR);
    if (n < 0) fail("Write destination");
    return static_cast<unsigned>(n);
}
void flush(Handle file) {
    int rc;
    do { rc = ::fsync(file); } while (rc < 0 && errno == EINTR);
    if (rc < 0) fail("Flush destination");
}
unsigned optional_error(int error, const char* operation) {
    if (error == ENOSYS || error == EOPNOTSUPP || error == EINVAL || error == EXDEV) return error;
    throw std::system_error(error, std::generic_category(), operation);
}
unsigned reserve_space(Handle file, std::uintmax_t bytes) {
    int rc;
    do { rc = ::fallocate(file, FALLOC_FL_KEEP_SIZE, 0, static_cast<off_t>(bytes)); }
    while (rc < 0 && errno == EINTR);
    return rc == 0 ? 0 : optional_error(errno, "Reserve staging space");
}
constexpr unsigned unsuitable_alignment = EINVAL;
unsigned direct_alignment(Handle file) {
#ifdef STATX_DIOALIGN
    struct statx info{};
    if (::statx(file, "", AT_EMPTY_PATH, STATX_DIOALIGN, &info) < 0)
        throw ModeUnavailable{optional_error(errno, "Query direct alignment")};
    if ((info.stx_mask & STATX_DIOALIGN) && info.stx_dio_mem_align && info.stx_dio_offset_align)
        return std::max(info.stx_dio_mem_align, info.stx_dio_offset_align);
#endif
    throw ModeUnavailable{EOPNOTSUPP};
}
void seek_to(Handle file, std::uintmax_t offset) {
    if (::lseek(file, static_cast<off_t>(offset), SEEK_SET) < 0) fail("Seek for buffered fallback");
}
unsigned native_chunk(Handle input, Handle output, std::uintmax_t, unsigned count,
                      unsigned& fallback) {
    ssize_t n;
    do { n = ::sendfile(output, input, nullptr, count); } while (n < 0 && errno == EINTR);
    if (n >= 0) return static_cast<unsigned>(n);
    fallback = optional_error(errno, "sendfile");
    return 0;
}
bool close_file(Handle file) { return ::close(file) == 0; }
void publish(const fs::path& temp, const fs::path& destination) {
#ifdef SYS_renameat2
    if (::syscall(SYS_renameat2, AT_FDCWD, temp.c_str(), AT_FDCWD, destination.c_str(),
                  RENAME_NOREPLACE) == 0) return;
    if (errno != ENOSYS && errno != EINVAL && errno != EOPNOTSUPP)
        fail("Publish destination without replacement");
#endif
    if (::link(temp.c_str(), destination.c_str()) < 0) fail("Link destination without replacement");
    if (::unlink(temp.c_str()) < 0) fail("Destination published, removing staging link");
}
#endif

struct File {
    Handle handle;
    File(const fs::path& path, bool output, turbo::Strategy strategy = turbo::Strategy::buffered)
        : handle(open_file(path, output, strategy)) {}
    File(const File&) = delete;
    File& operator=(const File&) = delete;
    ~File() { if (handle != invalid) close_file(handle); }
    void close_checked() {
        if (!close_file(std::exchange(handle, invalid))) fail("Close destination");
    }
};
using Clock = std::chrono::steady_clock;
std::uint64_t elapsed_ns(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
}

void check_cancelled(turbo::Cancelled cancelled) {
    if (cancelled && cancelled())
        throw std::system_error(std::make_error_code(std::errc::operation_canceled), "Copy cancelled");
}

unsigned rejected_async(unsigned error, std::uintmax_t position) {
    auto code = optional_error(error, "Submit asynchronous write");
    if (!position) throw ModeUnavailable{code};
    throw std::system_error(code, std::system_category(), "Asynchronous write after partial copy");
}

template<bool Timed>
unsigned write_async(Handle output, const char* data, unsigned size, std::uintmax_t position,
                     turbo::ProbeResult& stats) {
    Clock::time_point wait_start;
#ifdef _WIN32
    OVERLAPPED request{};
    request.Offset = static_cast<DWORD>(position);
    request.OffsetHigh = static_cast<DWORD>(position >> 32);
    // The handle is private and only one operation can be pending.
    if (!WriteFile(output, data, size, nullptr, &request)) {
        auto error = GetLastError();
        if (error != ERROR_IO_PENDING) return rejected_async(error, position);
    }
    if constexpr (Timed) wait_start = Clock::now();
    DWORD count;
    if (!GetOverlappedResult(output, &request, &count, TRUE)) fail("Complete asynchronous write");
#else
    aiocb request{};
    request.aio_fildes = output;
    request.aio_buf = const_cast<char*>(data);
    request.aio_nbytes = size;
    request.aio_offset = static_cast<off_t>(position);
    request.aio_sigevent.sigev_notify = SIGEV_NONE;
    if (::aio_write(&request) < 0) return rejected_async(errno, position);
    const aiocb* pending = &request;
    if constexpr (Timed) wait_start = Clock::now();
    int status;
    while ((status = ::aio_error(&request)) == EINPROGRESS) {
        // Signals can interrupt the wait. Always reap before reusing the buffer.
        ::aio_suspend(&pending, 1, nullptr);
    }
    auto count = ::aio_return(&request);
    if (status != 0) {
        if (count < 0 && !position && (status == ENOSYS || status == EOPNOTSUPP))
            throw ModeUnavailable{static_cast<unsigned>(status)};
        throw std::system_error(status, std::generic_category(), "Complete asynchronous write");
    }
    if (count < 0) fail("Collect asynchronous write");
#endif
    if (static_cast<std::uint64_t>(count) > size) throw std::runtime_error("Invalid write completion size");
    if constexpr (Timed) {
        stats.completion_wait_ns += elapsed_ns(wait_start);
        stats.peak_outstanding_bytes = std::max<std::uint64_t>(stats.peak_outstanding_bytes, size);
        ++stats.async_completions;
    }
    return static_cast<unsigned>(count);
}

template<bool Timed, class Operation>
unsigned io_call(turbo::Latency& latency, Operation operation) {
    if constexpr (!Timed) {
        return operation();
    } else {
        auto start = Clock::now();
        auto count = operation();
        auto duration = elapsed_ns(start);
        if (count) { // Exclude the EOF probe from payload-call latency.
            ++latency.calls;
            latency.total_ns += duration;
            latency.max_ns = std::max(latency.max_ns, duration);
        }
        return count;
    }
}

template<bool Timed>
std::uintmax_t copy_buffered(Handle input, Handle output, unsigned capacity, std::uintmax_t copied,
                            std::uintmax_t expected, turbo::ProbeResult& stats, turbo::Strategy strategy,
                            turbo::Cancelled cancelled) {
    auto read = [&](char* buffer) {
        check_cancelled(cancelled);
        return io_call<Timed>(stats.reads, [&] { return read_chunk(input, buffer, capacity); });
    };
    auto write = [&](const char* buffer, unsigned count) {
        if (count > expected - copied) throw std::runtime_error("Source grew during transfer");
        for (unsigned offset = 0; offset < count;) {
            check_cancelled(cancelled);
            auto written = io_call<Timed>(stats.writes, [&] {
                if (strategy == turbo::Strategy::async)
                    return write_async<Timed>(output, buffer + offset, count - offset, copied + offset, stats);
                return write_some(output, buffer + offset, count - offset);
            });
            if (!written) throw std::runtime_error("Destination write made no progress");
            offset += written;
        }
        copied += count;
    };
    if (strategy == turbo::Strategy::pipeline) {
        turbo::detail::pipeline<Timed>(capacity, read, write, stats.reader_wait_ns, stats.writer_wait_ns);
    } else if (strategy == turbo::Strategy::direct) {
        auto alignment = direct_alignment(output);
        if (!std::has_single_bit(alignment) || capacity % alignment || expected % alignment)
            throw ModeUnavailable{unsuitable_alignment};
        stats.alignment_bytes = alignment;
        auto align = std::align_val_t(std::max<std::size_t>(alignment, alignof(std::max_align_t)));
        auto release = [align](char* p) { ::operator delete(p, align); };
        std::unique_ptr<char, decltype(release)> buffer(
            static_cast<char*>(::operator new(capacity, align)), release);
        while (copied < expected) {
            unsigned target = static_cast<unsigned>(std::min<std::uintmax_t>(capacity, expected - copied));
            for (unsigned used = 0; used < target;) {
                auto n = io_call<Timed>(stats.reads, [&] {
                    return read_chunk(input, buffer.get() + used, target - used);
                });
                if (!n) throw std::runtime_error("Source shrank during direct copy");
                used += n;
            }
            write(buffer.get(), target);
            stats.direct_bytes += target;
        }
        // Direct I/O requires an aligned request and offset even at EOF.
        if (read_chunk(input, buffer.get(), static_cast<unsigned>(alignment)))
            throw std::runtime_error("Source grew during direct copy");
    } else {
        auto buffer = std::make_unique_for_overwrite<char[]>(capacity);
        while (auto count = read(buffer.get())) write(buffer.get(), count);
    }
    return copied;
}

template<bool Timed>
turbo::ProbeResult copy_sequential(const fs::path& source, const fs::path& destination, unsigned capacity,
                                   turbo::Strategy strategy, turbo::Cancelled cancelled) {
    turbo::ProbeResult stats{};
    File input(source, false);
    auto expected = source_size(input.handle);
    // Fast rejection. The publish operation enforces exclusivity even after a race.
    if (fs::exists(fs::symlink_status(destination)))
        throw fs::filesystem_error("Destination already exists", destination,
                                   std::make_error_code(std::errc::file_exists));
    std::random_device random;
    auto temp = destination.parent_path() / (".turbotransfer-" + std::to_string(random()) +
                                             "-" + std::to_string(random()) + ".part");
    File output(temp, true, strategy);
    std::uintmax_t copied = 0;
    try {
        if (strategy == turbo::Strategy::preallocate && expected) {
            auto start = Clock::now();
            stats.fallback_code = reserve_space(output.handle, expected);
            stats.preallocated = !stats.fallback_code;
            if constexpr (Timed) stats.allocation_ns = elapsed_ns(start);
        }
        if (strategy == turbo::Strategy::kernel) {
            auto start = Clock::now();
            while (copied < expected) {
                auto length = static_cast<unsigned>(std::min<std::uintmax_t>(capacity, expected - copied));
                auto n = native_chunk(input.handle, output.handle, copied, length, stats.fallback_code);
                ++stats.native_calls;
                if (stats.fallback_code) {
                    seek_to(input.handle, copied);
                    seek_to(output.handle, copied);
                    break;
                }
                if (!n) throw std::runtime_error("Unexpected EOF during native copy");
                copied += n;
            }
            stats.native_bytes = copied;
            if constexpr (Timed) stats.native_ns = elapsed_ns(start);
            if (source_size(input.handle) != expected) throw std::runtime_error("Source size changed");
            if (!stats.fallback_code) {
                // An apparent length of zero can describe a readable pseudo-file.
                // Explicit native offsets also need not advance the source file pointer.
                seek_to(input.handle, copied);
                char extra;
                if (read_chunk(input.handle, &extra, 1)) throw std::runtime_error("Source exceeds reported size");
            }
        }
        if (strategy != turbo::Strategy::kernel || stats.fallback_code) {
            copied = copy_buffered<Timed>(input.handle, output.handle, capacity, copied, expected, stats,
                                          strategy, cancelled);
        }
        if (copied != expected) throw std::runtime_error("Source shrank during transfer");
        check_cancelled(cancelled);
        if constexpr (Timed) {
            auto start = Clock::now();
            flush(output.handle);
            stats.flush_ns = elapsed_ns(start);
        } else {
            flush(output.handle);
        }
        output.close_checked();
        check_cancelled(cancelled);
        publish(temp, destination);
    } catch (...) {
        if (output.handle != invalid) close_file(std::exchange(output.handle, invalid));
        std::error_code ignored;
        fs::remove(temp, ignored);
        throw;
    }
    stats.bytes = copied;
    return stats;
}
}

turbo::ProbeResult turbo::probe(const fs::path& source, const fs::path& destination,
                               unsigned chunk_kib, bool timed, Strategy strategy, Cancelled cancelled) {
    if (!chunk_kib || chunk_kib > 65536) throw std::invalid_argument("Chunk must be 1..65536 KiB");
    unsigned capacity = chunk_kib * 1024;
    auto copy = timed ? copy_sequential<true> : copy_sequential<false>;
    try {
        return copy(source, destination, capacity, strategy, cancelled);
    } catch (const ModeUnavailable& unavailable) {
        check_cancelled(cancelled);
        auto result = copy(source, destination, capacity, Strategy::buffered, cancelled);
        result.fallback_code = unavailable.code;
        return result;
    }
}
