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

std::size_t min_index_ptr(const long long* a, std::size_t i, std::size_t j) noexcept
{
    if (i == j)
    {
        return i;
    }

    const std::size_t k = min_index_ptr(a, i + 1, j);
    return (a[i] < a[k]) ? i : k;
}

void selection_sort_rec_ptr(long long* a, std::size_t n, std::size_t index) noexcept
{
    if (index + 1 >= n)
    {
        return;
    }

    const std::size_t k = min_index_ptr(a, index, n - 1);

    if (k != index)
    {
        long long tmp = a[k];
        a[k] = a[index];
        a[index] = tmp;
    }

    selection_sort_rec_ptr(a, n, index + 1);
}

void selection_sort_rec(std::vector<long long>& arr, std::size_t n, std::size_t index = 0) noexcept
{
    if (index + 1 < n)
    {
        selection_sort_rec_ptr(arr.data(), n, index);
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
    selection_sort_rec(arr, arr.size());
    auto end = std::chrono::steady_clock::now();

    auto elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(end - start);
    auto elapsed_us = std::chrono::duration_cast<std::chrono::microseconds>(end - start);
    auto elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(end - start);

    std::cout << "Selection sort recursivo: ";
    for (std::size_t i = 0; i < arr.size(); ++i)
    {
        std::cout << arr[i] << (i + 1 < arr.size() ? " " : "");
    }
    std::cout   << "\nTiempo en milisegundos: " << elapsed_ms.count() << "\n"
                << "Tiempo en microsegundos: " << elapsed_us.count() << "\n"
                << "Tiempo en nanosegundos: " << elapsed_ns.count() << std::endl;

    return 0;
}