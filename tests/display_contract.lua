local space, engine = wag.space, wag.engine
local objects = require("Lumi.Basic.object")
local entry = "luaopen_display_contract_probe"
local open_probe = assert(package.loadlib("./Luminosa/Project/input_batch_inject.dll", entry))
local function check_probe(...)
    local n = select("#", ...)
    local geometry, crop_rgb, resize_client = ...
    if n ~= 3 or type(geometry) ~= "function" or type(crop_rgb) ~= "function" or type(resize_client) ~= "function" then
        error(string.format("%s: expected 3 functions (geometry, crop_rgb, resize_client); got %d results (first three: %s, %s, %s)",
            entry, n, type(geometry), type(crop_rgb), type(resize_client)))
    end
    return geometry, crop_rgb, resize_client
end
local geometry, crop_rgb, resize_client = check_probe(open_probe())
local file = assert(io.open("./Luminosa/Project/display-case.txt", "rb"))
local case = file:read("*a")
file:close()
assert(case == "windowed" or case == "borderless", "unknown display case")
local round, dels = 0, 0
local before, enter_frame, exit_frame

local function receipt(text) wag.log.info("display-contract " .. text) end
local function eq(label, got, want)
    assert(got == want, string.format("%s: expected %s, got %s", label, tostring(want), tostring(got)))
end
local function pair(label, w, h, ...)
    eq(label .. " result count", select("#", ...), 2)
    local x, y = ...
    eq(label .. " width", x, w)
    eq(label .. " height", y, h)
end
local function no_result(label, ...) eq(label .. " result count", select("#", ...), 0) end
local function one(label, want, ...)
    eq(label .. " result count", select("#", ...), 1)
    eq(label, (...), want)
end
local function rejected(key, ...)
    local ok, err = pcall(space[key], ...)
    assert(not ok and tostring(err):find(key, 1, true), key .. " expected named error; got " .. tostring(err))
end
local function same_rect(label, got, want)
    for _, k in ipairs({"x", "y", "w", "h"}) do eq(label .. "." .. k, got[k], want[k]) end
end
local function display(g)
    pair("live output vs SDL pixels", g.pw, g.ph, space.get_output_size())
    same_rect("display bounds", space.get_display_bounds(), g.bounds)
    same_rect("display work", space.get_display_work_area(), g.work)
    assert(g.display ~= 0 and g.bounds.w > 0 and g.bounds.h > 0 and g.work.w > 0 and g.work.h > 0,
        "no current display with usable bounds")
end
local function applied(w, h, mode, filter)
    pair("applied render", w, h, space.get_render_size())
    pair("frame-start scene", w, h, space.get_frame_size())
    one("present mode", mode, space.get_present_mode())
    one("present filter", filter, space.get_present_filter())
end
local function only_client(w, h)
    local g = geometry(true)
    eq("SDL fullscreen", g.fullscreen, false)
    pair("SDL client", w, h, g.window.w, g.window.h)
    pair("fixture requires 1:1 pixels", w, h, g.pw, g.ph)
    display(g)
    return g
end

-- Clip one *output* pixel from the staged image, using the public logical-center API.
-- The world is always 320x120. Fixed rows straddle the two half-open box edges.
local function pixels(letter)
    local sy, pad = letter and 2 or 4, letter and 120 or 0
    for _, row in ipairs({0, 119, 120, 239, 240, 359, 360, 479}) do
        local handle = wag.image.load_from_snapshot("display-pixel", 80.25,
            120 - (row + 0.5 - pad) / sy, 0.5, 1 / sy)
        local r, g, b = crop_rgb()
        pair("crop", 1, 1, wag.image.size(handle))
        wag.image.unload("display-pixel")
        local color = r * 65536 + g * 256 + b
        local want
        if letter then
            if row < 120 or row >= 360 then want = 0
            else want = row < 240 and 0xFFFFFF or 0x00FF00 end
        else
            -- With linear filtering the two center rows mix both halves.
            if row == 239 or row == 240 then
                assert(r == 255 and g > 0 and g < 255 and b == 0,
                    string.format("stretch row %d expected red/yellow mix, got #%06x", row, color))
            else want = row < 240 and 0xFF0000 or 0xFFFF00 end
        end
        if want ~= nil then eq(string.format("%s pixel (160,%d) #%06x", letter and "letterbox" or "stretch", row, color), color, want) end
    end
end

local function draw_half(top, bottom, color)
    local function v(x, y) return { x=x, y=y, z=0, u=0, v=0, color=color } end
    wag.draw.draw_vertices(0, 0, 0, v(0,top), v(320,top), v(320,bottom), v(0,bottom))
end
function MainRenderFunc()
    if case ~= "windowed" or (round ~= 2 and round ~= 3) then return end
    draw_half(120, 60, round == 2 and 0xFFFFFFFF or 0xFFFF0000)
    draw_half(60, 0, round == 2 and 0xFF00FF00 or 0xFFFFFF00)
end

local function on_del()
    dels = dels + 1
    eq("del round", round, 2)
    eq("del count", dels, 1)
    one("del fullscreen", "none", space.get_fullscreen())
    pair("del last processed window request", 640, 480, space.get_window_size())
    only_client(640, 480)
    if case == "windowed" then
        applied(320, 120, "letterbox", "nearest")
        pixels(true)
        receipt("del old applied; fresh letterbox black/white/green/black")
    else
        applied(320, 120, "letterbox", "linear")
        one("stage 11 owns pause before fullscreen apply", "paused", engine.get_state())
        receipt("del paused; fullscreen cache and SDL still windowed")
    end
end
local function guarded(f, ...)
    local ok, err = pcall(f, ...)
    if not ok then engine.exit(); error("display " .. case .. " round " .. round .. ": " .. tostring(err), 0) end
end
local witness
function GameInit()
    objects.register(1, { del = function() guarded(on_del) end })
    witness = objects.new(1, { visible=false })
end

local function windowed()
    if round == 1 then
        applied(1920, 1080, "letterbox", "linear")
        one("default fullscreen", "none", space.get_fullscreen())
        no_result("fullscreen same-mode no-op", space.set_fullscreen("none"))
        one("no window request yet", nil, space.get_window_size())
        local initial = geometry()
        display(initial)
        pair("preset", 1024, 768, lumi.screen.size_of("xga"))
        one("choose acknowledges submission", true, lumi.screen.choose("xga"))
        one("chosen name", "xga", lumi.screen.current())
        no_result("set_window_size", space.set_window_size(640, 480))
        one("pending is not processed", nil, space.get_window_size())
        pair("output after pending", initial.pw, initial.ph, space.get_output_size())
        no_result("set_viewport", space.set_viewport{render={l=0,b=0,w=320,h=120}, strategy="stretch"})
        local vp = space.get_viewport()
        eq("viewport strategy", vp.strategy, "stretch")
        eq("viewport l", vp.render.l, 0); eq("viewport b", vp.render.b, 0)
        pair("viewport render", 320, 120, vp.render.w, vp.render.h)
        eq("no viewport box", vp.viewport, nil); eq("no viewport transform", vp.transform, nil)
        no_result("max allowed, overwritten before allocation", space.set_render_size(16384, 1))
        no_result("rounded scene", space.set_render_size(319.6, 119.6))
        no_result("rounded zero leaves pending alone", space.set_render_size(0.49, 1))
        no_result("set_present_mode", space.set_present_mode("stretch"))
        no_result("last present mode", space.set_present_mode("letterbox"))
        no_result("set_present_filter", space.set_present_filter("nearest"))
        rejected("set_render_size", 0, 1); rejected("set_render_size", 1, -1)
        rejected("set_render_size", 1, 16384.01); rejected("set_render_size", 0/0, 1)
        rejected("set_render_size", 1, math.huge); rejected("set_window_size", 0, 1)
        rejected("set_fullscreen", "BORDERLESS"); rejected("set_present_mode", "Stretch")
        rejected("set_present_filter", "Nearest")
        applied(1920, 1080, "letterbox", "linear")
        receipt("choose=true; primitives=0 results; new viewport, old applied")
    elseif round == 2 then
        before = only_client(640, 480)
        applied(320, 120, "letterbox", "nearest")
        pair("processed window", 640, 480, space.get_window_size())
        one("selection is not actual", "xga", lumi.screen.current())
        local b, a = before.bounds, before.work
        wag.log.info(string.format("display-geometry id=%d bounds=(%d,%d,%d,%d) work=(%d,%d,%d,%d)",
            before.display, b.x,b.y,b.w,b.h, a.x,a.y,a.w,a.h))
        space.set_render_size(160, 60); space.set_present_mode("stretch"); space.set_present_filter("linear")
        space.set_window_size(640.25, 480.25)
        objects.kill(witness.handle)
        wag.draw.capture_snapshot()
    elseif round == 3 then
        eq("previous del", dels, 1)
        applied(160, 60, "stretch", "linear")
        pair("unrounded processed request", 640.25, 480.25, space.get_window_size())
        only_client(640, 480)
        wag.draw.capture_snapshot()
        receipt("next scene=160x60 stretch/linear; requested=640.25x480.25 actual=640x480")
    elseif round == 4 then
        pixels(false)
        -- An external resize inside the same hook distinguishes live output from stage 1.
        resize_client(632, 464)
        only_client(632, 464)
        applied(160, 60, "stretch", "linear")
        pair("SDL did not replace processed request", 640.25, 480.25, space.get_window_size())
        space.set_window_size(640.25, 480.25) -- deduplicate vs last request, not actual
        space.set_render_size(0.5, 1)
        receipt("fresh stretch red/yellow; same-hook live=632x464 frozen=160x60")
    elseif round == 5 then
        only_client(632, 464)
        applied(1, 1, "stretch", "linear")
        receipt("PASS windowed: duplicate request did not reassert window")
        engine.exit()
    end
end

local function desktop()
    one("fullscreen cache", "borderless", space.get_fullscreen())
    local g = geometry(true)
    eq("SDL fullscreen flag", g.fullscreen, true)
    eq("SDL exclusive display mode", g.exclusive, false)
    eq("display owning window", g.display, before.display)
    display(g)
    same_rect("desktop window", g.window, g.bounds)
end
local function restored(w, h)
    one("restored cache", "none", space.get_fullscreen())
    local g = only_client(w, h)
    eq("restored x", g.window.x, before.window.x); eq("restored y", g.window.y, before.window.y)
    eq("restored border", g.bordered, before.bordered); eq("restored maximization", g.maximized, before.maximized)
    eq("restored display", g.display, before.display)
end
local function borderless(info)
    if round == 1 then
        no_result("set_window_size", space.set_window_size(640, 480))
        space.set_render_size(320, 120)
    elseif round == 2 then
        before = only_client(640, 480)
        eq("fixture needs unmaximized window", before.maximized, false)
        assert(before.bounds.w > 640 or before.bounds.h > 480, "desktop must differ from 640x480 client")
        enter_frame = info.frame
        no_result("request enter", space.set_fullscreen("borderless"))
        space.set_render_size(160, 60)
        applied(320, 120, "letterbox", "linear")
        one("request is not cache", "none", space.get_fullscreen())
        one("request does not change this branch", "normal", engine.get_state())
        eq("request is not SDL state", geometry().fullscreen, false)
        objects.kill(witness.handle)
    elseif round == 3 then
        eq("del ran before this round", dels, 1)
        eq("first pause did not advance frame", info.frame, enter_frame)
        one("transition pause", "paused", engine.get_state())
        desktop()
        applied(160, 60, "letterbox", "linear")
        receipt("entered desktop borderless; fullscreen-only pause froze frame")
    elseif round == 4 then
        eq("transition released its own pause", info.frame, enter_frame + 1)
        one("fullscreen does not sustain pause", "normal", engine.get_state())
        exit_frame = info.frame
        engine.pause()
        no_result("request leave", space.set_fullscreen("none"))
        desktop()
    elseif round == 5 then
        restored(640, 480)
        eq("first exit pause", info.frame, exit_frame)
        one("exit pause", "paused", engine.get_state())
        receipt("restored original SDL rect and flags")
    elseif round == 6 then
        eq("user still freezes frame", info.frame, exit_frame)
        one("fullscreen did not release user pause", "paused", engine.get_state())
        engine.resume()
    elseif round == 7 then
        eq("user resumed", info.frame, exit_frame + 1)
        one("resumed", "normal", engine.get_state())
        before = only_client(640, 480)
        space.set_fullscreen("borderless")
    elseif round == 8 then
        desktop()
        no_result("request new restore size", space.set_window_size(512, 352))
        pair("size still pending", 640, 480, space.get_window_size())
    elseif round == 9 then
        desktop()
        pair("size processed, not current desktop", 512, 352, space.get_window_size())
        space.set_fullscreen("none")
    elseif round == 10 then
        restored(512, 352)
        receipt("PASS borderless: user pause retained; windowed override restored at saved position")
        engine.exit()
    end
end

function ExtFrameFunc(info)
    round = round + 1
    guarded(case == "windowed" and windowed or borderless, info)
end
