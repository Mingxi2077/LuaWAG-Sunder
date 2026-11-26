local root = wag.install_root
local project = root .. "/Luminosa/Project/"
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

local function say(value)
    wag.log.info("reload-layer " .. value)
end

local generation = read(project .. "generation.txt")
assert(generation == "old" or generation == "new", "unexpected generation")
local frames, initialized = 0, false

function GameInit()
    assert(layer_error_entered == generation, "failing module did not start")
    assert(layer_error_after == generation, "later module did not execute")
    if generation == "old" then
        assert(layer_error_completed == "old", "cold module did not complete")
        _G.layer_error_old_identity = {}
        say("old init")
    else
        assert(rawget(_G, "layer_error_old_identity") == nil, "old VM survived commit")
        assert(rawget(_G, "layer_error_completed") == nil, "failing module completed")
        say("new init; failed module incomplete; later module ran")
    end
    initialized = true
end

function ExtFrameFunc()
    frames = frames + 1
    if generation == "old" then
        if frames == 1 then
            write(debug_dir .. "command.txt", "reload scripts\n")
            say("old queued")
        elseif frames == 2 then
            local ready = read(debug_dir .. "reload_status.json")
            assert(ready:find('"phase":"ready"', 1, true), ready)
            write(debug_dir .. "layer_ready.json", ready)
            -- Both module sources remain unchanged; only new execution sees this sidecar.
            write(project .. "generation.txt", "new")
            say("old ready; sidecar new")
        else
            wag.engine.exit()
            error("old generation continued instead of committing")
        end
    end
end

function MainFrameFunc()
    if generation == "new" then
        assert(initialized and frames == 1, "missing new initialization or first frame")
        assert(layer_error_after == "new" and rawget(_G, "layer_error_completed") == nil)
        assert(wag.engine.get_state() == "normal", "new Main frame was not active")
        local status = read(debug_dir .. "reload_status.json")
        assert(status:find('"phase":"committed"', 1, true), status)
        write(debug_dir .. "layer_new_frame.json", status)
        say("new frame")
        wag.engine.exit()
    end
end
