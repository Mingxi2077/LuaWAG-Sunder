// =============================================================================
//  devtools/seam.hpp —— 开发期工具接进帧管线的**唯一入口**
//
//  【为什么要有这一层】引擎不该认识工具。
//      frame.cpp / engine.cpp 只 include 本头；工具的头（trace.hpp / img_probe.hpp）
//      只在本头里出现，而且**只在编译期开关打开时**才出现。
//
//  【关掉时是零】两个开关都没定义时：
//      · WAG_SEAM_* 宏展开成 ((void)0)  ⇒ 热路径零分支、零调用；
//      · on_frame_begin / on_before_present 是 inline 空函数 ⇒ 零链接依赖。
//      这是"观测不得改变被观测者"的落点：不是运行期判断后不走，是编译出来就是空。
//
//  【接缝范围（刻意不越界）】
//      接：12 个阶段的**边界**、present 之前的那一瞬。
//      固定阶段顺序属于帧线契约。热重载和渲染内部的诊断分项使用独立 tag，
//      可随实现演进，不扩充帧阶段。
//
//  【WAG_SEAM_ENTER 的参数是阶段名（裸 token）】
//      例：WAG_SEAM_ENTER(frame_begin)  ⇒  ::wag::trace::stage::frame_begin
//      这么写是为了让 frame.cpp 里的那一行**读起来就是阶段名**，
//      而不是一句 ::wag::trace::stage::... 的噪声。
// =============================================================================
#pragma once

#include <cstdint>

#if defined(WAG_DEVTOOLS_TRACE)
#    include <trace.hpp> // 来自 devtools/trace_probe（include 路径由 CMake 在开启时提供）
#    include "draw/render_trace.hpp"

namespace wag::devtools::reload_tag {
// Stable CSV a values. Payload and image counters are resource events.
enum : std::uint32_t {
    preflight_start = 3000,
    scan_sorted = 3001,
    read_begin = 3002,
    read_end = 3003,
    compile_begin = 3004,
    compile_end = 3005,
    preflight_end = 3006,
    candidate_source_low = 3007,
    candidate_source_high = 3008,
    commit_begin = 3010,
    old_close_begin = 3011,
    old_close_end = 3012,
    clear_end = 3013,
    assemble_begin = 3014,
    assemble_end = 3015,
    commit_success = 3016,
    source_decode = 3020,
    source_upload = 3021,
    snapshot_copy = 3022,
    // b is a GL texture name. Count acquired image names until actual deletion;
    // retirement/slot reuse does not release them. Render targets are excluded.
    source_texture_create = 3023,
    snapshot_texture_create = 3024,
    image_texture_delete = 3025,
};
} // namespace wag::devtools::reload_tag

namespace wag::devtools::collision_tag {
// CSV event/collide in main_logic. Large counts use a high word immediately
// before their low word. The common one-word case needs one ring write.
enum tag : std::uint32_t {
    cycle = 5000, main_begin = 5001, pause_begin = 5002, finish = 5003,
    rebuild_begin = 5010, rebuild_end = 5011, grid_entries = 5012,
    candidate_begin = 5020, candidate_end = 5021,
    pair_begin = 5030, one_begin = 5031, query_end = 5032,
    callback_begin = 5040, callback_end = 5041,
};

inline void record(tag id, std::uint64_t value) {
    const auto high = static_cast<std::uint32_t>(value >> 32);
    if (high != 0) {
        trace::event(trace::domain::collide, id + 100u, high);
    }
    trace::event(trace::domain::collide, id, static_cast<std::uint32_t>(value));
}
} // namespace wag::devtools::collision_tag
#endif

// ---- 阶段边界（trace）-------------------------------------------------------
#if defined(WAG_DEVTOOLS_TRACE)
#    define WAG_SEAM_ENTER(s)       ::wag::trace::enter(::wag::trace::stage::s)
#    define WAG_SEAM_EXIT(s)        ::wag::trace::exit(::wag::trace::stage::s)
#    define WAG_SEAM_EVENT(d, a, b) ::wag::trace::event(::wag::trace::domain::d, a, b)
#    define WAG_SEAM_MARK(x)        ::wag::trace::mark(x)
#    define WAG_SEAM_COLLISION(id, value) \
        ::wag::devtools::collision_tag::record(::wag::devtools::collision_tag::id, value)
#else
#    define WAG_SEAM_ENTER(s)       ((void)0)
#    define WAG_SEAM_EXIT(s)        ((void)0)
#    define WAG_SEAM_EVENT(d, a, b) ((void)0)
#    define WAG_SEAM_MARK(x)        ((void)0)
#    define WAG_SEAM_COLLISION(id, value) ((void)0)
#endif
// 注意：WAG_SEAM_SET_FRAME 不在这一组里 —— 它必须同时服务 probe（帧计数），
//   所以定义在下面"两个工具共用"的那一段。分开放会重定义（踩过）。

// ---- 帧开始 / present 之前（两个工具共用）-----------------------------------
#if defined(WAG_DEVTOOLS_TRACE) || defined(WAG_DEVTOOLS_PROBE)
namespace wag::devtools {
/// 一次性初始化（读环境变量、注册 atexit dump、给 trace 定时间原点）。
/// 【必须在任何记录之前调用】否则 reset 会把已经写下的记录擦掉（踩过）。
void ensure_init() noexcept;
/// 记下本帧帧号（放在阶段 1 之后：帧号在阶段 1 内才递增）。每帧一次。
void set_frame(std::uint64_t frame_count) noexcept;
} // namespace wag::devtools

#    define WAG_SEAM_INIT()      ::wag::devtools::ensure_init()
#    define WAG_SEAM_SET_FRAME(n) ::wag::devtools::set_frame(n)
#else
#    define WAG_SEAM_INIT()       ((void)0)
#    define WAG_SEAM_SET_FRAME(n) ((void)0)
#endif

// 【present 之前的探针】刻意留成调用点上的 #if 块，而不是宏：
//   它需要先问窗口要像素尺寸（一次平台调用），而"关掉时连这次调用都不该发生"
//   这件事必须让读 frame.cpp 的人一眼看见，不能藏进宏里。
#if defined(WAG_DEVTOOLS_PROBE)
namespace wag::devtools {
void on_before_present(double fb_w, double fb_h) noexcept;
} // namespace wag::devtools
#endif
