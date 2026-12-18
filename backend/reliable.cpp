// Reliability layer: mirrors V1's staging/flush/publication semantics while
// adding bounded cancellation, progress, exact post-publication comparison,
// versioned resumable checkpoints and bounded transient retries. V1 in
// transfer.cpp stays frozen and is not called here.
#include "reliable.hpp"
#include "pipeline.hpp"

#include <algorithm>
#include <bit>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cstring>
#include <fstream>
#include <iterator>
#include <map>
#include <memory>
#include <mutex>
#include <random>
#include <system_error>
#include <utility>
#include <vector>

#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winternl.h>
#else
#include <aio.h>
#include <fcntl.h>
#include <linux/falloc.h>
#include <sys/file.h>
#include <sys/sendfile.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif

namespace fs = std::filesystem;
using turbo::CopyCancelled;
using turbo::Strategy;

namespace {
constexpr unsigned chunk = 4 * 1024 * 1024;
constexpr std::uint64_t checkpoint_version = 1;
constexpr std::uint64_t checkpoint_limit = 64 * 1024;
constexpr std::uint64_t prefix_buffer = 1 * 1024 * 1024;
constexpr const char* staging_prefix = ".turbotransfer-";

std::string utf8_of(const fs::path& path) {
#ifdef _WIN32
    const auto& wide = path.native();
    if (wide.empty()) return {};
    int size = WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()),
                                   nullptr, 0, nullptr, nullptr);
    if (size <= 0) return {};
    std::string output(static_cast<std::size_t>(size), '\0');
    WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()),
                        output.data(), size, nullptr, nullptr);
    return output;
#else
    return path.string();
#endif
}

fs::path normalized(const fs::path& path) {
    std::error_code error;
    auto absolute = fs::absolute(path, error);
    if (error) absolute = path;
    auto canonical = fs::weakly_canonical(absolute, error);
    return error ? absolute.lexically_normal() : canonical;
}

std::uint64_t hash_update(std::uint64_t hash, const char* data, std::size_t size) {
    constexpr std::uint64_t prime = 1099511628211ULL;
    for (std::size_t index = 0; index < size; ++index) {
        hash ^= static_cast<unsigned char>(data[index]);
        hash *= prime;
    }
    return hash;
}

std::string hex64(std::uint64_t value) {
    constexpr char digits[] = "0123456789abcdef";
    std::string text(16, '0');
    for (int index = 15; index >= 0; --index) {
        text[static_cast<std::size_t>(index)] = digits[value & 0xf];
        value >>= 4;
    }
    return text;
}

bool parse_u64(const std::string& text, std::uint64_t& value, int base = 10) {
    if (text.empty()) return false;
    auto result = std::from_chars(text.data(), text.data() + text.size(), value, base);
    return result.ec == std::errc{} && result.ptr == text.data() + text.size();
}

std::uint64_t hash_text(const std::string& text) {
    constexpr std::uint64_t offset = 1469598103934665603ULL;
    return hash_update(offset, text.data(), text.size());
}

#ifdef _WIN32
using Handle = HANDLE;
const Handle invalid = INVALID_HANDLE_VALUE;

bool transient(int code) {
    return code == ERROR_LOCK_VIOLATION || code == ERROR_NOT_ENOUGH_MEMORY ||
           code == ERROR_NOT_ENOUGH_QUOTA || code == ERROR_RETRY;
}
[[noreturn]] void fail_code(int code, const char* operation) {
    throw std::system_error(code, std::system_category(), operation);
}
[[noreturn]] void fail(const char* operation) { fail_code(GetLastError(), operation); }

enum class OpenMode { read_source, read_shared, write_new, read_write };
struct OpenFlags {
    bool async{};
    bool direct{};
};
// The platform cannot honour a requested strategy. No payload bytes have been
// written when this is thrown from a preflight/open operation.
struct ModeUnavailable {
    unsigned code{};
};

Handle open_file(const fs::path& path, OpenMode mode, unsigned retries, OpenFlags flags = {}) {
    DWORD access = mode == OpenMode::read_source || mode == OpenMode::read_shared
                       ? GENERIC_READ
                       : GENERIC_WRITE;
    if (mode == OpenMode::read_write) access |= GENERIC_READ;
    DWORD disposition = mode == OpenMode::write_new ? CREATE_NEW : OPEN_EXISTING;
    DWORD share = mode == OpenMode::read_shared ? FILE_SHARE_READ | FILE_SHARE_WRITE
                                                : FILE_SHARE_READ;
    DWORD base_attr = (mode == OpenMode::write_new) ? FILE_ATTRIBUTE_HIDDEN : FILE_ATTRIBUTE_NORMAL;
    auto attributes = base_attr | FILE_FLAG_SEQUENTIAL_SCAN |
                      (flags.async ? FILE_FLAG_OVERLAPPED : 0) |
                      (flags.direct ? FILE_FLAG_NO_BUFFERING : 0);
    for (unsigned attempt = 0;; ++attempt) {
        auto file = CreateFileW(path.c_str(), access, share, nullptr, disposition, attributes,
                                nullptr);
        if (file != invalid) return file;
        auto code = static_cast<int>(GetLastError());
        if ((flags.async || flags.direct) &&
            (code == ERROR_NOT_SUPPORTED || code == ERROR_INVALID_FUNCTION ||
             code == ERROR_CALL_NOT_IMPLEMENTED || code == ERROR_INVALID_PARAMETER))
            throw ModeUnavailable{static_cast<unsigned>(code)};
        if (attempt >= retries || !transient(code))
            fail_code(code, mode == OpenMode::write_new ? "Create staging file"
                                                        : mode == OpenMode::read_source
                                                              ? "Open source"
                                                              : "Open staging file");
    }
}
unsigned read_some(Handle file, char* data, unsigned size, unsigned retries) {
    for (unsigned attempt = 0;; ++attempt) {
        DWORD count = 0;
        if (ReadFile(file, data, size, &count, nullptr)) return count;
        auto code = static_cast<int>(GetLastError());
        if (attempt >= retries || !transient(code)) fail_code(code, "Read source");
    }
}
unsigned write_some(Handle file, const char* data, unsigned size, unsigned retries) {
    for (unsigned attempt = 0;; ++attempt) {
        DWORD count = 0;
        if (WriteFile(file, data, size, &count, nullptr)) return count;
        auto code = static_cast<int>(GetLastError());
        if (attempt >= retries || !transient(code)) fail_code(code, "Write destination");
    }
}
void flush(Handle file, unsigned retries) {
    for (unsigned attempt = 0;; ++attempt) {
        if (FlushFileBuffers(file)) return;
        auto code = static_cast<int>(GetLastError());
        if (attempt >= retries || !transient(code)) fail_code(code, "Flush destination");
    }
}
bool close_file(Handle file) { return CloseHandle(file) != 0; }
void seek_to(Handle file, std::uint64_t offset) {
    LARGE_INTEGER position{};
    position.QuadPart = static_cast<LONGLONG>(offset);
    if (!SetFilePointerEx(file, position, nullptr, FILE_BEGIN)) fail("Seek staging file");
}
void truncate_at(Handle file, std::uint64_t offset) {
    seek_to(file, offset);
    if (!SetEndOfFile(file)) fail("Truncate staging file");
}
unsigned optional_mode_error(DWORD code, const char* operation) {
    if (code == ERROR_NOT_SUPPORTED || code == ERROR_INVALID_FUNCTION ||
        code == ERROR_CALL_NOT_IMPLEMENTED || code == ERROR_INVALID_PARAMETER ||
        code == ERROR_NOT_SAME_DEVICE)
        return static_cast<unsigned>(code);
    throw std::system_error(static_cast<int>(code), std::system_category(), operation);
}
unsigned reserve_space(Handle file, std::uintmax_t bytes) {
    FILE_ALLOCATION_INFO info{};
    info.AllocationSize.QuadPart = static_cast<LONGLONG>(bytes);
    if (SetFileInformationByHandle(file, FileAllocationInfo, &info, sizeof(info))) return 0;
    return optional_mode_error(GetLastError(), "Reserve staging space");
}
constexpr unsigned unsuitable_alignment = ERROR_INVALID_PARAMETER;
unsigned direct_alignment(Handle file) {
    FILE_STORAGE_INFO storage{};
    FILE_ALIGNMENT_INFO device{};
    if (!GetFileInformationByHandleEx(file, FileStorageInfo, &storage, sizeof(storage)) ||
        !GetFileInformationByHandleEx(file, FileAlignmentInfo, &device, sizeof(device)))
        throw ModeUnavailable{optional_mode_error(GetLastError(), "Query direct alignment")};
    if (!storage.LogicalBytesPerSector)
        throw ModeUnavailable{unsuitable_alignment};
    return std::max({storage.LogicalBytesPerSector, storage.PhysicalBytesPerSectorForPerformance,
                     device.AlignmentRequirement + 1});
}
void native_chunk(Handle input, Handle output, std::uint64_t offset, unsigned count,
                  unsigned& copied, unsigned& unavailable) {
    using CopyChunk = NTSTATUS(NTAPI*)(HANDLE, HANDLE, HANDLE, PIO_STATUS_BLOCK, ULONG,
                                       PLARGE_INTEGER, PLARGE_INTEGER, PULONG, PULONG, ULONG);
    static auto copy = reinterpret_cast<CopyChunk>(
        GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "NtCopyFileChunk"));
    if (!copy) {
        unavailable = ERROR_CALL_NOT_IMPLEMENTED;
        copied = 0;
        return;
    }
    LARGE_INTEGER source{}, destination{};
    source.QuadPart = destination.QuadPart = static_cast<LONGLONG>(offset);
    IO_STATUS_BLOCK io{};
    auto status = copy(input, output, nullptr, &io, count, &source, &destination, nullptr, nullptr, 0);
    if (status == 0x103L) {  // STATUS_PENDING; both handles are synchronous and private.
        if (WaitForSingleObject(output, INFINITE) != WAIT_OBJECT_0)
            fail("Wait for native copy");
        status = io.Status;
    }
    if (status < 0) {
        using StatusToDos = ULONG(WINAPI*)(NTSTATUS);
        static auto convert = reinterpret_cast<StatusToDos>(
            GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "RtlNtStatusToDosError"));
        auto error = convert ? convert(status) : ERROR_INVALID_FUNCTION;
        unavailable = optional_mode_error(error, "NtCopyFileChunk");
        copied = 0;
        return;
    }
    if (io.Information > count) throw std::runtime_error("Invalid native copy count");
    copied = static_cast<unsigned>(io.Information);
}
unsigned write_async(Handle file, const char* data, unsigned size, std::uint64_t position,
                     std::uint64_t written_so_far) {
    OVERLAPPED request{};
    request.Offset = static_cast<DWORD>(position);
    request.OffsetHigh = static_cast<DWORD>(position >> 32);
    if (!WriteFile(file, data, size, nullptr, &request)) {
        auto error = GetLastError();
        if (error != ERROR_IO_PENDING) {
            if (!written_so_far)
                throw ModeUnavailable{optional_mode_error(error, "Submit asynchronous write")};
            throw std::system_error(static_cast<int>(error), std::system_category(),
                                    "Submit asynchronous write");
        }
    }
    DWORD count = 0;
    if (!GetOverlappedResult(file, &request, &count, TRUE)) {
        auto error = GetLastError();
        if (!written_so_far)
            throw ModeUnavailable{optional_mode_error(error, "Complete asynchronous write")};
        throw std::system_error(static_cast<int>(error), std::system_category(),
                                "Complete asynchronous write");
    }
    if (count > size) throw std::runtime_error("Invalid asynchronous write completion");
    return count;
}
std::uintmax_t source_size(Handle file) {
    LARGE_INTEGER size{};
    if (!GetFileSizeEx(file, &size)) fail("Inspect source size");
    return static_cast<std::uintmax_t>(size.QuadPart);
}
void clear_hidden(const fs::path& path) {
    auto attrs = GetFileAttributesW(path.c_str());
    if (attrs == INVALID_FILE_ATTRIBUTES) fail("Inspect staging attributes before publication");
    if (attrs & FILE_ATTRIBUTE_HIDDEN) {
        DWORD updated = attrs & ~static_cast<DWORD>(FILE_ATTRIBUTE_HIDDEN);
        if (updated == 0) updated = FILE_ATTRIBUTE_NORMAL;
        if (!SetFileAttributesW(path.c_str(), updated))
            fail("Clear staging hidden attribute before publication");
    }
}
void publish(const fs::path& temp, const fs::path& destination) {
    clear_hidden(temp);
    if (!MoveFileExW(temp.c_str(), destination.c_str(), MOVEFILE_WRITE_THROUGH))
        fail("Publish destination without replacement");
}
void replace_file(const fs::path& from, const fs::path& to) {
    if (!MoveFileExW(from.c_str(), to.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
        fail("Replace checkpoint");
}
void flush_directory(const fs::path&) {
    // MOVEFILE_WRITE_THROUGH covers publication; directory handles are not opened
    // here to keep the normal path privilege-free.
}

struct Identity {
    std::string canonical;
    std::uintmax_t size{};
    std::uint64_t mtime{};
    std::uint64_t file_id{};
    std::uint64_t volume{};
};

Identity identity_of(Handle file, const fs::path& path, bool need_canonical = true) {
    BY_HANDLE_FILE_INFORMATION info{};
    if (!GetFileInformationByHandle(file, &info)) fail("Inspect source");
    if (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)
        throw std::runtime_error("Expected a regular file");
    Identity identity;
    if (need_canonical) identity.canonical = utf8_of(normalized(path));
    identity.size = (static_cast<std::uintmax_t>(info.nFileSizeHigh) << 32U) | info.nFileSizeLow;
    identity.mtime = (static_cast<std::uint64_t>(info.ftLastWriteTime.dwHighDateTime) << 32U) |
                     info.ftLastWriteTime.dwLowDateTime;
    identity.file_id = (static_cast<std::uint64_t>(info.nFileIndexHigh) << 32U) |
                       info.nFileIndexLow;
    identity.volume = info.dwVolumeSerialNumber;
    return identity;
}

std::uint64_t device_of(const fs::path& path, bool directory) {
    auto file = CreateFileW(path.c_str(), FILE_READ_ATTRIBUTES,
                            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                            OPEN_EXISTING, directory ? FILE_FLAG_BACKUP_SEMANTICS : 0, nullptr);
    if (file == invalid) fail("Inspect destination volume");
    BY_HANDLE_FILE_INFORMATION info{};
    auto ok = GetFileInformationByHandle(file, &info);
    CloseHandle(file);
    if (!ok) fail("Inspect destination volume");
    return info.dwVolumeSerialNumber;
}
#else
using Handle = int;
constexpr Handle invalid = -1;

bool transient(int code) {
    return code == EAGAIN || code == EWOULDBLOCK || code == ENOMEM || code == EBUSY ||
           code == EINTR;
}
[[noreturn]] void fail_code(int code, const char* operation) {
    throw std::system_error(code, std::generic_category(), operation);
}
[[noreturn]] void fail(const char* operation) { fail_code(errno, operation); }

enum class OpenMode { read_source, read_shared, write_new, read_write };
struct OpenFlags {
    bool async{};
    bool direct{};
};
struct ModeUnavailable {
    unsigned code{};
};

Handle open_file(const fs::path& path, OpenMode mode, unsigned retries, OpenFlags flags = {}) {
    int base = mode == OpenMode::write_new   ? O_WRONLY | O_CREAT | O_EXCL
               : mode == OpenMode::read_write ? O_RDWR
                                              : O_RDONLY | O_NONBLOCK;
    for (unsigned attempt = 0;; ++attempt) {
        auto file = ::open(path.c_str(), base | O_CLOEXEC | (flags.direct ? O_DIRECT : 0), 0600);
        if (file != invalid) return file;
        auto code = errno;
        if (flags.direct && (code == EINVAL || code == EOPNOTSUPP || code == ENOTSUP))
            throw ModeUnavailable{static_cast<unsigned>(code)};
        if (attempt >= retries || !transient(code))
            fail_code(code, mode == OpenMode::write_new ? "Create staging file"
                                                        : mode == OpenMode::read_source
                                                              ? "Open source"
                                                              : "Open staging file");
    }
}
unsigned read_some(Handle file, char* data, unsigned size, unsigned retries) {
    for (unsigned attempt = 0;; ++attempt) {
        auto count = ::read(file, data, size);
        if (count >= 0) return static_cast<unsigned>(count);
        auto code = errno;
        if (attempt >= retries || !transient(code)) fail_code(code, "Read source");
    }
}
unsigned write_some(Handle file, const char* data, unsigned size, unsigned retries) {
    for (unsigned attempt = 0;; ++attempt) {
        auto count = ::write(file, data, size);
        if (count >= 0) return static_cast<unsigned>(count);
        auto code = errno;
        if (attempt >= retries || !transient(code)) fail_code(code, "Write destination");
    }
}
void flush(Handle file, unsigned retries) {
    for (unsigned attempt = 0;; ++attempt) {
        if (::fsync(file) == 0) return;
        auto code = errno;
        if (attempt >= retries || !transient(code)) fail_code(code, "Flush destination");
    }
}
bool close_file(Handle file) { return ::close(file) == 0; }
void seek_to(Handle file, std::uint64_t offset) {
    if (::lseek(file, static_cast<off_t>(offset), SEEK_SET) < 0) fail("Seek staging file");
}
void truncate_at(Handle file, std::uint64_t offset) {
    if (::ftruncate(file, static_cast<off_t>(offset)) < 0) fail("Truncate staging file");
    seek_to(file, offset);
}
unsigned optional_mode_error(int error, const char* operation) {
    if (error == ENOSYS || error == EOPNOTSUPP || error == ENOTSUP || error == EINVAL ||
        error == EXDEV)
        return static_cast<unsigned>(error);
    throw std::system_error(error, std::generic_category(), operation);
}
unsigned reserve_space(Handle file, std::uintmax_t bytes) {
    int rc;
    do { rc = ::fallocate(file, FALLOC_FL_KEEP_SIZE, 0, static_cast<off_t>(bytes)); }
    while (rc < 0 && errno == EINTR);
    return rc == 0 ? 0 : optional_mode_error(errno, "Reserve staging space");
}
constexpr unsigned unsuitable_alignment = EINVAL;
unsigned direct_alignment(Handle file) {
#ifdef STATX_DIOALIGN
    struct statx info{};
    if (::statx(file, "", AT_EMPTY_PATH, STATX_DIOALIGN, &info) < 0)
        throw ModeUnavailable{optional_mode_error(errno, "Query direct alignment")};
    if ((info.stx_mask & STATX_DIOALIGN) && info.stx_dio_mem_align && info.stx_dio_offset_align)
        return std::max(info.stx_dio_mem_align, info.stx_dio_offset_align);
#endif
    throw ModeUnavailable{EOPNOTSUPP};
}
void native_chunk(Handle input, Handle output, std::uint64_t, unsigned count, unsigned& copied,
                  unsigned& unavailable) {
    ssize_t n;
    do { n = ::sendfile(output, input, nullptr, count); } while (n < 0 && errno == EINTR);
    if (n >= 0) {
        copied = static_cast<unsigned>(n);
        return;
    }
    unavailable = optional_mode_error(errno, "sendfile");
    copied = 0;
}
unsigned write_async(Handle file, const char* data, unsigned size, std::uint64_t position,
                     std::uint64_t written_so_far) {
    aiocb request{};
    request.aio_fildes = file;
    request.aio_buf = const_cast<char*>(data);
    request.aio_nbytes = size;
    request.aio_offset = static_cast<off_t>(position);
    request.aio_sigevent.sigev_notify = SIGEV_NONE;
    if (::aio_write(&request) < 0) {
        auto error = errno;
        if (!written_so_far)
            throw ModeUnavailable{optional_mode_error(error, "Submit asynchronous write")};
        throw std::system_error(error, std::generic_category(), "Submit asynchronous write");
    }
    const aiocb* pending = &request;
    int status;
    while ((status = ::aio_error(&request)) == EINPROGRESS)
        ::aio_suspend(&pending, 1, nullptr);
    auto count = ::aio_return(&request);
    if (status != 0) {
        if (!written_so_far)
            throw ModeUnavailable{optional_mode_error(status, "Complete asynchronous write")};
        throw std::system_error(status, std::generic_category(), "Complete asynchronous write");
    }
    if (count < 0) fail("Collect asynchronous write");
    if (static_cast<std::uint64_t>(count) > size)
        throw std::runtime_error("Invalid asynchronous write completion");
    return static_cast<unsigned>(count);
}
std::uintmax_t source_size(Handle file) {
    struct stat info{};
    if (::fstat(file, &info) < 0) fail("Inspect source size");
    return static_cast<std::uintmax_t>(info.st_size);
}
#ifndef RENAME_NOREPLACE
#define RENAME_NOREPLACE (1 << 0)
#endif
void publish(const fs::path& temp, const fs::path& destination) {
#ifdef SYS_renameat2
    if (::syscall(SYS_renameat2, AT_FDCWD, temp.c_str(), AT_FDCWD, destination.c_str(),
                  RENAME_NOREPLACE) == 0)
        return;
    if (errno != ENOSYS && errno != EINVAL && errno != EOPNOTSUPP)
        fail("Publish destination without replacement");
#endif
    if (::link(temp.c_str(), destination.c_str()) < 0) fail("Link destination without replacement");
    if (::unlink(temp.c_str()) < 0) fail("Destination published, removing staging link");
}
void replace_file(const fs::path& from, const fs::path& to) {
    if (::rename(from.c_str(), to.c_str()) < 0) fail("Replace checkpoint");
}
void flush_directory(const fs::path& directory) {
    auto handle = ::open(directory.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (handle == invalid) return;
    ::fsync(handle);  // Best effort: not every filesystem supports directory fsync.
    ::close(handle);
}

struct Identity {
    std::string canonical;
    std::uintmax_t size{};
    std::uint64_t mtime{};
    std::uint64_t file_id{};
    std::uint64_t volume{};
};

Identity identity_of(Handle file, const fs::path& path, bool need_canonical = true) {
    struct stat info {};
    if (::fstat(file, &info) < 0) fail("Inspect source");
    if (!S_ISREG(info.st_mode)) throw std::runtime_error("Expected a regular file");
    Identity identity;
    if (need_canonical) identity.canonical = utf8_of(normalized(path));
    identity.size = static_cast<std::uintmax_t>(info.st_size);
    identity.mtime = static_cast<std::uint64_t>(info.st_mtim.tv_sec) * 1000000000ULL +
                     static_cast<std::uint64_t>(info.st_mtim.tv_nsec);
    identity.file_id = static_cast<std::uint64_t>(info.st_ino);
    identity.volume = static_cast<std::uint64_t>(info.st_dev);
    return identity;
}

std::uint64_t device_of(const fs::path& path, bool) {
    struct stat info {};
    if (::stat(path.c_str(), &info) < 0) fail("Inspect destination volume");
    return static_cast<std::uint64_t>(info.st_dev);
}
#endif

struct File {
    Handle handle;
    File(const fs::path& path, OpenMode mode, unsigned retries, OpenFlags flags = {})
        : handle(open_file(path, mode, retries, flags)) {}
    File(const File&) = delete;
    File& operator=(const File&) = delete;
    ~File() {
        if (handle != invalid) close_file(handle);
    }
    void close_checked() {
        if (!close_file(std::exchange(handle, invalid))) fail("Close destination");
    }
    void reassign(const fs::path& path, OpenMode mode, unsigned retries, OpenFlags flags = {}) {
        if (handle != invalid) {
            close_file(handle);
            handle = invalid;
        }
        handle = open_file(path, mode, retries, flags);
    }
};

unsigned read_exact(Handle file, char* data, unsigned size, unsigned retries) {
    unsigned total = 0;
    while (total < size) {
        auto count = read_some(file, data + total, size - total, retries);
        if (!count) break;
        total += count;
    }
    return total;
}

bool cancel_requested(const std::function<bool()>& check) { return check && check(); }

void check_cancel(const std::function<bool()>& cancelled) {
    if (cancel_requested(cancelled)) throw CopyCancelled{};
}

struct CallLatency {
    double seconds{};
    double max_seconds{};
    std::uint64_t calls{};

    void record(std::chrono::steady_clock::time_point begin) {
        const double elapsed =
            std::chrono::duration<double>(std::chrono::steady_clock::now() - begin).count();
        seconds += elapsed;
        max_seconds = std::max(max_seconds, elapsed);
        ++calls;
    }
};

struct CopyState {
    std::uint64_t expected{};
    std::uint64_t copied{};
    std::uint64_t hash{};
    bool hash_known{true};
    bool preallocated{};
    double hash_seconds{};
    CallLatency source_reads;
    CallLatency destination_writes;
    CallLatency kernel_copies;
};

const char* strategy_name(Strategy strategy) {
    switch (strategy) {
    case Strategy::buffered: return "buffered";
    case Strategy::preallocate: return "preallocate";
    case Strategy::kernel: return "kernel";
    case Strategy::async: return "async";
    case Strategy::pipeline: return "pipeline";
    case Strategy::direct: return "direct";
    }
    return "buffered";
}

struct StrategyOutcome {
    bool fallback{};
    std::string used{"buffered"};
    std::string note;
    std::string preallocate_error;
};

void write_chunk(Handle output, const char* data, unsigned size, std::uint64_t position,
                 unsigned retries, Strategy strategy, std::uint64_t written_this_call,
                 const std::function<bool()>& cancelled, CallLatency& latency) {
    for (unsigned offset = 0; offset < size;) {
        check_cancel(cancelled);
        auto remaining = size - offset;
        unsigned written;
        const auto begin = std::chrono::steady_clock::now();
        if (strategy == Strategy::async)
            written = write_async(output, data + offset, remaining, position + offset,
                                  written_this_call + offset);
        else
            written = write_some(output, data + offset, remaining, retries);
        // For asynchronous mode this includes completion wait. For synchronous
        // modes it brackets one write_some request, including bounded retries.
        latency.record(begin);
        if (!written) throw std::runtime_error("Destination write made no progress");
        offset += written;
    }
}

// BufferedReader with cancellation and an exact remaining-byte clamp. The
// pipeline strategy runs the reader and writer on different threads, so user
// callbacks are serialized by one mutex and the byte clamp stays reader-local.
void copy_streaming(CopyState& state, Handle input, Handle output, unsigned capacity,
                    Strategy strategy, unsigned retries,
                    const std::function<bool()>& cancelled,
                    const std::function<void()>& report) {
    const auto start = state.copied;
    auto remaining = state.expected - state.copied;
    std::mutex callback_mutex;
    std::function<bool()> check = cancelled;
    std::function<void()> notify = report;
    if (strategy == Strategy::pipeline) {
        check = [&callback_mutex, cancelled] {
            std::lock_guard<std::mutex> lock(callback_mutex);
            return cancel_requested(cancelled);
        };
        notify = [&callback_mutex, report] {
            std::lock_guard<std::mutex> lock(callback_mutex);
            report();
        };
    }
    auto read = [&](char* buffer) {
        check_cancel(check);
        auto want = static_cast<unsigned>(std::min<std::uint64_t>(capacity, remaining));
        const auto begin = std::chrono::steady_clock::now();
        auto count = read_some(input, buffer, want, retries);
        state.source_reads.record(begin);
        remaining -= count;
        return count;
    };
    auto write = [&](const char* buffer, unsigned count) {
        write_chunk(output, buffer, count, state.copied, retries, strategy,
                    state.copied - start, check, state.destination_writes);
        if (state.hash_known) {
            const auto h0 = std::chrono::steady_clock::now();
            state.hash = hash_update(state.hash, buffer, count);
            state.hash_seconds +=
                std::chrono::duration<double>(std::chrono::steady_clock::now() - h0).count();
        }
        state.copied += count;
        notify();
    };
    if (strategy == Strategy::pipeline) {
        std::uint64_t reader_wait = 0, writer_wait = 0;
        turbo::detail::pipeline<false>(capacity, read, write, reader_wait, writer_wait);
    } else {
        auto buffer = std::make_unique_for_overwrite<char[]>(capacity);
        for (;;) {
            auto count = read(buffer.get());
            if (!count) break;
            write(buffer.get(), count);
        }
    }
    char extra{};
    const auto eof_begin = std::chrono::steady_clock::now();
    const auto extra_count = read_some(input, &extra, 1, retries);
    state.source_reads.record(eof_begin);
    if (extra_count)
        throw std::runtime_error("Source grew during transfer");
}

#ifdef _WIN32
struct AlignedBuffer {
    char* data{};
    std::size_t alignment{};
    explicit AlignedBuffer(unsigned capacity, unsigned align)
        : alignment(std::max<std::size_t>(align, alignof(std::max_align_t))) {
        data = static_cast<char*>(::operator new(capacity, std::align_val_t{alignment}));
    }
    ~AlignedBuffer() { ::operator delete(data, std::align_val_t{alignment}); }
    AlignedBuffer(const AlignedBuffer&) = delete;
    AlignedBuffer& operator=(const AlignedBuffer&) = delete;
};
#else
struct AlignedBuffer {
    char* data{};
    std::size_t alignment{};
    explicit AlignedBuffer(unsigned capacity, unsigned align) : alignment(align) {
        if (::posix_memalign(reinterpret_cast<void**>(&data), alignment, capacity) != 0)
            throw std::bad_alloc();
    }
    ~AlignedBuffer() { ::free(data); }
    AlignedBuffer(const AlignedBuffer&) = delete;
    AlignedBuffer& operator=(const AlignedBuffer&) = delete;
};
#endif

void copy_direct(CopyState& state, Handle input, Handle output, unsigned capacity,
                 unsigned retries, const std::function<bool()>& cancelled,
                 const std::function<void()>& report) {
    auto alignment = direct_alignment(output);
    const auto start = state.copied;
    if (!std::has_single_bit(alignment) || capacity % alignment ||
        state.expected % alignment || start % alignment)
        throw ModeUnavailable{unsuitable_alignment};
    AlignedBuffer buffer(capacity, alignment);
    while (state.copied < state.expected) {
        auto target = static_cast<unsigned>(
            std::min<std::uint64_t>(capacity, state.expected - state.copied));
        for (unsigned used = 0; used < target;) {
            check_cancel(cancelled);
            const auto begin = std::chrono::steady_clock::now();
            auto count = read_some(input, buffer.data + used, target - used, retries);
            state.source_reads.record(begin);
            if (!count) throw std::runtime_error("Source shrank during direct copy");
            used += count;
        }
        write_chunk(output, buffer.data, target, state.copied, retries, Strategy::direct,
                    state.copied - start, cancelled, state.destination_writes);
        if (state.hash_known) {
            const auto h0 = std::chrono::steady_clock::now();
            state.hash = hash_update(state.hash, buffer.data, target);
            state.hash_seconds +=
                std::chrono::duration<double>(std::chrono::steady_clock::now() - h0).count();
        }
        state.copied += target;
        report();
    }
    if (source_size(input) != state.expected)
        throw std::runtime_error("Source size changed during direct copy");
}

// Returns true when the native kernel path completed. A false result means the
// caller must finish with the buffered loop from the current copied offset.
bool copy_kernel(CopyState& state, Handle input, Handle output, unsigned capacity,
                 unsigned retries, const std::function<bool()>& cancelled,
                 const std::function<void()>& report, StrategyOutcome& outcome) {
    const auto start = state.copied;
    while (state.copied < state.expected) {
        check_cancel(cancelled);
        auto length = static_cast<unsigned>(
            std::min<std::uint64_t>(capacity, state.expected - state.copied));
        unsigned copied = 0, unavailable = 0;
        const auto begin = std::chrono::steady_clock::now();
        native_chunk(input, output, state.copied, length, copied, unavailable);
        state.kernel_copies.record(begin);
        if (unavailable) {
            if (state.copied == start) throw ModeUnavailable{unavailable};
            seek_to(input, state.copied);
            seek_to(output, state.copied);
            outcome.fallback = true;
            outcome.used = "buffered";
            outcome.note = "kernel copy stopped at offset " + std::to_string(state.copied) +
                           " (error " + std::to_string(unavailable) +
                           "); continued buffered";
            return false;
        }
        if (!copied) throw std::runtime_error("Unexpected EOF during native copy");
        state.copied += copied;
        state.hash_known = false;
        report();
    }
    if (source_size(input) != state.expected)
        throw std::runtime_error("Source size changed during native copy");
    seek_to(input, state.expected);
    char extra{};
    if (read_some(input, &extra, 1, retries))
        throw std::runtime_error("Source grew during transfer");
    return true;
}

bool staging_name(const std::string& name) {
    return name.find_first_of("/\\:") == std::string::npos &&
           name.size() > std::strlen(staging_prefix) &&
           name.compare(0, std::strlen(staging_prefix), staging_prefix) == 0 &&
           name.size() > 5 && name.compare(name.size() - 5, 5, ".part") == 0;
}

fs::path state_path(const fs::path& destination) {
    auto parent = destination.parent_path();
    if (parent.empty()) parent = ".";
    return parent / (std::string(staging_prefix) + hex64(hash_text(utf8_of(normalized(destination)))) +
                     ".state");
}

// A lease lives beside the destination so independent processes coordinate on
// the same filesystem. Acquisition never waits behind a paused or slow writer.
class DestinationLease {
public:
    explicit DestinationLease(fs::path state, [[maybe_unused]] unsigned retries = 0) : path_(std::move(state)) {
        path_ += ".lock";
#ifdef _WIN32
        handle_ = CreateFileW(path_.c_str(), GENERIC_READ | DELETE, 0, nullptr, CREATE_NEW,
                              FILE_ATTRIBUTE_TEMPORARY | FILE_ATTRIBUTE_HIDDEN |
                                  FILE_FLAG_DELETE_ON_CLOSE,
                              nullptr);
#else
        constexpr char marker[] = "TurboTransfer destination lock v1";
        bool created = true;
        handle_ = ::open(path_.c_str(), O_RDWR | O_CLOEXEC | O_NOFOLLOW | O_CREAT | O_EXCL, 0600);
        if (handle_ == invalid && errno == EEXIST) {
            created = false;
            handle_ = ::open(path_.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
        }
        if (handle_ == invalid) return;
        struct stat opened{}, named{};
        char saved[sizeof(marker)]{};
        bool owned = ::flock(handle_, LOCK_EX | LOCK_NB) == 0 &&
                     ::fstat(handle_, &opened) == 0 && S_ISREG(opened.st_mode) &&
                     opened.st_nlink == 1 && ::lstat(path_.c_str(), &named) == 0 &&
                     opened.st_dev == named.st_dev && opened.st_ino == named.st_ino;
        if (owned) {
            if (created) {
                try {
                    unsigned written = 0;
                    while (written < sizeof(marker)) {
                        auto count = write_some(handle_, marker + written,
                                                static_cast<unsigned>(sizeof(marker)) - written, retries);
                        if (!count) throw std::runtime_error("Cannot initialize destination lock");
                        written += count;
                    }
                } catch (...) {
                    ::unlink(path_.c_str());
                    close_file(std::exchange(handle_, invalid));
                    throw;
                }
            } else {
                if (opened.st_size == static_cast<off_t>(sizeof(marker))) {
                    std::size_t read_total = 0;
                    while (read_total < sizeof(marker)) {
                        auto count = ::read(handle_, saved + read_total, sizeof(marker) - read_total);
                        if (count < 0 && errno == EINTR) continue;
                        if (count <= 0) break;
                        read_total += static_cast<std::size_t>(count);
                    }
                    owned = read_total == sizeof(marker) &&
                            std::memcmp(marker, saved, sizeof(saved)) == 0;
                } else {
                    owned = false;
                }
            }
        }
        if (!owned) {
            if (created) ::unlink(path_.c_str());
            close_file(std::exchange(handle_, invalid));
        }
#endif
    }

    DestinationLease(const DestinationLease&) = delete;
    DestinationLease& operator=(const DestinationLease&) = delete;
    explicit operator bool() const { return handle_ != invalid; }
    ~DestinationLease() {
        if (handle_ == invalid) return;
#ifndef _WIN32
        ::unlink(path_.c_str());
#endif
        close_file(handle_);
    }
private:
    fs::path path_;
    Handle handle_{invalid};
};

fs::path staging_path(const fs::path& destination, const std::string& name) {
    auto parent = destination.parent_path();
    if (parent.empty()) parent = ".";
    return parent / name;
}

std::uint64_t prefix_hash(const fs::path& staging, std::uint64_t length, unsigned retries) {
    if (length == 0) return hash_text(std::string{});
    File input(staging, OpenMode::read_shared, retries);
    auto buffer = std::make_unique_for_overwrite<char[]>(prefix_buffer);
    std::uint64_t hash = hash_text(std::string{});
    std::uint64_t remaining = length;
    while (remaining) {
        auto want = static_cast<unsigned>(std::min<std::uint64_t>(prefix_buffer, remaining));
        auto count = read_exact(input.handle, buffer.get(), want, retries);
        if (count != want) return 0;  // Signals an unreadable prefix, never a valid hash.
        hash = hash_update(hash, buffer.get(), count);
        remaining -= count;
    }
    return hash;
}

struct Checkpoint {
    std::string source;
    std::string destination;
    std::string staging;
    std::uint64_t source_size{};
    std::uint64_t source_mtime{};
    std::uint64_t source_file_id{};
    std::uint64_t source_volume{};
    std::uint64_t destination_device{};
    std::uint64_t offset{};
    std::uint64_t prefix_hash{};
    std::uint64_t chunk{};
};

bool load_checkpoint(const fs::path& file, Checkpoint& checkpoint, std::string& error) {
    std::error_code status_error;
    if (!fs::is_regular_file(fs::symlink_status(file, status_error))) {
        error = "checkpoint is missing or is not a regular file";
        return false;
    }
    auto size = fs::file_size(file, status_error);
    if (status_error) {
        error = "checkpoint is missing or unreadable";
        return false;
    }
    if (size > checkpoint_limit) {
        error = "checkpoint exceeds the bounded limit";
        return false;
    }
    std::ifstream input(file, std::ios::binary);
    std::string text(static_cast<std::size_t>(size), '\0');
    if (size && !input.read(text.data(), static_cast<std::streamsize>(size))) {
        error = "checkpoint could not be read";
        return false;
    }
    std::map<std::string, std::string> values;
    std::size_t start = 0;
    bool first = true;
    while (start <= text.size()) {
        auto end = text.find('\n', start);
        auto line = text.substr(start, end == std::string::npos ? std::string::npos : end - start);
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (first) {
            if (line != "turbo-checkpoint-version=1") {
                error = "unsupported checkpoint version";
                return false;
            }
            first = false;
        } else if (!line.empty()) {
            auto equals = line.find('=');
            if (equals == std::string::npos) {
                error = "malformed checkpoint line";
                return false;
            }
            auto key = line.substr(0, equals);
            if (!values.emplace(key, line.substr(equals + 1)).second) {
                error = "duplicate checkpoint field " + key;
                return false;
            }
            static const std::string allowed[] = {
                "source", "destination", "staging", "source_size", "source_mtime",
                "source_file_id", "source_volume", "destination_device", "offset",
                "prefix_hash", "chunk"};
            if (std::find(std::begin(allowed), std::end(allowed), key) == std::end(allowed)) {
                error = "unknown checkpoint field " + key;
                return false;
            }
        }
        if (end == std::string::npos) break;
        start = end + 1;
    }
    static const char* required[] = {"source", "destination", "staging", "source_size",
                                     "source_mtime", "source_file_id", "source_volume",
                                     "destination_device", "offset", "prefix_hash", "chunk"};
    for (const auto* key : required) {
        if (!values.count(key)) {
            error = std::string("missing checkpoint field ") + key;
            return false;
        }
    }
    checkpoint.source = values["source"];
    checkpoint.destination = values["destination"];
    checkpoint.staging = values["staging"];
    if (!parse_u64(values["source_size"], checkpoint.source_size) ||
        !parse_u64(values["source_mtime"], checkpoint.source_mtime) ||
        !parse_u64(values["source_file_id"], checkpoint.source_file_id) ||
        !parse_u64(values["source_volume"], checkpoint.source_volume) ||
        !parse_u64(values["destination_device"], checkpoint.destination_device) ||
        !parse_u64(values["offset"], checkpoint.offset) ||
        !parse_u64(values["prefix_hash"], checkpoint.prefix_hash, 16) ||
        !parse_u64(values["chunk"], checkpoint.chunk)) {
        error = "checkpoint has a malformed numeric field";
        return false;
    }
    return true;
}

bool save_checkpoint(const fs::path& file, const Checkpoint& checkpoint, unsigned retries) {
    std::string text = "turbo-checkpoint-version=1\n";
    text += "source=" + checkpoint.source + "\n";
    text += "destination=" + checkpoint.destination + "\n";
    text += "staging=" + checkpoint.staging + "\n";
    text += "source_size=" + std::to_string(checkpoint.source_size) + "\n";
    text += "source_mtime=" + std::to_string(checkpoint.source_mtime) + "\n";
    text += "source_file_id=" + std::to_string(checkpoint.source_file_id) + "\n";
    text += "source_volume=" + std::to_string(checkpoint.source_volume) + "\n";
    text += "destination_device=" + std::to_string(checkpoint.destination_device) + "\n";
    text += "offset=" + std::to_string(checkpoint.offset) + "\n";
    text += "prefix_hash=" + hex64(checkpoint.prefix_hash) + "\n";
    text += "chunk=" + std::to_string(checkpoint.chunk) + "\n";
    auto temporary = file;
    temporary += ".tmp";
    {
        std::error_code ignored;
        fs::remove(temporary, ignored);
    }
    File output(temporary, OpenMode::write_new, retries);
    try {
        std::size_t written = 0;
        while (written < text.size()) {
            auto count = write_some(output.handle, text.data() + written,
                                    static_cast<unsigned>(text.size() - written), retries);
            if (!count) throw std::runtime_error("Checkpoint write made no progress");
            written += count;
        }
        flush(output.handle, retries);
        output.close_checked();
    } catch (...) {
        std::error_code ignored;
        fs::remove(temporary, ignored);
        throw;
    }
    replace_file(temporary, file);
    return true;
}

bool checkpoint_staging_in(const fs::path& folder, const Checkpoint& checkpoint,
                           fs::path& staging) {
    if (!staging_name(checkpoint.staging)) return false;
    staging = folder / checkpoint.staging;
    std::error_code error;
    auto status = fs::symlink_status(staging, error);
    if (error || !fs::is_regular_file(status)) return false;
    return true;
}

bool checkpoint_staging(const fs::path& destination, const Checkpoint& checkpoint,
                        fs::path& staging) {
    auto parent = destination.parent_path();
    if (parent.empty()) parent = ".";
    return checkpoint_staging_in(parent, checkpoint, staging);
}

void discard_checkpoint_files(const fs::path& destination, const Checkpoint& checkpoint) {
    fs::path staging;
    if (checkpoint_staging(destination, checkpoint, staging)) {
        std::error_code ignored;
        fs::remove(staging, ignored);
    }
}

void remove_checkpoint(const fs::path& destination, const fs::path& state) {
    Checkpoint checkpoint;
    std::string error;
    if (load_checkpoint(state, checkpoint, error)) discard_checkpoint_files(destination, checkpoint);
    std::error_code ignored;
    fs::remove(state, ignored);
}
}  // namespace

turbo::CheckpointStatus turbo::inspect_checkpoint(const fs::path& source,
                                                  const fs::path& destination) {
    CheckpointStatus status;
    auto state = state_path(destination);
    std::string error;
    Checkpoint checkpoint;
    if (!fs::exists(state)) {
        status.reason = "no checkpoint";
        return status;
    }
    status.present = true;
    if (!load_checkpoint(state, checkpoint, error)) {
        status.reason = error;
        return status;
    }
    Identity identity;
    try {
        File input(source, OpenMode::read_source, 0);
        identity = identity_of(input.handle, source);
    } catch (const std::exception& failure) {
        status.reason = failure.what();
        return status;
    }
    if (checkpoint.source != identity.canonical ||
        checkpoint.destination != utf8_of(normalized(destination))) {
        status.reason = "checkpoint belongs to another source or destination";
        return status;
    }
    if (checkpoint.source_size != identity.size || checkpoint.source_mtime != identity.mtime ||
        checkpoint.source_file_id != identity.file_id ||
        checkpoint.source_volume != identity.volume) {
        status.reason = "source changed since the checkpoint";
        return status;
    }
    fs::path staging;
    if (!checkpoint_staging(destination, checkpoint, staging)) {
        status.reason = "checkpoint staging file is missing";
        return status;
    }
    if (checkpoint.offset > identity.size) {
        status.reason = "checkpoint offset exceeds the source size";
        return status;
    }
    std::error_code size_error;
    auto staging_size = fs::file_size(staging, size_error);
    if (size_error || staging_size < checkpoint.offset) {
        status.reason = "staging file is shorter than the checkpoint offset";
        return status;
    }
    try {
        auto parent = destination.parent_path();
        if (parent.empty()) parent = ".";
        if (device_of(parent, true) != checkpoint.destination_device) {
            status.reason = "destination volume changed";
            return status;
        }
        if (device_of(staging, false) != checkpoint.destination_device) {
            status.reason = "staging file is on another volume";
            return status;
        }
        if (prefix_hash(staging, checkpoint.offset, 0) != checkpoint.prefix_hash) {
            status.reason = "staging prefix does not match the checkpoint";
            return status;
        }
        if (prefix_hash(source, checkpoint.offset, 0) != checkpoint.prefix_hash) {
            status.reason = "source prefix does not match the checkpoint";
            return status;
        }
    } catch (const std::exception& failure) {
        status.reason = failure.what();
        return status;
    }
    status.usable = true;
    status.offset = checkpoint.offset;
    return status;
}

bool turbo::discard_checkpoint(const fs::path& source, const fs::path& destination) {
    auto state = state_path(destination);
    if (!fs::exists(state)) return false;
    DestinationLease lease(state);
    if (!lease) return false;
    std::string error;
    Checkpoint checkpoint;
    if (!load_checkpoint(state, checkpoint, error)) return false;
    if (checkpoint.source != utf8_of(normalized(source)) ||
        checkpoint.destination != utf8_of(normalized(destination))) {
        return false;
    }
    discard_checkpoint_files(destination, checkpoint);
    std::error_code ignored;
    fs::remove(state, ignored);
    return true;
}

std::uint64_t turbo::cleanup_orphans(const fs::path& folder,
                                     std::uint64_t minimum_age_seconds) {
    // Unclaimed parts also belong to older V1/probe processes. A filename
    // and timestamp alone cannot prove that such a payload is abandoned.
    std::uint64_t removed = 0;
    std::error_code ec;
    for (fs::directory_iterator it(folder, ec), end; !ec && it != end; it.increment(ec)) {
        const auto state = it->path();
        if (state.extension() != ".state" ||
            utf8_of(state.filename()).rfind(staging_prefix, 0) != 0) continue;
        try {
            DestinationLease lease(state);
            if (!lease) continue;
            Checkpoint checkpoint;
            std::string reason;
            if (!load_checkpoint(state, checkpoint, reason) || !staging_name(checkpoint.staging))
                continue;
            const fs::path destination =
                fs::path(std::u8string(checkpoint.destination.begin(), checkpoint.destination.end()));
            if (normalized(state_path(destination)) != normalized(state)) continue;
            std::error_code error;
            if (fs::symlink_status(state.parent_path() / checkpoint.staging, error).type() !=
                fs::file_type::not_found)
                continue;
            auto modified = fs::last_write_time(state, error);
            if (error || modified > fs::file_time_type::clock::now()) continue;
            auto age = std::chrono::duration_cast<std::chrono::seconds>(
                           fs::file_time_type::clock::now() - modified)
                           .count();
            if (static_cast<std::uint64_t>(age) >= minimum_age_seconds &&
                fs::remove(state, error))
                ++removed;
        } catch (...) {
            continue;
        }
    }
    return removed;
}

bool turbo::is_not_found_error(const std::error_code& error) {
    if (!error) return false;
#ifdef _WIN32
    if (error.category() == std::system_category() &&
        (error.value() == ERROR_FILE_NOT_FOUND || error.value() == ERROR_PATH_NOT_FOUND))
        return true;
#endif
    return error == std::errc::no_such_file_or_directory;
}

bool turbo::validate_destination_path(const fs::path& destination, std::string& error) {
    if (destination.empty()) {
        error = "destination path is empty";
        return false;
    }
    const auto filename = destination.filename();
    if (filename.empty() || filename == "." || filename == "..") {
        error = "destination must name a file or folder";
        return false;
    }
#ifdef _WIN32
    auto has_invalid_chars = [](std::wstring_view part) {
        for (wchar_t ch : part) {
            if (ch < 32 || ch == L'<' || ch == L'>' || ch == L':' || ch == L'"' ||
                ch == L'/' || ch == L'\\' || ch == L'|' || ch == L'?' || ch == L'*')
                return true;
        }
        return false;
    };
    auto is_reserved_name = [](std::wstring_view name) {
        auto dot = name.find(L'.');
        auto stem = dot == std::wstring_view::npos ? name : name.substr(0, dot);
        while (!stem.empty() && stem.back() == L' ') stem.remove_suffix(1);
        if (stem.size() == 3) {
            wchar_t u[3]{};
            for (std::size_t i = 0; i < 3; ++i)
                u[i] = (stem[i] >= L'a' && stem[i] <= L'z') ? static_cast<wchar_t>(stem[i] - 32)
                                                             : stem[i];
            std::wstring_view upper(u, 3);
            if (upper == L"CON" || upper == L"PRN" || upper == L"AUX" || upper == L"NUL")
                return true;
        } else if (stem.size() == 4) {
            wchar_t u[4]{};
            for (std::size_t i = 0; i < 4; ++i)
                u[i] = (stem[i] >= L'a' && stem[i] <= L'z') ? static_cast<wchar_t>(stem[i] - 32)
                                                             : stem[i];
            std::wstring_view prefix(u, 3);
            if ((prefix == L"COM" || prefix == L"LPT") && u[3] >= L'1' && u[3] <= L'9')
                return true;
        }
        return false;
    };
    for (const auto& component : destination.relative_path()) {
        const auto& part = component.native();
        if (part.empty() || part == L"." || part == L"..") continue;
        if (has_invalid_chars(part)) {
            error = "destination contains characters not supported by Windows";
            return false;
        }
        if (part.back() == L' ' || part.back() == L'.') {
            error = "destination name cannot end with a space or period on Windows";
            return false;
        }
        if (is_reserved_name(part)) {
            error = "destination uses a reserved Windows device name";
            return false;
        }
    }
#endif
    return true;
}

turbo::CopyOutcome turbo::copy_reliable(const fs::path& source, const fs::path& destination,
                                        const CopyControl& control) {
    auto retries = std::min(control.retries, 5u);
    auto interval = control.checkpoint_interval ? control.checkpoint_interval : (64ULL << 20U);
    if (!control.chunk_bytes || control.chunk_bytes > (64U << 20U))
        throw std::invalid_argument("chunk_bytes must be between 1 KiB and 64 MiB");
    unsigned capacity = control.chunk_bytes;
    using Clock = std::chrono::steady_clock;
    auto elapsed_s = [](Clock::time_point since) {
        return std::chrono::duration<double>(Clock::now() - since).count();
    };
    auto report = [&](CopyPhase phase, std::string subphase, std::uint64_t done,
                      std::uint64_t total) {
        if (control.progress) control.progress({done, total, phase, std::move(subphase)});
    };
    auto check = [&] {
        if (cancel_requested(control.cancelled)) throw CopyCancelled{};
    };

    check();
    std::string dest_error;
    if (!validate_destination_path(destination, dest_error))
        throw std::invalid_argument(dest_error);

    File input(source, OpenMode::read_source, retries);
    auto identity = identity_of(input.handle, source);
    std::error_code dst_ec;
    auto dst_status = fs::symlink_status(destination, dst_ec);
    if (dst_status.type() == fs::file_type::symlink || (!dst_ec && fs::exists(dst_status)))
        throw fs::filesystem_error("Destination already exists", destination,
                                   std::make_error_code(std::errc::file_exists));
    if (dst_ec && !is_not_found_error(dst_ec))
        throw fs::filesystem_error("Inspect destination", destination, dst_ec);

    auto state_file = state_path(destination);
    DestinationLease lease(state_file, retries);
    if (!lease) throw std::runtime_error("Destination is busy or its lock cannot be created");
    if (fs::exists(fs::symlink_status(state_file))) {
        Checkpoint existing;
        std::string reason;
        if (!control.resume || !load_checkpoint(state_file, existing, reason) ||
            existing.source != identity.canonical ||
            existing.destination != utf8_of(normalized(destination)))
            throw std::runtime_error("Destination is reserved by an existing checkpoint");
    }
    auto destination_parent = destination.parent_path();
    if (destination_parent.empty()) destination_parent = ".";

    CopyOutcome outcome;
    fs::path staging;
    std::uint64_t offset = 0;
    std::uint64_t hash = hash_text(std::string{});
    bool resuming = false;
    bool checkpoint_valid = false;

    if (control.resume) {
        Checkpoint checkpoint;
        std::string error;
        if (fs::exists(state_file)) {
            if (load_checkpoint(state_file, checkpoint, error) &&
                checkpoint.source == identity.canonical &&
                checkpoint.destination == utf8_of(normalized(destination)) &&
                checkpoint.source_size == identity.size &&
                checkpoint.source_mtime == identity.mtime &&
                checkpoint.source_file_id == identity.file_id &&
                checkpoint.source_volume == identity.volume &&
                checkpoint.offset <= identity.size && checkpoint.chunk > 0 &&
                checkpoint.chunk <= (256ULL << 20U)) {
                fs::path candidate;
                std::error_code size_error;
                if (checkpoint_staging(destination, checkpoint, candidate)) {
                    auto staged = fs::file_size(candidate, size_error);
                    if (!size_error && staged >= checkpoint.offset &&
                        device_of(destination_parent, true) == checkpoint.destination_device &&
                        device_of(candidate, false) == checkpoint.destination_device &&
                        prefix_hash(candidate, checkpoint.offset, retries) ==
                            checkpoint.prefix_hash &&
                        prefix_hash(source, checkpoint.offset, retries) ==
                            checkpoint.prefix_hash) {
                        staging = candidate;
                        offset = checkpoint.offset;
                        hash = checkpoint.prefix_hash;
                        resuming = true;
                        checkpoint_valid = true;
                    }
                }
            }
            if (!resuming) {
                // A stale, forged or unusable checkpoint is never appended to.
                Checkpoint referenced;
                std::string reason;
                if (load_checkpoint(state_file, referenced, reason))
                    discard_checkpoint_files(destination, referenced);
                std::error_code ignored;
                fs::remove(state_file, ignored);
            }
        }
    }

    std::uint64_t last_saved = offset;
    bool published = false;
    if (!resuming) {
        std::random_device random;
        staging = staging_path(destination,
                               std::string(staging_prefix) + std::to_string(random()) + "-" +
                                   std::to_string(random()) + ".part");
    }

    auto active = control.strategy;
    OpenFlags flags;
    if (active == Strategy::async) flags.async = true;
    if (active == Strategy::direct) flags.direct = true;
    StrategyOutcome strategy_outcome;
    strategy_outcome.used = strategy_name(active);
    auto initial_mode = resuming ? OpenMode::read_write : OpenMode::write_new;
    std::unique_ptr<File> output;
    try {
        output = std::make_unique<File>(staging, initial_mode, retries, flags);
    } catch (const ModeUnavailable& failure) {
        auto note = "requested strategy '" + std::string(strategy_name(active)) +
                    "' could not open the staging file (error " +
                    std::to_string(failure.code) + ")";
        if (!control.allow_fallback)
            throw std::runtime_error(note + "; fallback is not allowed");
        flags = {};
        output = std::make_unique<File>(staging, initial_mode, retries, flags);
        strategy_outcome.fallback = true;
        strategy_outcome.used = "buffered";
        strategy_outcome.note = note + "; used buffered";
        active = Strategy::buffered;
    }
    if (resuming) {
        if (fs::file_size(staging) > offset) truncate_at(output->handle, offset);
        else seek_to(output->handle, offset);
        // The source must continue at the checkpoint offset; otherwise the
        // prefix is copied twice and the tail is silently wrong.
        if (offset) seek_to(input.handle, offset);
    }

    CopyState state;
    state.expected = identity.size;
    state.copied = offset;
    state.hash = hash;
    // Only compute the running prefix FNV-1a hash when checkpoints may be saved.
    state.hash_known = control.resume;

    auto current_hash = [&] {
        if (!state.hash_known) {
            const auto h0 = Clock::now();
            state.hash = prefix_hash(staging, state.copied, retries);
            state.hash_seconds += elapsed_s(h0);
            state.hash_known = true;
        }
        return state.hash;
    };

    auto save = [&](std::uint64_t at) {
        const auto s0 = Clock::now();
        const double hash_before = state.hash_seconds;
        Checkpoint checkpoint;
        checkpoint.source = identity.canonical;
        checkpoint.destination = utf8_of(normalized(destination));
        checkpoint.staging = utf8_of(staging.filename());
        checkpoint.source_size = identity.size;
        checkpoint.source_mtime = identity.mtime;
        checkpoint.source_file_id = identity.file_id;
        checkpoint.source_volume = identity.volume;
        checkpoint.destination_device = device_of(destination_parent, true);
        checkpoint.offset = at;
        checkpoint.prefix_hash = current_hash();
        checkpoint.chunk = capacity;
        save_checkpoint(state_file, checkpoint, retries);
        checkpoint_valid = true;
        last_saved = at;
        const double hash_delta = state.hash_seconds - hash_before;
        outcome.checkpoint_save_seconds += std::max(0.0, elapsed_s(s0) - hash_delta);
        ++outcome.checkpoint_count;
    };

    auto save_on_cancel = [&] {
        if (!control.resume || published) return;
        if (!output || output->handle == invalid) return;
        try {
            report(CopyPhase::copying, "flushing_checkpoint", state.copied, identity.size);
            const auto f0 = Clock::now();
            flush(output->handle, retries);
            outcome.checkpoint_flush_seconds += elapsed_s(f0);
            output->close_checked();
            report(CopyPhase::copying, "saving_checkpoint", state.copied, identity.size);
            save(state.copied);
        } catch (...) {
            // Resume data is a best-effort convenience; the cancellation stands.
        }
    };

    auto on_progress = [&] {
        report(CopyPhase::copying, "copying", state.copied, identity.size);
        if (control.resume && state.copied - last_saved >= interval) {
            report(CopyPhase::copying, "flushing_checkpoint", state.copied, identity.size);
            const auto f0 = Clock::now();
            flush(output->handle, retries);
            outcome.checkpoint_flush_seconds += elapsed_s(f0);

            report(CopyPhase::copying, "saving_checkpoint", state.copied, identity.size);
            save(state.copied);

            // Reset chunk timing boundary after checkpoint I/O so flush/save
            // latency is never charged to the next chunk's instantaneous rate.
            report(CopyPhase::copying, "copying", state.copied, identity.size);
        }
    };

    auto fallback_to_buffered = [&](const std::string& note) {
        output->reassign(staging, OpenMode::read_write, retries, {});
        if (fs::file_size(staging) > state.copied) truncate_at(output->handle, state.copied);
        else seek_to(output->handle, state.copied);
        seek_to(input.handle, state.copied);
        strategy_outcome.fallback = true;
        strategy_outcome.used = "buffered";
        if (!note.empty()) {
            if (!strategy_outcome.note.empty()) strategy_outcome.note += "; ";
            strategy_outcome.note += note;
        }
    };

    try {
        report(CopyPhase::copying, "copying", state.copied, identity.size);
        if (control.preallocate || active == Strategy::preallocate) {
            auto code = reserve_space(output->handle, identity.size);
            if (code) {
                strategy_outcome.preallocate_error =
                    "reserve failed with error " + std::to_string(code);
                if (active == Strategy::preallocate) {
                    auto note = "preallocation is unavailable for this destination (error " +
                                std::to_string(code) + ")";
                    if (!control.allow_fallback)
                        throw std::runtime_error(note + "; fallback is not allowed");
                    strategy_outcome.fallback = true;
                    strategy_outcome.used = "buffered";
                    strategy_outcome.note = note + "; used buffered";
                }
            } else {
                state.preallocated = true;
            }
        }

        const auto copy_t0 = Clock::now();
        if (active == Strategy::kernel) {
            try {
                if (!copy_kernel(state, input.handle, output->handle, capacity, retries,
                                 control.cancelled, on_progress, strategy_outcome)) {
                    if (!control.allow_fallback)
                        throw std::runtime_error(strategy_outcome.note +
                                                 "; fallback is not allowed");
                    copy_streaming(state, input.handle, output->handle, capacity,
                                   Strategy::buffered, retries, control.cancelled, on_progress);
                }
            } catch (const ModeUnavailable& failure) {
                if (state.copied != offset) throw;
                auto note = "kernel-assisted copy is unavailable (error " +
                            std::to_string(failure.code) + ")";
                if (!control.allow_fallback)
                    throw std::runtime_error(note + "; fallback is not allowed");
                seek_to(input.handle, state.copied);
                seek_to(output->handle, state.copied);
                strategy_outcome.fallback = true;
                strategy_outcome.used = "buffered";
                strategy_outcome.note = note + "; used buffered";
                copy_streaming(state, input.handle, output->handle, capacity, Strategy::buffered,
                               retries, control.cancelled, on_progress);
            }
        } else if (active == Strategy::direct) {
            try {
                copy_direct(state, input.handle, output->handle, capacity, retries,
                            control.cancelled, on_progress);
            } catch (const ModeUnavailable& failure) {
                if (state.copied != offset) throw;
                auto note = "direct I/O is unavailable for this destination (error " +
                            std::to_string(failure.code) + ")";
                if (!control.allow_fallback)
                    throw std::runtime_error(note + "; fallback is not allowed");
                fallback_to_buffered(note + "; used buffered");
                copy_streaming(state, input.handle, output->handle, capacity, Strategy::buffered,
                               retries, control.cancelled, on_progress);
            }
        } else if (active == Strategy::async) {
            try {
                copy_streaming(state, input.handle, output->handle, capacity, Strategy::async,
                               retries, control.cancelled, on_progress);
            } catch (const ModeUnavailable& failure) {
                if (state.copied != offset) throw;
                auto note = "asynchronous writes are unavailable (error " +
                            std::to_string(failure.code) + ")";
                if (!control.allow_fallback)
                    throw std::runtime_error(note + "; fallback is not allowed");
                fallback_to_buffered(note + "; used buffered");
                copy_streaming(state, input.handle, output->handle, capacity, Strategy::buffered,
                               retries, control.cancelled, on_progress);
            }
        } else {
            copy_streaming(state, input.handle, output->handle, capacity, active, retries,
                           control.cancelled, on_progress);
        }
        const double copy_wall = elapsed_s(copy_t0);
        outcome.checkpoint_hash_seconds = state.hash_seconds;
        outcome.write_seconds = std::max(0.0, copy_wall - outcome.checkpoint_flush_seconds -
                                                  outcome.checkpoint_save_seconds -
                                                  outcome.checkpoint_hash_seconds);
        outcome.source_read_seconds = state.source_reads.seconds;
        outcome.source_read_max_seconds = state.source_reads.max_seconds;
        outcome.source_read_calls = state.source_reads.calls;
        outcome.destination_write_seconds = state.destination_writes.seconds;
        outcome.destination_write_max_seconds = state.destination_writes.max_seconds;
        outcome.destination_write_calls = state.destination_writes.calls;
        outcome.kernel_copy_seconds = state.kernel_copies.seconds;
        outcome.kernel_copy_max_seconds = state.kernel_copies.max_seconds;
        outcome.kernel_copy_calls = state.kernel_copies.calls;

        if (state.copied != identity.size)
            throw std::runtime_error("Source shrank during transfer");
        if (cancel_requested(control.cancelled)) throw CopyCancelled{};
        report(CopyPhase::flushing, "flushing", state.copied, identity.size);
        const auto ff0 = Clock::now();
        flush(output->handle, retries);
        if (cancel_requested(control.cancelled)) throw CopyCancelled{};
        const double save_before_final = outcome.checkpoint_save_seconds;
        const double hash_before_final = state.hash_seconds;
        if (control.resume) save(state.copied);
        output->close_checked();
        const double final_save_delta = (outcome.checkpoint_save_seconds - save_before_final) +
                                        (state.hash_seconds - hash_before_final);
        outcome.checkpoint_hash_seconds = state.hash_seconds;
        outcome.final_flush_seconds = std::max(0.0, elapsed_s(ff0) - final_save_delta);

        report(CopyPhase::publishing, "publishing", state.copied, identity.size);
        const auto pub0 = Clock::now();
        File current_source(source, OpenMode::read_source, retries);
        const auto current = identity_of(current_source.handle, source, false);
        if (current.size != identity.size || current.mtime != identity.mtime ||
            current.file_id != identity.file_id || current.volume != identity.volume)
            throw std::runtime_error("Source changed during transfer");
        publish(staging, destination);
        published = true;
        flush_directory(destination_parent);
        if (fs::exists(state_file)) remove_checkpoint(destination, state_file);
        outcome.publish_seconds = elapsed_s(pub0);
    } catch (const CopyCancelled&) {
        // A cancellation inside a copy loop must persist the confirmed prefix
        // before the handle is closed, otherwise resume would silently restart.
        save_on_cancel();
        if (output && output->handle != invalid)
            close_file(std::exchange(output->handle, invalid));
        bool keep = control.resume && checkpoint_valid &&
                    !(control.discard_partial && control.discard_partial());
        if (!keep && !published) {
            std::error_code ignored;
            fs::remove(staging, ignored);
            fs::remove(state_file, ignored);
        }
        throw;
    } catch (...) {
        bool keep = control.resume && checkpoint_valid &&
                    !(control.discard_partial && control.discard_partial());
        if (output && output->handle != invalid) {
            if (keep && !published) {
                try {
                    truncate_at(output->handle, last_saved);
                } catch (...) {
                }
            }
            close_file(std::exchange(output->handle, invalid));
        }
        if (!published && !keep) {
            std::error_code ignored;
            fs::remove(staging, ignored);
            fs::remove(state_file, ignored);
        }
        throw;
    }
    outcome.bytes = state.copied;
    outcome.resumed = resuming;
    outcome.resumed_from = offset;
    outcome.preallocated = state.preallocated;
    outcome.preallocate_error = strategy_outcome.preallocate_error;
    outcome.strategy_used = strategy_outcome.used;
    outcome.strategy_fallback = strategy_outcome.fallback;
    outcome.strategy_note = strategy_outcome.note;
    if (resuming) {
        // The resumed staging file has been renamed into place; the checkpoint
        // itself is already gone.
        std::error_code ignored;
        fs::remove(state_file, ignored);
    }

    if (control.verify) {
        check();
        report(CopyPhase::verifying, "verifying", state.copied, identity.size);
        const auto v0 = Clock::now();
        try {
            verify_equal(source, destination, control.cancelled);
        } catch (...) {
            // The destination was created by this call and never existed before,
            // so removing an unverified result cannot discard user data.
            std::error_code ignored;
            fs::remove(destination, ignored);
            throw;
        }
        outcome.verify_seconds = elapsed_s(v0);
        outcome.verified = true;
        report(CopyPhase::verified, "verified", state.copied, identity.size);
    }
    return outcome;
}

std::uint64_t turbo::verify_equal(const fs::path& source, const fs::path& destination,
                                  const std::function<bool()>& cancelled) {
    auto check = [&] { if (cancel_requested(cancelled)) throw CopyCancelled{}; };
    constexpr unsigned compare_chunk = chunk;
    File left(source, OpenMode::read_source, 0);
    Identity left_identity = identity_of(left.handle, source, false);
    File right(destination, OpenMode::read_source, 0);
    Identity right_identity = identity_of(right.handle, destination, false);
    auto expected = left_identity.size;
    if (right_identity.size != expected)
        throw CopyVerificationError("Verification size mismatch for " + utf8_of(destination));

    auto left_buffer = std::make_unique_for_overwrite<char[]>(compare_chunk);
    auto right_buffer = std::make_unique_for_overwrite<char[]>(compare_chunk);
    std::uint64_t compared = 0;
    while (compared < expected) {
        check();
        auto want = static_cast<unsigned>(
            std::min<std::uintmax_t>(compare_chunk, expected - compared));
        auto left_count = read_exact(left.handle, left_buffer.get(), want, 0);
        auto right_count = read_exact(right.handle, right_buffer.get(), want, 0);
        if (left_count != want || right_count != want)
            throw CopyVerificationError("Verification read short at offset " +
                                        std::to_string(compared));
        if (std::memcmp(left_buffer.get(), right_buffer.get(), want) != 0)
            throw CopyVerificationError("Verification content mismatch at offset " +
                                        std::to_string(compared));
        compared += want;
    }
    check();
    if (read_some(left.handle, left_buffer.get(), compare_chunk, 0) ||
        read_some(right.handle, right_buffer.get(), compare_chunk, 0))
        throw CopyVerificationError("Verification length mismatch for " + utf8_of(destination));
    return compared;
}
