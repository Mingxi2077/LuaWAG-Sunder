local root = wag.install_root
local base = root .. "/Luminosa/"
local marker = base .. "Project/generation.txt"
local function write(path, value)
    local f = assert(io.open(path, "wb"))
    assert(f:write(value))
    assert(f:close())
end
local f = assert(io.open(marker, "rb"))
local generation = f:read("*a")
assert(f:close())
local frames = 0
local function restore()
    assert(os.rename(base .. "waglib/INIT.LUA", base .. "waglib/rename_probe"))
    assert(os.rename(base .. "waglib/rename_probe", base .. "waglib/init.lua"))
    assert(os.rename(base .. "waglib", base .. "rename_probe"))
    assert(os.rename(base .. "rename_probe", base .. "WagLib"))
end
function GameInit()
    if generation == "old" then
        assert(os.rename(base .. "WagLib", base .. "rename_probe"))
        assert(os.rename(base .. "rename_probe", base .. "waglib"))
        assert(os.rename(base .. "waglib/init.lua", base .. "waglib/rename_probe"))
        assert(os.rename(base .. "waglib/rename_probe", base .. "waglib/INIT.LUA"))
        write(marker, "new")
    else
        restore()
        wag.log.info("bootstrap-case new generation initialized")
    end
end
function ExtFrameFunc()
    frames = frames + 1
    if generation == "new" then
        wag.log.info("bootstrap-case new frame")
        wag.engine.exit()
    elseif frames == 1 then
        write(root .. "/debug/command.txt", "reload scripts\n")
    elseif frames == 3 then
        restore()
        wag.engine.exit()
    end
end
