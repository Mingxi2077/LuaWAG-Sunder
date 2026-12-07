-- Loaded after the real Project.main; the project owns all updates and rendering.
local prefix = (...):match("^(.*)%.[^.]+$")
local input = require("WagLib.input")
local S = require(prefix .. ".state")
local M = S.M
local replay = require(prefix .. ".replay")
local init, ext, exit = GameInit, ExtFrameFunc, GameExit
local rows, keys = {}, {}
local function inactive() return false end
local function origin() return 0, 0 end
local source = {
    down = function(action) return keys[action] ~= nil end,
    press = function(action) return keys[action] == "press" end,
    release = inactive, mouse_pos = origin, wheel = origin,
    gamepad_devices = function() return {} end, gamepad_connected = inactive,
    gamepad_down = inactive, gamepad_press = inactive, gamepad_release = inactive,
    gamepad_axis = function() return 0 end,
}
local confirm = { seed_confirm = "press", seed_jump = "press" }
local down_confirm = { seed_down = "press", seed_confirm = "press", seed_jump = "press" }
local pause = { seed_pause = "press" }

local function world()
    local p, radial, aimed = M.player, M.bosses[1], M.bosses[2]
    return {
        time = M.time, x = p.x, y = p.y, vx = p.vx, vy = p.vy,
        score = M.score, score_timer = M.score_timer, deaths = M.deaths,
        invuln = M.invuln, target_fps = M.target_fps, bullets = #M.bullets,
        radial_y = radial and radial.y, phase = aimed and aimed.phase,
        aimed_x = aimed and aimed.x, aimed_y = aimed and aimed.y, aimed_fire = aimed and aimed.fire,
    }
end

local function same_world(label, expected)
    local actual = world()
    for field, value in pairs(expected) do
        if actual[field] ~= value then
            error(string.format("%s %s expected %s, got %s", label, field, tostring(value), tostring(actual[field])))
        end
    end
end

-- Resume at the next Ext entry, after collision and pending state changes have settled.
local function step(action, controls, mode, state, cursor)
    coroutine.yield(action, controls)
    assert(M.mode == mode and wag.engine.get_state() == state and replay.index == cursor,
        string.format("%s expected %s/%s cursor %d, got %s/%s cursor %d",
            action, mode, state, cursor, M.mode, wag.engine.get_state(), replay.index))
end

local function pause_and_resume(mode, cursor, expected, resumed_mode)
    step("open_" .. mode, pause, mode, "paused", cursor)
    same_world("open_" .. mode, expected)
    for i = 1, 75 do
        step(mode, nil, mode, "paused", cursor)
        same_world(mode, expected)
    end
    step("resume_" .. mode, confirm, resumed_mode, "normal", cursor)
    same_world("resume_" .. mode, expected)
end

local function scenario()
    assert(M.ready and M.mode == "menu")
    for _, name in ipairs({"bg", "map", "circle", "glow", "rect"}) do
        assert(type(M[name]) == "number" and M[name] > 0, "missing SeedGame shader " .. name)
    end
    local font = require("Lumi.Basic.font")
    for _, name in ipairs({S.UI_FONT, S.MENU_FONT, S.TITLE_FONT}) do
        assert(font.handle(name), "missing SeedGame font " .. name)
    end
    local music = assert(wag.audio.lookup("game.ogg"), "missing SeedGame BGM")
    assert(wag.audio.duration(music) == 4410 / 44100, "unexpected SeedGame BGM duration")
    for i = 1, 60 do step("menu", nil, "menu", "normal", 1) end
    step("start", confirm, "play", "normal", 1)
    local recorded = {}
    for i = 1, 360 do
        local controls = {}
        controls[math.floor((i - 1) / 75) % 2 == 0 and "seed_right" or "seed_left"] = true
        if i % 61 == 3 then controls.seed_jump = "press" end
        step("play", controls, "play", "normal", 1)
        assert(replay.recording and #replay.frames == i, "missing recording step " .. i)
        recorded[i] = world()
        if i == 180 then pause_and_resume("pause", 1, recorded[i], "play") end
    end
    step("open_save", pause, "pause", "paused", 1)
    same_world("open_save", recorded[360])
    step("release_save", nil, "pause", "paused", 1)
    same_world("release_save", recorded[360])
    step("save_request", down_confirm, "pause", "normal", 1)
    same_world("save_request", recorded[360])
    step("deferred_menu", nil, "menu", "normal", 1)
    assert(M.last_replay_saved, "recording was not saved")
    local recording = assert(io.open(wag.install_root .. "/seedgame.rep", "rb"))
    assert(recording:read("*l") == "seedgame-rep 2" and recording:read("*l") == "360",
        "expected the 360-step recording in the package root")
    assert(recording:close())
    step("load", down_confirm, "replay", "normal", 1)
    assert(replay.playing and #replay.frames == 360, "recording was not loaded")
    for i = 1, 360 do
        step("replay", nil, "replay", "normal", i + 1)
        same_world("replay step " .. i, recorded[i])
        if i == 180 then pause_and_resume("replay_pause", 181, recorded[i], "replay") end
    end
    step("eof", nil, "menu", "normal", 1)
    assert(not replay.playing and M.time == recorded[360].time, "EOF advanced playback")
    local jump = assert(wag.audio.lookup("se_ch02.wav"), "missing SeedGame jump sound")
    assert(wag.audio.duration(jump) == 1024 / 44100, "unexpected SeedGame jump sound duration")
    wag.log.info("seedgame-render PASS")
end

local driver = coroutine.create(scenario)
local empty = {}
function GameInit(info)
    init(info)
    input.set_source(source)
    wag.log.info("seedgame-render font " .. assert(os.getenv("WAG_BENCH_FONT")))
end
function FocusLoseFunc() end
function FocusGainFunc() end

function ExtFrameFunc(info)
    local ok, action, controls = coroutine.resume(driver)
    local done = coroutine.status(driver) == "dead"
    if not ok then wag.log.info("seedgame-render FAIL " .. tostring(action)) end
    local cycle = #rows + 1
    -- Ext entry: the internal frame is latched at frame begin; output is the current backbuffer size.
    local fw, fh = wag.space.get_frame_size()
    local ow, oh = wag.space.get_output_size()
    rows[cycle] = {cycle, info.frame, done and "exit" or action, M.mode,
                   wag.engine.get_state(), M.target_fps, #M.bullets, fw, fh, ow, oh}
    if done then
        wag.engine.exit()
    else
        keys = controls or empty
        ext(info)
    end
end

function GameExit(info)
    local f = assert(io.open("phase.csv", "w"))
    assert(f:write("cpu_frame,frame,action,mode,state,target,bullets,frame_w,frame_h,output_w,output_h\n"))
    for _, row in ipairs(rows) do assert(f:write(table.concat(row, ","), "\n")) end
    assert(f:close())
    if exit then exit(info) end
end
