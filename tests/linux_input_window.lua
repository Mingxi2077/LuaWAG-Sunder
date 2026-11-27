-- Loaded as the isolated test project's main.lua by run_linux_input_window.py.
local key = require("WagLib.keycode").KEY
local space, input, engine = wag.space, wag.input, wag.engine
local trace = assert(io.open(wag.install_root .. "/frames.tsv", "a"))
local edge, z_event, renders = "-", "-", 0

local function size(w, h) return ("%dx%d"):format(w, h) end
local function bit(value) return value and 1 or 0 end

function GameInit()
    space.set_window_size(640, 480)
    space.set_render_size(320, 120)
end

function FocusLoseFunc(info)
    edge = ("lost/%d/%d"):format(bit(info.has_focus), bit(input.down(key.Z)))
end

function FocusGainFunc(info)
    edge = ("gained/%d"):format(bit(info.has_focus))
end

function EventFunc(info)
    for _, event in ipairs(info.event) do
        if event.scancode == key.Z then
            z_event = event.kind
        elseif event.kind == "key_down" and not event["repeat"] then
            if event.scancode == key.P then engine.pause() end
            if event.scancode == key.R then engine.resume() end
            if event.scancode == key.Q then engine.exit() end
        end
    end
end

local function sample(branch, info)
    local w, h = space.get_window_size()
    local row = {info.frame, branch, engine.get_state(), bit(info.has_focus), edge,
        z_event, bit(input.down(key.Z)), bit(input.press(key.Z)), bit(input.release(key.Z)),
        w and size(w, h) or "-", size(space.get_output_size()), size(space.get_frame_size()), renders}
    assert(trace:write(table.concat(row, "\t"), "\n"))
    assert(trace:flush())
    edge, z_event = "-", "-"
end

function MainFrameFunc(info) sample("normal", info) end
function PauseFrameFunc(info) sample("paused", info) end
function ExtRenderFunc() renders = renders + 1 end
function GameExit() assert(trace:close()) end
