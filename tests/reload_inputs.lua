local root = require("WagLib.resolve").install_root()
local project = root .. "/Luminosa/Project/"
local debug_dir = root .. "/debug/"

local function read(path)
    local file = assert(io.open(path, "rb"))
    local data = assert(file:read("*a"))
    assert(file:close())
    return data
end

local function write(path, data)
    local file = assert(io.open(path, "wb"))
    assert(file:write(data))
    assert(file:close())
end

local function say(text)
    wag.log.info("reload-inputs " .. text)
end

local function expect_missing(name, side_effect)
    local ok, err = pcall(require, name)
    assert(rawget(_G, side_effect) == nil, name .. " executed from disk")
    assert(not ok, name .. " unexpectedly loaded: " .. tostring(err))
    assert(type(err) == "string" and err:match("^[^\n]+") == "module '" .. name .. "' not found:",
        name .. " failed for the wrong reason: " .. tostring(err))
    assert(package.loaded[name] == nil, name .. " left a loaded-module entry")
end

if read(project .. "reload_gc_mode.txt") == "rejected" then
    local frames, finalized = 0, 0
    local old_identity = {}
    function GameInit()
        _G.reload_gc_identity = old_identity
        collectgarbage("collect")
        collectgarbage("stop")
        local probe = newproxy(true)
        getmetatable(probe).__gc = function() finalized = finalized + 1 end
    end
    function ExtFrameFunc()
        frames = frames + 1
        if frames == 1 then
            write(root .. "/Luminosa/Theme/gc_bad.lua", "@\n")
            write(debug_dir .. "command.txt", "reload scripts\n")
            say("gc stopped; rejection queued")
        elseif frames == 2 then
            local status = read(debug_dir .. "reload_status.json")
            assert(status:find('"phase":"rejected"', 1, true), status)
            assert(rawequal(_G.reload_gc_identity, old_identity), "old VM was replaced")
            assert(not collectgarbage("isrunning"), "preflight restarted stopped GC")
            assert(finalized == 0, "preflight ran a pending finalizer")
            assert(rawget(_G, "reload_gc_candidate_executed") == nil, "preflight executed candidate")
            collectgarbage("collect")
            assert(finalized == 1, "pending-finalizer probe did not execute exactly once")
            say("gc rejection kept old VM; stopped=true candidate=nil finalizers=0->1")
            wag.engine.exit()
        else
            wag.engine.exit()
            error("GC rejection fixture did not finish")
        end
    end
    return
end

local generation = read(project .. "generation.txt")
local frames = 0
local rendered = false
local script_dir = root .. "/Luminosa/WagLib/"

function GameInit()
    local path = package.path
    package.path = root .. "/external/?.lua;" .. path
    package.preload["Theme.preloaded"] = function() return "preload" end
    say(("%s resolution=%s %s %s %s"):format(generation, require("Theme.choice"),
        require("Theme.folder.item"), require("Theme.preloaded"), require("Theme.outside")))
    package.path = root .. "/Luminosa/?.lua.;" .. root .. "/external/?.lua"
    say(generation .. " Win32 alias=" .. require("Theme.path_alias"))
    package.path = path .. ";" .. root .. "/Luminosa/?.wagmod"
    say(("%s extensions=%s %s"):format(generation, require("Theme.Upper"), require("Theme.custom")))
    package.path = path .. ";" .. root .. "/external/?.lua"
    if generation == "old" then
        assert(os.remove(project .. "auto_added.lua"))
        assert(os.remove(project .. "auto_renamed.lua"))
        assert(os.remove(script_dir .. "phase3_late_added.lua"))
    else
        say("new init; early " .. require("WagLib.phase3_early"))
        say(("auto removed=%s added=%s renamed=%s"):format(
            tostring(rawget(_G, "probe_removed")), tostring(rawget(_G, "probe_added")),
            tostring(package.loaded["Project.auto_renamed"])))
    end
end

function ExtFrameFunc()
    frames = frames + 1
    local engine = wag.engine
    if generation == "old" then
        if frames == 1 then
            engine.pause()
        elseif frames == 2 then
            assert(engine.get_state() == "paused")
            write(debug_dir .. "command.txt", "reload scripts\n")
            say("old paused; queued")
        elseif frames == 3 then
            local status = read(debug_dir .. "reload_status.json")
            write(debug_dir .. "phase3_ready.json", status)
            assert(status:find('"phase":"ready"', 1, true), status)
            write(project .. "generation.txt", "new")
            assert(os.remove(project .. "auto_removed.lua"))
            write(project .. "auto_added.lua", '_G.probe_added = "disk"\n')
            assert(os.rename(project .. "auto_original.lua", project .. "auto_renamed.lua"))
            write(script_dir .. "phase3_early.lua", 'return "disk"\n')
            write(script_dir .. "phase3_late.lua", 'return "disk"\n')
            -- Even an implementation that executes the module and then fails must be rejected.
            write(script_dir .. "phase3_late_added.lua", '_G.probe_late_added = true; error("late-added disk module executed")\n')
            assert(os.remove(root .. "/Luminosa/Theme/vanishing.lua"))
            write(root .. "/Luminosa/Theme/Upper.LUA", 'return "disk"\n')
            write(root .. "/Luminosa/Theme/custom.wagmod", 'return "external-live"\n')
            say("old changed disk after ready")
        end
    elseif frames == 1 then
        say("new first Ext " .. engine.get_state())
    elseif frames == 2 then
        expect_missing("WagLib.phase3_late_added", "probe_late_added")
        say("late added target-not-found; side-effect=nil loaded=nil")
        say(("late value=%s added=%s removed=%s first_pause_render=%s"):format(
            require("WagLib.phase3_late"), "missing",
            require("Theme.vanishing"), tostring(rendered)))
        assert(engine.get_state() == "paused")
        engine.resume()
    end
    if frames > 8 then
        engine.exit()
        error("reload-inputs did not finish")
    end
end

function PauseFrameFunc()
    if generation == "new" then say("new Pause " .. frames) end
end

function PauseRenderFunc()
    if generation == "new" then rendered = true end
end

function MainFrameFunc()
    if generation == "new" then say("new Main " .. frames) end
end

function MainRenderFunc()
    if generation == "new" then
        say("new Main render " .. frames)
        wag.engine.exit()
    end
end
