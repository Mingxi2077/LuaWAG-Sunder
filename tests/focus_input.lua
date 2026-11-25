local KEY = require("WagLib.keycode").KEY
local load_inject = assert(package.loadlib("./Luminosa/Project/focus_input_inject.dll",
    "luaopen_focus_input_inject"))
local inject, clear_filter = load_inject()

local keys = { [KEY.Z] = "Z", [KEY.X] = "X", [KEY.C] = "C" }
local wheels = { [101] = true, [102] = true, [103] = true }
local completed = 0

local function batch_signature(events)
    if events == nil then return "nil" end
    if type(events) ~= "table" then return type(events) end

    -- Ignore unrelated platform events without treating a non-nil batch as nil.
    local markers = {}
    for _, event in ipairs(events) do
        if event.kind == "key_down" and keys[event.scancode] then
            local suffix = event["repeat"] == false and "" or "(not non-repeat)"
            markers[#markers + 1] = keys[event.scancode] .. suffix
        elseif event.kind == "wheel" and event.dx == 0 and wheels[event.dy] then
            markers[#markers + 1] = "wheel:" .. event.dy
        end
    end
    return "table[" .. table.concat(markers, ",") .. "]"
end

local function sample(phase, round, info)
    if round >= 4 and round <= 6 then
        wag.log.info(string.format("focus-input %s round=%d batch=%s",
            phase, round, batch_signature(info.event)))
    end
end

function FocusLoseFunc(info)
    sample("lose", completed + 1, info)
end

function FocusGainFunc(info)
    sample("gain", completed + 1, info)
end

function EventFunc(info)
    sample("on_event", completed + 1, info)
end

function ExtFrameFunc(info)
    completed = completed + 1
    sample("ext", completed, info)

    -- Queue the next round before its platform pump, independent of frame time.
    if completed == 3 then
        inject(KEY.Z, 101)
    elseif completed == 4 then
        inject(KEY.X, 102, false)
    elseif completed == 5 then
        inject(KEY.C, 103, true)
    elseif completed == 6 then
        wag.engine.exit()
    end
end

function GameExit()
    clear_filter()
end
