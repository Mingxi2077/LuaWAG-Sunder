-- The runner omits Lumi so each VM owns exactly one dispatcher before the
-- first collision callback. No registry inspection or native injector is used.
local root = wag.install_root
local project, debug_dir = root .. "/Luminosa/Project/", root .. "/debug/"
local container, collide, engine = wag.container, wag.collide, wag.engine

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
    wag.log.info("reload-collision " .. value)
end

local scenario = read(project .. "collision_case.txt")
local generation = read(project .. "generation.txt")
assert(scenario == "del-main" or scenario == "del-pause", "unexpected case")
assert(generation == "old" or generation == "new", "unexpected generation")
local paused = scenario == "del-pause"
local expected_main = paused and 2 or 1
local frames, main_calls, pause_calls, del_calls = 0, 0, 0, 0
local forward_calls, reverse_calls, dropped_calls = 0, 0, 0
local ready, completed = false, false
local victim, left, right

local function dispatch(kind, handle)
    assert(kind == "del" and handle == victim, "unexpected dispatcher invocation")
    assert(not container.alive(handle), "del ran before invalidation")
    del_calls = del_calls + 1
    assert(del_calls == 1, "duplicate del")
    if generation == "old" then
        assert(ready and frames == 2, "old del was not in the ready round")
        assert(container.count_occupied_all() == 0, "old victim was not recycled")
        -- This is after collision settlement and before this round's reload commit.
        collide.check(1, 2, function()
            error("old collision callback survived replacement")
        end)
        say("old del queued pair after recycle")
    else
        assert(frames == expected_main and main_calls == 1, "new del in wrong round")
        assert(forward_calls == 1 and reverse_calls == 1, "del preceded collision settlement")
        say("new dispatcher usable")
    end
end

function GameInit()
    assert(container.count_live_all() == 0 and container.count_occupied_all() == 0,
        "generation did not start with empty pools")
    container.set_dispatcher(dispatch)
    container.register_class(1, {del = dispatch})
    container.register_class(2, {})
    local pool = container.new_pool("reload-collision")
    victim = container.spawn(pool, {class = 1, visible = false})
    if generation == "new" then
        local function point(group)
            return container.spawn(pool, {class = 2, visible = false, group = group,
                x = 0, y = 0, collides = true, hit = {kind = "point"}})
        end
        left, right = point(1), point(2)
    end
    say(generation .. " init " .. scenario)
end

function ExtFrameFunc()
    frames = frames + 1
    if generation == "old" then
        if frames == 1 then
            if paused then engine.pause() end
            write(debug_dir .. "command.txt", "reload scripts\n")
            say("old queued reload")
        elseif frames == 2 then
            assert(engine.get_state() == (paused and "paused" or "normal"), "wrong old mode")
            local status = read(debug_dir .. "reload_status.json")
            assert(status:find('"phase":"ready"', 1, true), status)
            write(debug_dir .. "collision_ready.json", status)
            write(project .. "generation.txt", "new")
            ready = true
            container.kill(victim)
            assert(not container.alive(victim) and container.count_occupied_all() == 1,
                "kill did not leave the old victim pending recycle")
            say("old ready; killed victim")
        else
            engine.exit()
            error("old generation continued after ready")
        end
        return
    end

    if frames == 1 then
        assert(engine.get_state() == (paused and "paused" or "normal"), "wrong first new mode")
        local status = read(debug_dir .. "reload_status.json")
        assert(status:find('"phase":"committed"', 1, true), status)
        write(debug_dir .. "collision_frame.json", status)
        say("new first Ext " .. engine.get_state())
    elseif frames == expected_main + 1 then
        engine.exit()
        assert(main_calls == 1 and pause_calls == (paused and 1 or 0), "wrong new frame branches")
        assert(forward_calls == 1 and reverse_calls == 1 and dropped_calls == 0,
            "new collision callbacks lost, aliased, duplicated, or run during Pause")
        assert(del_calls == 1 and container.count_live_all() == 2 and container.count_occupied_all() == 2,
            "new dispatcher or recycle failed")
        write(debug_dir .. "collision_result.json", ('{"case":"%s","generation":"new",' ..
            '"main":%d,"pause":%d,"forward":%d,"reverse":%d,"dropped":%d,"del":%d}\n'):format(
            scenario, main_calls, pause_calls, forward_calls, reverse_calls, dropped_calls, del_calls))
        completed = true
        say("PASS " .. scenario)
    elseif frames > expected_main + 1 then
        engine.exit()
        error("new generation exceeded expected rounds")
    end
end

function PauseFrameFunc()
    if generation == "old" or completed then return end
    assert(paused and frames == 1 and main_calls == 0, "unexpected new Pause")
    pause_calls = pause_calls + 1
    -- The old request and this request reuse the same registry slot in their
    -- respective VMs. Dropping both in the new VM corrupts its reference free list.
    -- Different groups avoid failing early on duplicate-request detection.
    collide.check(3, 4, function()
        dropped_calls = dropped_calls + 1
        error("Pause request was not dropped")
    end)
    engine.resume()
    say("new Pause queued discard; resume requested")
end

function MainFrameFunc()
    if generation == "old" or completed then return end
    assert(frames == expected_main and engine.get_state() == "normal", "unexpected new Main")
    main_calls = main_calls + 1
    assert(main_calls == 1, "duplicate new Main")
    collide.check(1, 2, function(hits)
        forward_calls = forward_calls + 1
        assert(forward_calls == 1 and #hits == 2 and hits[1] == left and hits[2] == right,
            "forward callback was replaced or received wrong handles")
        say("new forward callback usable")
    end)
    collide.check(2, 1, function(hits)
        reverse_calls = reverse_calls + 1
        assert(reverse_calls == 1 and #hits == 2 and hits[1] == right and hits[2] == left,
            "reverse callback was replaced or received wrong handles")
        say("new reverse callback usable")
    end)
    assert(forward_calls == 0 and reverse_calls == 0, "collision ran during registration")
    container.kill(victim)
    say("new Main registered both directions")
end

function GameExit()
    assert(generation == "new" and completed, "exit before new generation completed")
    say("new exit complete")
end
