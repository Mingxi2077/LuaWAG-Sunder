#include "script/reload_preflight.hpp"

#include "devtools/seam.hpp"
#include "script/state.hpp"
#include "platform/utf8_path.hpp"

#include <lua.hpp>

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <optional>
#include <system_error>

namespace wag::script {
namespace {

namespace fs = std::filesystem;

void add_error(preflight_result& out, std::string path, std::string message) {
    out.errors.push_back(reload_error{std::move(path), std::move(message)});
}

#ifdef _WIN32
std::string windows_fold(std::wstring text) {
    const int len = static_cast<int>(text.size());
    const int size = LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_UPPERCASE,
                                   text.data(), len, nullptr, 0, nullptr, nullptr, 0);
    if (size > 0) {
        std::wstring upper(size, L'\0');
        if (LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_UPPERCASE,
                          text.data(), len, upper.data(), size, nullptr, nullptr, 0)) {
            return wag::paths::narrow_utf8(upper);
        }
    }
    return wag::paths::narrow_utf8(text);
}
#endif

bool lua_source_extension(const fs::path& path) {
#ifdef _WIN32
    return windows_fold(path.extension().wstring()) == ".LUA";
#else
    return path.extension() == ".lua";
#endif
}

bool record_directory_mode(preflight_result& out, const fs::path& directory,
                           std::set<std::string, std::less<>>& modes,
                           std::string_view key, const std::string& display) {
#ifdef _WIN32
    const auto handle = CreateFileW(directory.c_str(), FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS, nullptr);
    if (handle == INVALID_HANDLE_VALUE) {
        add_error(out, display, std::system_category().message(static_cast<int>(GetLastError())));
        return false;
    }
    // The Win32 structure is a single ULONG; older SDK targets omit its typedef.
    ULONG flags = 0;
    const bool queried = GetFileInformationByHandleEx(
        handle, FileCaseSensitiveInfo, &flags, sizeof(flags)) != 0;
    const auto error = queried ? ERROR_SUCCESS : GetLastError();
    CloseHandle(handle);
    if (queried && (flags & FILE_CS_FLAG_CASE_SENSITIVE_DIR)) {
        modes.emplace(key);
    } else if (!queried && error != ERROR_INVALID_PARAMETER &&
               error != ERROR_NOT_SUPPORTED && error != ERROR_INVALID_FUNCTION) {
        add_error(out, display, std::system_category().message(static_cast<int>(error)));
        return false;
    }
#else
    (void)out;
    (void)directory;
    (void)modes;
    (void)key;
    (void)display;
#endif
    return true;
}

template<class CaseSensitive>
std::string file_key(const fs::path& path, CaseSensitive is_case_sensitive) {
#ifdef _WIN32
    std::string result = path.has_root_path() ? windows_fold(path.root_path().generic_wstring()) : "";
    for (const auto& component : path.relative_path()) {
        std::wstring name = component.wstring();
        if (name.empty()) continue;
        const auto part = is_case_sensitive(result)
            ? wag::paths::narrow_utf8(name) : windows_fold(std::move(name));
        if (!result.empty() && result.back() != '/') result.push_back('/');
        result += part;
    }
    return result;
#else
    (void)is_case_sensitive;
    return path.generic_string();
#endif
}

fs::path absolute_normal_path(const fs::path& path, std::error_code& ec) {
#ifdef _WIN32
    // Match Win32's lexical rules without consulting files that may have changed
    // after capture. Intermediate and final components have different rules.
    const auto input = path.native();
    if (input.size() >= 4 && input[0] == L'\\' && input[1] == L'\\' &&
        input[2] == L'?' && input[3] == L'\\') {
        if (input.find(L'/') != std::wstring::npos ||
            input.find(L"\\\\", 4) != std::wstring::npos) {
            ec = std::make_error_code(std::errc::invalid_argument);
            return {};
        }
        ec.clear();
        if (input.size() >= 8 && _wcsnicmp(input.c_str(), L"\\\\?\\UNC\\", 8) == 0) {
            return fs::path(L"\\\\" + input.substr(8));
        }
        if (input.size() >= 6 && input[5] == L':') return fs::path(input.substr(4));
        ec = std::make_error_code(std::errc::not_supported);
        return {};
    }
    const DWORD size = GetFullPathNameW(input.c_str(), 0, nullptr, nullptr);
    if (size == 0) {
        ec = std::error_code(static_cast<int>(GetLastError()), std::system_category());
        return {};
    }
    std::wstring result(size, L'\0');
    const DWORD length = GetFullPathNameW(input.c_str(), size, result.data(), nullptr);
    if (length == 0 || length >= size) {
        ec = length == 0
            ? std::error_code(static_cast<int>(GetLastError()), std::system_category())
            : std::make_error_code(std::errc::filename_too_long);
        return {};
    }
    result.resize(length);
    ec.clear();
    return fs::path(result);
#else
    return fs::absolute(path, ec).lexically_normal();
#endif
}

std::string capture_root_key(preflight_result& out, const fs::path& root) {
    auto& modes = out.case_sensitive_root_parents;
    auto exact = [&modes](const auto& parent) { return modes.contains(parent); };
#ifdef _WIN32
    auto parent = root.root_path();
    for (const auto& name : root.relative_path()) {
        if (!record_directory_mode(out, parent, modes, file_key(parent, exact), "Luminosa")) {
            return {};
        }
        parent /= name;
    }
#endif
    return file_key(root, exact);
}

bool inside(std::string_view path, std::string_view base) {
    return path == base || (path.starts_with(base) && path[base.size()] == '/');
}

bool is_exact(lua_State* L, int modes, const std::string& parent) {
    lua_getfield(L, modes, parent.c_str());
    const bool exact = lua_toboolean(L, -1) != 0;
    lua_pop(L, 1);
    return exact;
}

std::optional<fs::path> managed_path(lua_State* L, const fs::path& requested) {
    const std::string_view base = lua_tostring(L, lua_upvalueindex(3));
    const std::string_view physical_base = lua_tostring(L, lua_upvalueindex(4));
    std::error_code ec;
#ifdef _WIN32
    const auto raw = requested.native();
    const bool extended = raw.size() >= 4 && raw[0] == L'\\' && raw[1] == L'\\' &&
                          raw[2] == L'?' && raw[3] == L'\\';
#endif
    auto normal = absolute_normal_path(requested, ec);
    if (ec || normal.filename().empty()) return std::nullopt;
#ifdef _WIN32
    // An explicit unnamed data stream is the captured file, not a custom suffix.
    // Normalize the whole path first: a dot before the stream suffix is significant.
    auto leaf = normal.filename().wstring();
    const auto stream = leaf.find(L':');
    if (stream != std::wstring::npos) {
        const auto base = leaf.substr(0, stream);
        const auto suffix = windows_fold(leaf.substr(stream));
        const bool unnamed = suffix == "::$DATA";
        if (!unnamed) return std::nullopt;
        leaf = base;
        normal.replace_filename(leaf);
    }
#endif
    const auto relative = [](const fs::path& path, std::string_view root) {
        auto part = path.begin();
        for (const auto& component : wag::paths::path_from_utf8(root)) {
            (void)component;
            ++part;
        }
        fs::path result;
        for (; part != path.end(); ++part) result /= *part;
        return result;
    };
    auto exact = [L](const auto& parent) { return is_exact(L, lua_upvalueindex(6), parent); };
    if (inside(file_key(normal, exact), base)) return relative(normal, base);

#ifdef _WIN32
    if (extended) return std::nullopt;
#endif

    const auto physical = fs::weakly_canonical(normal, ec);
    if (!ec && inside(file_key(physical, exact), physical_base)) {
        return relative(physical, physical_base);
    }
    return std::nullopt;
}

#ifndef _WIN32
// POSIX must traverse a directory before ".." can leave it. Inside Luminosa
// that directory belongs to the candidate, even if the live tree has changed.
std::optional<fs::path> walk_candidate_parents(lua_State* L, const fs::path& requested) {
    std::error_code ec;
    const auto absolute = fs::absolute(requested, ec);
    if (ec) return std::nullopt;
    const fs::path logical(lua_tostring(L, lua_upvalueindex(3)));
    const fs::path physical(lua_tostring(L, lua_upvalueindex(4)));
    auto dir = absolute.root_path();
    auto parents = absolute.parent_path().relative_path();
    for (const auto& base : {logical, physical}) {
        if (inside(absolute.generic_string(), base.native())) {
            dir = physical;
            parents = absolute.parent_path().lexically_relative(base);
            break;
        }
    }
    for (const auto& part : parents) {
        if (part == ".") continue;
        if (part == "..") {
            dir = dir.parent_path();
            continue;
        }
        dir /= part;
        if (dir == logical) dir = physical;
        if (dir == physical) continue;
        if (inside(dir.native(), physical.native())) {
            const auto key = dir.lexically_relative(physical).native();
            lua_getfield(L, lua_upvalueindex(7), key.c_str());
            const bool captured = lua_toboolean(L, -1);
            lua_pop(L, 1);
            if (!captured) return std::nullopt;
        } else {
            dir = fs::canonical(dir, ec);
            if (ec || !fs::is_directory(dir, ec)) return std::nullopt;
        }
    }
    return dir / absolute.filename();
}
#endif

int load_candidate(lua_State* L, const char* filename) {
    const auto requested = wag::paths::path_from_utf8(filename);
    std::optional<fs::path> relative;
#ifndef _WIN32
    if (lua_source_extension(requested) &&
        std::find(requested.begin(), requested.end(), "..") != requested.end()) {
        if (const auto walked = walk_candidate_parents(L, requested)) {
            relative = managed_path(L, *walked);
        }
        if (!relative) {
            // Only a live external file may satisfy this template after a
            // candidate miss. Resolve its original spelling with POSIX lookup.
            std::error_code ec;
            const auto live = fs::canonical(requested, ec);
            if (ec || inside(live.native(), lua_tostring(L, lua_upvalueindex(4)))) return -1;
        }
    } else
#endif
    {
        relative = managed_path(L, requested);
    }
    if (relative) {
        const auto key = file_key(*relative, [L](const std::string& parent) {
            return is_exact(L, lua_upvalueindex(5), parent);
        });
        lua_getfield(L, lua_upvalueindex(2), key.c_str());
        if (!lua_isnil(L, -1)) {
            lua_rawgeti(L, -1, 1);
            lua_rawgeti(L, -2, 2);
            size_t size = 0;
            const char* bytes = lua_tolstring(L, -2, &size);
            return luaL_loadbuffer(L, bytes, size, lua_tostring(L, -1));
        }
        lua_pop(L, 1);
        // Explicit templates with another suffix are outside the source capture.
        if (lua_source_extension(wag::paths::path_from_utf8(key))) return -1;
    }
    // Keep the ordinary LuaJIT file-loading behavior for external templates.
    auto* file = std::fopen(filename, "r");
    if (!file) return -1;
    std::fclose(file);
    return luaL_loadfile(L, filename);
}

int cached_module_searcher(lua_State* L) {
    const char* name = luaL_checkstring(L, 1);
    lua_getfield(L, lua_upvalueindex(1), "path");
    const char* path = lua_tostring(L, -1);
    if (!path) return luaL_error(L, "'package.path' must be a string");
    const char* module_path = luaL_gsub(L, name, ".", LUA_DIRSEP);
    luaL_Buffer misses;
    luaL_buffinit(L, &misses);
    while (*path) {
        if (*path == *LUA_PATHSEP) {
            ++path;
            continue;
        }
        const char* end = std::strchr(path, *LUA_PATHSEP);
        if (!end) end = path + std::strlen(path);
        const int top = lua_gettop(L);
        lua_pushlstring(L, path, static_cast<size_t>(end - path));
        const char* filename = luaL_gsub(L, lua_tostring(L, -1), LUA_PATH_MARK, module_path);
        const int status = load_candidate(L, filename);
        if (status == 0) return 1;
        if (status > 0) {
            return luaL_error(L, "error loading module '%s' from file '%s':\n\t%s",
                              name, filename, lua_tostring(L, -1));
        }
        lua_pushfstring(L, "\n\tno file '%s'", filename);
        lua_replace(L, top + 1);
        lua_settop(L, top + 1);
        luaL_addvalue(&misses);
        path = end;
    }
    luaL_pushresult(&misses);
    return 1;
}

struct suspend_automatic_gc {
    lua_State* L;
    bool running;
    explicit suspend_automatic_gc(lua_State* state)
        : L(state), running(lua_gc(L, LUA_GCISRUNNING, 0) != 0) {
        if (running) lua_gc(L, LUA_GCSTOP, 0);
    }
    ~suspend_automatic_gc() {
        if (running) lua_gc(L, LUA_GCRESTART, -1);
    }
};

} // namespace

bool parse_reload_scope(std::string_view text, reload_scope& out) noexcept {
    if (text == "scripts") {
        out = reload_scope::scripts;
        return true;
    }
    return false;
}

preflight_result preflight_scripts(state& script_state,
                                   const std::string& install_root) {
    preflight_result out;
    out.scope = reload_scope::scripts;

    std::error_code ec;
    const auto requested = wag::paths::path_from_utf8(install_root) / "Luminosa";
#ifdef _WIN32
    const auto base = absolute_normal_path(requested, ec);
#else
    const auto base = fs::absolute(requested, ec);
#endif
    const auto physical = ec ? fs::path{} : fs::canonical(base, ec);
    if (ec) {
        add_error(out, "Luminosa", ec.message());
        return out;
    }
    out.root_key = capture_root_key(out, base);
    if (!out.errors.empty()) return out;
    out.physical_root_key = physical == base ? out.root_key : capture_root_key(out, physical);
    if (!out.errors.empty() ||
        !record_directory_mode(out, base, out.case_sensitive_dirs, "", "Luminosa")) return out;

    std::vector<std::pair<std::string, fs::path>> files;

    fs::recursive_directory_iterator it(base, ec);
    const fs::recursive_directory_iterator end;
    if (ec) {
        add_error(out, "Luminosa", "目录扫描失败：" + ec.message());
        return out;
    }

    for (; it != end && !ec; it.increment(ec)) {
        const fs::directory_entry& entry = *it;
        const auto status = entry.symlink_status(ec);
        if (ec) break;
        if (!fs::is_directory(status) &&
            (!fs::is_regular_file(status) || !lua_source_extension(entry.path()))) {
            continue;
        }

        const auto rel = entry.path().lexically_relative(base);
        auto rel_text = wag::paths::utf8_from_path(rel);
#ifdef _WIN32
        std::replace(rel_text.begin(), rel_text.end(), '\\', '/');
#endif
        if (fs::is_directory(status)) {
#ifdef _WIN32
            const auto key = file_key(rel, [&out](const auto& parent) {
                return out.case_sensitive_dirs.contains(parent);
            });
            if (!record_directory_mode(out, entry.path(), out.case_sensitive_dirs, key, rel_text)) break;
#else
            out.captured_dirs.insert(std::move(rel_text));
#endif
            continue;
        }
        files.emplace_back(std::move(rel_text), entry.path());
    }
    if (ec) {
        add_error(out, "Luminosa", "目录扫描中断：" + ec.message());
        return out;
    }
    if (!out.errors.empty()) return out;

    std::sort(files.begin(), files.end(),
              [](const auto& a, const auto& b) { return a.first < b.first; });
    WAG_SEAM_MARK(devtools::reload_tag::scan_sorted);

    const auto source_key = [&out](const fs::path& path) {
        return file_key(path, [&out](const auto& parent) {
            return out.case_sensitive_dirs.contains(parent);
        });
    };
    const auto bootstrap_key = source_key(fs::path("WagLib/init.lua"));
    lua_State* const L = script_state.raw();
    if (L == nullptr) {
        add_error(out, "Luminosa", "Lua 状态未建立，无法预检");
        return out;
    }

    // luaL_loadbuffer may otherwise step the old VM's GC and run project __gc.
    const suspend_automatic_gc no_gc(L);
    for (const auto& [rel, full] : files) {
        if (source_key(wag::paths::path_from_utf8(rel)) == bootstrap_key) {
            out.bootstrap_path = rel;
        }

        WAG_SEAM_MARK(devtools::reload_tag::read_begin);
        std::ifstream in(full, std::ios::binary);
        if (!in) {
            WAG_SEAM_EVENT(resource, devtools::reload_tag::read_end, 0);
            add_error(out, rel, "文件无法打开");
            continue;
        }
        std::string source((std::istreambuf_iterator<char>(in)),
                           std::istreambuf_iterator<char>());
        WAG_SEAM_EVENT(resource, devtools::reload_tag::read_end,
                       static_cast<std::uint32_t>(source.size()));
        if (in.bad()) {
            add_error(out, rel, "文件读取失败");
            continue;
        }
        // 与 state::do_file 一致：剥掉 UTF-8 BOM。
        if (source.size() >= 3 &&
            static_cast<unsigned char>(source[0]) == 0xEF &&
            static_cast<unsigned char>(source[1]) == 0xBB &&
            static_cast<unsigned char>(source[2]) == 0xBF) {
            source.erase(0, 3);
        }

        out.sources.push_back(reload_source{rel, source});
        ++out.checked;

        const int top = lua_gettop(L);
        const std::string chunk = "@Luminosa/" + rel;
        WAG_SEAM_MARK(devtools::reload_tag::compile_begin);
        const int rc = luaL_loadbuffer(L, source.data(), source.size(),
                                       chunk.c_str());
        WAG_SEAM_MARK(devtools::reload_tag::compile_end);
        if (rc != 0) {
            const char* const message = lua_tostring(L, -1);
            add_error(out, rel,
                      message != nullptr ? message : "Lua 编译失败");
        }
        lua_settop(L, top);
    }

    if (out.bootstrap_path.empty()) {
        add_error(out, "WagLib/init.lua", "引导脚本缺失");
    }

    out.ok = out.errors.empty();
    return out;
}

void install_cached_modules(state& script_state,
                            const preflight_result& candidate) {
    lua_State* L = script_state.raw();
    lua_getglobal(L, "package");
    lua_getfield(L, -1, "loaders");
    lua_pushvalue(L, -2);
    lua_newtable(L);
    for (const auto& s : candidate.sources) {
        const auto key = file_key(wag::paths::path_from_utf8(s.path), [&candidate](const auto& parent) {
            return candidate.case_sensitive_dirs.contains(parent);
        });
        const std::string chunk = "@Luminosa/" + s.path;
        lua_createtable(L, 2, 0);
        lua_pushlstring(L, s.source.data(), s.source.size());
        lua_rawseti(L, -2, 1);
        lua_pushlstring(L, chunk.data(), chunk.size());
        lua_rawseti(L, -2, 2);
        lua_setfield(L, -2, key.c_str());
    }
    lua_pushlstring(L, candidate.root_key.data(), candidate.root_key.size());
    lua_pushlstring(L, candidate.physical_root_key.data(), candidate.physical_root_key.size());
    const auto push_modes = [L](const auto& modes) {
        lua_newtable(L);
        for (const auto& dir : modes) {
            lua_pushboolean(L, 1);
            lua_setfield(L, -2, dir.c_str());
        }
    };
    push_modes(candidate.case_sensitive_dirs);
    push_modes(candidate.case_sensitive_root_parents);
#ifdef _WIN32
    lua_pushcclosure(L, cached_module_searcher, 6);
#else
    push_modes(candidate.captured_dirs);
    lua_pushcclosure(L, cached_module_searcher, 7);
#endif
    // Leave preload and native searchers in their original slots.
    lua_rawseti(L, -2, 2);
    lua_pop(L, 2);
}

bool reload_root_is_case_sensitive(const preflight_result& candidate) {
#ifdef _WIN32
    return candidate.case_sensitive_dirs.contains("");
#else
    (void)candidate;
    return true;
#endif
}

} // namespace wag::script
