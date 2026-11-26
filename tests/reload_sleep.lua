local root = wag.install_root
local project, debug_dir = root .. "/Luminosa/Project/", root .. "/debug/"
local space, engine, container = wag.space, wag.engine, wag.container
local objects = require("Lumi.Basic.object")
local function guarded(f, ...)
    local ok, err = pcall(f, ...)
    if not ok then engine.exit(); error(err, 0) end
end
local function read(path)
    local f = assert(io.open(path, "rb")); local s = assert(f:read("*a")); assert(f:close()); return s
end
local function write(path, s)
    local f = assert(io.open(path, "wb")); assert(f:write(s)); assert(f:close())
end
local generation = read(project .. "generation.txt")
assert(generation == "old" or generation == "new", generation)
local geometry, crop_rgb, client = assert(package.loadlib(
    project .. "input_batch_inject.dll", "luaopen_reload_sleep_probe"))()
assert(type(geometry) == "function" and type(crop_rgb) == "function" and type(client) == "function",
    "reload sleep probe needs geometry, crop_rgb, client")
local round, main, pause, dels = 0, 0, 0, 0
local renders = {begin = 0, main = 0, pause = 0, ext = 0, finish = 0}
local sleeper, victim, completed, frozen_frame
local function say(s) wag.log.info("reload-sleep " .. s) end
local function pair(label, w, h, aw, ah)
    assert(aw == w and ah == h, ("%s expected %dx%d, got %s x %s"):format(label,w,h,tostring(aw),tostring(ah)))
end
local function display(w, h, mode, filter)
    pair("applied render", w, h, space.get_render_size())
    assert(space.get_present_mode() == mode and space.get_present_filter() == filter, "wrong applied present/filter")
    assert(space.get_fullscreen() == "none", "unexpected fullscreen")
end
local function size(w, h)
    local g = geometry()
    pair("SDL client", w, h, g.window.w, g.window.h)
    pair("1:1 SDL pixels", w, h, g.pw, g.ph)
    pair("live output", w, h, space.get_output_size())
    assert(not g.fullscreen, "unexpected SDL fullscreen")
end
local function render_counts(n, p)
    assert(renders.begin == n + p and renders.main == n and renders.pause == p and
        renders.ext == n + p and renders.finish == n + p,
        ("render dispatch begin/main/pause/ext/end=%d/%d/%d/%d/%d; expected main=%d pause=%d"):format(
            renders.begin,renders.main,renders.pause,renders.ext,renders.finish,n,p))
end
local function pixels(old)
    local sy, pad = old and 2 or 4, old and 120 or 0
    for _, row in ipairs({0,119,120,239,240,359,360,479}) do
        local image = wag.image.load_from_snapshot("sleep-pixel", 80.25,
            120 - (row + 0.5 - pad) / sy, 0.5, 1 / sy)
        pair("crop", 1, 1, wag.image.size(image))
        local r,g,b = crop_rgb()
        wag.image.unload("sleep-pixel")
        local color, want = r * 65536 + g * 256 + b
        if old then
            want = (row < 120 or row >= 360) and 0 or (row < 240 and 0xFFFFFF or 0x00FF00)
        elseif row == 239 or row == 240 then
            assert(r == 255 and g > 0 and g < 255 and b == 0,
                ("linear row %d expected red/yellow mix, got #%06x"):format(row,color))
        else want = row < 240 and 0xFF0000 or 0xFFFF00 end
        if want then assert(color == want, ("row %d got #%06x expected #%06x"):format(row,color,want)) end
    end
end
local function del(kind, handle)
    assert(kind == "del" and generation == "old", "unexpected del dispatch")
    dels = dels + 1
    assert(not container.alive(handle), "del received a live handle")
    render_counts(2, 0)
    if handle == sleeper then
        assert(round == 2 and dels == 1 and container.count_occupied_all() == 1, "sleep entry recycle")
        size(640,480)
        pixels(true)
        say("old picture verified letterbox/nearest")
        -- Present and capture have finished; the next frame samples the real zero client.
        client(false)
        size(640,0)
        say("old SDL=640x0 after present")
    else
        assert(handle == victim and round == 4 and dels == 2 and main == 4 and pause == 0, "sleep del timing")
        assert(container.count_live_all() == 0 and container.count_occupied_all() == 0, "sleep did not recycle")
        size(640,0)
        display(320,120,"letterbox","nearest")
        space.set_render_size(160,60)
        space.set_present_mode("stretch")
        space.set_present_filter("linear")
        engine.pause()
        display(320,120,"letterbox","nearest")
        assert(engine.get_state() == "normal", "del pause applied before its boundary")
        write(project .. "generation.txt", "new")
        say("old sleep del recycled; queued 160x60 stretch/linear pause")
    end
end
function GameInit()
    space.set_viewport{render={l=0,b=0,w=320,h=120}, strategy="stretch"}
    if generation == "old" then
        space.set_window_size(640,480)
        space.set_render_size(320,120)
        space.set_present_mode("letterbox")
        space.set_present_filter("nearest")
        objects.register(1,{del=function(b) guarded(del, "del", b.handle) end})
        sleeper = objects.new(1,{visible=false}).handle
        victim = objects.new(1,{visible=false}).handle
    else
        size(640,0)
        display(160,60,"stretch","linear")
        assert(container.count_occupied_all() == 0, "reload did not clear old pools")
        say("new init inherited 160x60 stretch/linear; SDL=640x0")
    end
end
function ExtFrameFunc(info)
    round = round + 1
    if generation == "old" then
        assert(round <= 4 and main == round - 1 and pause == 0, "old Ext/Main dispatch")
        if round == 2 then
            size(640,480)
            display(320,120,"letterbox","nearest")
            objects.kill(sleeper)
        elseif round >= 3 then
            size(640,0)
            render_counts(2,0)
            assert(dels == 1, "old sleep entry del missing")
            if round == 3 then
                write(debug_dir .. "command.txt", "reload scripts\n")
                say("old sleep Ext/Main continues; render delta=0; reload queued")
            else
                local status = read(debug_dir .. "reload_status.json")
                assert(status:find('"phase":"ready"',1,true), status)
                write(debug_dir .. "sleep_ready.json", status)
                objects.kill(victim)
                assert(not container.alive(victim) and container.count_occupied_all() == 1, "kill must retain slot until recycle")
                say("old ready SDL=640x0; render delta=0; killed victim")
            end
        end
        return
    end
    assert(engine.get_state() == "paused" and main == 0 and pause == round - 1, "new Ext/Pause dispatch")
    display(160,60,"stretch","linear")
    pair("frame canvas",160,60,space.get_frame_size())
    if round == 1 then
        local status = read(debug_dir .. "reload_status.json")
        assert(status:find('"phase":"committed"',1,true),status)
        frozen_frame = info.frame
    end
    assert(info.frame == frozen_frame, "inherited pause advanced logical frame")
    if round <= 4 then
        size(640,0)
        render_counts(0,0)
        say("new sleep Ext " .. round .. " SDL=640x0 render=0")
        if round == 4 then
            -- This frame already sampled zero: even after restoration it must not render.
            client(true)
            size(640,480)
            say("restored SDL=640x480 inside Ext; current frame remains asleep")
        end
    elseif round == 5 then
        size(640,480)
        render_counts(0,0)
        say("first active Ext paused; frame=160x60 stretch/linear")
    elseif round == 6 then
        size(640,480)
        render_counts(0,1)
        pixels(false)
        completed = true
        say("PASS first active Pause snapshot red/yellow linear; next Ext read pixels")
        engine.exit()
    else error("new generation exceeded expected rounds") end
end
function MainFrameFunc()
    assert(generation == "old", "new generation dispatched Main")
    main = main + 1
end
function PauseFrameFunc()
    if completed then return end
    assert(generation == "new", "old generation dispatched Pause")
    pause = pause + 1
    if round <= 4 then render_counts(0,0); say("new sleep Pause " .. round .. " render=0") end
end
local function half(top, bottom, color)
    local function v(x,y) return {x=x,y=y,z=0,u=0,v=0,color=color} end
    wag.draw.draw_vertices(0,0,0,v(0,top),v(320,top),v(320,bottom),v(0,bottom))
end
local function rendered(key)
    assert((generation == "old" and round <= 2) or (generation == "new" and round == 5),
        "render hook during sleep: " .. generation .. " round " .. round .. " " .. key)
    renders[key] = renders[key] + 1
end
function OnRenderBegin() if not completed then rendered("begin") end end
function MainRenderFunc()
    assert(generation == "old", "new generation rendered Main")
    rendered("main")
    half(120,60,0xFFFFFFFF); half(60,0,0xFF00FF00)
end
function PauseRenderFunc()
    if completed then return end
    assert(generation == "new", "old generation rendered Pause")
    rendered("pause")
    size(640,480)
    display(160,60,"stretch","linear")
    half(120,60,0xFFFF0000); half(60,0,0xFFFFFF00)
end
function ExtRenderFunc() if not completed then rendered("ext") end end
function OnRenderEnd()
    if completed then return end
    rendered("finish")
    if generation == "new" or round == 2 then wag.draw.capture_snapshot() end
    if generation == "new" then say("first active Pause rendered and capture requested") end
end
function GameExit()
    assert(generation == "new" and completed, "exit before sleep recovery completed")
    say("new exit complete")
end
-- Engine hook errors are recoverable L2; end this fixture on the first failure.
for _, name in ipairs({"on_game_init", "on_frame_ext", "on_frame_main", "on_frame_pause",
    "on_render_begin", "on_render_main", "on_render_pause", "on_render_ext", "on_render_end"}) do
    local hook = wag.hook[name]
    wag.hook[name] = function(...) guarded(hook, ...) end
end
