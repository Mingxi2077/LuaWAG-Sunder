local KEY = require("WagLib.keycode").KEY
local inject, clear_filter = assert(package.loadlib("./Luminosa/Project/focus_input_inject.dll",
    "luaopen_focus_input_inject"))()
local round, lost, gained = 0, 0, 0
local last_main, paused_frame, scene
local event_batches = {}

local function marker(info, number)
    for _, event in ipairs(info.event or {}) do
        if event.kind == "wheel" and event.dy == number then return true end
    end
    return false
end

function FocusLoseFunc(info)
    assert(round == 4 and info.event == nil and not info.has_focus)
    assert(not wag.input.down(KEY.F16) and wag.input.press(KEY.F16))
    lost = lost + 1
end

function FocusGainFunc(info)
    assert(info.event == nil and info.has_focus)
    if round == 7 then gained = gained + 1 end
end

function EventFunc(info)
    for number = 411, 415 do
        if marker(info, number) then
            assert(event_batches[number] == nil)
            event_batches[number] = round + 1
        end
    end
end

function ExtFrameFunc(info)
    round = round + 1
    scene = nil
    if round == 1 then
        inject(KEY.F15, 410, true)
    elseif round == 3 then
        assert(info.has_focus)
        inject(KEY.F16, 411)
    elseif round == 4 then
        assert(event_batches[411] == 4 and marker(info, 411))
        assert(wag.input.down(KEY.F16) and wag.input.press(KEY.F16))
        inject(KEY.F17, 412, false)
    elseif round == 5 then
        assert(lost == 1 and not info.has_focus)
        assert(event_batches[412] == 5 and marker(info, 412))
        assert(wag.engine.get_state() == "normal")
        inject(KEY.F18, 413)
    elseif round == 6 then
        assert(not info.has_focus and wag.engine.get_state() == "paused")
        assert(event_batches[413] == 6 and marker(info, 413))
        wag.engine.resume()
        inject(KEY.F19, 414)
    elseif round == 7 then
        assert(not info.has_focus and wag.engine.get_state() == "paused")
        assert(event_batches[414] == 7 and marker(info, 414))
        wag.engine.pause()
        inject(KEY.F20, 415, true)
    elseif round == 8 then
        assert(gained == 1 and info.has_focus)
        assert(event_batches[415] == 8 and marker(info, 415))
        assert(wag.engine.get_state() == "paused")
    elseif round == 9 then
        assert(info.has_focus and wag.engine.get_state() == "paused")
        wag.engine.resume()
    elseif round == 10 then
        assert(info.has_focus and wag.engine.get_state() == "normal")
    end
end

function MainFrameFunc(info)
    assert(round <= 5 or round == 10)
    scene = "Main"
    if round == 5 then last_main = info.frame end
    if round == 10 then assert(info.frame == paused_frame + 1) end
end

function PauseFrameFunc(info)
    if round < 4 then return end
    assert(round >= 6 and round <= 9)
    scene = "Pause"
    if round == 6 then paused_frame = info.frame end
    assert(info.frame == last_main and info.frame == paused_frame)
    if round <= 8 then assert(marker(info, round + 407)) end
end

function MainRenderFunc()
    assert(scene == "Main", "Main render does not share logic branch")
end

function PauseRenderFunc()
    if round >= 4 then assert(scene == "Pause", "Pause render does not share logic branch") end
end

function ExtRenderFunc()
    if round >= 4 then
        wag.log.info(string.format("focus-pause round=%d %s", round, tostring(scene)))
    end
    if round == 10 then wag.engine.exit() end
end

function GameExit()
    clear_filter()
end
