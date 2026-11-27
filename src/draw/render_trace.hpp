#pragma once

#include <cstdint>

namespace wag::draw {

// Definitions stay identical in every translation unit; only call sites and the
// implementation are gated by WAG_DEVTOOLS_TRACE (a PRIVATE build definition).
struct render_trace {
    enum class timer : std::uint32_t {
        sort_check, sort, emit, submit, present_blit, swap_cpu, count
    };
    enum class counter : std::uint32_t {
        items, batches, upload_bytes, state_breaks, capacity_breaks,
        segment_end_breaks, texture_breaks, blend_breaks, selected_commits,
        empty_commits, mask_passes, count
    };
    enum tag : std::uint32_t {
        sample_begin = 4000, sample_end = 4001,
        timer_base = 4010, counter_base = 4020,
        target_bind = 4031, target_restore = 4032,
        gpu_issued = 4040, gpu_skipped = 4041, gpu_unsupported = 4042,
        gpu_result_source = 4050, gpu_ns_low = 4051, gpu_ns_high = 4052,
        gpu_pending_at_exit = 4053, gpu_wrap_ambiguous = 4054, counter_bits = 4060,
        present_blend_query_begin = 4061, present_blend_query_end = 4062,
        post_sort_blend_query_begin = 4065, post_sort_blend_query_end = 4066,
        end_frame_sort_done = 4067, end_frame_emit_begin = 4068
    };

    class cpu_scope {
    public:
        explicit cpu_scope(timer metric) noexcept;
        ~cpu_scope();
        cpu_scope(const cpu_scope&) = delete;
        cpu_scope& operator=(const cpu_scope&) = delete;
    private:
        timer metric_;
        std::uint64_t start_ns_;
    };

    static std::uint32_t next_frame();
    static void begin_sample(std::uint32_t source);
    static void end_sample();
    static void begin_gpu();
    static void end_gpu();
    static void poll_gpu();
    static void shutdown();
    static void count(counter metric, std::uint64_t amount = 1) noexcept;
    static void count_state_break(bool texture, bool blend, bool alpha, bool vcolor,
                                  bool fog, bool shader, bool params, bool inv_size) noexcept;
    // Draw target events reuse the FBO name already known at the binding site.
    static void target(tag operation, std::uint32_t fbo);
};

} // namespace wag::draw
