// =============================================================================
//  bench/collide_check.cpp
//
//  碰撞流水线的验证程序（侧表 R18 + 宽相 R7 + 窄相 R20 + 报告 R15）。
//
//  【验证什么】
//    ① 组对过滤：只报 (gA,gB) 的对；同组、无关组不报
//    ② 宽相剪枝：远处的对象不产生候选对
//    ③ 跨格去重：两个 AABB 共享两个格子时，这一对只报一次
//    ④ swap-remove：删一条之后其余条目仍正确
//    ⑤ check_one：单容器 vs 一组的快路径
//    ⑥ 偏移 + 旋转：判定中心随 rot 旋转
//
//  【怎么跑】CMake target: collide_check (bench/CMakeLists.txt).
// =============================================================================

#include "container/collide.hpp"
#include "log/log.hpp"

#include <cstdio>
#include <utility>
#include <vector>

namespace {

int failures = 0;

void check(bool ok, const char* what) {
    std::printf("%s  %s\n", ok ? "[ok]  " : "[FAIL]", what);
    if (!ok) {
        ++failures;
    }
}

using wag::container::collision_world;
using wag::container::container_pool_set;
using wag::container::handle;
using wag::container::hit_entry;
using wag::container::hit_kind;

struct collector {
    std::vector<std::pair<handle, handle>> pairs;
};

void collect(void* user, handle a, handle b) {
    auto* c = static_cast<collector*>(user);
    c->pairs.emplace_back(a, b);
}

bool has_only_ordered_pair(const collector& c, handle a, handle b) {
    return c.pairs.size() == 1 && c.pairs.front() == std::pair{a, b};
}

bool has_pair(const collector& c, handle a, handle b) {
    for (const auto& [left, right] : c.pairs) {
        if ((left == a && right == b) || (left == b && right == a)) {
            return true;
        }
    }
    return false;
}

hit_entry point() {
    return hit_entry{0, hit_kind::point, 0.0f, 0.0f, 0.0f, 0.0f};
}

hit_entry ellipse(float rx, float ry, float ox = 0.0f, float oy = 0.0f) {
    return hit_entry{0, hit_kind::ellipse, rx, ry, ox, oy};
}

/// 一个"池 + 世界"的测试场景；每个场景独立，避免计数互相污染。
struct scene {
    container_pool_set pools;
    collision_world world;

    explicit scene(float cell_size = 64.0f) : world(pools, cell_size) {
        (void)pools.create_pool("test");
    }

    handle spawn(float x, float y, float rot, std::uint8_t group,
                 const hit_entry& e) {
        handle h;
        wag::container::container* c = pools.allocate(0, h);
        c->x = x;
        c->y = y;
        c->rot = rot;
        c->group = group;
        c->collides = 1;
        pools.pool(0).side_table().add(wag::container::handle_index(h), e);
        return h;
    }
};

} // namespace

int main() {
    using namespace wag::container;

    std::setvbuf(stdout, nullptr, _IONBF, 0);
    wag::log::init(".", true, wag::log::mode::non_interactive);

    // 当前引擎 cell=32：错误的正方形 AABB 会让 x=32 的真实命中落在另一格。
    {
        scene s(32.0f);
        const hit_entry square{0, hit_kind::rect, 2, 2, 0, 0};
        const handle a = s.spawn(30.75f, 10, 0.785398163f, 1, square);
        const handle b = s.spawn(32, 10, 0, 2, point());
        s.world.rebuild();
        collector pair;
        s.world.check(1, 2, collect, &pair);
        check(has_only_ordered_pair(pair, a, b),
              "旋转正方形跨格：组对查询报告 (a,b)");
        collector reverse_pair;
        s.world.check(2, 1, collect, &reverse_pair);
        check(has_only_ordered_pair(reverse_pair, b, a),
              "旋转正方形跨格：反向组对查询报告 (b,a)");
        collector one;
        s.world.check_one(a, 2, collect, &one);
        check(has_only_ordered_pair(one, a, b),
              "旋转正方形跨格：check_one 报告 (a,b)");
        collector reverse_one;
        s.world.check_one(b, 1, collect, &reverse_one);
        check(has_only_ordered_pair(reverse_one, b, a),
              "旋转正方形跨格：反向 check_one 报告 (b,a)");
    }
    {
        scene s(32.0f);
        const handle a = s.spawn(0, 0, 0, 1, ellipse(8, 1));
        const handle b = s.spawn(4.75f, 1.75f, 0, 2, ellipse(1, 1));
        s.world.rebuild();
        collector pair;
        s.world.check(1, 2, collect, &pair);
        check(s.world.candidate_count() == 1, "圆-椭圆严格内部交叠：宽相有候选");
        check(has_only_ordered_pair(pair, a, b),
              "圆-椭圆严格内部交叠：组对查询报告 (a,b)");
        collector reverse_pair;
        s.world.check(2, 1, collect, &reverse_pair);
        check(has_only_ordered_pair(reverse_pair, b, a),
              "圆-椭圆严格内部交叠：反向组对查询报告 (b,a)");
        collector one;
        s.world.check_one(a, 2, collect, &one);
        check(has_only_ordered_pair(one, a, b),
              "圆-椭圆严格内部交叠：check_one 报告 (a,b)");
        collector reverse_one;
        s.world.check_one(b, 1, collect, &reverse_one);
        check(has_only_ordered_pair(reverse_one, b, a),
              "圆-椭圆严格内部交叠：反向 check_one 报告 (b,a)");
    }

    // =========================================================================
    //  ① 组对过滤 + ② 宽相剪枝 + ⑤ check_one
    // =========================================================================
    {
        scene s;
        const handle a = s.spawn(100, 100, 0, 1, ellipse(8, 3));
        const handle b = s.spawn(105, 100, 0, 2, point());
        const handle c = s.spawn(500, 500, 0, 2, point());
        const handle d = s.spawn(100, 100, 0, 1, point());
        const handle e = s.spawn(127, 100, 0, 1, ellipse(8, 3));
        const handle f = s.spawn(129, 100, 0, 2, point());

        s.world.rebuild();
        check(s.world.item_count() == 6, "rebuild 收进 6 个条目");

        collector col;
        s.world.check(1, 2, collect, &col);
        check(has_pair(col, a, b), "组 1 vs 2：报出 A-B");
        check(has_pair(col, e, f), "组 1 vs 2：报出跨格边界的 E-F");
        check(!has_pair(col, a, c) && !has_pair(col, a, d),
              "组 1 vs 2：不报远处的 C、不报同组的 D");
        check(!has_pair(col, a, e), "组 1 vs 2：不报两个互不重叠的椭圆");

        collector same;
        s.world.check(1, 1, collect, &same);
        check(has_pair(same, a, d), "组 1 vs 1：报出重叠的 A-D");
        check(!has_pair(same, a, b), "组 1 vs 1：不报跨组的 A-B");

        collector one;
        s.world.check_one(a, 2, collect, &one);
        check(has_pair(one, a, b), "check_one(A, 组2)：报出 A-B");
        check(one.pairs.size() == 1, "check_one(A, 组2)：只报一对（C 太远）");

        // 宽相剪枝：6 个对象的全部对数 = 15；候选对应远小于它
        check(s.world.candidate_count() < 15, "宽相剪枝：候选对少于全对数");
        check(s.world.candidate_count() >= 3, "宽相剪枝：候选对仍包含近处的对");
    }

    // =========================================================================
    //  check_one 专用重建：不构建未使用的网格
    // =========================================================================
    {
        scene s;
        const handle a = s.spawn(100, 100, 0, 1, ellipse(8, 3));
        const handle b = s.spawn(105, 100, 0, 2, point());

        s.world.rebuild_for_check_one();
        collector one;
        s.world.check_one(a, 2, collect, &one);
        check(one.pairs.size() == 1 && has_pair(one, a, b),
              "check_one 专用重建仍报告预期命中");
        check(s.world.candidate_count() == 0,
              "check_one 专用重建跳过宽相候选对");
    }

    // =========================================================================
    //  ③ 跨格去重
    // =========================================================================
    {
        scene s;
        // 两个 rx=40 的椭圆相距 1 ⇒ AABB 都是 [260,340]×[260,340]，
        // 横跨 x=256..320 与 320..384 两个格子 ⇒ 不做全局去重就会报两次
        const handle g = s.spawn(300, 300, 0, 3, ellipse(40, 40));
        const handle h = s.spawn(301, 300, 0, 4, ellipse(40, 40));

        s.world.rebuild();
        collector col;
        s.world.check(3, 4, collect, &col);

        std::size_t n = 0;
        for (const auto& p : col.pairs) {
            if ((p.first == g && p.second == h) ||
                (p.first == h && p.second == g)) {
                ++n;
            }
        }
        check(n == 1, "共享两个格子的同一对只报一次");
        check(s.world.candidate_count() == 1, "候选对也只有一对");
    }

    // =========================================================================
    //  ④ swap-remove
    // =========================================================================
    {
        scene s;
        const handle a = s.spawn(0, 0, 0, 1, ellipse(10, 10));
        const handle b = s.spawn(5, 0, 0, 2, point());
        const handle c = s.spawn(5, 5, 0, 2, point());

        s.world.rebuild();
        collector before;
        s.world.check(1, 2, collect, &before);
        check(before.pairs.size() == 2, "删除前：A 同时碰到 B 与 C");

        // 删中间那条（B）⇒ 最后一条（C）会被 swap 到它的位置
        s.pools.pool(0).side_table().remove(handle_index(b));
        s.pools.kill(b);

        // 模拟前一个请求回调销毁 B，后续请求继续使用本轮候选。
        collector cached_pair;
        s.world.check(2, 1, collect, &cached_pair);
        check(has_only_ordered_pair(cached_pair, c, a), "销毁 B 后，缓存组对仍报告活对象 C-A");
        collector cached_one;
        s.world.check_one(a, 2, collect, &cached_one);
        check(has_only_ordered_pair(cached_one, a, c), "销毁 B 后，缓存 check_one 仍报告 A-C");

        s.world.rebuild();
        collector after;
        s.world.check(1, 2, collect, &after);
        check(after.pairs.size() == 1, "删除 B 后只剩一对");
        check(has_pair(after, a, c), "swap-remove 之后 A-C 仍然正确");
        check(!has_pair(after, a, b), "B 不再被报告");
    }

    // =========================================================================
    //  ⑥ 偏移 + 旋转
    // =========================================================================
    {
        scene s;
        // 椭圆中心在局部 (10,0)；rot=90° ⇒ 世界中心 (0,10)
        const handle a = s.spawn(0, 0, 1.5707963f, 5, ellipse(8, 3, 10, 0));
        const handle hit = s.spawn(0, 10, 0, 6, point());
        const handle miss = s.spawn(10, 0, 0, 6, point());

        s.world.rebuild();
        collector col;
        s.world.check(5, 6, collect, &col);
        check(has_pair(col, a, hit), "偏移随 rot 旋转：点(0,10) 命中");
        check(!has_pair(col, a, miss), "偏移随 rot 旋转：点(10,0) 不命中");
    }

    // 按 Lua 生命周期入口的顺序更新侧表，再标记旧槽已销毁。
    {
        scene s;
        const hit_entry source_hit = ellipse(8, 3);
        const handle killed = s.spawn(0, 0, 0, 1, source_hit);
        const handle replaced = s.spawn(0, 0, 0, 1, source_hit);
        const handle target = s.spawn(3, 0, 0, 2, point());
        const handle replacement = s.spawn(0, 0, 0, 1, source_hit);
        for (const handle old : {killed, replaced}) {
            s.pools.pool(0).side_table().remove(handle_index(old));
            s.pools.kill(old);
        }

        s.world.rebuild_for_check_one();
        collector live;
        s.world.check_one(replacement, 2, collect, &live);
        check(has_only_ordered_pair(live, replacement, target),
              "新句柄 check_one 仍有真实命中");
        collector after_kill;
        s.world.check_one(killed, 2, collect, &after_kill);
        check(after_kill.pairs.empty(), "结算前 kill 的旧来源没有命中");
        collector after_replace;
        s.world.check_one(replaced, 2, collect, &after_replace);
        check(after_replace.pairs.empty(), "结算前 replace 的旧来源没有命中");
    }

    std::printf("\n%s（失败 %d 项）\n", failures == 0 ? "全部通过" : "有失败",
                failures);
    return failures == 0 ? 0 : 1;
}
