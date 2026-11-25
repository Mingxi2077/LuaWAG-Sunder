local resolve = require("WagLib.resolve")
local probe, image
local hooks, finalizers = 0, 0

local function image_size()
    local width, height = wag.image.size(image)
    return tostring(width) .. "x" .. tostring(height)
end

function GameInit()
    image = wag.image.load_from_file("exit-probe", resolve.luminosa_dir() .. "/Project/exit-probe.bmp")
    probe = newproxy(true)
    getmetatable(probe).__gc = function(self)
        finalizers = finalizers + 1
        wag.log.info(string.format("normal-exit finalizer calls=%d hooks=%d same=%s image=%s",
            finalizers, hooks, tostring(rawequal(self, probe)), image_size()))
    end
    wag.log.info("normal-exit ready image=" .. image_size())
end

function ExtFrameFunc()
    -- The probe must survive an ordinary GC while referenced by the fixture.
    collectgarbage("collect")
    wag.log.info("normal-exit request")
    wag.engine.exit()
end

function GameExit()
    hooks = hooks + 1
    wag.log.info(string.format("normal-exit hook calls=%d finalizers=%d retained=%s",
        hooks, finalizers, tostring(type(probe) == "userdata")))
end
