local root = wag.install_root
local project = root .. "/Luminosa/Project/"
local basic = root .. "/Luminosa/Lumi/Basic/"
local debug_dir = root .. "/debug/"
local function read(path)
    local file = assert(io.open(path, "rb"))
    local value = assert(file:read("*a"))
    assert(file:close())
    return value
end
local function write(path, value)
    local file = assert(io.open(path, "wb"))
    assert(file:write(value))
    assert(file:close())
end
local mode = read(project .. "mode.txt")
local generation = read(project .. "generation.txt")
local broken = mode:match("^hot%-broken%-(.+)$")
local present = broken ~= nil or mode == "full" or mode == "late-remove"
    or (mode == "late-add" and generation == "old")
local has_drag = present or mode == "drag-only" or mode == "drag-extension-case"
local has_text = present or mode == "text-only" or mode == "text-name-case"
assert((type(wag.text) == "table") == has_text, "text availability before Project")
local drag = package.loaded["Lumi.Basic.drag_pause"]
assert((type(drag) == "table") == has_drag, "drag availability before Project")
if drag then assert(not drag.installed, "drag installed before Project") end
local function main() end
MainFrameFunc = main
PauseFrameFunc = function() end
local initialized, frames = false, 0

function GameInit()
    if mode == "cold-generated" then
        assert(os.remove(project .. "a_generated.lua"))
        assert(layer_generated == (generation == "old" and "before-project" or nil),
            "cold must discover generated files; hot must keep its captured inventory")
    end
    if drag then
        assert(drag.installed and wag.hook.on_frame_main ~= main,
            "drag did not capture preset Pause before Project and install afterwards")
    else
        assert(wag.hook.on_frame_main == main, "absent drag changed Main")
    end
    assert(type(lumi.screen.choose) == "function", "screen depends on Lumi directory")
    if mode == "late-add" and generation == "old" then
        assert(os.remove(basic .. "drag_pause.lua"))
        assert(os.remove(basic .. "text.lua"))
    end
    initialized = true
    wag.log.info("layer-optional " .. generation .. " init " .. mode)
end

function ExtFrameFunc()
    frames = frames + 1
    assert(initialized, "frame before initialization")
    if generation == "new" then
        assert(frames == 1, "not the first new frame")
        local status = read(debug_dir .. "reload_status.json")
        assert(status:find('"phase":"committed"', 1, true), status)
        write(debug_dir .. "layer_frame.json", status)
        wag.log.info("layer-optional new frame " .. mode)
        wag.engine.exit()
    elseif frames == 1 then
        if broken then
            assert(broken == "drag_pause" or broken == "text", "unexpected broken module")
            write(basic .. broken .. ".lua", string.format(
                'wag.log.info(%q)\nerror(%q)\n',
                "layer-optional hot failure executing " .. broken,
                "layer-optional hot error " .. broken))
        end
        write(debug_dir .. "command.txt", "reload scripts\n")
    elseif frames == 2 then
        local status = read(debug_dir .. "reload_status.json")
        assert(status:find('"phase":"ready"', 1, true), status)
        write(debug_dir .. "layer_ready.json", status)
        write(project .. "generation.txt", "new")
        if broken then wag.log.info("layer-optional old ready " .. mode) end
        if mode == "late-add" then
            write(basic .. "drag_pause.lua", 'error("late live drag executed")')
            write(basic .. "text.lua", 'error("late live text executed")')
        elseif mode == "late-remove" then
            assert(os.remove(basic .. "drag_pause.lua"))
            assert(os.remove(basic .. "text.lua"))
        end
    else
        wag.engine.exit()
        error("old generation continued after ready")
    end
end
