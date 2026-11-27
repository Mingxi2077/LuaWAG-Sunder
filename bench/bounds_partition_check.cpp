#include "container/broad.hpp"
#include "container/hit.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <thread>
#include <utility>
#include <vector>

namespace {
using namespace wag::container;
using bits = std::array<std::uint32_t, 4>;
using pair_list = std::vector<std::pair<std::uint32_t, std::uint32_t>>;

struct input {
    hit_entry shape;
    float x, y, rotation;
};

std::vector<input> make_inputs(std::uint32_t count) {
    constexpr std::array shapes{
        hit_entry{0, hit_kind::point, 0, 0, 0, 0},
        hit_entry{0, hit_kind::ellipse, 2, 2, -1, 0},
        hit_entry{0, hit_kind::ellipse, 1, 3, 2, 1},
        hit_entry{0, hit_kind::rect, 6, 2, -2, 1},
    };
    std::vector<input> inputs;
    inputs.reserve(count);
    for (std::uint32_t i = 0; i < count; ++i) {
        const float x = 3.0f * static_cast<float>(i % 256) - 192.0f;
        const float y = 4.0f * static_cast<float>(i / 256) - 100.0f;
        const float rotation = 0.25f * static_cast<float>(static_cast<int>(i % 13) - 6);
        inputs.push_back({shapes[i % shapes.size()], x, y, rotation});
    }
    return inputs;
}

hit_aabb bounds(const input& item) {
    return hit_world_aabb(item.shape, item.x, item.y, item.rotation);
}

void compute_partitioned(const std::vector<input>& inputs, std::vector<hit_aabb>& output,
                         std::size_t worker_limit) {
    const auto count = inputs.size();
    const auto workers = std::min(worker_limit, count);
    std::vector<std::jthread> threads;
    for (std::size_t part = 0; part < workers; ++part) {
        const auto first = part * count / workers;
        const auto last = (part + 1) * count / workers;
        threads.emplace_back([&inputs, &output, first, last] {
            for (auto i = first; i < last; ++i) output[i] = bounds(inputs[i]);
        });
    }
    // jthread joins before the caller reads the boxes and inserts them in original order.
}

bool check(std::uint32_t count) {
    const auto inputs = make_inputs(count);
    std::vector<hit_aabb> expected;
    uniform_grid serial_grid(8.0f);
    for (std::uint32_t i = 0; i < count; ++i) {
        expected.push_back(bounds(inputs[i]));
        serial_grid.insert(i, expected.back());
    }
    pair_list serial_pairs;
    serial_grid.candidate_pairs(serial_pairs);
    if (count > 1 && serial_pairs.empty()) {
        std::fprintf(stderr, "%u inputs produced no reference pairs\n", count);
        return false;
    }

    for (const unsigned workers : {1u, 2u, 4u}) {
        constexpr float missing = std::numeric_limits<float>::quiet_NaN();
        std::vector<hit_aabb> result(count, {missing, missing, missing, missing});
        compute_partitioned(inputs, result, workers);
        uniform_grid grid(8.0f);
        for (std::uint32_t i = 0; i < count; ++i) {
            if (std::bit_cast<bits>(result[i]) != std::bit_cast<bits>(expected[i])) {
                std::fprintf(stderr, "%u inputs, %u workers: bounds differ at %u\n", count, workers, i);
                return false;
            }
            grid.insert(i, result[i]);
        }
        pair_list pairs;
        grid.candidate_pairs(pairs);
        if (grid.item_count() != serial_grid.item_count() || pairs != serial_pairs) {
            std::fprintf(stderr, "%u inputs, %u workers: grid entries or candidate pairs differ\n", count, workers);
            return false;
        }
    }
    std::printf("PASS inputs=%u ordered_pairs=%zu worker_limits=1,2,4\n", count, serial_pairs.size());
    return true;
}
} // namespace

int main() {
    for (const auto count : {0u, 1u, 3u, 4099u, 32768u}) {
        if (!check(count)) return 1;
    }
    return 0;
}
