#include "container/pool.hpp"
#include "log/log.hpp"

#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <vector>

namespace {

constexpr std::size_t count = 950'000;
constexpr int warmup = 60;
constexpr int samples = 180;

float vx(std::size_t i) { return 0.25f * static_cast<float>(i % 7 + 1); }
float vy(std::size_t i) { return -0.125f * static_cast<float>(i % 5 + 1); }

} // namespace

int main() {
    using namespace wag::container;
    using clock = std::chrono::steady_clock;
    wag::log::init(".", true, wag::log::mode::non_interactive);

    container_pool_set pools;
    std::vector<container*> slots;
    slots.reserve(count);
    std::uint32_t pool = 0;
    for (std::size_t i = 0; i < count; ++i) {
        if (i % pool_capacity == 0) {
            pool = pools.create_pool("motion-update");
        }
        handle h;
        auto* c = pools.allocate(pool, h);
        c->x = static_cast<float>(i);
        c->y = -static_cast<float>(i);
        c->vx = vx(i);
        c->vy = vy(i);
        slots.push_back(c);
    }

    // Nothing is killed or recycled, so the pointers to the fixed slots stay live.
    std::array<long long, samples> elapsed_ns{};
    for (int step = 0; step < warmup + samples; ++step) {
        const auto begin = clock::now();
        for (auto* c : slots) {
            c->x += c->vx;
            c->y += c->vy;
        }
        const auto end = clock::now();
        if (step >= warmup) {
            elapsed_ns[step - warmup] =
                std::chrono::duration_cast<std::chrono::nanoseconds>(end - begin).count();
        }
    }

    std::size_t verified = 0;
    bool matches = true;
    for (std::uint32_t p = 0; p < pools.pool_count(); ++p) {
        pools.pool(p).for_each_live([&](const container& c) {
            const auto i = verified++;
            const float x = static_cast<float>(i);
            if (i >= count || slots[i] != &c ||
                c.x != x + (warmup + samples) * vx(i) ||
                c.y != -x + (warmup + samples) * vy(i)) {
                matches = false;
            }
        });
    }
    if (!matches || verified != count) {
        std::fprintf(stderr, "Motion verification failed (visited %zu slots)\n", verified);
        return 1;
    }

    std::puts("step,update_ns");
    for (int i = 0; i < samples; ++i) {
        std::printf("%d,%lld\n", warmup + i + 1, elapsed_ns[i]);
    }
    return 0;
}
