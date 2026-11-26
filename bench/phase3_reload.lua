-- Run as Luminosa/Project/main.lua in an isolated package with --control=debug.
local root = require("WagLib.resolve").install_root()
local debug_dir = root .. "/debug/"
local now = assert(package.loadlib(root .. "/reload_clock.dll", "luaopen_phase3_clock"))
local engine, space, draw = wag.engine, wag.space, wag.draw

local function read(name)
    local file = assert(io.open(debug_dir .. name, "rb"))
    local data = assert(file:read("*a"))
    assert(file:close())
    return data
end

local function write(name, data)
    local file = assert(io.open(debug_dir .. name, "wb"))
    assert(file:write(data))
    assert(file:close())
end

local generation = read("stage.txt")
assert(generation == "old" or generation == "new", generation)
local mode, warmup = read("reload-case.txt"):match("^(%a+) (%d+)$")
assert(mode == "render" or mode == "zero", mode)
warmup = assert(tonumber(warmup))
local rows = {"event,generation,qpc,ext,main,render,width,height"}
local ext, main, render = 0, 0, 0
local sent, latest_logic, latest_logic_ext = false, nil, nil

local function mark(event, ticks, width, height)
    rows[#rows + 1] = ("%s,%s,%.0f,%d,%d,%d,%d,%d"):format(event, generation,
        ticks, ext, main, render, width or 0, height or 0)
end

local color = generation == "old" and 0xFFD02020 or 0xFF20D020
local function vertex(x, y)
    return {x=x, y=y, z=0, u=0, v=0, color=color}
end
local quad = {vertex(0, 360), vertex(640, 360), vertex(640, 0), vertex(0, 0)}

function GameInit()
    if generation == "old" then
        space.set_window_size(640, 360)
        space.set_render_size(640, 360)
        space.set_viewport{render={l=0, b=0, w=640, h=360}, strategy="stretch"}
        space.set_present_mode("stretch")
        wag.time.set_target_fps(60)
    end
    mark("init", now())
end

function ExtFrameFunc()
    ext = ext + 1
    if generation == "new" then
        if ext == 1 then mark("first_ext", now()) end
        if mode == "zero" then engine.exit() end -- The runner will reject nonzero counts.
    elseif sent then
        local ticks = now()
        local status = read("reload_status.json")
        write("observed-status.json", status)
        if not status:find('"phase":"ready"', 1, true) then
            engine.exit()
            error("Expected ready on the old frame: " .. status)
        end
        mark("ready", ticks)
        write("old-events.csv", table.concat(rows, "\n") .. "\n")
        if mode == "zero" then engine.exit() end
    elseif render == warmup then
        assert(main == warmup + 1 and ext == warmup + 2, "old generation did not warm up in active frames")
        write("stage.txt", "new")
        write("command.tmp", "reload scripts\n")
        -- Same OS counter as the host sampler, just before publication to the control poll.
        mark("request", now())
        assert(os.rename(debug_dir .. "command.tmp", debug_dir .. "command.txt"))
        sent = true
    end
end

function MainFrameFunc()
    main = main + 1
    if generation == "new" then
        latest_logic = now()
        latest_logic_ext = ext
        if main == 1 then mark("first_main", latest_logic) end
    end
end

function MainRenderFunc()
    -- Display requests take effect at the end of the setup frame.
    if generation == "old" and ext == 1 then return end
    local w, h = space.get_frame_size()
    local ow, oh = space.get_output_size()
    assert(w == 640 and h == 360 and ow == w and oh == h,
        ("unexpected render/output extent: %dx%d/%dx%d"):format(w, h, ow, oh))
    draw.draw_vertices(0, -1, 0, unpack(quad))
    render = render + 1
    if generation == "new" then
        local ticks = now()
        assert(latest_logic_ext == ext and engine.get_state() == "normal",
            "render without new active logic in the same frame")
        mark("render_frame_main", latest_logic)
        mark("first_render", ticks, w, h)
        engine.exit()
    end
end

function GameExit()
    if generation == "new" then
        mark("exit", now())
        write("new-events.csv", table.concat(rows, "\n") .. "\n")
    end
end
