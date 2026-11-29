-- Run the staged Phase 4 project against a draw recorder, without a window or GL.
package.path = "Luminosa/?.lua;" .. package.path
local tick, calls, exited = -1, 0, false
local function noop() end
local function size() return 640, 360 end

local function load_image(name, path)
    local file = assert(io.open(path, "rb"))
    assert(file:close())
    assert(name == path:match("([^/]+)%.[^.]+$"))
    return path:match("([^/]+)$")
end

local function record(image, layer, z, x, y, w, h, sx, sy, sw, sh)
    local i = calls - 1
    calls = calls + 1
    if i == -1 then
        assert(image == "black.bmp" and layer == -1 and z == 0)
        assert(x == 0 and y == 360 and w == 640 and h == 360)
    elseif i < 2048 then
        local row = math.floor(i / 64)
        assert(image == "atlas.png" and layer == 0 and z == i)
        assert(x == 8*(i%64) + (i+tick)%4 and y == 360 - 8*row - (row+tick)%4)
        assert(w == 4 and h == 4 and sx == 4*(i%8) and sy == 0 and sw == 4 and sh == 4)
    elseif i < 4096 then
        i = i - 2048
        -- Solve directly from the last respawn, independently of the incremental update.
        local age = (i + tick + 1) % 64
        local reset = tick - age
        local px, py, elapsed = 17*i, 31*i, tick+1
        if reset >= 0 then px, py, elapsed = 13*i+7*reset, 11*i+3*reset, age end
        assert(image == "white.bmp" and layer == 1 and z == i and w == 2 and h == 2)
        assert(x == (px + elapsed*(1+i%5))%640 and y == 360 - (py + elapsed*(1+i%3))%360)
    else
        i = i - 4096
        assert(i < 128 and image == ("alpha%d.png"):format(i%3) and layer == 2 and z == i)
        assert(x == (37*i+3*tick)%544 and y == 360 - (19*i+tick)%296 and w == 96 and h == 64)
    end
end

wag = {
    image = {load_from_file=load_image}, draw = {draw_image=record},
    space = {set_window_size=noop, set_render_size=noop, set_viewport=noop,
             set_present_mode=noop, set_present_filter=noop, get_output_size=size, get_frame_size=size},
    time = {set_target_fps=noop}, engine = {exit=function() exited = true end},
}
require("Project.main")
GameInit()
require("Project.mixed_layer.scene").render()
assert(calls == 1, "only the background is drawn before tick zero")
for frame = 1, 65 do
    tick, calls = frame - 1, 0
    local info = {frame=frame}
    ExtFrameFunc(info)
    MainFrameFunc(info)
    MainRenderFunc(info)
    assert(calls == 4225 and exited == (frame == 65))
end
GameExit()
