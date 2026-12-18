// Linux test interposer. Only the child probe receives LD_PRELOAD.
#include <algorithm>
#include <aio.h>
#include <csignal>
#include <cstring>
#include <dlfcn.h>
#include <cerrno>
#include <cstdlib>
#include <fcntl.h>
#include <sys/sendfile.h>
#include <unistd.h>

extern "C" int aio_write(aiocb* request) noexcept {
    const char* mode = std::getenv("TURBO_TEST_ASYNC");
    if (mode && std::strcmp(mode, "unsupported") == 0) {
        errno = EOPNOTSUPP;
        return -1;
    }
    if (mode && std::strcmp(mode, "failure") == 0) request->aio_fildes = -1;
    static auto submit = reinterpret_cast<decltype(&aio_write)>(dlsym(RTLD_NEXT, "aio_write64"));
    if (!submit) { errno = ENOSYS; return -1; }
    int rc = submit(request);
    // Deliver a real interrupt after submission, before the probe collects the result.
    if (rc == 0 && mode && std::strcmp(mode, "interrupt") == 0) std::raise(SIGINT);
    return rc;
}

extern "C" ssize_t sendfile(int out, int in, off_t*, size_t count) noexcept {
    static bool first = true;
    if (first) {
        first = false;
        char prefix[13];
        auto n = read(in, prefix, std::min(count, sizeof(prefix)));
        return n > 0 ? write(out, prefix, static_cast<size_t>(n)) : n;
    }
    errno = std::getenv("TURBO_TEST_FATAL") ? EIO : EOPNOTSUPP;
    return -1;
}

extern "C" int fallocate(int, int, off_t, off_t) noexcept {
    errno = std::getenv("TURBO_TEST_FATAL") ? ENOSPC : EOPNOTSUPP;
    return -1;
}
