// =============================================================================
//  bench/hit_check.cpp
//
//  碰撞几何的验证程序（R20 的精确度分级逐条对）。
//
//  【它验证什么】
//    ① 记录是 24 B（编译期已在 hit.hpp 里钉死，这里再读一次运行期 sizeof）
//    ② 点 vs 椭圆 / 点 vs 矩形：精确（含旋转与局部偏移）
//    ③ 圆 vs 矩形：精确
//    ④ 圆 vs 椭圆：最短距离（相切算相交，稍外算不相交）
//    ⑤ 椭圆 vs 椭圆 / 椭圆 vs 矩形：检查外接圆近似的示例
//    ⑥ 矩形 vs 矩形：SAT（轴对齐 + 旋转）
//    ⑦ AABB：圆与角度无关；矩形（含正方形）旋转后的解析值
//
//  【怎么跑】CMake target: hit_check (bench/CMakeLists.txt).
// =============================================================================

#include "container/hit.hpp"

#include <cmath>
#include <cstdio>
#include <initializer_list>

namespace {

int failures = 0;

void check(bool ok, const char* what) {
    std::printf("%s  %s\n", ok ? "[ok]  " : "[FAIL]", what);
    if (!ok) {
        ++failures;
    }
}

bool near(float a, float b, float eps = 1e-4f) {
    return std::fabs(a - b) <= eps;
}

using wag::container::hit_aabb;
using wag::container::hit_entry;
using wag::container::hit_kind;
using wag::container::hit_overlap;
using wag::container::hit_world_aabb;

hit_entry make_point(float ox = 0.0f, float oy = 0.0f) {
    return hit_entry{0, hit_kind::point, 0.0f, 0.0f, ox, oy};
}

hit_entry make_ellipse(float rx, float ry, float ox = 0.0f, float oy = 0.0f) {
    return hit_entry{0, hit_kind::ellipse, rx, ry, ox, oy};
}

hit_entry make_rect(float w, float h, float ox = 0.0f, float oy = 0.0f) {
    return hit_entry{0, hit_kind::rect, w, h, ox, oy};
}

constexpr float pi = 3.14159265358979323846f;
constexpr float half_pi = pi * 0.5f;
constexpr float quarter_pi = pi * 0.25f;

} // namespace

int main() {
    using namespace wag::container;

    // ---- ① 记录大小 ----
    check(sizeof(hit_entry) == 24, "判定记录是 24 B（R20）");

    // ---- ② 点 vs 椭圆 ----
    const hit_entry e = make_ellipse(8, 3);
    check(hit_overlap(make_point(), 105, 100, 0, e, 100, 100, 0),
          "点(105,100) 在 8×3 椭圆内");
    check(!hit_overlap(make_point(), 109, 100, 0, e, 100, 100, 0),
          "点(109,100) 在 8×3 椭圆外");
    check(hit_overlap(make_point(), 100, 102, 0, e, 100, 100, 0),
          "点(100,102) 在椭圆内");
    check(!hit_overlap(make_point(), 100, 104, 0, e, 100, 100, 0),
          "点(100,104) 在椭圆外");
    check(!hit_overlap(make_point(), 106, 102, 0, e, 100, 100, 0),
          "点(106,102) 刚出椭圆（0.75² + 0.667² > 1）");

    // 旋转 90°：rx 沿世界 y 轴
    check(hit_overlap(make_point(), 100, 107, 0, e, 100, 100, half_pi),
          "旋转 90° 后，点(100,107) 在椭圆内");
    check(!hit_overlap(make_point(), 107, 100, 0, e, 100, 100, half_pi),
          "旋转 90° 后，点(107,100) 在椭圆外（ry 只有 3）");

    // 局部偏移随 rot 旋转
    const hit_entry e_off = make_ellipse(8, 3, 10, 0);
    check(hit_overlap(make_point(), 10, 0, 0, e_off, 0, 0, 0),
          "偏移 (10,0) 在 rot=0 时把中心移到 (10,0)");
    check(hit_overlap(make_point(), 0, 10, 0, e_off, 0, 0, half_pi),
          "偏移 (10,0) 在 rot=90° 时把中心移到 (0,10)");

    // ---- 点 vs 矩形 ----
    const hit_entry r = make_rect(10, 4);
    check(hit_overlap(make_point(), 4, 1, 0, r, 0, 0, 0), "点(4,1) 在 10×4 矩形内");
    check(!hit_overlap(make_point(), 6, 1, 0, r, 0, 0, 0), "点(6,1) 在矩形外");
    check(hit_overlap(make_point(), 0, 2, 0, r, 0, 0, 0), "点(0,2) 在矩形边上");
    check(!hit_overlap(make_point(), 0, 2.1f, 0, r, 0, 0, 0), "点(0,2.1) 在矩形外");
    check(hit_overlap(make_point(), 1, 4, 0, r, 0, 0, half_pi),
          "旋转 90° 后，点(1,4) 在矩形内");
    check(!hit_overlap(make_point(), 5.1f, 0, 0, r, 0, 0, half_pi),
          "旋转 90° 后，点(5.1,0) 在矩形外");

    // ---- ③ 圆 vs 矩形（精确）----
    const hit_entry c2 = make_ellipse(2, 2);
    check(hit_overlap(c2, 6, 0, 0, r, 0, 0, 0), "半径 2 的圆在 (6,0) 碰到矩形");
    check(!hit_overlap(c2, 8, 0, 0, r, 0, 0, 0), "半径 2 的圆在 (8,0) 碰不到矩形");
    check(hit_overlap(c2, 6, 2, 0, r, 0, 0, 0), "圆在角上 (6,2) 碰到矩形");
    check(!hit_overlap(c2, 6.5f, 3.5f, 0, r, 0, 0, 0),
          "圆在 (6.5,3.5) 离角 1.5√2 > 2，碰不到");

    // ---- ④ 圆 vs 椭圆（最短距离）----
    const hit_entry big = make_ellipse(8, 3);
    check(hit_overlap(c2, 10, 0, 0, big, 0, 0, 0),
          "圆(10,0) 与椭圆相切 ⇒ 算相交");
    check(!hit_overlap(c2, 10.1f, 0, 0, big, 0, 0, 0),
          "圆(10.1,0) 稍外 ⇒ 不算相交");
    check(hit_overlap(c2, 0, 5, 0, big, 0, 0, 0),
          "圆(0,5) 与椭圆的短轴端相切 ⇒ 算相交");

    // 共同点 (4.5, 0.8125) 严格在两形状内部：椭圆式=0.9765625，圆距离²=0.94140625。
    const hit_entry thin = make_ellipse(8, 1);
    const hit_entry c1 = make_ellipse(1, 1);
    check(hit_overlap(c1, 4.75f, 1.75f, 0, thin, 0, 0, 0),
          "斜向圆-椭圆严格内部交叠，不能漏判");
    check(hit_overlap(thin, 0, 0, 0, c1, 4.75f, 1.75f, 0),
          "严格内部交叠交换参数仍命中");
    for (const float angle : {quarter_pi, 1.2f, -half_pi}) {
        const float cx = 4.75f * std::cos(angle) - 1.75f * std::sin(angle);
        const float cy = 4.75f * std::sin(angle) + 1.75f * std::cos(angle);
        check(hit_overlap(c1, cx, cy, 0, thin, 0, 0, angle),
              "整体旋转后的严格内部交叠仍命中");
        check(hit_overlap(thin, 0, 0, angle, c1, cx, cy, 0),
              "整体旋转并交换参数仍命中");
    }
    check(!hit_overlap(c1, 8, 2, 0, thin, 0, 0, 0),
          "斜向有明确分离轴的圆-椭圆不命中");
    check(!hit_overlap(thin, 0, 0, 0, c1, 8, 2, 0),
          "斜向分离交换参数仍不命中");
    // 沿法向 (1/8, 1) 分离，即便两 AABB 的内部重叠。
    const float co = std::cos(quarter_pi);
    const float si = std::sin(quarter_pi);
    const float miss_x = 7 * co - 1.875f * si;
    const float miss_y = 7 * si + 1.875f * co;
    check(!hit_overlap(thin, 0, 0, quarter_pi, c1, miss_x, miss_y, 0) &&
          !hit_overlap(c1, miss_x, miss_y, 0, thin, 0, 0, quarter_pi),
          "整体旋转后的斜向分离，两个方向均不命中");

    // 椭圆在 (64,27) 的单位外法线为 (3/5,4/5)，圆心沿其外移 5。
    const hit_entry oblique = make_ellipse(80, 45);
    const hit_entry c5 = make_ellipse(5, 5);
    check(hit_overlap(c5, 67, 31, 0, oblique, 0, 0, 0) &&
          hit_overlap(oblique, 0, 0, 0, c5, 67, 31, 0),
          "斜向外切，两个方向均命中");
    check(!hit_overlap(c5, 67, 31.125f, 0, oblique, 0, 0, 0),
          "斜向外切后沿外法线有正位移，判定分离");

    // (100,432) 在椭圆上，沿外法线偏移 (3,4) 恰好到圆心。
    const hit_entry tangent_ellipse = make_ellipse(260, 468);
    constexpr float tangent_x = 103.0f;
    constexpr float tangent_y = 436.0f;
    const float inward_y = std::nextafter(tangent_y, 0.0f);
    const float outward_y = std::nextafter(tangent_y, 437.0f);
    check(hit_overlap(tangent_ellipse, 0, 0, 0, c5, tangent_x, tangent_y, 0),
          "精确斜切：椭圆对圆命中");
    check(hit_overlap(c5, tangent_x, tangent_y, 0, tangent_ellipse, 0, 0, 0),
          "精确斜切：圆对椭圆命中");
    check(hit_overlap(tangent_ellipse, 0, 0, 0, c5, tangent_x, inward_y, 0),
          "斜切内移 1 float ULP：椭圆对圆命中");
    check(hit_overlap(c5, tangent_x, inward_y, 0, tangent_ellipse, 0, 0, 0),
          "斜切内移 1 float ULP：圆对椭圆命中");
    check(!hit_overlap(tangent_ellipse, 0, 0, 0, c5, tangent_x, outward_y, 0),
          "斜切外移 1 float ULP：椭圆对圆分离");
    check(!hit_overlap(c5, tangent_x, outward_y, 0, tangent_ellipse, 0, 0, 0),
          "斜切外移 1 float ULP：圆对椭圆分离");

    check(!hit_overlap(c2, 0, 5.1f, 0, big, 0, 0, 0),
          "短轴边界之外仍分离");
    check(hit_overlap(make_ellipse(3, 3), 0, 0, 1.2f, c2, 3, 4, -half_pi),
          "圆-圆 3-4-5 外切，旋转不改变边界");
    check(!hit_overlap(make_ellipse(3, 3), 0, 0, 0, c2, 3.1f, 4, 0),
          "圆-圆相切稍外仍分离");
    const hit_entry zero = make_ellipse(0, 0);
    check(hit_overlap(zero, 0, 0, 0, zero, 0, 0, 0),
          "两个零半径圆同心仍相交");
    check(!hit_overlap(zero, 0.1f, 0, 0, zero, 0, 0, 0),
          "两个零半径圆异心不相交");
    check(hit_overlap(zero, 8, 0, 0, thin, 0, 0, 0),
          "零半径圆在椭圆端点仍相交");
    check(!hit_overlap(zero, 8.1f, 0, 0, thin, 0, 0, 0),
          "零半径圆在椭圆之外仍分离");
    const hit_entry vertical = make_ellipse(0, 3);
    check(hit_overlap(c1, 0.75f, 3.5f, 0, vertical, 0, 0, 0),
          "圆与退化竖线段端部严格交叠不漏判");
    check(hit_overlap(vertical, 0, 0, 0, c1, 0.75f, 3.5f, 0),
          "退化线段与圆交换参数仍命中");
    check(hit_overlap(c1, 1, 1, 0, vertical, 0, 0, 0),
          "圆与退化线段侧边相切仍相交");
    check(!hit_overlap(c1, 1.01f, 1, 0, vertical, 0, 0, 0),
          "圆在退化线段侧边之外仍分离");
    check(hit_overlap(c1, 3.5f, 0.75f, 0, make_ellipse(3, 0), 0, 0, 0),
          "横线段端部严格交叠不漏判");
    check(hit_overlap(zero, 0, 2, 0, vertical, 0, 0, 0),
          "零半径圆在退化线段上仍相交");
    check(!hit_overlap(zero, 0.1f, 2, 0, vertical, 0, 0, 0),
          "零半径圆在线段之外仍分离");
    const hit_entry offset_segment = make_ellipse(0, 3, 2, -1);
    const float end_x = 2.75f * co - 2.5f * si;
    const float end_y = 2.75f * si + 2.5f * co;
    check(hit_overlap(c1, end_x, end_y, 0, offset_segment, 0, 0, quarter_pi),
          "旋转并偏移的退化线段端部仍命中");

    // ---- ⑤ 椭圆 vs 椭圆（保守）----
    const hit_entry ea = make_ellipse(8, 3);
    check(hit_overlap(ea, 0, 0, 0, ea, 12, 0, 0),
          "两个 8×3 椭圆相距 12（真实相交）⇒ 报相交");
    check(!hit_overlap(ea, 0, 0, 0, ea, 17, 0, 0),
          "相距 17（真实分离）⇒ 报分离");
    // 这一条是**保守的代价**：真实分离（3+3=6 < 9），退化成圆后会报相交
    check(hit_overlap(ea, 0, 0, 0, ea, 0, 9, 0),
          "相距 9（真实分离，但退化圆后报相交）⇒ 保守，宁可多判");
    check(hit_overlap(ea, 0, 0, 0, ea, 0, 5, 0),
          "相距 5（真实相交）⇒ 报相交");

    // ---- 椭圆 vs 矩形（保守）----
    const hit_entry r4 = make_rect(4, 4);
    check(hit_overlap(ea, 0, 0, 0, r4, 10, 0, 0),
          "椭圆(8×3) 与矩形(10,0) 相切 ⇒ 报相交（退化圆）");
    check(!hit_overlap(ea, 0, 0, 0, r4, 20, 0, 0),
          "矩形在 (20,0) ⇒ 报分离");

    // ---- ⑥ 矩形 vs 矩形（SAT）----
    const hit_entry r10x4 = make_rect(10, 4);
    check(hit_overlap(r10x4, 0, 0, 0, r10x4, 9, 0, 0),
          "两个 10×4 相距 9 ⇒ 相交");
    check(!hit_overlap(r10x4, 0, 0, 0, r10x4, 11, 0, 0),
          "相距 11 ⇒ 分离");
    // A 旋转 90° 后变成 4 宽 × 10 高（x ∈ [-2,2]，y ∈ [-5,5]）
    check(hit_overlap(r10x4, 0, 0, half_pi, r10x4, 3, 0, 0),
          "A 旋转 90° 后与 (3,0) 的矩形相交");
    // B 在 (5,0) 时 x ∈ [0,10]，与 A 的 [-2,2] 仍然重叠 ⇒ 相交（不是分离）
    check(hit_overlap(r10x4, 0, 0, half_pi, r10x4, 5, 0, 0),
          "A 旋转 90° 后与 (5,0) 的矩形仍然相交（x 重叠 0..2）");
    // 真正分离：B 在 (8,0) ⇒ x ∈ [3,13]，与 A 的 [-2,2] 不相交
    check(!hit_overlap(r10x4, 0, 0, half_pi, r10x4, 8, 0, 0),
          "A 旋转 90° 后与 (8,0) 的矩形分离");
    check(hit_overlap(r10x4, 0, 0, quarter_pi, r10x4, 0, 0, quarter_pi),
          "两个 45° 的矩形同心 ⇒ 相交");

    // ---- ⑦ AABB ----
    const hit_entry circle5 = make_ellipse(5, 5);
    const hit_aabb b0 = hit_world_aabb(circle5, 100, 100, 0);
    const hit_aabb b1 = hit_world_aabb(circle5, 100, 100, 1.234f);
    check(near(b0.min_x, 95) && near(b0.max_y, 105), "圆 AABB = 中心 ± 5");
    check(near(b1.min_x, 95) && near(b1.max_y, 105),
          "圆的 AABB 与角度无关（跳过三角函数）");

    const hit_aabb b2 = hit_world_aabb(make_rect(10, 4), 0, 0, 0);
    check(near(b2.min_x, -5) && near(b2.max_y, 2), "10×4 矩形 rot=0 的 AABB");
    const hit_aabb b3 = hit_world_aabb(make_rect(10, 4), 0, 0, half_pi);
    check(near(b3.min_x, -2) && near(b3.max_y, 5), "10×4 矩形 rot=90° 的 AABB");
    const hit_aabb b4 = hit_world_aabb(make_rect(10, 4), 0, 0, quarter_pi);
    check(near(b4.max_x, 4.9497f) && near(b4.max_y, 4.9497f),
          "10×4 矩形 rot=45° 的 AABB = ±4.9497");

    const hit_aabb b5 = hit_world_aabb(make_ellipse(8, 3, 10, 0), 0, 0, half_pi);
    check(near(b5.min_x, -3) && near(b5.max_y, 18),
          "偏移(10,0) + rot=90° ⇒ 中心(0,10)，AABB 宽 6 高 16");

    const hit_aabb square = hit_world_aabb(make_rect(2, 2), 30.75f, 10, quarter_pi);
    check(near(square.max_x, 32.164214f) && near(square.min_y, 8.585786f),
          "旋转正方形 AABB 包含旋转后伸出的角");
    check(hit_overlap(make_rect(2, 2), 30.75f, 10, quarter_pi,
                      make_point(), 32, 10, 0),
          "跨格点在旋转正方形内部，窄相命中");

    // ---- 点 vs 点 ----
    check(hit_overlap(make_point(), 3, 4, 0, make_point(), 3, 4, 0),
          "同一个坐标的两个点 ⇒ 相交");
    check(!hit_overlap(make_point(), 3, 4, 0, make_point(), 3.001f, 4, 0),
          "相差 0.001 的两个点 ⇒ 不相交（点没有半径）");

    std::printf("\n%s（失败 %d 项）\n", failures == 0 ? "全部通过" : "有失败",
                failures);
    return failures == 0 ? 0 : 1;
}
