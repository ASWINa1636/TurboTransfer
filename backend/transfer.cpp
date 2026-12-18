#include "transfer.hpp"

#include <memory>
#include <random>
#include <stdexcept>
#include <string>
#include <system_error>
#include <utility>

#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#else
#include <cerrno>
#include <fcntl.h>
#include <linux/fs.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif

namespace fs = std::filesystem;
namespace {
constexpr unsigned chunk = 4 * 1024 * 1024;

#ifdef _WIN32
using Handle = HANDLE;
const Handle invalid = INVALID_HANDLE_VALUE;
[[noreturn]] void fail(const char* operation) {
    throw std::system_error(static_cast<int>(GetLastError()), std::system_category(), operation);
}
Handle open_file(const fs::path& path, bool output) {
    auto file = CreateFileW(path.c_str(), output ? GENERIC_WRITE : GENERIC_READ,
                            output ? 0 : FILE_SHARE_READ, nullptr,
                            output ? CREATE_NEW : OPEN_EXISTING,
                            FILE_ATTRIBUTE_NORMAL | FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (file == invalid) fail(output ? "Create staging file" : "Open source");
    return file;
}
std::uintmax_t source_size(Handle file) {
    if (GetFileType(file) != FILE_TYPE_DISK) throw std::runtime_error("Expected a regular file");
    LARGE_INTEGER size;
    if (!GetFileSizeEx(file, &size)) fail("Get source size");
    return static_cast<std::uintmax_t>(size.QuadPart);
}
unsigned read_chunk(Handle file, char* data) {
    DWORD count;
    if (!ReadFile(file, data, chunk, &count, nullptr)) fail("Read source");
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
Handle open_file(const fs::path& path, bool output) {
    int flags = output ? O_WRONLY | O_CREAT | O_EXCL : O_RDONLY | O_NONBLOCK;
    auto file = ::open(path.c_str(), flags | O_CLOEXEC, 0600);
    if (file == invalid) fail(output ? "Create staging file" : "Open source");
    return file;
}
std::uintmax_t source_size(Handle file) {
    struct stat info{};
    if (::fstat(file, &info) < 0) fail("Inspect source");
    if (!S_ISREG(info.st_mode)) throw std::runtime_error("Expected a regular file");
    return static_cast<std::uintmax_t>(info.st_size);
}
unsigned read_chunk(Handle file, char* data) {
    ssize_t n;
    do { n = ::read(file, data, chunk); } while (n < 0 && errno == EINTR);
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
    File(const fs::path& path, bool output) : handle(open_file(path, output)) {}
    File(const File&) = delete;
    File& operator=(const File&) = delete;
    ~File() { if (handle != invalid) close_file(handle); }
    void close_checked() {
        if (!close_file(std::exchange(handle, invalid))) fail("Close destination");
    }
};
}

std::uintmax_t turbo::copy(const fs::path& source, const fs::path& destination) {
    File input(source, false);
    auto expected = source_size(input.handle);
    // Fast rejection. The publish operation enforces exclusivity even after a race.
    if (fs::exists(fs::symlink_status(destination)))
        throw fs::filesystem_error("Destination already exists", destination,
                                   std::make_error_code(std::errc::file_exists));
    auto buffer = std::make_unique_for_overwrite<char[]>(chunk);
    std::random_device random;
    auto temp = destination.parent_path() / (".turbotransfer-" + std::to_string(random()) +
                                             "-" + std::to_string(random()) + ".part");
    File output(temp, true);
    std::uintmax_t copied = 0;
    try {
        while (auto count = read_chunk(input.handle, buffer.get())) {
            if (count > expected - copied) throw std::runtime_error("Source grew during transfer");
            for (unsigned offset = 0; offset < count;) {
                auto written = write_some(output.handle, buffer.get() + offset, count - offset);
                if (!written) throw std::runtime_error("Destination write made no progress");
                offset += written;
            }
            copied += count;
        }
        if (copied != expected) throw std::runtime_error("Source shrank during transfer");
        flush(output.handle);
        output.close_checked();
        publish(temp, destination);
    } catch (...) {
        if (output.handle != invalid) close_file(std::exchange(output.handle, invalid));
        std::error_code ignored;
        fs::remove(temp, ignored);
        throw;
    }
    return copied;
}
