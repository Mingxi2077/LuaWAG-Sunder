local root = wag.install_root
local project = root .. "/Luminosa/Project/"
local function read(path)
    local f = assert(io.open(path, "rb")); local value = assert(f:read("*a")); assert(f:close()); return value
end
local function write(path, value)
    local f = assert(io.open(path, "wb")); assert(f:write(value)); assert(f:close())
end
local case = read(project .. "case.txt")
local generation = read(project .. "generation.txt")
local expected = case == "pause" and "paused" or "normal"
local frame, logic, renders = 0, 0, 0
function GameInit()
    if generation == "old" then
        if case == "resume" then wag.engine.pause() end
    else
        if case == "pause" then wag.engine.pause() else wag.engine.resume() end
        wag.log.info("reload-init-pause new requested " .. expected)
    end
end
function ExtFrameFunc()
    frame = frame + 1
    if generation == "old" then
        if frame == 2 then write(root .. "/debug/command.txt", "reload scripts\n")
        elseif frame == 3 then
            assert(read(root .. "/debug/reload_status.json"):find('"phase":"ready"', 1, true))
            write(project .. "generation.txt", "new")
        end
    elseif frame == 3 then
        wag.engine.exit()
        assert(logic == 2 and renders == 2, ("init %s lost: logic=%d render=%d"):format(case, logic, renders))
        wag.log.info("reload-init-pause new " .. expected .. " logic=2 render=2")
    end
    if frame > 5 then wag.engine.exit(); error("reload did not finish") end
end
local function on_logic(mode)
    if generation == "new" and frame <= 2 then
        if mode == expected and wag.engine.get_state() == expected then logic = logic + 1 end
    end
end
local function on_render(mode)
    if generation == "new" and frame <= 2 and mode == expected then renders = renders + 1 end
end
function MainFrameFunc() on_logic("normal") end
function PauseFrameFunc() on_logic("paused") end
function MainRenderFunc() on_render("normal") end
function PauseRenderFunc() on_render("paused") end
