// =============================================================================
//  bench/pool_check.cpp
//
//  容器池的验证程序（不依赖图形/脚本；链接容器及其错误、日志和诊断模块）。
//
//  【它验证什么】
//    ① 64 B 结构体与句柄布局（编译期 static_assert 已在 container.hpp 里）
//    ② 每池恰好 32767：第 32767 个成功，第 32768 个失败（try_allocate 返回空）
//    ③ kill 立即使句柄不可用；dead 槽仍占用，回收前不能重新分配（R21.2）
//    ④ 回收后代号 +1：旧句柄失效，新句柄可用
//    ⑤ 80% 预警：进入区间记一次，回落再升上来再记一次（R22）
//    ⑥ 多池：池 id 单调、句柄按池路由
//    ⑦ 活槽遍历：稀疏池、触顶后的槽位空洞、kill 与回收复用
//    ⑧ 原生池满／旧句柄错误由 check_pool 单独启动进程，核对诊断与退出结果
//
//  【怎么跑】
//    cmake -S . -B build/pool-check -DWAG_NO_EXTERNAL_DEPS=ON -DWAG_DEPLOY_RUNTIME=OFF
//    cmake --build build/pool-check --target check_pool
// =============================================================================

#include "container/pool.hpp"
#include "log/log.hpp"

#include <cstdio>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

namespace {

int failures = 0;

void check(bool ok, const char* what) {
    std::printf("%s  %s\n", ok ? "[ok]  " : "[FAIL]", what);
    if (!ok) {
        ++failures;
    }
}

std::size_t count_substring_in_file(const std::string& path,
                                    const std::string& needle) {
    std::ifstream in(path, std::ios::binary);
    std::size_t n = 0;
    std::string line;
    while (std::getline(in, line)) {
        if (line.find(needle) != std::string::npos) {
            ++n;
        }
    }
    return n;
}

// 原生错误会终止进程，check_pool 从外部核对退出与诊断。
int run_child(const char* mode) {
    // 只向 stderr 写诊断，避免子进程污染父进程的日志断言。
    wag::log::init(".", true, wag::log::mode::non_interactive);
    wag::container::container_pool_set set;
    const std::uint32_t pid = set.create_pool("child");

    if (std::strcmp(mode, "--expect-full") == 0) {
        for (std::uint32_t i = 0; i <= wag::container::pool_capacity; ++i) {
            wag::container::handle h;
            (void)set.allocate(pid, h);
        }
        return 0; // 不应该到达：第 32768 次必须 abort
    }

    if (std::strcmp(mode, "--expect-stale") == 0) {
        wag::container::handle h;
        (void)set.allocate(pid, h);
        set.kill(h);
        set.recycle_dead();
        wag::container::handle replacement;
        (void)set.allocate(pid, replacement);
        (void)set.get(h); // 同槽已复用，旧代号仍不能访问新容器。
        return 0;         // 不应该到达
    }

    return 2;
}

} // namespace

int main(int argc, char** argv) {
    // 【为什么要关掉 stdout 缓冲】验证程序会故意触发原生错误（abort），
    // 缓冲里的输出会跟着丢失 —— 关掉缓冲才能看到"死在哪一条"。
    std::setvbuf(stdout, nullptr, _IONBF, 0);

    if (argc >= 2) {
        return run_child(argv[1]);
    }

    wag::log::init(".", false, wag::log::mode::non_interactive);

    using namespace wag::container;

    container_pool_set set;
    const std::uint32_t pid = set.create_pool("bullets");
    check(pid == 0, "第一个池的 id 是 0");
    check(set.pool_count() == 1, "池数为 1");

    container_pool& pool = set.pool(pid);
    check(pool.capacity() == 32767, "容量是 32767");
    check(pool.alive_count() == 0, "初始存活数为 0");

    // ---- ② 填满 32767 ----
    std::vector<handle> hs;
    hs.reserve(pool_capacity);
    bool all_ok = true;
    bool order_ok = true;
    for (std::uint32_t i = 0; i < pool_capacity; ++i) {
        handle h = invalid_handle;
        container* c = set.allocate(pid, h);
        if (c == nullptr || h == invalid_handle) {
            all_ok = false;
            break;
        }
        if (handle_pool(h) != pid || handle_index(h) != i || handle_gen(h) != 1) {
            order_ok = false;
        }
        hs.push_back(h);
    }
    check(all_ok, "32767 次分配全部成功");
    check(order_ok, "下标按 0..32766 递增、代号从 1 起、池 id 正确");
    check(pool.alive_count() == 32767, "存活数达到 32767");
    check(pool.warn_entries() == 1, "80% 预警进入了一次");

    handle extra = invalid_handle;
    check(pool.try_allocate(extra) == nullptr, "第 32768 个分配失败（池满）");
    check(extra == invalid_handle, "池满时输出句柄被复位为 invalid");

    // ---- ③ 标记 dead 不算空位 ----
    const handle h0 = hs[0];
    check(pool.try_get(h0) != nullptr, "kill 前句柄可用");
    set.kill(h0);
    check(pool.try_get(h0) == nullptr, "kill 后旧句柄立即不可用");
    const object_counts pending = pool.count_objects(std::nullopt);
    check(pending.live == pool_capacity - 1, "kill 后 Live 减少一项");
    check(pending.occupied == pool_capacity, "kill 后槽位仍被占用");
    extra = invalid_handle;
    check(pool.try_allocate(extra) == nullptr,
          "回收之前不能复用 dead 槽（R21.2）");

    // ---- ④ 回收后代号 +1 ----
    set.recycle_dead();
    const object_counts reclaimed = pool.count_objects(std::nullopt);
    check(reclaimed.live == pool_capacity - 1 && reclaimed.occupied == reclaimed.live,
          "回收后释放槽位，Live 不再变化");
    check(pool.try_get(h0) == nullptr, "回收后旧句柄仍不可用");

    handle h_new = invalid_handle;
    container* c_new = set.allocate(pid, h_new);
    check(c_new != nullptr && pool.try_get(h_new) == c_new, "新句柄可访问新容器");
    check(handle_pool(h_new) == handle_pool(h0) && handle_index(h_new) == handle_index(h0),
          "回收后复用同一池的同一槽");
    check(handle_gen(h_new) == handle_gen(h0) + 1, "复用的槽代号 +1");
    check(pool.try_get(h0) == nullptr, "复用后旧句柄不能访问新容器");
    check(pool.alive_count() == 32767, "存活数回到 32767");

    // ---- ⑤ 80% 预警：回落再升上来再记一次 ----
    const std::uint32_t drop = 6554; // 32767 - 6554 = 26213 < 26214
    for (std::uint32_t i = 1; i <= drop; ++i) {
        set.kill(hs[i]);
    }
    set.recycle_dead();
    check(pool.alive_count() == 32767 - drop, "批量回收后降到 80% 以下");

    for (std::uint32_t i = 0; i < drop; ++i) {
        handle h = invalid_handle;
        (void)set.allocate(pid, h);
        hs[handle_index(h)] = h;
    }
    check(pool.warn_entries() == 2, "重新升到 80% 后再记一次");

    // ---- ⑥ 多池 ----
    const std::uint32_t pid2 = set.create_pool("particles");
    check(pid2 == 1, "第二个池 id 是 1（单调、不复用）");

    handle h2 = invalid_handle;
    check(set.allocate(pid2, h2) != nullptr, "第二个池可以独立分配");
    check(handle_pool(h2) == 1, "句柄里带的是第二个池的 id");
    check(set.get(h2) != nullptr, "按句柄路由到正确的池");
    check(set.get(hs[7000]) != nullptr, "第一个池里未被回收的句柄仍然可用");

    // 第二个池的代号递增
    for (std::uint32_t round = 2; round <= 4; ++round) {
        set.kill(h2);
        set.recycle_dead();
        handle hh = invalid_handle;
        (void)set.allocate(pid2, hh);
        h2 = hh;
        if (handle_gen(h2) != round) {
            check(false, "第二个池的代号没有按 2/3/4 递增");
            break;
        }
    }
    check(handle_gen(h2) == 4, "第二个池回收三次后代号为 4");

    // ---- ⑦ 活槽遍历 ----
    const auto live_slots = [](const container_pool& p) {
        std::vector<const container*> live;
        p.for_each_live([&](const container& c) { live.push_back(&c); });
        return live;
    };

    const container_pool& sparse = set.pool(pid2);
    check(live_slots(sparse) == std::vector{&sparse.at(0)},
          "稀疏池只遍历已分配的活槽");

    std::vector<handle> sparse_handles{h2};
    for (std::uint32_t i = 1; i <= 15; ++i) {
        handle h = invalid_handle;
        (void)set.allocate(pid2, h);
        sparse_handles.push_back(h);
    }
    for (std::uint32_t i = 1; i < 14; ++i) {
        set.kill(sparse_handles[i]);
    }
    const auto sparse_remaining = std::vector{&sparse.at(0), &sparse.at(14), &sparse.at(15)};
    check(live_slots(sparse) == sparse_remaining, "稀疏池跳过 dead 槽并保留内部活槽");
    set.recycle_dead();
    check(sparse.alive_count() == 3 && sparse.peak_alive() == 16,
          "当前占用为 3，历史峰值仍为 16");
    check(live_slots(sparse) == sparse_remaining, "稀疏池回收后跨过空洞，访问顺序不变");

    handle sparse_reused = invalid_handle;
    (void)set.allocate(pid2, sparse_reused);
    check(handle_index(sparse_reused) == 13 &&
              handle_gen(sparse_reused) == handle_gen(sparse_handles[13]) + 1 &&
              set.try_get(sparse_handles[13]) == nullptr,
          "稀疏池先复用内部空槽，旧句柄保持失效");
    check(live_slots(sparse) ==
              std::vector{&sparse.at(0), &sparse.at(13), &sparse.at(14), &sparse.at(15)},
          "稀疏池复用槽按下标插回访问序列");

    for (const handle h : {h2, sparse_reused, sparse_handles[14], sparse_handles[15]}) {
        set.kill(h);
    }
    check(live_slots(sparse).empty(), "全部标死的稀疏池不访问任何槽");
    set.recycle_dead();
    check(live_slots(sparse).empty(), "历史前缀非零的空池不访问任何槽");

    for (std::uint32_t i = 1; i < pool_capacity - 1; ++i) {
        set.kill(hs[i]);
    }
    const auto remaining = std::vector{&pool.at(0), &pool.at(pool_capacity - 1)};
    check(live_slots(pool) == remaining, "kill 后立即跳过 dead 槽");
    set.recycle_dead();
    check(live_slots(pool) == remaining, "曾满池回收后跨过空洞，仍遍历最高活槽");

    handle reused = invalid_handle;
    (void)set.allocate(pid, reused);
    check(live_slots(pool) ==
              std::vector{&pool.at(0), &pool.at(pool_capacity - 2), &pool.at(pool_capacity - 1)},
          "回收复用的槽按下标顺序重新进入遍历");

    // ---- 日志里应当恰好有两条 80% 预警 ----
    wag::log::shutdown();
    const std::size_t warns = count_substring_in_file("engine.log", "达 80%");
    check(warns == 2, "日志里恰好两条 80% 预警");

    std::printf("\n%s（失败 %d 项）\n", failures == 0 ? "全部通过" : "有失败",
                failures);
    return failures == 0 ? 0 : 1;
}
