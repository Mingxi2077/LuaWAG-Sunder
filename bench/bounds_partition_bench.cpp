// Three batch rebuilds on the same fixed pools. Candidate generation is lazy in
// collision_world and belongs to the first group request, outside rebuild timing.
#include "container/collide.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <charconv>
#include <chrono>
#include <cstdio>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

namespace {
using namespace wag::container;
using bounds_bits = std::array<std::uint32_t, 4>;
using insert_stream = std::vector<std::pair<std::uint32_t, bounds_bits>>;
using pairs = std::vector<std::pair<std::uint32_t, std::uint32_t>>;
using hits = std::vector<std::pair<handle, handle>>;
constexpr float cell_size = 32.0f;

struct workload {
    const char* name;
    unsigned count, pools;
};
constexpr workload cases[] = {
    {"seed35", 35, 1}, {"seed60", 60, 1}, {"mixed60", 60, 3}, {"mixed4099", 4099, 3}
};
enum class path { immediate, staged, partitioned };
constexpr std::array paths{path::immediate, path::staged, path::partitioned};
constexpr std::array names{"immediate", "staged", "partitioned"};

struct item_ref {
    handle h;
    hit_entry shape;
};
struct world {
    std::vector<item_ref> items;
    uniform_grid grid{cell_size};
    pairs candidates;
};

handle spawn(container_pool& pool, hit_entry shape, float x, float y, float rot, unsigned group) {
    handle h;
    auto* c = pool.allocate(h);
    c->collides = 1;
    c->group = static_cast<std::uint8_t>(group);
    c->x = x;
    c->y = y;
    c->rot = rot;
    pool.side_table().add(handle_index(h), shape);
    return h;
}

hit_entry circle(float r) { return {0, hit_kind::ellipse, r, r, 0, 0}; }

void populate(container_pool_set& pools, workload test) {
    for (unsigned p = 0; p < test.pools; ++p) (void)pools.create_pool(std::to_string(p));
    if (test.pools == 1) {
        // Projects/SeedGame/game.lua boss homes, boss radii and both bullet radii.
        // Bullet coordinates are a fixed layout, not sampled playback frames.
        struct boss_proxy { float x, y, radius, bullet_radius; };
        constexpr std::array bosses{boss_proxy{380, 120, 66, 10}, boss_proxy{-420, 250, 54, 9}};
        auto& pool = pools.pool(0);
        for (unsigned i = 0; i < std::min<std::size_t>(test.count, bosses.size()); ++i) {
            const auto& b = bosses[i];
            spawn(pool, circle(b.radius), b.x, b.y, 0, 3);
        }
        for (int shot = 0; shot < static_cast<int>(test.count) - 2; ++shot) {
            const auto& b = bosses[shot % 5 == 4 ? 1 : 0];
            spawn(pool, circle(b.bullet_radius), b.x + (shot * 37 % 241 - 120),
                  b.y + (shot * 53 % 151 - 75), 0, 1);
        }
        return;
    }
    constexpr std::array shapes{hit_entry{0, hit_kind::point, 0, 0, 0, 0},
                                hit_entry{0, hit_kind::ellipse, 10, 10, 0, 0},
                                hit_entry{0, hit_kind::ellipse, 14, 4, 3, -2},
                                hit_entry{0, hit_kind::rect, 27, 9, -4, 1}};
    const auto removed = spawn(pools.pool(0), circle(1), 0, 0, 0, 1);
    for (unsigned i = 0; i < test.count; ++i) {
        const float x = 9.f * (i % 64) - 286.f;
        const float y = 11.f * (i / 64) - 170.f;
        const float rot = 0.25f * (static_cast<int>(i % 13) - 6);
        spawn(pools.pool(i % test.pools), shapes[i % shapes.size()], x, y, rot, i % 5 ? 1 : 3);
    }
    pools.pool(0).side_table().remove(handle_index(removed));
    pools.kill(removed); // The last entry now precedes the surviving lower slot indices.
}

enum class observe { plain, phases, boxes };
using timer = std::chrono::steady_clock;
constexpr unsigned max_workers = 32;
struct costs {
    double rebuild, fused, gather, box_stage, launch, join, longest_shard, insert;
};
struct sample {
    costs us{};
    std::array<double, max_workers> shard_us{};
    std::size_t input_bytes{}, box_bytes{}, thread_handle_bytes{};
    insert_stream inserts;
};

template<observe Mode>
inline void insert_box(uniform_grid& grid, std::uint32_t id, const hit_aabb& box, sample& s) {
    grid.insert(id, box);
    if constexpr (Mode == observe::boxes) s.inserts.emplace_back(id, std::bit_cast<bounds_bits>(box));
}

template<observe Mode>
timer::time_point stamp() {
    if constexpr (Mode == observe::phases) return timer::now();
    return {};
}

double us(timer::time_point from, timer::time_point to) {
    return std::chrono::duration<double, std::micro>(to - from).count();
}

// All routes materialize the production handle/shape item in pool/side-table order.
template<class Fn>
void visit_items(world& w, const container_pool_set& pools, Fn consume) {
    for (std::uint32_t p = 0; p < pools.pool_count(); ++p) {
        const auto& pool = pools.pool(p);
        const auto& side = pool.side_table();
        for (std::size_t i = 0; i < side.size(); ++i) {
            const auto& shape = side.at(i);
            const auto& c = pool.at(shape.container);
            if (!c.collides) throw std::logic_error("non-collidable side-table entry");
            const auto h = make_handle(p, shape.container, pool.generation_of(shape.container));
            w.items.push_back({h, shape});
            consume(shape, c);
        }
    }
}

struct input {
    hit_entry shape;
    float x, y, rot;
};

void compute(const std::vector<input>& values, std::vector<hit_aabb>& boxes,
             std::size_t first, std::size_t last) {
    for (auto i = first; i < last; ++i) {
        const auto& v = values[i];
        boxes[i] = hit_world_aabb(v.shape, v.x, v.y, v.rot);
    }
}

template<observe Mode>
void dispatch(const std::vector<input>& values, std::vector<hit_aabb>& boxes,
              unsigned limit, sample& s, bool reverse) {
    const auto count = values.size();
    const auto workers = std::min<std::size_t>(limit, count);
    const auto start = stamp<Mode>();
    std::vector<std::jthread> threads;
    threads.reserve(workers);
    for (std::size_t job = 0; job < workers; ++job) {
        auto part = job;
        if constexpr (Mode == observe::boxes) {
            if (reverse) part = workers - 1 - job;
        }
        const auto first = part * count / workers;
        const auto last = (part + 1) * count / workers;
        threads.emplace_back([&, part, first, last] {
            const auto begin = stamp<Mode>();
            compute(values, boxes, first, last);
            if constexpr (Mode == observe::phases) s.shard_us[part] = us(begin, timer::now());
        });
        // Force reverse completion only in the additional determinism check.
        if constexpr (Mode == observe::boxes) {
            if (reverse) threads.back().join();
        }
    }
    const auto launched = stamp<Mode>();
    threads.clear(); // Join all writers before the grid consumes their slots.
    if constexpr (Mode == observe::phases) {
        s.us.join = us(launched, timer::now());
        s.us.launch = us(start, launched);
        const auto first = s.shard_us.begin();
        s.us.longest_shard = workers ? *std::max_element(first, first + workers) : 0;
        s.thread_handle_bytes = threads.capacity() * sizeof(std::jthread);
    }
}

template<observe Mode>
void rebuild(world& w, const container_pool_set& pools, path route, unsigned workers,
             sample& s, bool reverse = false) {
    w.items.clear();
    w.candidates.clear();
    w.grid.clear();
    const auto start = stamp<Mode>();
    if (route == path::immediate) {
        visit_items(w, pools, [&](const hit_entry& shape, const wag::container::container& c) {
            const auto box = hit_world_aabb(shape, c.x, c.y, c.rot);
            insert_box<Mode>(w.grid, static_cast<std::uint32_t>(w.items.size() - 1), box, s);
        });
        if constexpr (Mode == observe::phases) s.us.fused = us(start, timer::now());
        return;
    }
    // Scratch belongs to this rebuild. Both staged paths pay for allocation,
    // materialization and destruction; the shared world retains capacity like production.
    std::size_t count = 0;
    for (std::uint32_t p = 0; p < pools.pool_count(); ++p) count += pools.pool(p).side_table().size();
    std::vector<input> values;
    values.reserve(count);
    std::vector<hit_aabb> boxes(count);
    visit_items(w, pools, [&](const hit_entry& shape, const wag::container::container& c) {
        values.push_back({shape, c.x, c.y, c.rot});
    });
    const auto gathered = stamp<Mode>();
    if (route == path::staged) compute(values, boxes, 0, count);
    else dispatch<Mode>(values, boxes, workers, s, reverse);
    const auto computed = stamp<Mode>();
    for (std::uint32_t i = 0; i < count; ++i) {
        insert_box<Mode>(w.grid, i, boxes[i], s);
    }
    if constexpr (Mode == observe::phases) {
        s.us.insert = us(computed, timer::now());
        s.us.gather = us(start, gathered);
        s.us.box_stage = us(gathered, computed);
        s.input_bytes = values.capacity() * sizeof(input);
        s.box_bytes = boxes.capacity() * sizeof(hit_aabb);
    }
}

hits ordered_hits(container_pool_set& pools, const world& w, const pairs& candidates,
                  std::uint8_t ga, std::uint8_t gb) {
    hits result;
    for (const auto& [ia, ib] : candidates) {
        const auto& a = w.items[ia];
        const auto& b = w.items[ib];
        const auto* ca = pools.get(a.h);
        const auto* cb = pools.get(b.h);
        const bool direct = ca->group == ga && cb->group == gb;
        if (!direct && !(ca->group == gb && cb->group == ga)) continue;
        if (hit_overlap(a.shape, ca->x, ca->y, ca->rot, b.shape, cb->x, cb->y, cb->rot)) {
            result.push_back(direct ? std::pair{a.h, b.h} : std::pair{b.h, a.h});
        }
    }
    return result;
}

// Derive the serial insertion contract from pool state, independently of every rebuild route.
insert_stream expected_inserts(const container_pool_set& pools) {
    insert_stream expected;
    for (std::uint32_t p = 0; p < pools.pool_count(); ++p) {
        const auto& pool = pools.pool(p);
        const auto& side = pool.side_table();
        for (std::size_t i = 0; i < side.size(); ++i) {
            const auto& shape = side.at(i);
            const auto& c = pool.at(shape.container);
            const auto box = hit_world_aabb(shape, c.x, c.y, c.rot);
            expected.emplace_back(static_cast<std::uint32_t>(expected.size()), std::bit_cast<bounds_bits>(box));
        }
    }
    return expected;
}

std::optional<std::size_t> first_wrong_insert(const insert_stream& expected, const insert_stream& actual) {
    const auto [want, got] = std::mismatch(expected.begin(), expected.end(), actual.begin(), actual.end());
    if (want == expected.end() && got == actual.end()) return std::nullopt;
    return static_cast<std::size_t>(want - expected.begin());
}

void check_insert_controls() {
    // Both boxes straddle x=0. Translating together preserves four grid entries and pair (0,1).
    constexpr hit_aabb box{-1, 4, 1, 5};
    constexpr auto bits = std::bit_cast<bounds_bits>(box);
    const insert_stream expected{{0, bits}, {1, bits}};
    uniform_grid grid(cell_size);
    sample shifted;
    const hit_aabb moved{box.min_x + cell_size, box.min_y, box.max_x + cell_size, box.max_y};
    for (std::uint32_t id : {0u, 1u}) insert_box<observe::boxes>(grid, id, moved, shifted);
    pairs candidates;
    grid.candidate_pairs(candidates);
    if (grid.item_count() != 4 || candidates != pairs{{0, 1}} || first_wrong_insert(expected, shifted.inserts) != 0)
        throw std::runtime_error("one-cell shift control must preserve counts/pairs and differ at insert 0");

    grid.clear();
    sample missing;
    insert_box<observe::boxes>(grid, 0, box, missing);
    if (first_wrong_insert(expected, missing.inserts) != 1)
        throw std::runtime_error("missing-tail control must differ at insert 1");
}

void check(workload test) {
    container_pool_set pools;
    populate(pools, test);
    collision_world production(pools, cell_size);
    production.rebuild();
    auto collect = [](void* dst, handle a, handle b) { static_cast<hits*>(dst)->emplace_back(a, b); };
    hits forward, backward;
    production.check(1, 3, collect, &forward);
    production.check(3, 1, collect, &backward);
    if (production.item_count() != test.count || (test.count >= 35 && forward.empty()))
        throw std::runtime_error(std::string(test.name) + ": unexpected production item count or empty hit list");

    pairs expected_pairs;
    const auto expected = expected_inserts(pools);
    std::size_t expected_entries = 0;
    world w;
    for (path route : paths) {
        const char* name = names[static_cast<unsigned>(route)];
        for (bool reverse : {false, true}) {
            if (reverse && route != path::partitioned) continue;
            const auto label = std::string(test.name) + "/" + name + (reverse ? "/reverse: " : ": ");
            sample s;
            rebuild<observe::boxes>(w, pools, route, 4, s, reverse);
            if (const auto bad = first_wrong_insert(expected, s.inserts)) {
                throw std::runtime_error(label + "grid insert differs at " + std::to_string(*bad) +
                                         " (expected size " + std::to_string(expected.size()) +
                                         ", actual " + std::to_string(s.inserts.size()) + ")");
            }
            auto& actual = w.candidates;
            w.grid.candidate_pairs(actual);
            if (w.items.size() != test.count)
                throw std::runtime_error(label + "item count differs");
            if (actual.size() != production.candidate_count())
                throw std::runtime_error(label + "candidate count differs from production");
            if (ordered_hits(pools, w, actual, 1, 3) != forward ||
                ordered_hits(pools, w, actual, 3, 1) != backward)
                throw std::runtime_error(label + "ordered hits differ from production");
            if (route == path::immediate) {
                expected_pairs = actual;
                expected_entries = w.grid.item_count();
            } else if (actual != expected_pairs || w.grid.item_count() != expected_entries) {
                throw std::runtime_error(label + "grid entry count or ordered candidates differ");
            }
        }
    }
    std::printf("PASS case=%s pools=%u items=%u grid_entries=%zu ordered_pairs=%zu hits_1_3=%zu\n",
                test.name, test.pools, test.count, expected_entries, expected_pairs.size(), forward.size());
}

void report(const char* metric, const std::vector<costs>& samples, double costs::*field) {
    std::vector<double> sorted;
    sorted.reserve(samples.size());
    for (const auto& row : samples) sorted.push_back(row.*field);
    std::sort(sorted.begin(), sorted.end());
    // Nearest rank, including a single-sample run.
    const auto n = sorted.size();
    std::printf("metric=%s p50_us=%.3f p95_us=%.3f\n", metric, sorted[n - n / 2 - 1],
                sorted[n - n / 20 - 1]);
}

void measure(workload test, path route, unsigned rounds, unsigned warmup, unsigned workers) {
    container_pool_set pools;
    populate(pools, test);
    std::vector<costs> samples(rounds);
    // Separate populations. The full-rebuild clock includes scratch release and
    // thread teardown, with no inner clocks or verification writes.
    world clean;
    sample full;
    for (unsigned i = 0; i < warmup; ++i) rebuild<observe::plain>(clean, pools, route, workers, full);
    for (auto& row : samples) {
        const auto start = timer::now();
        rebuild<observe::plain>(clean, pools, route, workers, full);
        row.rebuild = us(start, timer::now());
    }
    world profiled;
    sample detail;
    for (unsigned i = 0; i < warmup; ++i) rebuild<observe::phases>(profiled, pools, route, workers, detail);
    for (auto& row : samples) {
        rebuild<observe::phases>(profiled, pools, route, workers, detail);
        const auto total = row.rebuild;
        row = detail.us;
        row.rebuild = total;
    }
    if (clean.items.size() != test.count || profiled.items.size() != test.count ||
        clean.grid.item_count() != profiled.grid.item_count())
        throw std::runtime_error("plain/profiled rebuild item counts differ from workload");
    const auto thread_count = route == path::partitioned ? std::min(test.count, workers) : 0u;
    std::printf("scope=rebuild_simulation frame=unmeasured candidates_narrow_lua=excluded "
                "case=%s path=%s pools=%u items=%u grid_cell=32 grid_entries=%zu "
                "worker_threads=%u warmup_per_pass=%u samples_per_pass=%u\n",
                test.name, names[static_cast<unsigned>(route)], test.pools, test.count,
                clean.grid.item_count(), thread_count, warmup, rounds);
    std::printf("scratch_input_bytes=%zu scratch_box_bytes=%zu thread_handle_bytes=%zu "
                "peak_extra_buffer_bytes=%zu excludes=shared_items_grid,thread_runtime_and_stacks,allocator_overhead\n",
                detail.input_bytes, detail.box_bytes, detail.thread_handle_bytes,
                detail.input_bytes + detail.box_bytes + detail.thread_handle_bytes);
    report("full_rebuild", samples, &costs::rebuild);
    if (route == path::immediate) {
        report("fused_gather_box_insert", samples, &costs::fused);
    } else {
        report("gather_copy_and_scratch_setup", samples, &costs::gather);
        if (route == path::partitioned) {
            report("partition_box_stage_wall", samples, &costs::box_stage);
            report("dispatch_wall", samples, &costs::launch);
            report("join_wait_wall", samples, &costs::join);
            report("longest_shard_kernel", samples, &costs::longest_shard);
        } else {
            report("serial_box_kernel", samples, &costs::box_stage);
        }
        report("ordered_grid_insert", samples, &costs::insert);
    }
}

void usage(FILE* out) {
    std::fputs(
        "bounds_partition_bench [--check]\n"
        "bounds_partition_bench --time CASE PATH [samples [warmup [workers]]]\n"
        "  CASE: seed35 | seed60 | mixed60 | mixed4099    PATH: immediate | staged | partitioned\n"
        "  Defaults: 200 samples, 20 warmups per pass, 4 new threads per partitioned rebuild (1..32).\n"
        "  seed35/60: two SeedGame boss circles and 33/58 bullets at fixed synthetic coordinates.\n"
        "  mixed60/4099: fixed point/circle/oriented ellipse/rect layout across three pools after swap-remove.\n"
        "  --time runs one case/path per process. Full rebuild and phase profiles run in separate passes.\n"
        "  Gather includes scratch allocation. Dispatch and join overlap worker computation;\n"
        "  longest_shard_kernel is one worker's elapsed box loop and is nested in the partition stage.\n"
        "  Extra bytes count live scratch buffer capacities; worker stacks/runtime are unmeasured.\n"
        "  All times end before candidate enumeration, narrow phase, Lua and the rest of the frame.\n", out);
}

unsigned number(const char* arg) {
    unsigned result{};
    const std::string_view text(arg);
    const auto end = text.data() + text.size();
    const auto [ptr, err] = std::from_chars(text.data(), end, result);
    if (err != std::errc{} || ptr != end) throw std::invalid_argument("invalid unsigned integer: " + std::string(text));
    return result;
}
} // namespace

int main(int argc, char** argv) {
    try {
        using namespace std::literals;
        if (argc == 1 || (argc == 2 && argv[1] == "--check"sv)) {
            check_insert_controls();
            check({"empty", 0, 1});
            check({"mixed3", 3, 3});
            for (auto test : cases) check(test);
        } else if (argc == 2 && argv[1] == "--help"sv) {
            usage(stdout);
        } else if (argc >= 4 && argc <= 7 && argv[1] == "--time"sv) {
            const auto* test = std::find_if(std::begin(cases), std::end(cases),
                [&](workload w) { return w.name == std::string_view(argv[2]); });
            const auto route = std::find(names.begin(), names.end(), std::string_view(argv[3]));
            if (test == std::end(cases) || route == names.end()) throw std::invalid_argument("unknown case or path");
            const auto rounds = argc > 4 ? number(argv[4]) : 200u;
            const auto warmup = argc > 5 ? number(argv[5]) : 20u;
            const auto workers = argc > 6 ? number(argv[6]) : 4u;
            if (!rounds || !workers || workers > max_workers) throw std::invalid_argument("samples must be positive and workers in 1..32");
            measure(*test, paths[route - names.begin()], rounds, warmup, workers);
        } else {
            throw std::invalid_argument("unknown arguments");
        }
    } catch (const std::invalid_argument& e) {
        std::fprintf(stderr, "%s\n", e.what());
        usage(stderr);
        return 2;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "FAIL %s\n", e.what());
        return 1;
    }
}
