local root = wag.install_root
local project = root .. "/Luminosa/Project/"
local function read(path)
    local f = assert(io.open(path, "rb"))
    local value = assert(f:read("*a")); assert(f:close()); return value
end
local function write(path, value)
    local f = assert(io.open(path, "wb")); assert(f:write(value)); assert(f:close())
end
local case = read(project .. "case.txt")
local generation = read(project .. "generation.txt")
local frames = 0
local cases = {
    directory = {path="Theme /?.lua", cold="external", hot="external", external=true},
    ["directory-dot"] = {path="Theme./?.lua", cold="ready", hot="ready"},
    ["directory-double-dot"] = {path="Theme../?.lua", cold="external", hot="external", external=true},
    stream = {path="Theme/?.lua::$DATA", cold="ready", hot="ready"},
    ["stream-lower"] = {path="Theme/?.lua::$data", cold="ready", hot="ready"},
    ["stream-colon"] = {path="Theme/?.lua:", cold="external", hot="external", external=true},
    ["stream-dot"] = {path="Theme/?.lua.::$DATA", cold="external", hot="external", external=true},
    ["stream-space"] = {path="Theme/?.lua::$DATA ", cold="ready", hot="ready"},
    ["named-stream"] = {path="Theme/?.lua:variant:$DATA", cold="named-ready", hot="named-disk"},
    ["stream-missing"] = {path="Theme/?.lua::$DATA", cold="missing", hot="missing", missing=true},
    extended = {path="Theme/probe.lua", cold="ready", hot="ready", extended=true},
    ["extended-stream"] = {path="Theme/probe.lua::$DATA", cold="ready", hot="ready", extended=true},
    ["extended-file-dot"] = {path="Theme/probe.lua.", cold="external", hot="external", extended=true, external=true},
    ["extended-directory-dot"] = {path="Theme./probe.lua", cold="external", hot="external", extended=true, external=true},
    ["extended-stream-tail-dot"] = {path="Theme/probe.lua::$DATA.", cold="external", hot="external", extended=true, external=true},
    ["extended-forward-slash"] = {path="Theme/probe.lua", cold="external", hot="external", extended=true, external=true, slash=true},
    ["extended-double-separator"] = {path="Theme//probe.lua", cold="external", hot="external", extended=true, external=true},
    ["extended-trailing-separator"] = {path="Theme/probe.lua/", cold="external", hot="external", extended=true, external=true},
    ["normal-trailing-separator"] = {path="Theme/?.lua/", cold="external", hot="external", external=true},
}
local spec = assert(cases[case], "unknown path alias case: " .. case)
assert(generation == "old" or generation == "new", "unexpected generation: " .. generation)
local added_path = root .. "/Luminosa/Theme/phase3_alias_added.lua"
local named_path = root .. "/Luminosa/Theme/probe.lua:variant:$DATA"
local function check()
    local value
    if spec.missing then
        local name = "phase3_alias_added"
        local ok, err = pcall(require, name)
        assert(rawget(_G, "path_alias_added_executed") == nil, "missing candidate executed from disk")
        assert(not ok, name .. " unexpectedly loaded: " .. tostring(err))
        assert(type(err) == "string" and err:match("^[^\n]+") == "module '" .. name .. "' not found:",
            "wrong missing-module error: " .. tostring(err))
        assert(package.loaded[name] == nil, "missing candidate left a loaded-module entry")
        value = "missing"
    else
        value = require(spec.extended and "?" or "probe")
    end
    local expected = generation == "old" and spec.cold or spec.hot
    assert(value == expected, case .. " " .. generation .. ": expected " .. expected .. ", got " .. tostring(value))
    wag.log.info("path-alias " .. case .. " " .. generation .. " " .. value)
end
function GameInit()
    package.path = root .. "/Luminosa/" .. spec.path
    if spec.extended then
        -- require('?') preserves the prefix's only wildcard; the filename stays literal.
        package.path = "\\\\?\\" .. package.path:gsub("/", "\\")
        if spec.slash then
            package.path = package.path:gsub("\\probe%.lua$", "/probe.lua")
        end
    end
    if spec.external then
        package.path = package.path .. ";" .. root .. "/external/" .. (spec.extended and "probe.lua" or "?.lua")
    end
    if spec.extended then
        local _, wildcards = package.path:gsub("%?", "")
        assert(wildcards == 1, "extended template must have only the prefix wildcard")
    end
    if generation == "old" then
        if spec.missing then assert(os.remove(added_path)) end
        if case == "named-stream" then write(named_path, 'return "named-ready"') end
        check()
    end
end
function ExtFrameFunc()
    local ok, err = pcall(function()
        frames = frames + 1
        if generation == "old" then
            if frames == 1 then
                write(root .. "/debug/command.txt", "reload scripts\n")
            elseif frames == 2 then
                local status = read(root .. "/debug/reload_status.json")
                assert(status:find('"phase":"ready"', 1, true), status)
                write(root .. "/debug/path_alias_ready.json", status)
                write(project .. "generation.txt", "new")
                write(root .. "/Luminosa/Theme/probe.lua", 'return "disk"')
                if case == "named-stream" then write(named_path, 'return "named-disk"') end
                if spec.missing then
                    write(added_path, '_G.path_alias_added_executed = true; return "disk"')
                end
            end
        elseif frames == 2 then
            check()
            wag.engine.exit()
        end
        assert(frames < 5, "reload did not complete")
    end)
    if not ok then wag.engine.exit(); error(err, 0) end
end
