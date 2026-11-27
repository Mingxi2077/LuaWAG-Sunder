#include "draw/render_trace.hpp"

#if defined(WAG_DEVTOOLS_TRACE)
#include "devtools/seam.hpp"
#include "draw/gl_api.hpp"
#include "error/error.hpp"

#include <array>
#include <chrono>
#include <limits>

namespace wag::draw {
namespace {
using clock = std::chrono::steady_clock;
#if defined(WAG_HAVE_SDL3)
struct query_pair {
    gl_api::uint_t names[2]{};
    std::uint32_t source = 0;
    std::uint64_t issue_ns = 0;
    bool pending = false;
};
std::array<query_pair, 8> queries{};
int current_query = -1;
std::size_t next_query = 0;
#endif

// Process lifetime: pause and script reload must not reset source IDs or queries.
std::uint32_t loop_id = 0;
std::uint32_t sample_id = 0;
bool sample_active = false;
std::array<std::uint64_t, static_cast<std::size_t>(render_trace::timer::count)> times{};
std::array<std::uint64_t, static_cast<std::size_t>(render_trace::counter::count)> counts{};
// Mask zero declares histogram coverage for this sample. Masks 1..255 are sparse bins.
constexpr std::uint32_t break_base = 0x5000;
std::array<std::uint64_t, 256> state_break_counts{};
bool initialized = false;
gl_api::int_t bits = 0;

std::uint64_t now_ns() noexcept {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            clock::now().time_since_epoch()).count());
}

void record(render_trace::tag tag, std::uint32_t payload) {
    WAG_SEAM_EVENT(draw, tag, payload);
}

void record_metric(std::uint32_t tag, std::uint64_t value, std::uint32_t high_tag_offset = 100) {
    // A nonzero high word immediately precedes its legacy low-word event.
    const auto high = static_cast<std::uint32_t>(value >> 32);
    if (high != 0) {
        WAG_SEAM_EVENT(draw, tag + high_tag_offset, high);
    }
    WAG_SEAM_EVENT(draw, tag, static_cast<std::uint32_t>(value));
}

void initialize() {
    if (initialized) {
        return;
    }
    WAG_SEAM_INIT();
#if defined(WAG_HAVE_SDL3)
    gl_api::get_query_iv(gl_api::timestamp, gl_api::query_counter_bits, &bits);
    if (bits < 0 || bits > 64) {
        fail_internal("render trace: GL timestamp counter width is outside [0, 64]");
    }
    if (bits != 0) {
        for (auto& pair : queries) {
            gl_api::gen_queries(2, pair.names);
        }
    }
#endif
    record(render_trace::counter_bits, static_cast<std::uint32_t>(bits));
    initialized = true;
}
} // namespace

render_trace::cpu_scope::cpu_scope(timer metric) noexcept
    : metric_(metric), start_ns_(now_ns()) {}

render_trace::cpu_scope::~cpu_scope() {
    if (sample_active) {
        times[static_cast<std::size_t>(metric_)] += now_ns() - start_ns_;
    }
}

std::uint32_t render_trace::next_frame() {
    if (loop_id == std::numeric_limits<std::uint32_t>::max()) {
        fail_internal("render trace: CPU source id exhausted");
    }
    return ++loop_id;
}

void render_trace::begin_sample(std::uint32_t source) {
    initialize();
    sample_id = source;
    times.fill(0);
    counts.fill(0);
    state_break_counts.fill(0);
    sample_active = true;
    record(sample_begin, source);
    WAG_SEAM_EVENT(draw, break_base, source);
}

void render_trace::end_sample() {
    for (std::size_t i = 0; i < times.size(); ++i) {
        record_metric(timer_base + static_cast<std::uint32_t>(i), times[i] / 1000);
    }
    for (std::size_t i = 0; i < counts.size(); ++i) {
        record_metric(counter_base + static_cast<std::uint32_t>(i), counts[i]);
    }
    for (std::uint32_t mask = 1; mask < state_break_counts.size(); ++mask) {
        if (state_break_counts[mask] != 0) {
            record_metric(break_base + mask, state_break_counts[mask], 0x100);
        }
    }
    record(sample_end, sample_id);
    sample_active = false;
}

void render_trace::count(counter metric, std::uint64_t amount) noexcept {
    if (sample_active) {
        counts[static_cast<std::size_t>(metric)] += amount;
    }
}

void render_trace::count_state_break(bool texture, bool blend, bool alpha, bool vcolor,
                                    bool fog, bool shader, bool params, bool inv_size) noexcept {
    if (sample_active) {
        const unsigned mask = texture | (blend << 1) | (alpha << 2) | (vcolor << 3) |
                              (fog << 4) | (shader << 5) | (params << 6) | (inv_size << 7);
        ++state_break_counts[mask];
        ++counts[static_cast<std::size_t>(counter::state_breaks)];
        counts[static_cast<std::size_t>(counter::texture_breaks)] += texture;
        counts[static_cast<std::size_t>(counter::blend_breaks)] += blend;
    }
}

void render_trace::target(tag operation, std::uint32_t fbo) {
    if (sample_active) {
        record(operation, fbo);
    }
}

void render_trace::begin_gpu() {
    if (bits == 0) {
        record(gpu_unsupported, sample_id);
        return;
    }
#if defined(WAG_HAVE_SDL3)
    for (std::size_t n = 0; n < queries.size(); ++n) {
        const auto index = (next_query + n) % queries.size();
        auto& pair = queries[index];
        if (pair.pending) {
            continue;
        }
        current_query = static_cast<int>(index);
        next_query = (index + 1) % queries.size();
        pair.source = sample_id;
        record(gpu_issued, sample_id);
        pair.issue_ns = now_ns();
        gl_api::query_counter(pair.names[0], gl_api::timestamp);
        return;
    }
#endif
    record(gpu_skipped, sample_id);
}

void render_trace::end_gpu() {
#if defined(WAG_HAVE_SDL3)
    if (current_query >= 0) {
        auto& pair = queries[static_cast<std::size_t>(current_query)];
        // Timeline span includes CPU supply gaps and state_apply; it is not GPU
        // busy time. Shader probes and swap must follow this timestamp.
        gl_api::query_counter(pair.names[1], gl_api::timestamp);
        pair.pending = true;
        current_query = -1;
    }
#endif
}

void render_trace::poll_gpu() {
#if defined(WAG_HAVE_SDL3)
    for (auto& pair : queries) {
        if (!pair.pending) {
            continue;
        }
        gl_api::uint_t available_begin = 0, available_end = 0;
        gl_api::get_query_object_uiv(pair.names[0], gl_api::query_result_available,
                                     &available_begin);
        gl_api::get_query_object_uiv(pair.names[1], gl_api::query_result_available,
                                     &available_end);
        if (available_begin == 0 || available_end == 0) {
            continue;
        }
        // Bracket GPU work from before begin issue to after availability. Host
        // age is a conservative upper bound: a whole counter period makes the
        // number of wraps ambiguous, even when the modulo result looks short.
        if (bits < 64 && now_ns() - pair.issue_ns >= (std::uint64_t{1} << bits)) {
            record(gpu_wrap_ambiguous, pair.source);
            pair.pending = false;
            continue;
        }
        std::uint64_t begin = 0, end = 0;
        gl_api::get_query_object_ui64v(pair.names[0], gl_api::query_result, &begin);
        gl_api::get_query_object_ui64v(pair.names[1], gl_api::query_result, &end);
        std::uint64_t elapsed = end - begin;
        // Reading through the 64-bit API does not imply a 64-bit counter.
        if (bits < 64) {
            elapsed &= (std::uint64_t{1} << bits) - 1;
        }
        record(gpu_result_source, pair.source);
        record(gpu_ns_low, static_cast<std::uint32_t>(elapsed));
        record(gpu_ns_high, static_cast<std::uint32_t>(elapsed >> 32));
        pair.pending = false;
    }
#endif
}

void render_trace::shutdown() {
    poll_gpu();
#if defined(WAG_HAVE_SDL3)
    for (auto& pair : queries) {
        if (pair.pending) {
            record(gpu_pending_at_exit, pair.source);
        }
        if (pair.names[0] != 0) {
            gl_api::delete_queries(2, pair.names);
        }
        pair = {};
    }
#endif
}
} // namespace wag::draw
#endif
