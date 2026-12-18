// Linux fault interposer for the reliability path. Only the child under test
// receives LD_PRELOAD; behaviour is selected by TURBO_RELIABLE_WRITE.
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <dlfcn.h>
#include <unistd.h>

extern "C" ssize_t write(int fd, const void* buffer, size_t count) noexcept {
    static auto real_write =
        reinterpret_cast<ssize_t (*)(int, const void*, size_t)>(dlsym(RTLD_NEXT, "write"));
    if (!real_write) {
        errno = ENOSYS;
        return -1;
    }
    const char* mode = std::getenv("TURBO_RELIABLE_WRITE");
    if (!mode) return real_write(fd, buffer, count);
    if (std::strcmp(mode, "diskfull") == 0) {
        errno = ENOSPC;
        return -1;
    }
    if (std::strcmp(mode, "device") == 0) {
        errno = EIO;
        return -1;
    }
    if (std::strcmp(mode, "partial") == 0 && count > 1) count /= 2;
    if (std::strcmp(mode, "retry-once") == 0) {
        static bool failed = false;
        if (!failed) {
            failed = true;
            errno = EAGAIN;
            return -1;
        }
    }
    return real_write(fd, buffer, count);
}
