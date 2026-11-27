local root = require("WagLib.resolve").install_root()
local debug_dir = root .. "/debug/"
local asset_dir = root .. "/published/"
local generation = require("Project.asset_generation")
local space, image, container, draw = wag.space, wag.image, wag.container, wag.draw
local windows = package.config:sub(1, 1) == "\\"
local probe = windows and "input_batch_inject.dll" or "package_root_probe.so"
local geometry, crop_rgb = assert(package.loadlib(root .. "/Luminosa/Project/" .. probe,
    "luaopen_display_contract_probe"))()
local output_w, output_h = 640, 480

-- The same sprite placement and frame indices are used by all generations.
local sprites = {{"hero", 0, 32}, {"hero", 1, 96}, {"stripe", 0, 160}, {"sign", 0, 224}}
local tick, step = 0, "initial"
local capture = false
local hot = generation == "g1" or generation == "g2"
assert(hot or generation == "initial" or generation == "cold-g1" or generation == "cold-g2",
    "unexpected generation: " .. tostring(generation))
local renders, logic_tick = 0, 0
local captured, sampled = nil, false
local handles = {}
local finalizer_probe

local function finalizer_record(name)
    return name .. " begin 1\n" .. name .. " spawned 1 5 5\n"
end

local expected_finalizers = generation == "g1" and finalizer_record("initial")
    or generation == "g2" and (finalizer_record("initial") .. finalizer_record("g1")) or ""

local function check_finalizers()
    local file = assert(io.open(debug_dir .. "finalizers.txt", "rb"))
    local actual = assert(file:read("*a"))
    assert(file:close())
    assert(actual == expected_finalizers,
        generation .. ": unexpected finalizer order/count: " .. actual)
end

local function write(name, value, mode)
    local file = assert(io.open(debug_dir .. name, mode))
    assert(file:write(value))
    assert(file:close())
end

local function exists(name)
    local file, err, errno = io.open(debug_dir .. name, "rb")
    if not file then assert(errno == 2, err); return false end
    assert(file:close())
    return true
end

function GameInit()
    check_finalizers()
    assert(package.loaded["Theme.late"] == nil, "late module already loaded during initialization")
    assert(container.count_live_all() == 0 and container.count_occupied_all() == 0,
        generation .. ": new generation did not receive empty pools")
    if windows then
        space.set_window_size(output_w, output_h)
    else
        -- An X11 resize can land between capture and readback. Keep the original output.
        output_w, output_h = space.get_output_size()
        assert(output_w > 0 and output_h > 0, "empty SDL output at startup")
    end
    space.set_render_size(320, 240)
    space.set_viewport{render={l=0, b=0, w=320, h=240}, strategy="stretch"}
    space.set_present_mode("stretch")
    space.set_present_filter("nearest")

    local catalog = dofile(asset_dir .. "catalog.lua")
    local pool = container.new_pool("asset-increment")
    container.register_class(1, {})
    local images = {}
    for _, sprite in ipairs(sprites) do
        local name, frame, x = unpack(sprite)
        if not images[name] then
            local branch = assert(catalog.frames[name], name)
            local handle = image.load_from_file(catalog.namespace .. ":frames:" .. name, asset_dir .. branch.bmp)
            image.define_frames(handle, dofile(asset_dir .. branch.table))
            images[name] = handle
        end
        handles[#handles + 1] = container.spawn(pool,
            {class=1, img=images[name], frame=frame, x=x, y=128, sx=8, sy=8})
    end
    local calls = 0
    finalizer_probe = newproxy(true)
    getmetatable(finalizer_probe).__gc = function(self)
        calls = calls + 1
        -- Record entry first: even a swallowed VM-close error leaves an incomplete receipt.
        write("finalizers.txt", ("%s begin %d\n"):format(generation, calls), "ab")
        assert(calls == 1 and rawequal(self, finalizer_probe), "unexpected finalizer invocation")
        assert(container.count_live_all() == 4 and container.count_occupied_all() == 4,
            "native pools were cleared before old VM close")
        for _, handle in ipairs(handles) do assert(container.alive(handle), "old sprite lost before close") end
        local spawned = container.spawn(pool, {class=1, visible=false})
        local live, occupied = container.count_live_all(), container.count_occupied_all()
        assert(container.alive(spawned) and live == 5 and occupied == 5,
            "finalizer did not create its native object")
        write("finalizers.txt", ("%s spawned %d %d %d\n"):format(
            generation, calls, live, occupied), "ab")
    end
end

local function read_pixels(stage)
    check_finalizers()
    assert(captured and captured.stage == stage and tick == captured.tick + 1,
        "capture must be read in the next Ext frame")
    if stage ~= "rejected" then
        assert(package.loaded["Theme.late"] == nil, "late require was not the first import")
        if hot then assert(tick == 2, "hot late require must run in frame 2") end
    end
    local late = require("Theme.late")
    assert(late == generation, ("%s: late require expected %s, got %s"):format(
        stage, generation, tostring(late)))
    assert(container.count_live_all() == 4 and container.count_occupied_all() == 4,
        stage .. ": unexpected pool contents")
    for _, handle in ipairs(handles) do assert(container.alive(handle), stage .. ": dead sprite") end
    local g = geometry(true)
    assert(g.pw == output_w and g.ph == output_h,
        ("expected %dx%d output, got %dx%d"):format(output_w, output_h, g.pw, g.ph))
    local pw, ph = 320 / g.pw, 240 / g.ph
    local y = (math.floor(123.75 / ph) + 0.5) * ph
    local colors = {}
    -- Interior of each sprite, followed by the black gap to the right of the last one.
    for _, x in ipairs({36.25, 100.25, 164.25, 228.25, 236.25}) do
        local cx = (math.floor(x / pw) + 0.5) * pw
        image.load_from_snapshot("asset-probe", cx, y, pw, ph)
        colors[#colors + 1] = ("%02x%02x%02x"):format(crop_rgb())
    end
    local value = table.concat(colors, " ")
    wag.log.info("asset-increment " .. stage .. " " .. value)
    -- Publish the receipt before the RGB marker; the host checks capture identity and frame order.
    write(stage .. ".capture.json", ('{"generation":"%s","late":"%s","capture_tick":%d,' ..
        '"capture_render":%d,"read_tick":%d,"output":[%d,%d]}\n'):format(
        generation, late, captured.tick, captured.render, tick, g.pw, g.ph), "wb")
    write("pixels.tmp", value .. "\n", "wb")
    assert(os.rename(debug_dir .. "pixels.tmp", debug_dir .. stage .. ".rgb"))
    captured = nil
end

local function advance()
    tick = tick + 1
    capture = false
    if hot and tick == 1 then
        -- After GameInit, poison the live file before this generation's first require.
        assert(package.loaded["Theme.late"] == nil, "late module loaded before disk edit")
        local file = assert(io.open(root .. "/Luminosa/Theme/late.lua", "wb"))
        assert(file:write('return "disk"\n'))
        assert(file:close())
    end
    if captured then
        local stage = captured.stage
        read_pixels(stage)
        if stage == "rejected" then
            step = "wait-for-fix"
        else
            sampled = true
            if generation == "initial" then step = "wait-for-reject"
            elseif generation == "g1" then step = "wait-for-second"
            else wag.engine.exit() end
        end
        return
    end
    if step == "wait-for-reject" and exists("reject.ready") then
        write("command.txt", "reload scripts\n", "ab")
        step = "capture-rejection"
    elseif step == "capture-rejection" then
        -- The engine polls control before Ext; request a fresh snapshot after rejection.
        capture = true
        step = "await-rejection-capture"
    elseif step == "wait-for-fix" and exists("fix.ready") then
        write("command.txt", "reload scripts\n", "ab")
        step = "wait-for-commit"
    elseif step == "wait-for-second" and exists("second.ready") then
        write("command.txt", "reload scripts\n", "ab")
        step = "wait-for-commit"
    end
end

function ExtFrameFunc()
    local ok, err = pcall(advance)
    if not ok then wag.engine.exit(); error(err, 0) end
end

function MainFrameFunc()
    logic_tick = tick
end

function MainRenderFunc()
    renders = renders + 1
    assert(logic_tick == tick, "render without new generation logic in the same frame")
    -- Paint a known backdrop so a missing blue hero frame cannot match the scene clear.
    local function black(x, y) return {x=x, y=y, z=0, u=0, v=0, color=0xFF000000} end
    draw.draw_vertices(0, -1, 0, black(0,240), black(320,240), black(320,0), black(0,0))
    draw.emit_containers()
    -- Cold start needs one frame to apply display requests. Hot generations inherit
    -- the same display configuration and must capture their first active render.
    if capture or (not sampled and (hot or tick >= 2)) then
        assert(not captured, "overwriting an unread capture")
        if hot and not sampled then assert(renders == 1, "missed first hot render") end
        draw.capture_snapshot()
        captured = {stage=capture and "rejected" or generation, tick=tick, render=renders}
    end
end
