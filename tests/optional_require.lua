-- Run from the repository root with LuaJIT; no engine or window is needed.
local root = (arg[0]:gsub("\\", "/")):match("^(.*)/tests/[^/]+$") or "."
package.path = root .. "/runtime/Luminosa/?.lua;" .. root .. "/runtime/Luminosa/?/init.lua;" .. package.path
local optional = require("WagLib.load").load_optional
local loaders = package.loaders
local original = {}
for i, loader in ipairs(loaders) do original[i] = loader end
local names, passed = {}, 0
local function name(suffix)
    local value = "optional_require_test." .. suffix
    names[#names + 1] = value
    return value
end
local function clean()
    assert(package.loaders == loaders, "loaders table replaced")
    assert(#loaders == #original, "temporary searcher leaked")
    for i, loader in ipairs(original) do assert(loaders[i] == loader, "search order changed") end
end
local function check(label, test)
    test()
    clean()
    passed = passed + 1
    print("PASS optional-require " .. label)
end

check("loaded wins", function()
    local n, value = name("loaded"), {}
    package.loaded[n] = value
    package.preload[n] = function() error("loaded value was ignored") end
    assert(optional(n) == value)
end)
check("preload without file once", function()
    local n, value, calls = name("preloaded"), {}, 0
    package.preload[n] = function() calls = calls + 1; return value end
    assert(optional(n) == value and optional(n) == value and calls == 1)
end)
check("custom searcher once", function()
    local n, value, searches, executions = name("custom"), {}, 0, 0
    local searcher = function(request)
        if request == n then
            searches = searches + 1
            return function() executions = executions + 1; return value end
        end
    end
    table.insert(loaders, searcher)
    assert(optional(n) == value and searches == 1 and executions == 1)
    assert(loaders[#loaders] == searcher)
    table.remove(loaders)
end)
check("missing leaves no cached sentinel", function()
    local n = name("missing")
    assert(optional(n) == nil and package.loaded[n] == nil)
    assert(optional(n) == nil and package.loaded[n] == nil)
    package.preload[n] = function() return "later" end
    assert(optional(n) == "later")
end)
check("false and nil keep require semantics", function()
    local f, n, calls = name("false"), name("nil"), 0
    package.preload[f] = function() calls = calls + 1; return false end
    package.preload[n] = function() end
    assert(optional(f) == false and optional(f) == false and calls == 2)
    assert(optional(n) == true and package.loaded[n] == true)
end)
check("execution error and same-name error cache", function()
    local n, marker, calls = name("error"), {}, 0
    package.preload[n] = function() calls = calls + 1; error(marker, 0) end
    local ok, err = pcall(optional, n)
    assert(not ok and err == marker and calls == 1)
    clean()
    local cached = package.loaded[n]
    local ordinary_ok, ordinary_err = pcall(require, n)
    local optional_ok, optional_err = pcall(optional, n)
    assert(not ordinary_ok and not optional_ok and calls == 1)
    assert(tostring(ordinary_err):find("loop or previous error", 1, true))
    assert(tostring(optional_err):find("loop or previous error", 1, true))
    assert(package.loaded[n] == cached, "failed module cache was cleared")
end)
check("missing dependency is not optional target", function()
    local n, dependency = name("dependent"), name("dependency")
    package.preload[n] = function() return require(dependency) end
    local ok, err = pcall(optional, n)
    assert(not ok and tostring(err):find("module '" .. dependency .. "' not found", 1, true))
    assert(package.loaded[dependency] == nil)
end)
check("searcher error propagates", function()
    local n, marker, calls = name("search_error"), {}, 0
    local searcher = function(request)
        if request == n then calls = calls + 1; error(marker, 0) end
    end
    table.insert(loaders, 1, searcher)
    local ok, err = pcall(optional, n)
    assert(not ok and err == marker and calls == 1)
    assert(loaders[1] == searcher and #loaders == #original + 1)
    table.remove(loaders, 1)
end)
check("cleanup by identity when module appends searcher", function()
    local n = name("append")
    local appended = function() end
    package.preload[n] = function() table.insert(loaders, appended); return "ok" end
    assert(optional(n) == "ok")
    assert(#loaders == #original + 1 and loaders[#loaders] == appended)
    table.remove(loaders)
end)
check("nested optional cleanup", function()
    local outer, inner = name("outer"), name("inner")
    package.preload[outer] = function() assert(optional(inner) == nil); return "outer" end
    assert(optional(outer) == "outer" and package.loaded[inner] == nil)
end)
for _, n in ipairs(names) do package.loaded[n], package.preload[n] = nil, nil end
print("PASS optional-require total=" .. passed)
