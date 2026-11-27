#pragma once

// =============================================================================
// script/reload_preflight.hpp
//
// 热重载预检：只读文件、只编译、不执行、不开第二 Lua 状态。
//
// scripts 预检结果供帧尾提交使用。
// =============================================================================

#include <cstddef>
#include <cstdint>
#include <set>
#include <string>
#include <string_view>
#include <vector>

namespace wag::script {

struct state;

enum class reload_scope : std::uint8_t { scripts };

/// 只接受 "scripts"；大小写敏感、不接受空白。
[[nodiscard]] bool parse_reload_scope(std::string_view text,
                                      reload_scope& out) noexcept;

struct reload_error {
    std::string path;     ///< 相对 Luminosa 的路径，或 "Luminosa"
    std::string message;  ///< 人类可读原因
};

struct reload_source {
    std::string path;     ///< 相对 Luminosa 的 .lua 路径
    std::string source;   ///< 预检时读入的字节（提交时用同一份）
};

struct preflight_result {
    bool ok = false;
    reload_scope scope = reload_scope::scripts;
    std::size_t checked = 0;
    std::vector<reload_error> errors;
    std::vector<reload_source> sources;
    std::string bootstrap_path;
    std::string root_key;
    std::string physical_root_key;
    std::set<std::string, std::less<>> case_sensitive_root_parents;
    std::set<std::string, std::less<>> case_sensitive_dirs;
#ifndef _WIN32
    std::set<std::string, std::less<>> captured_dirs;
#endif
};

/// 预检 `<install_root>/Luminosa` 下的全部 .lua。
///
/// 规则：
/// · 递归扫描；跳过符号链接；
/// · 必须有 `WagLib/init.lua`；各层目录缺失是允许的；
/// · 每个文件用当前 Lua 状态 luaL_loadbuffer 编译，**不执行**；
/// · 源码缓存与错误清单一起返回；
/// · 不在第一个错误处停。
preflight_result preflight_scripts(state& script_state,
                                   const std::string& install_root);

bool reload_root_is_case_sensitive(const preflight_result& candidate);

/// 把预检缓存安装成新 Lua 状态的模块搜索器（提交用）。
///
/// 在 Lua 文件搜索槽按 package.path 解析，受管路径只查预检字节；
/// 不移动预载、自定义及原生模块搜索器。
///
/// 必须在 initialize_script_runtime 之后、执行引导脚本之前调用。
void install_cached_modules(state& script_state,
                            const preflight_result& candidate);

} // namespace wag::script
