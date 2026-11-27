-- run_phase5_collision.py supplies quartets, pool_count, per_tile, shape, action, warmup, samples.
local c, collide = wag.container, wag.collide
local pools, ordinal, proof, rows = {}, {}, {}, {}
local source, current, settling
local cycle, last_action = 0, 1 + warmup + samples

function GameInit()
    wag.space.set_window_size(640, 360)
    wag.space.set_render_size(640, 360)
    wag.time.set_target_fps(60)
    c.register_class(1, {})
    for p = 1, pool_count do pools[p] = c.new_pool("phase5-" .. p) end

    local point = {kind="point"}
    local shapes = {{kind="rect", w=2, h=2}, point, {kind="ellipse", rx=1, ry=1},
                    {kind="ellipse", rx=3, ry=0.5}}
    local offsets = {-1.25, 0, -0.5, 0.875}
    local angles = {math.pi / 4, 0, 0, math.pi / 2}
    local groups = {1, 2, 2, 1}
    for q = 0, quartets - 1 do
        local tile = math.floor(q / per_tile)
        local seam, y = 32 + (tile % 64) * 96, 16 + math.floor(tile / 64) * 64
        for slot = 1, 4 do
            local id = 4 * q + slot
            local handle = c.spawn(pools[(id-1) % pool_count + 1], {
                class=1, group=groups[slot], visible=false, collides=true,
                hit=shape == "mixed" and shapes[slot] or point,
                x=seam+offsets[slot], y=y, rot=angles[slot],
            })
            ordinal[handle] = id
            if id == 1 then source = handle end
        end
    end
    local out = assert(io.open("pools.csv", "w"))
    assert(out:write("pool,live\n"))
    for p, pool in ipairs(pools) do
        assert(out:write(string.format("%d,%d\n", p, c.count_live(pool))))
    end
    assert(out:close())
end

local function callback(name)
    return function(hits)
        assert(settling and current[name] == -1, "unexpected callback " .. name)
        assert(#hits % 2 == 0, "incomplete hit pair")
        current[name] = #hits / 2
        if cycle == 1 then proof[name] = hits end
    end
end
local forward, reverse, one = callback("forward"), callback("reverse"), callback("one")

function ExtFrameFunc(info)
    cycle = cycle + 1
    if current then
        current.stats = collide.stats()
        current.observed_ext = cycle
    end
    if cycle > last_action then
        current = nil
        wag.engine.exit()
        return
    end
    local phase = cycle == 1 and "proof" or (cycle <= 1 + warmup and "warmup" or "sample")
    -- Exercise the nonempty -> empty reset before timing the no-request baseline.
    local request = cycle == 1 and action == "none" and "pair" or action
    current = {cycle=cycle, frame=info.frame, phase=phase, action=request,
               forward=-1, reverse=-1, one=-1}
    rows[cycle] = current
end

function MainFrameFunc()
    if not current then return end
    local request = current.action
    if request == "one" or request == "multi" then collide.check_one(source, 2, one) end
    if request == "pair" or request == "multi" then collide.check(1, 2, forward) end
    if request == "multi" then collide.check(2, 1, reverse) end
    settling = true
end

function PauseFrameFunc()
    error("unexpected paused cycle " .. cycle .. " in normal-frame collision benchmark")
end

function OnRenderBegin()
    settling = false
    if current then current.rendered = true end
end

function GameExit()
    assert(cycle == last_action + 1, "incomplete collision run at cycle " .. cycle)
    local out = assert(io.open("collision.csv", "w"))
    assert(out:write("cpu_frame,logical_frame,observed_ext,phase,action,requests,items,candidates,hits,ms,forward,reverse,one\n"))
    for _, r in ipairs(rows) do
        assert(r.rendered, "render pipeline slept on cycle " .. r.cycle)
        local s = r.stats
        assert(out:write(string.format("%d,%d,%d,%s,%s,%d,%d,%d,%d,%.9f,%d,%d,%d\n",
            r.cycle, r.frame, r.observed_ext, r.phase, r.action, s.requests, s.items,
            s.candidates, s.hits, s.ms, r.forward, r.reverse, r.one)))
    end
    assert(out:close())

    out = assert(io.open("ordered-hits.csv", "w"))
    assert(out:write("request,left,right\n"))
    for _, name in ipairs({"forward", "reverse", "one"}) do
        local hits = proof[name] or {}
        for i = 1, #hits, 2 do
            assert(out:write(string.format("%s,%d,%d\n", name, ordinal[hits[i]], ordinal[hits[i+1]])))
        end
    end
    assert(out:close())
end
