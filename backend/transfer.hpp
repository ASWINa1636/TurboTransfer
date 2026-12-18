#pragma once
#include <cstdint>
#include <filesystem>

namespace turbo {
// Copies a stable regular file to a new path. Throws on I/O or publication failure.
std::uintmax_t copy(const std::filesystem::path& source, const std::filesystem::path& destination);
}
