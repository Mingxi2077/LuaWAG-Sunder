-- Process-external verifier: pipe Invoke-ReleaseTest.Lines as UTF-8 into
-- luajit tests/reload_window.lua --check-log CASE. Status JSON is checked separately.
if not wag and arg and arg[1] == "--check-log" then
    local case = assert(arg[2], "missing case")
    local scope = "拒绝 reload scope（probe-unsupported）"
    local script_fail = "缓存脚本执行失败（@Luminosa/WagLib/init.lua）"
    local reload_fail = "提交失败：新状态引导脚本执行失败"
    local expected = {"start"}
    local function add(...)
        for i = 1, select("#", ...) do expected[#expected + 1] = select(i, ...) end
    end
    if case == "audio-ownership" then
        add("pending-visible-before-mixer", "detached-and-reloaded", "old-mixer-voice-survived", "stop-received")
    elseif case == "display-commit" or case == "display-exit" or case == "display-fail" then
        add("old init " .. case, "preflight 0", "old queued display and BGM", "new init inherited display; mixer empty")
        if case == "display-fail" then add("inject outer boot error", script_fail, reload_fail) else add("committed") end
        if case == "display-commit" then add("new first ext inherited display", "new display applied; old BGM in mixer") end
    else
        assert(case == "replace" or case == "reject" or case == "scope" or case == "scope-first", case)
        if case == "replace" or case == "reject" then add("old pool alive") end
        if case == "scope-first" then add("queued unsupported", scope, "status absent") end
        add("staged A", "preflight 0", "pulse 1", "queued B")
        add(case == "replace" and "preflight 0" or case == "reject" and "preflight 1" or scope)
        add("pulse 2", "changed disk", "ext old 1")
        if case == "reject" then add("ext old 2", "reject kept old pool") else
            local gen = case == "replace" and "B" or "A"
            if case == "replace" then add("new pool clean; spawn alive") end
            add("init " .. gen, "committed", "ext " .. gen .. " 1", "ext " .. gen .. " 2")
        end
    end
    add("closing")
    if case == "reject" then add("old exit") end
    if case:match("^display%-") then add("new exit " .. case) end
    add("exit called", "Lua closed", "engine closed")

    local origin = {start = "1/main", ["preflight 0"] = "1/reload", ["preflight 1"] = "1/reload",
        committed = "1/reload", closing = "1/engine", ["exit called"] = "1/engine",
        ["Lua closed"] = "1/engine", ["engine closed"] = "1/engine",
        [scope] = "2/reload", [script_fail] = "2/script", [reload_fail] = "2/reload"}
    local at = 1
    for line in io.lines() do
        local level, channel, text = line:match("^%[L(%d+)%]%[[^%]]+%]%[([^%]]+)%] (.*)$")
        local event
        if level == "2" then
            assert((channel == "reload" and (text == scope or text == reload_fail)) or
                (channel == "script" and text == script_fail), "unexpected warning: " .. line)
            event = text
        elseif line:match("^%[L") then
            assert(level == "1", line)
            if channel == "script" then
                assert(not text:find("脚本钩子执行出错（继续关闭）", 1, true), line)
                event = text:match(case == "audio-ownership" and "^audio%-ownership (.+)$" or "^reload%-window (.+)$")
            elseif channel == "关闭序列" then error(line)
            elseif channel == "reload" then
                local count = text:match("^reload scripts 预检（通过 checked=[1-9]%d* errors=(0)）$") or
                    text:match("^reload scripts 预检（失败 checked=[1-9]%d* errors=([1-9]%d*)）$")
                event = count and ("preflight " .. count) or (text == "reload scripts 已提交" and "committed")
                assert(event, line)
            elseif channel == "main" and text == "LuaWAG 启动" then event = "start"
            elseif channel == "engine" then
                if text == "关闭序列开始" then event = "closing"
                elseif text == "关闭序列：on_game_exit 已调用" then event = "exit called"
                elseif text == "关闭序列：Lua 状态已关闭" then event = "Lua closed"
                elseif text == "引擎关闭" then event = "engine closed" end
            end
        end
        if event then
            assert(event == expected[at] and level .. "/" .. channel == (origin[event] or "1/script"),
                ("%s: expected %s; saw %s"):format(case, tostring(expected[at]), line))
            at = at + 1
        end
    end
    assert(at == #expected + 1, "missing receipt: " .. tostring(expected[at]))
    return
end

local function read(path)
    local file = assert(io.open(path, "rb"))
    local bytes = assert(file:read("*a"))
    assert(file:close())
    return bytes
end

local function write(path, bytes, mode)
    local file = assert(io.open(path, mode))
    assert(file:write(bytes))
    assert(file:close())
end

local project = "./Luminosa/Project/"
local main = project .. "main.lua"
local status = "./debug/reload_status.json"
local casefile = project .. "reload_case.txt"
local scenario = read(casefile)

local function say(text)
    wag.log.info("reload-window " .. text)
end

local function queue(scope)
    write("./debug/command.txt", "reload " .. scope .. "\n", "ab")
end

-- In an isolated release package only. The case file carries the old IDs,
-- not Lua state; all three cases use the normal cached bootstrap and no drag DLL.
if scenario:match("^display%-") then
    local name, voice, handle = scenario:match("^(display%-%a+)\n(%d+) (%d+)$")
    name = name or scenario
    assert(name == "display-commit" or name == "display-exit" or name == "display-fail", name)
    local new = voice ~= nil
    voice, handle = tonumber(voice), tonumber(handle)
    local space, audio = wag.space, wag.audio
    local lib = require("WagLib.audio")
    local input = require("WagLib.input")
    local action = "reload-window/old-only"
    local frames = 0

    local function display(full, w, h, mode, filter)
        local aw, ah = space.get_render_size()
        assert(space.get_fullscreen() == full and aw == w and ah == h and
            space.get_present_mode() == mode and space.get_present_filter() == filter,
            ("display: %s %dx%d %s %s"):format(space.get_fullscreen(), aw, ah,
                space.get_present_mode(), space.get_present_filter()))
    end

    function GameInit()
        if not new then
            assert(space.get_fullscreen() == "none" and audio.current_music() == nil)
            handle = assert(audio.load("reload-window", project .. "reload.wav"))
            input.bind(action, {mouse = {1}})
            assert(type(input.down(action)) == "boolean")
            rawset(_G, "reload_window_old", true)
            space.set_viewport{render = {l = 1, b = 2, w = 123, h = 77}, strategy = "stretch"}
            say("old init " .. name)
            return
        end
        write("./debug/after-b.json", read(status), "wb")
        assert(rawget(_G, "reload_window_old") == nil)
        local ok, why = pcall(input.down, action)
        assert(not ok and tostring(why):find(action, 1, true) and tostring(why):find("未绑定", 1, true), tostring(why))
        local vp = space.get_viewport()
        assert(vp.strategy == "letterbox" and vp.render.l == -960 and vp.render.b == -540
            and vp.render.w == 1920 and vp.render.h == 1080, "logical viewport not reset by boot")
        display("borderless", 384, 216, "stretch", "nearest")
        assert(audio.lookup("reload-window") == handle and audio.is_active(voice))
        assert(audio.current_music() == nil and lib.music_voice == nil, "BGM reached mixer before new init")
        space.set_fullscreen("none")
        space.set_render_size(512, 288)
        space.set_present_mode("letterbox")
        space.set_present_filter("linear")
        display("borderless", 384, 216, "stretch", "nearest")
        if name == "display-fail" then
            -- Throw from the outer cached bootstrap, AFTER standard GameInit,
            -- not from the module loader (recoverable) or GameInit itself (L4).
            wag.boot.run = function()
                say("inject outer boot error")
                error("reload-window injected outer boot error")
            end
        end
        say("new init inherited display; mixer empty")
    end

    function ExtFrameFunc()
        frames = frames + 1
        if not new then
            if frames == 1 then queue("scripts"); return end
            assert(frames == 2, "old generation ran another frame")
            write("./debug/after-a.json", read(status), "wb")
            assert(space.get_viewport().render.w == 123 and space.get_fullscreen() == "none")
            voice = assert(audio.play(handle, {music = true, loop = true}))
            assert(audio.current_music() == nil and audio.is_active(voice))
            space.set_fullscreen("borderless")
            space.set_render_size(384, 216)
            space.set_present_mode("stretch")
            space.set_present_filter("nearest")
            assert(space.get_fullscreen() == "none" and space.get_present_mode() == "letterbox"
                and space.get_present_filter() == "linear")
            write(casefile, ("%s\n%d %d"):format(name, voice, handle), "wb")
            say("old queued display and BGM")
            if name == "display-exit" then wag.engine.exit() end
            return
        end
        assert(name == "display-commit", "new frame after exit or failed bootstrap")
        if frames == 1 then
            display("borderless", 384, 216, "stretch", "nearest")
            say("new first ext inherited display")
            return
        end
        display("none", 512, 288, "letterbox", "linear")
        local v, h = audio.current_music()
        if v == nil then assert(frames < 300, "no old BGM mixer receipt"); return end
        assert(v == voice and h == handle and lib.music_voice == nil, "wrong or re-adopted BGM")
        say("new display applied; old BGM in mixer")
        wag.engine.exit()
    end

    function GameExit()
        assert(new, "old GameExit called during replacement")
        if name == "display-commit" then
            assert(frames >= 2)
            display("none", 512, 288, "letterbox", "linear")
        else
            assert(frames == 0 and audio.current_music() == nil, "new generation advanced before close")
            display("borderless", 384, 216, "stretch", "nearest")
        end
        say("new exit " .. name)
    end
    return
end

assert(scenario == "replace" or scenario == "reject" or scenario == "scope" or scenario == "scope-first")
local is_scope = scenario == "scope" or scenario == "scope-first"
local open_inject = assert(package.loadlib(project .. "reload_window_inject.dll",
    "luaopen_reload_window_inject"))
local arm, pulse = open_inject()
local container = wag.container
local old_handle

if scenario == "replace" or scenario == "reject" then
    function GameInit()
        local objects = require("Lumi.Basic.object")
        objects.register(1, {del = function() say("old del") end})
        old_handle = objects.new(1, {visible = false}).handle
        assert(container.alive(old_handle) and container.count_live_all() == 1)
        say("old pool alive")
    end

    function GameExit()
        say("old exit")
    end
end

local function candidate(generation)
    return ([=[
local generation = %q
local check_pool = %s
local frames = 0
function GameInit()
    if check_pool then
        local container = wag.container
        assert(container.count_live_all() == 0 and container.count_occupied_all() == 0)
        local objects = require("Lumi.Basic.object")
        objects.register(1, {})
        local handle = objects.new(1, {visible = false}).handle
        assert(container.alive(handle) and container.count_live_all() == 1)
        wag.log.info("reload-window new pool clean; spawn alive")
    end
    wag.log.info("reload-window init " .. generation)
end
function ExtFrameFunc()
    frames = frames + 1
    wag.log.info("reload-window ext " .. generation .. " " .. frames)
    if frames == 2 then wag.engine.exit() end
end
]=]):format(generation, tostring(scenario == "replace"))
end

local rounds, processed, normal = 0, 0, 0
function ExtFrameFunc(info)
    rounds = rounds + 1
    if scenario == "scope-first" and rounds == 1 then
        queue("probe-unsupported")
        say("queued unsupported")
    elseif scenario == "scope-first" and rounds == 2 then
        local file, err, errno = io.open(status, "rb")
        if file then
            file:close()
            error("Initial unsupported scope created a scripts snapshot")
        end
        assert(errno == 2, err) -- ENOENT in the fresh Windows control directory, not EACCES etc.
        say("status absent")
    elseif rounds == 3 then
        write(main, candidate("A"), "wb")
        arm()
        say("staged A")
    elseif rounds > 3 then
        local step, drive_error = pulse()
        if drive_error ~= "" then
            wag.engine.exit()
            error(drive_error)
        elseif step == -1 then
            return
        elseif step == 1 and processed == 0 and info.dragging == true then
            processed = 1
            write("./debug/after-a.json", read(status), "wb")
            say("pulse 1")
            write(main, scenario == "reject" and "local bad = @\n" or candidate("B"), "wb")
            queue(is_scope and "probe-unsupported" or "scripts")
            say("queued B")
        elseif step == 2 and processed == 1 and info.dragging == true then
            processed = 2
            local snapshot = read(status)
            if scenario == "reject" then
                assert(snapshot:find("near '@'", 1, true), "wrong reason for syntax rejection: " .. snapshot)
            end
            write("./debug/after-b.json", snapshot, "wb")
            say("pulse 2")
            -- A commit must use checked bytes, not this later disk version.
            write(main, candidate("disk"), "wb")
            say("changed disk")
        elseif step == 0 and processed == 2 and info.dragging == false then
            normal = normal + 1
            say("ext old " .. normal)
            if normal == 2 then
                if scenario == "reject" then
                    assert(container.alive(old_handle) and container.count_live_all() == 1)
                    say("reject kept old pool")
                end
                wag.engine.exit()
            end
        else
            wag.engine.exit()
            error(string.format("Unexpected reload fixture step: pulse=%d, processed=%d, dragging=%s",
                step, processed, tostring(info.dragging)))
        end
    end
end
