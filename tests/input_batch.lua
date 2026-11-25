local input = require("WagLib.input")
local KEY = require("WagLib.keycode").KEY
local inject = assert(package.loadlib("./Luminosa/Project/input_batch_inject.dll",
    "luaopen_input_batch_inject"))()
local file = assert(io.open("./Luminosa/Project/input-case.txt", "rb"))
local mode = file:read("*a")
file:close()
assert(mode == "letterbox" or mode == "stretch", "unknown input fixture mode")
local completed = 0
local event_receipts = 0
input.bind("batch-held", { keys = { "F21" } })

local function expect(condition, message)
    if not condition then
        wag.engine.exit()
        error(message, 2)
    end
end

local fake = {
    down = function() return false end,
    press = function() return false end,
    release = function() return true end,
    mouse_pos = function() return 903, 904 end,
    wheel = function() return 901, 902 end,
    gamepad_devices = function() return { 7 } end,
    gamepad_connected = function() return true end,
    gamepad_down = function() return true end,
    gamepad_press = function() return false end,
    gamepad_release = function() return true end,
    gamepad_axis = function() return 0.25 end,
}

local function fake_queries()
    expect(not input.down("batch-held") and not input.press("batch-held"), "fake key Down/Press")
    expect(input.release("batch-held"), "fake key Release")
    local x, y = input.mouse_pos()
    expect(x == 903 and y == 904, "fake mouse position")
    x, y = input.wheel()
    expect(x == 901 and y == 902, "fake wheel")
    local devices = input.gamepad_devices()
    expect(#devices == 1 and devices[1] == 7 and input.gamepad_connected(7), "fake gamepad connection")
    expect(input.gamepad_down(7, 0) and not input.gamepad_press(7, 0), "fake gamepad Down/Press")
    expect(input.gamepad_release(7, 0) and input.gamepad_axis(7, 0) == 0.25, "fake gamepad Release/axis")
end

local names = { [KEY.F20] = "tap", [KEY.F21] = "held", [KEY.F22] = "repeat" }
local function signature(events)
    local markers = {}
    for i, event in ipairs(events) do
        local kind = event.kind
        if kind == "key_down" or kind == "key_up" then
            local name = names[event.scancode] or tostring(event.scancode)
            markers[i] = name .. ":" .. kind .. ":" .. tostring(event["repeat"])
        elseif kind == "mouse_down" or kind == "mouse_up" then
            markers[i] = kind .. ":" .. tostring(event.button)
        elseif kind == "wheel" then
            markers[i] = kind .. ":" .. tostring(event.dx) .. ":" .. tostring(event.dy)
        else
            markers[i] = tostring(kind)
        end
    end
    return table.concat(markers, ",")
end

local expected = {
    [4] = "held:key_up:false,tap:key_down:false,tap:key_up:false,held:key_down:false,"
        .. "repeat:key_down:true,mouse_down:5,mouse_move,mouse_up:5,wheel:0:7,wheel:0:11",
    [6] = "held:key_up:false,repeat:key_up:false,mouse_up:5",
}
local function key(scancode, down, press, release)
    expect(wag.input.down(scancode) == down, "Down mismatch: " .. scancode)
    expect(wag.input.press(scancode) == press, "Press mismatch: " .. scancode)
    expect(wag.input.release(scancode) == release, "Release mismatch: " .. scancode)
end

local function position(label, x, y, expected_x, expected_y)
    expect(type(x) == "number" and type(y) == "number"
        and math.abs(x - expected_x) < 1e-6 and math.abs(y - expected_y) < 1e-6,
        string.format("%s coordinates: expected (%g, %g), got (%s, %s)",
            label, expected_x, expected_y, tostring(x), tostring(y)))
end

-- SDL client 640x480, scene 320x120; letterbox occupies y=[120,360), stretch y=[0,480).
-- The viewport is stretched in BOTH cases: only the outer presentation changes.
local letterbox = mode == "letterbox"
local down_y, move_y, up_y = letterbox and 76 or 60, letterbox and 60 or 52, letterbox and -4 or 20
local other_mode, other_move_y = letterbox and "stretch" or "letterbox", letterbox and 52 or 60

local function check(phase, round, info)
    expect(wag.space.get_present_mode() == (round == 5 and other_mode or mode), phase .. " applied mode in round " .. round)
    if round == 5 then
        expect(info.event == nil, "empty round must expose nil to Ext")
    else
        expect(type(info.event) == "table", "nonempty round must expose an event array")
        local actual = signature(info.event)
        expect(actual == expected[round], "event order or payload mismatch: " .. actual)
    end
    key(KEY.F20, false, round == 4, false)
    key(KEY.F21, round < 6, round == 4, round == 6)
    key(KEY.F22, round < 6, false, round == 6)
    expect(not wag.input.mouse_down(5) and wag.input.mouse_press(5) == (round == 4), "mouse Down/Press mismatch")
    expect(not wag.input.mouse_release(5), "phantom mouse release")
    local x, y = wag.input.wheel()
    expect(x == 0 and y == (round == 4 and 18 or 0), "wheel snapshot mismatch")
    if round == 4 then
        local down, move, up = info.event[6], info.event[7], info.event[8]
        position(phase .. " mouse_move", move.x, move.y, 16, move_y)
        x, y = wag.input.mouse_pos()
        position(phase .. " mouse_pos", x, y, 16, move_y)
        position(phase .. " mouse_down", down.x, down.y, -32, down_y)
        position(phase .. " mouse_up", up.x, up.y, 48, up_y)
        fake_queries()
    elseif round == 5 then
        x, y = wag.input.mouse_pos()
        position("empty batch remaps last raw motion", x, y, 16, other_move_y)
    elseif round == 6 then
        local up = info.event[3]
        position(phase .. " top-left mouse_up", up.x, up.y, -48, letterbox and 108 or 76)
        x, y = wag.input.mouse_pos()
        position(phase .. " last motion after another button", x, y, 16, move_y)
    end
    wag.log.info(string.format("input-batch %s round=%d", phase, round))
end

function EventFunc(info)
    local round = completed + 1
    if round < 4 or round > 6 then return end
    event_receipts = event_receipts + 1
    expect(round ~= 5, "empty round dispatched on_event")
    check("event", round, info)
    if round == 4 then
        expect(select("#", wag.space.set_present_mode(other_mode)) == 0, "set_present_mode returned a value")
        expect(wag.space.get_present_mode() == mode, "EventFunc request escaped the frame tail")
        local x, y = wag.input.mouse_pos()
        position("after EventFunc request", x, y, 16, move_y)
        -- Ext must receive the original array and items after both edits.
        info.event[1].kind = "fixture_mutated_item"
        info.event[#info.event + 1] = { kind = "fixture_extra_item" }
    end
end

function ExtFrameFunc(info)
    completed = completed + 1
    if completed == 1 then
        wag.space.set_window_size(640, 480)
        wag.space.set_render_size(320, 120)
        wag.space.set_present_mode(mode)
    elseif completed == 3 then
        local sw, sh = wag.space.get_frame_size()
        local ow, oh = wag.space.get_output_size()
        expect(sw == 320 and sh == 120 and ow == 640 and oh == 480 and wag.space.get_present_mode() == mode,
            string.format("%s fixture geometry: frame=%sx%s output=%sx%s", mode, sw, sh, ow, oh))
        wag.space.set_viewport { render = { l = -48, b = 12, w = 128, h = 64 }, strategy = "stretch" }
        input.set_source(fake)
        inject(1)
    elseif completed >= 4 and completed <= 6 then
        local count = completed == 5 and 0 or 1
        expect(event_receipts == count, string.format("on_event count in round %d: expected %d, got %d",
            completed, count, event_receipts))
        event_receipts = 0
        check("ext", completed, info)
        if completed == 4 then
            input.use_device()
            expect(input.down("batch-held") and input.press("batch-held"), "use_device must restore device state")
            local x, y = input.mouse_pos()
            position("restored device mouse", x, y, 16, move_y)
            input.set_source(fake)
            input.set_source(nil)
            expect(input.down("batch-held") and input.press("batch-held"), "set_source(nil) must restore device state")
        elseif completed == 5 then
            expect(input.down("batch-held") and not input.press("batch-held"), "held action in empty round")
            wag.log.info(string.format("input-batch Event request %s->%s old-y=%d next-empty-y=%d",
                mode, other_mode, move_y, other_move_y))
            wag.space.set_present_mode(mode)
            inject(2)
        else
            expect(not input.down("batch-held") and input.release("batch-held"), "released action in final round")
            wag.log.info(string.format("input-batch %s scene=320x120 output=640x480 down=(-32,%d) move=(16,%d) up=(48,%d)",
                mode, down_y, move_y, up_y))
            wag.log.info("input-batch PASS ordered edges, coordinates, empty batch, isolated snapshots, query source")
            wag.engine.exit()
        end
    end
end
