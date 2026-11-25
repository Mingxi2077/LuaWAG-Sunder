local objects = require("Lumi.Basic.object")
local container = wag.container
local original, handle, kill_frame
local followup, followup_handle
local calls = 0

local function sample(phase, observed_handle)
    wag.log.info(string.format("frame-del %s alive=%s live=%d occupied=%d calls=%d",
        phase, tostring(container.alive(observed_handle or handle)), container.count_live_all(),
        container.count_occupied_all(), calls))
end

function GameInit()
    objects.register(1, {
        del = function(b)
            calls = calls + 1
            if calls == 1 then
                local same = rawequal(b, original) and b.handle == handle
                sample("del same=" .. tostring(same))
                followup = objects.new(1, { visible = false })
                followup_handle = followup.handle
                assert(followup_handle ~= handle and container.alive(followup_handle))
                objects.kill(followup_handle)
                sample("queued followup", followup_handle)
            else
                local same = rawequal(b, followup) and b.handle == followup_handle
                sample("followup del same=" .. tostring(same), followup_handle)
            end
        end,
    })
    original = objects.new(1, { visible = false })
    handle = original.handle
end

function ExtFrameFunc(info)
    if kill_frame == nil then
        kill_frame = info.frame
        sample("before frame=" .. info.frame)
        objects.kill(handle)
        sample("kill frame=" .. info.frame)
    elseif info.frame == kill_frame + 1 then
        sample("next frame=" .. info.frame, followup_handle)
    else
        sample("finish frame=" .. info.frame, followup_handle)
        wag.engine.exit()
    end
end

function OnRenderEnd(info)
    if info.frame == kill_frame then
        sample("render_end frame=" .. info.frame)
    elseif info.frame == kill_frame + 1 then
        sample("followup render_end frame=" .. info.frame, followup_handle)
    end
end
