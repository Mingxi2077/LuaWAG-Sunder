#include "script/reload_preflight.hpp"
#include "script/state.hpp"
#include <lua.hpp>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>

namespace {
int finalized = 0;
int finalize(lua_State*) { ++finalized; return 0; }
void require(bool condition, const char* message) {
    if (!condition) throw std::runtime_error(message);
}
}

int main(int argc, char** argv) {
    try {
        require(argc == 2 || argc == 3, "expected isolated fixture root and optional bootstrap outcome");
        const std::filesystem::path root(argv[1]);
        wag::script::state state;
        require(state.create(), "Lua creation failed");
        if (argc == 3) {
            const std::string expected(argv[2]);
            require(expected == "accepted" || expected == "rejected", "unknown bootstrap outcome");
            const auto result = wag::script::preflight_scripts(state, root.string());
            std::size_t expected_checked = 1;
#if defined(__linux__)
            // Linux matches the actual directory entry's suffix, even on a case-folded mount.
            unsigned fixture_files = 0;
            for (const auto& entry : std::filesystem::recursive_directory_iterator(root / "Luminosa")) {
                if (!entry.is_regular_file()) continue;
                ++fixture_files;
                expected_checked = entry.path().extension() == ".lua" ? 1u : 0u;
            }
            require(fixture_files == 1, "expected one bootstrap fixture file");
#endif
            require(result.checked == expected_checked, "wrong bootstrap fixture source count");
            require(result.ok == (expected == "accepted"), "wrong case-sensitive bootstrap outcome");
            if (result.ok) require(result.bootstrap_path == "WagLib/init.lua", "wrong bootstrap selected");
            else require(result.bootstrap_path.empty() && result.errors.size() == 1 &&
                         result.errors[0].path == "WagLib/init.lua", "wrong rejection reason");
            std::cout << "PASS case-sensitive bootstrap " << expected << '\n';
            return 0;
        }
        auto* L = state.raw();
        for (bool valid : {false, true}) {
            std::ofstream source(root / "Luminosa/WagLib/init.lua", std::ios::binary);
            source << "candidate_executed = true\n";
            for (int i = 0; i < 2000; ++i) source << "do local payload = 'allocation pressure' end\n";
            if (!valid) source << "local invalid = @\n";
            source.close();
            require(!source.fail(), "fixture write failed");
            for (bool running : {false, true}) {
                for (int round = 0; round < 3; ++round) {
                    lua_gc(L, LUA_GCCOLLECT, 0);
                    lua_gc(L, LUA_GCSTOP, 0);
                    finalized = 0;
                    lua_newuserdata(L, 1);
                    lua_newtable(L);
                    lua_pushcfunction(L, finalize);
                    lua_setfield(L, -2, "__gc");
                    lua_setmetatable(L, -2);
                    lua_pop(L, 1);
                    lua_pushinteger(L, 731);
                    const int top = lua_gettop(L);
                    if (running) lua_gc(L, LUA_GCRESTART, -1);
                    const auto result = wag::script::preflight_scripts(state, root.string());
                    require(result.ok == valid && result.checked == 1, "wrong preflight result");
                    require(result.errors.size() == (valid ? 0u : 1u), "unexpected preflight errors");
                    require(finalized == 0, "preflight ran old finalizer");
                    require((lua_gc(L, LUA_GCISRUNNING, 0) != 0) == running, "GC mode changed");
                    require(lua_gettop(L) == top && lua_tointeger(L, -1) == 731, "old stack changed");
                    lua_getglobal(L, "candidate_executed");
                    require(lua_isnil(L, -1), "preflight executed candidate");
                    lua_pop(L, 2);
                    lua_gc(L, LUA_GCCOLLECT, 0);
                    require(finalized == 1, "finalizer fixture was not collectible");
                }
            }
        }
        std::cout << "PASS reload-preflight-gc: accept/reject, GC on/off, 3 rounds each\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}
