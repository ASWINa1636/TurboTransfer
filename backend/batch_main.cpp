#include "batch.hpp"
#include <chrono>
#include <iostream>
#include <string>
#include <vector>

namespace {
#ifdef _WIN32
using Argument = std::wstring;
std::string narrow(const std::wstring& value) {
    std::string output;
    output.reserve(value.size());
    for (auto character : value)
        output.push_back(character >= 0 && character < 0x80 ? static_cast<char>(character) : '?');
    return output;
}
#else
using Argument = std::string;
std::string narrow(const std::string& value) { return value; }
#endif

bool parse_retries(const std::string& text, unsigned& value) {
    if (text.empty() || text.size() > 2) return false;
    unsigned parsed = 0;
    for (auto character : text) {
        if (character < '0' || character > '9') return false;
        parsed = parsed * 10 + static_cast<unsigned>(character - '0');
    }
    if (parsed > 5) return false;
    value = parsed;
    return true;
}

bool parse_chunk_kib(const std::string& text, unsigned& value) {
    if (text.empty() || text.size() > 5) return false;
    unsigned parsed = 0;
    for (auto character : text) {
        if (character < '0' || character > '9') return false;
        parsed = parsed * 10 + static_cast<unsigned>(character - '0');
    }
    if (parsed < 1 || parsed > 65536) return false;
    value = parsed;
    return true;
}
}  // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t** argv) {
#else
int main(int argc, char** argv) {
#endif
    std::vector<Argument> arguments(argv + 1, argv + argc);
    turbo::BatchOptions options;
    std::vector<Argument> paths;
    for (std::size_t index = 0; index < arguments.size(); ++index) {
        auto flag = narrow(arguments[index]);
        if (flag == "--verify") {
            options.verify = true;
        } else if (flag == "--resume") {
            options.resume = true;
        } else if (flag == "--retries") {
            if (index + 1 >= arguments.size() ||
                !parse_retries(narrow(arguments[++index]), options.retries)) {
                std::cerr << "--retries expects 0..5\n";
                return 2;
            }
        } else if (flag == "--strategy") {
            if (index + 1 >= arguments.size()) {
                std::cerr << "--strategy expects a name\n";
                return 2;
            }
            options.strategy = narrow(arguments[++index]);
        } else if (flag == "--allow-fallback") {
            options.allow_fallback = true;
        } else if (flag == "--preallocate") {
            options.preallocate = true;
        } else if (flag == "--chunk-kib") {
            if (index + 1 >= arguments.size() ||
                !parse_chunk_kib(narrow(arguments[++index]), options.chunk_kib)) {
                std::cerr << "--chunk-kib expects 1..65536\n";
                return 2;
            }
        } else if (!flag.empty() && flag[0] == '-') {
            std::cerr << "Unknown option " << flag << '\n';
            return 2;
        } else {
            paths.push_back(arguments[index]);
        }
    }
    if (paths.size() != 2) {
        std::cerr << "Usage: turbobatch SOURCE NEW_DESTINATION [--verify] [--resume] "
                     "[--retries N] [--strategy NAME] [--allow-fallback] [--preallocate] "
                     "[--chunk-kib N]\n";
        return 2;
    }
    try {
        auto start = std::chrono::steady_clock::now();
        auto result = turbo::batch_copy(paths[0], paths[1], options);
        std::chrono::duration<double> elapsed = std::chrono::steady_clock::now() - start;
        for (const auto& skip : result.skipped)
            std::cerr << "Skipped " << skip.path.string() << ": " << skip.message << '\n';
        for (const auto& failure : result.errors)
            std::cerr << "Failed " << failure.path.string() << ": " << failure.message << '\n';
        std::cout << "{\"files_copied\":" << result.files_copied
                  << ",\"directories_created\":" << result.directories_created
                  << ",\"bytes_copied\":" << result.bytes_copied
                  << ",\"files_skipped\":" << result.files_skipped
                  << ",\"files_verified\":" << result.files_verified
                  << ",\"files_resumed\":" << result.files_resumed
                  << ",\"strategy_requested\":\"" << result.strategy_requested
                  << "\",\"strategy_used\":\"" << result.strategy_used
                  << "\",\"strategy_fallbacks\":" << result.strategy_fallbacks
                  << ",\"cancelled\":" << (result.cancelled ? "true" : "false")
                  << ",\"error_count\":" << result.error_count
                  << ",\"elapsed_seconds\":" << elapsed.count() << "}\n";
        return result.ok() ? 0 : 1;
    } catch (const std::exception& error) {
        std::cerr << "Batch transfer failed: " << error.what() << '\n';
        return 1;
    }
}
