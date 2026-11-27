#include "draw/gl_api.hpp"
#include "draw/render_trace.hpp"
#include "devtools/seam.hpp"

#include <array>
#include <chrono>
#include <cstdio>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace {
using api = wag::draw::gl_api;
using observer = wag::draw::render_trace;
using clock_type = std::chrono::steady_clock;

void require(bool ok, const char* reason) {
    if (!ok) {
        throw std::runtime_error(reason);
    }
}

// Only GL entry points are replaced. Samples, polling, retirement and trace
// records are produced by the engine implementation, without an SDL window.
struct query {
    bool allocated = false;
    bool written = false;
    bool available = false;
    bool consumed = false;
    std::uint64_t value = 0;
    clock_type::time_point issued{};
};
std::array<query, 17> gpu{};
api::uint_t next_name = 1;
api::int_t counter_width = 64;
std::uint64_t begin_value = 100;
std::uint64_t end_value = 0x10000010Cull; // 4,294,967,464 ns after begin.
unsigned issue_calls = 0;
unsigned result_reads = 0;
unsigned deleted_names = 0;
unsigned width_reads = 0;

void gen_queries(api::int_t n, api::uint_t* names) {
    for (api::int_t i = 0; i < n; ++i) {
        require(next_name < gpu.size(), "allocated more than eight query pairs");
        names[i] = next_name++;
        gpu[names[i]].allocated = true;
    }
}

void delete_queries(api::int_t n, const api::uint_t* names) {
    for (api::int_t i = 0; i < n; ++i) {
        auto& q = gpu.at(names[i]);
        require(q.allocated, "query was deleted twice or without allocation");
        q.allocated = false;
        ++deleted_names;
    }
}

void get_query_iv(api::enum_t target, api::enum_t pname, api::int_t* value) {
    require(target == api::timestamp && pname == api::query_counter_bits,
            "queried the wrong timestamp capability");
    ++width_reads;
    *value = counter_width;
}

void query_counter(api::uint_t name, api::enum_t target) {
    auto& q = gpu.at(name);
    require(q.allocated && target == api::timestamp, "invalid timestamp issue");
    require(!q.written || q.consumed || q.available,
            "overwrote a query whose result is not available");
    q.written = true;
    q.available = false;
    q.consumed = false;
    q.value = (name % 2 != 0) ? begin_value : end_value;
    q.issued = clock_type::now();
    ++issue_calls;
}

void get_query_object_uiv(api::uint_t name, api::enum_t pname, api::uint_t* value) {
    const auto& q = gpu.at(name);
    require(q.allocated && q.written && pname == api::query_result_available,
            "polled a timestamp before it was issued");
    *value = q.available ? 1 : 0;
}

void get_query_object_ui64v(api::uint_t name, api::enum_t pname, std::uint64_t* value) {
    auto& q = gpu.at(name);
    require(q.allocated && q.written && q.available && !q.consumed &&
                pname == api::query_result,
            "read an unavailable or already consumed result (would block real GL)");
    *value = q.value;
    q.consumed = true;
    ++result_reads;
}

void install_fake_gpu() {
    api::gen_queries = gen_queries;
    api::delete_queries = delete_queries;
    api::get_query_iv = get_query_iv;
    api::query_counter = query_counter;
    api::get_query_object_uiv = get_query_object_uiv;
    api::get_query_object_ui64v = get_query_object_ui64v;
}

std::vector<std::uint32_t> payloads(std::uint32_t tag) {
    std::vector<std::uint32_t> found;
    for (std::size_t i = 0; i < wag::trace::size(); ++i) {
        const auto& event = *wag::trace::at(i);
        if (event.a == tag) {
            require(event.kind == static_cast<std::uint16_t>(wag::trace::kind::event) &&
                        event.domain == static_cast<std::uint16_t>(wag::trace::domain::draw),
                    "render payload is not a draw event");
            found.push_back(event.b);
        }
    }
    return found;
}

void expect_payloads(std::uint32_t tag, std::initializer_list<std::uint32_t> wanted,
                     const char* reason) {
    require(payloads(tag) == std::vector<std::uint32_t>(wanted), reason);
}

void expect_result(std::uint32_t source, std::uint64_t expected) {
    unsigned found = 0;
    for (std::size_t i = 0; i < wag::trace::size(); ++i) {
        const auto& event = *wag::trace::at(i);
        if (event.a != 4050 || event.b != source) {
            continue;
        }
        require(i + 2 < wag::trace::size(), "GPU result lacks both timestamp words");
        const auto& low = *wag::trace::at(i + 1);
        const auto& high = *wag::trace::at(i + 2);
        require(low.a == 4051 && high.a == 4052, "GPU result words are not adjacent");
        require((std::uint64_t{high.b} << 32 | low.b) == expected,
                "GPU duration/source association is wrong");
        ++found;
    }
    require(found == 1, "GPU source has no result or was reported twice");
}

std::uint32_t sample() {
    const auto source = observer::next_frame();
    // Frozen logical frames must not be used as query identities.
    wag::trace::set_frame(7);
    observer::begin_sample(source);
    observer::begin_gpu();
    observer::end_gpu();
    observer::end_sample();
    return source;
}

void ready(api::uint_t first) {
    gpu.at(first).available = true;
    gpu.at(first + 1).available = true;
}

void pool_case() {
    for (unsigned i = 1; i <= 8; ++i) {
        require(sample() == i, "source IDs did not advance with a frozen logical frame");
        observer::poll_gpu();
    }
    require(result_reads == 0, "pending results were read");
    require(sample() == 9, "skipped sample lost its CPU source ID");
    expect_payloads(4041, {9}, "a full ring must emit gpu_skipped");
    require(issue_calls == 16, "a full ring issued or overwrote a timestamp");

    // Source 2 completes ahead of source 1; one available endpoint is insufficient.
    gpu[3].available = true;
    observer::poll_gpu();
    expect_payloads(4050, {}, "a partially available pair was retired");
    require(result_reads == 0, "partially available pair caused a result read");
    ready(3);
    observer::poll_gpu();
    expect_payloads(4050, {2}, "ready results lost their original source ID");
    expect_result(2, 4'294'967'464ull);

    require(sample() == 10, "recycled slot reset the CPU source ID");
    expect_payloads(4040, {1,2,3,4,5,6,7,8,10}, "free slot was not reused");
    ready(3);
    observer::poll_gpu();
    expect_result(10, 4'294'967'464ull);
    expect_payloads(4050, {2,10}, "reused slot returned the previous source");

    // Shutdown must poll once, report ready work, mark the rest and delete all names.
    ready(1);
    observer::shutdown();
    expect_result(1, 4'294'967'464ull);
    expect_payloads(4053, {3,4,5,6,7,8}, "shutdown lost or duplicated pending identities");
    require(deleted_names == 16, "shutdown did not release all query names");
    expect_payloads(4060, {64}, "counter width must be emitted once");
}

void unsupported_case() {
    counter_width = 0;
    sample();
    sample();
    observer::poll_gpu();
    observer::shutdown();
    expect_payloads(4060, {0}, "zero-bit counter was not reported");
    expect_payloads(4042, {1,2}, "unsupported samples lack explicit status");
    expect_payloads(4040, {}, "unsupported counter issued a query");
    expect_payloads(4050, {}, "unsupported counter produced a duration");
    require(next_name == 1 && issue_calls == 0 && result_reads == 0 && deleted_names == 0,
            "unsupported counter accessed query objects");
}

void upload_case() {
    counter_width = 0;
    auto check = [](std::uint64_t first, std::uint64_t second,
                    std::uint32_t high, std::uint32_t low) {
        observer::begin_sample(observer::next_frame());
        observer::begin_gpu();
        observer::count(observer::counter::upload_bytes, first);
        observer::count(observer::counter::upload_bytes, second);
        observer::end_gpu();
        const auto start = wag::trace::size();
        observer::end_sample();
        const auto end = wag::trace::size();
        unsigned uploads = 0;
        for (auto i = start; i < end; ++i) {
            const auto& event = *wag::trace::at(i);
            if (event.a != 4022) continue;
            ++uploads;
            require(event.b == low, "wrong upload_bytes low word");
            if (high != 0) {
                require(i > start, "missing upload_bytes high word");
                const auto& prefix = *wag::trace::at(i - 1);
                require(prefix.a == 4122 && prefix.b == high,
                        "upload_bytes lost its matching high word");
            }
        }
        require(uploads == 1, "expected one upload_bytes low word per sample");
        // Six timers, eleven counters and sample_end, plus any high word.
        require(end - start == 18u + (high != 0), "unexpected sample event count");
    };
    check(0xffffffff, 0, 0, 0xffffffff);
    check(0xffffffff, 109, 1, 108);
    check(0xffffffff, 1, 1, 0);
    check(0xffffffff00000000ull, 0xffffffff, 0xffffffff, 0xffffffff);
    check(108, 0, 0, 108);
    observer::shutdown();
}

void breaks_case() {
    counter_width = 0;
    observer::begin_sample(observer::next_frame());
    observer::begin_gpu();
    const auto before = wag::trace::size();
    // Different multiplicities distinguish swapped bit assignments.
    for (unsigned bit = 0; bit < 8; ++bit) {
        for (unsigned i = 0; i <= bit; ++i) {
            observer::count_state_break(bit == 0, bit == 1, bit == 2, bit == 3,
                                        bit == 4, bit == 5, bit == 6, bit == 7);
        }
    }
    for (int i = 0; i < 4096; ++i) {
        observer::count_state_break(true, true, true, true, true, true, true, true);
    }
    require(wag::trace::size() == before, "state breaks wrote events during submission");
    observer::count(observer::counter::batches, 4132);
    observer::end_gpu();
    observer::end_sample();
    require(wag::trace::size() - before == 18 + 9, "expected one record per occupied bin");
    sample(); // A new empty sample must not inherit the histogram.
    expect_payloads(0x5000, {1, 2}, "histogram sample identity lost");
    for (unsigned bit = 0; bit < 8; ++bit) {
        expect_payloads(0x5000 + (1u << bit), {bit + 1}, "incorrect state bit count");
    }
    expect_payloads(0x50ff, {4096}, "overlapping factors split one break");
    expect_payloads(4023, {4132, 0}, "state break total wrong");
    expect_payloads(4026, {4097, 0}, "texture projection wrong");
    expect_payloads(4027, {4098, 0}, "blend projection wrong");
    observer::shutdown();
}

void wrap32_case() {
    counter_width = 32;
    begin_value = 0xFFFFFFF0ull;
    end_value = 0x20;
    sample();
    ready(1);
    observer::poll_gpu();
    expect_result(1, 48);
    expect_payloads(4054, {}, "short crossing of zero was incorrectly ambiguous");
    observer::shutdown();
    expect_payloads(4053, {}, "ready short-wrap query remained pending");
}

void ambiguous_case() {
    counter_width = 1;
    begin_value = 1;
    end_value = 0;
    sample();
    ready(1);
    require(clock_type::now() - gpu[1].issued >= std::chrono::nanoseconds{2},
            "test requires at least one 2 ns counter period of host age");
    observer::poll_gpu();
    expect_payloads(4054, {1}, "missing gpu_wrap_ambiguous: modulo span was claimed as exact");
    expect_payloads(4050, {}, "ambiguous query still emitted an exact duration");
    expect_payloads(4051, {}, "ambiguous query emitted a fabricated low word");
    expect_payloads(4052, {}, "ambiguous query emitted a fabricated high word");
    observer::poll_gpu();
    expect_payloads(4054, {1}, "ambiguous query was not retired");

    // Exercise reuse after ambiguous retirement, including the same physical slot.
    for (unsigned i = 2; i <= 9; ++i) {
        require(sample() == i, "ambiguous retirement reset CPU source IDs");
    }
    expect_payloads(4040, {1,2,3,4,5,6,7,8,9}, "ambiguous slot was not freed");
    expect_payloads(4041, {}, "ambiguous retirement left the ring full");
    observer::shutdown();
    expect_payloads(4053, {9,2,3,4,5,6,7,8}, "retired source reappeared at shutdown");
    require(deleted_names == 16, "ambiguous case leaked query names");
}
} // namespace

int main(int argc, char** argv) {
    try {
        require(argc == 2, "usage: render_trace pool|unsupported|upload|breaks|wrap32|ambiguous");
        install_fake_gpu();
        wag::devtools::ensure_init();
        const std::string_view which = argv[1];
        if (which == "pool") pool_case();
        else if (which == "unsupported") unsupported_case();
        else if (which == "upload") upload_case();
        else if (which == "breaks") breaks_case();
        else if (which == "wrap32") wrap32_case();
        else if (which == "ambiguous") ambiguous_case();
        else throw std::runtime_error("unknown case");
        require(width_reads == 1, "timestamp capability initialized more than once");
        require(wag::trace::dropped() == 0, "test overflowed the real trace ring");
        std::printf("PASS render_trace %s\n", argv[1]);
        return 0;
    } catch (const std::exception& error) {
        std::fprintf(stderr, "FAIL render_trace: %s\n", error.what());
        wag::trace::dump_csv(std::cerr);
        return 1;
    }
}
