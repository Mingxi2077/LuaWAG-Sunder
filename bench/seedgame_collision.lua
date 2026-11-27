-- This optional observer is loaded after the historical SeedGame driver.
local ext, exit = ExtFrameFunc, GameExit
local cycle, previous_mode = 0, nil
local rows = {}

local function save_previous()
    if cycle == 0 then return end
    if previous_mode == "paused" then
        rows[cycle] = {cycle, "", "", "", "", ""}
    else
        local s = wag.collide.stats()
        rows[cycle] = {cycle, s.requests, s.items, s.candidates, s.hits, string.format("%.9f", s.ms)}
    end
end

function ExtFrameFunc(info)
    save_previous()
    cycle = cycle + 1
    previous_mode = wag.engine.get_state()
    ext(info)
end

function GameExit(info)
    save_previous()
    exit(info)
    local out = assert(io.open("collision-stats.csv", "w"))
    assert(out:write("cpu_frame,requests,items,candidates,hits,ms\n"))
    for _, row in ipairs(rows) do assert(out:write(table.concat(row, ",") .. "\n")) end
    assert(out:close())
end
