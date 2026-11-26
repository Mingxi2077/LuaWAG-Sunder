local space = wag.space
local dll = "./Luminosa/Project/input_batch_inject.dll"
local inject = assert(package.loadlib(dll, "luaopen_input_batch_inject"))()
local geometry, crop_rgb = assert(package.loadlib(dll, "luaopen_display_contract_probe"))()

-- Actual content rectangles, in output pixels measured from the top left.
local cases = {
    {640, 481, "letterbox", 0, 120, 640, 240},
    {645, 241, "letterbox", 1, 0, 643, 241},
    {645, 241, "stretch", 0, 0, 645, 241},
}
local index, phase = 1, 0
local draw_scene = false
local thin = {
    -- Scene size, logical size, logical fit, presentation mode, output fit.
    {320,120, 320,0.125, 0,59.9375,320,0.125, "stretch", 0,0,640,480},
    {320,120, 0.125,120, 159.9375,0,0.125,120, "stretch", 0,0,640,480},
    {2048,1, 2048,1, 0,0,2048,1, "letterbox", 0,239.84375,640,0.3125},
    {1,2048, 1,2048, 0,0,1,2048, "letterbox", 319.8828125,0,0.234375,480},
}
local thin_checks = {}

function MainRenderFunc()
    if not draw_scene then return end
    local function v(x,y) return {x=x, y=y, z=0, u=0, v=0, color=0xFF00FF00} end
    wag.draw.draw_vertices(0, 0, 0, v(0,120), v(320,120), v(320,0), v(0,0))
    wag.draw.capture_snapshot()
end

local function check_thin(info)
    local n = index - #cases
    local sw,sh, lw,lh, vx,vy,vw,vh, mode, ox,oy,ow,oh = unpack(thin[n])
    if phase == 0 then
        space.set_window_size(640, 480)
        space.set_render_size(sw, sh)
        space.set_viewport{render={l=0,b=0,w=lw,h=lh}, strategy="letterbox"}
        space.set_present_mode(mode)
    elseif phase == 1 then
        local g = geometry(true)
        assert(g.pw == 640 and g.ph == 480 and g.window.w == g.pw and g.window.h == g.ph,
            "wrong thin fixture output")
        draw_scene = true
        inject(3)
    else
        local function world(px, py)
            return ((px-ox)*sw/ow-vx)*lw/vw, lh-((py-oy)*sh/oh-vy)*lh/vh
        end
        local function check(label, x, y, ex, ey)
            if not (math.abs(x-ex) < 1e-4 and math.abs(y-ey) < 1e-4) then
                thin_checks[#thin_checks+1] = string.format("thin %d %s (%g,%g) expected (%g,%g)", n,label,x,y,ex,ey)
            end
        end
        assert(info.event and #info.event == 3 and info.event[2].kind == "mouse_move", "missing thin mouse batch")
        local move = info.event[2]
        check("move", move.x, move.y, world(160.5, 120.25))
        local x,y = wag.input.mouse_pos()
        check("device", x,y, world(160.5, 120.25))
        local cx,cy = world(160.5,120.5)
        local ok, err = pcall(wag.image.load_from_snapshot, "thin-edge", cx, cy, lw*sw/(ow*vw), lh*sh/(oh*vh))
        if ok then
            local r,g,b = crop_rgb()
            assert(r == 0 and g == 0 and b == 0, "zero-row or zero-column view drew content")
        else
            thin_checks[#thin_checks+1] = string.format("thin %d crop %s", n, err)
        end
        index = index + 1
        if n == #thin then
            wag.engine.exit()
            assert(#thin_checks == 0, table.concat(thin_checks, " | "))
            wag.log.info("odd-present PASS subpixel scene and output (both axes)")
        end
    end
end

local function step(info)
    draw_scene = false
    if index > #cases then
        check_thin(info)
        phase = (phase + 1) % 3
        return
    end
    local w, h, mode, left, top, bw, bh = unpack(cases[index])
    if phase == 0 then
        space.set_window_size(w, h)
        space.set_render_size(320, 120)
        space.set_viewport{render={l=0,b=0,w=320,h=120}, strategy="stretch"}
        space.set_present_mode(mode)
        space.set_present_filter("nearest")
    elseif phase == 1 then
        local g = geometry(true)
        assert(g.pw == w and g.ph == h and g.window.w == w and g.window.h == h, "wrong fixture output")
        draw_scene = true
        inject(3)
    else
        local errors = {}
        local function world(px, py)
            return (px-left)*320/bw, 120-(py-top)*120/bh
        end
        local function position(label, x, y, px, py)
            local ex, ey = world(px, py)
            if math.abs(x-ex) > 1e-5 or math.abs(y-ey) > 1e-5 then
                errors[#errors+1] = string.format("%s (%g,%g) expected (%g,%g)", label,x,y,ex,ey)
            end
        end
        local events = assert(info.event, "missing injected batch")
        assert(#events == 3 and events[1].kind == "mouse_down" and
            events[2].kind == "mouse_move" and events[3].kind == "mouse_up", "wrong mouse batch")
        position("down", events[1].x, events[1].y, 160.5, 359.5)
        position("move", events[2].x, events[2].y, 160.5, 120.25)
        position("up", events[3].x, events[3].y, 320.5, 0.25)
        local x, y = wag.input.mouse_pos()
        position("device", x, y, 160.5, 120.25)
        local function pixel(px, py, want)
            local cx, cy = world(px+0.5, py+0.5)
            wag.image.load_from_snapshot("edge", cx, cy, 320/bw, 120/bh)
            local r,g,b = crop_rgb()
            if r ~= 0 or g ~= want or b ~= 0 then
                errors[#errors+1] = string.format("pixel (%d,%d) #%02x%02x%02x expected green=%d", px,py,r,g,b,want)
            end
        end
        if top > 0 then
            pixel(160, top+bh-1, 255)
            pixel(160, top-1, 0)
        elseif left > 0 then
            pixel(left+bw-1, 120, 255)
            pixel(left-1, 120, 0)
        else
            pixel(320, 120, 255)
        end
        assert(#errors == 0, table.concat(errors, " | "))
        wag.log.info(string.format("odd-present PASS %dx%d %s", w,h,mode))
        index = index + 1
    end
    phase = (phase + 1) % 3
end

function ExtFrameFunc(info)
    local ok, err = pcall(step, info)
    if not ok then wag.engine.exit(); error(err, 0) end
end
