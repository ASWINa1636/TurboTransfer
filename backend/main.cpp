#include "transfer.hpp"
#include <chrono>
#include <iostream>

#ifdef _WIN32
int wmain(int argc, wchar_t** argv) {
#else
int main(int argc, char** argv) {
#endif
    if (argc != 3) {
        std::cerr << "Usage: turbocopy SOURCE NEW_DESTINATION\n";
        return 2;
    }
    try {
        auto start = std::chrono::steady_clock::now();
        auto bytes = turbo::copy(argv[1], argv[2]);
        std::chrono::duration<double> elapsed = std::chrono::steady_clock::now() - start;
        std::cout << bytes << " bytes in " << elapsed.count() << " seconds\n";
    } catch (const std::exception& e) {
        std::cerr << "Transfer failed: " << e.what() << '\n';
        return 1;
    }
}
