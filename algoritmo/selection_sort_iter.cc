#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

void usage(const char* prog_name)
{
    std::cout   << "Invalid argument:\n"
                << prog_name << " <path_to_file>" << std::endl;

    exit(-1);
}

std::vector<long long> load_vector_from_file(const std::filesystem::path& filepath)
{
    if (!std::filesystem::exists(filepath))
    {
        throw std::runtime_error("El fichero no existe: " + std::filesystem::absolute(filepath).string());
    }

    std::ifstream file(filepath);
    if (!file.is_open())
    {
        throw std::runtime_error("No se pudo abrir el fichero: " + filepath.string());
    }

    std::vector<long long> arr;
    long long x = 0;
    while (file >> x)
    {
        arr.push_back(x);
    }

    return arr;
}

void selection_sort_iter(std::vector<long long>& arr) noexcept
{
    const std::size_t n = arr.size();
    long long* const a = arr.data();

    for (std::size_t i = 0; i + 1 < n; ++i)
    {
        std::size_t min_idx = i;
        long long min_val = a[i];

        for (std::size_t j = i + 1; j < n; ++j)
        {
            if (a[j] < min_val)
            {
                min_val = a[j];
                min_idx = j;
            }
        }

        if (min_idx != i)
        {
            a[min_idx] = a[i];
            a[i] = min_val;
        }
    }
}

int main(int argc, char* argv[])
{
    if (argc != 2)
    {
        usage(argv[0]);
    }

    std::vector<long long> arr;
    try
    {
        arr = load_vector_from_file(argv[1]);
    }
    catch (const std::exception& e)
    {
        std::cerr << "Error: " << e.what() << std::endl;
        return -1;
    }

    auto start = std::chrono::steady_clock::now();
    selection_sort_iter(arr);
    auto end = std::chrono::steady_clock::now();

    auto elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(end - start);
    auto elapsed_us = std::chrono::duration_cast<std::chrono::microseconds>(end - start);
    auto elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(end - start);

    std::cout << "Selection sort iterativo: ";
    for (std::size_t i = 0; i < arr.size(); ++i)
    {
        std::cout << arr[i] << (i + 1 < arr.size() ? " " : "");
    }
    std::cout   << "\nTiempo en milisegundos: " << elapsed_ms.count() << "\n"
                << "Tiempo en microsegundos: " << elapsed_us.count() << "\n"
                << "Tiempo en nanosegundos: " << elapsed_ns.count() << std::endl;

    return 0;
}