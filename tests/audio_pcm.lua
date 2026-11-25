local audio = wag.audio
local project = "Luminosa/Project/"
local name = "pcm-generation"
local duration = 4096 / 44100
local adjusted_gain = 0.75
local peaks = { A = math.sqrt(0.5) / 4, B = math.sqrt(0.5) / 2 }
local scenario, old, voice
local phase, ticks = "baseline", 0

local function record(event)
    wag.log.info("audio-pcm " .. event)
end

local function valid(handle)
    return math.abs((audio.duration(handle) or -1) - duration) < 1e-8
end

local function probe_stale_play(event)
    -- A wrongly accepted probe is a silent SE, not a replacement for the music voice.
    local ok, result = pcall(audio.play, old, { volume = 0 })
    if ok and result ~= nil then
        audio.stop(result)
        record(event .. " accepted")
    elseif not ok and type(result) == "string" and result:find("wag.audio.play", 1, true)
        and result:find("got = " .. tostring(old), 1, true) then
        record(event .. " rejected")
    else
        record(event .. " unexpected result=" .. tostring(result):gsub("[\r\n]", " "))
    end
end

local function replace()
    if scenario == "pending-reload" then
        audio.unload(name)
        record((audio.lookup(name) == nil and audio.duration(old) == nil)
            and "detached" or "detach-incomplete")
        probe_stale_play("detached-play")
    end
    local new = audio.load(name, project .. "pcm-b.wav")
    local old_status = audio.duration(old) == nil and "stale" or "queryable"
    local new_status = new ~= old and audio.lookup(name) == new and valid(new)
    record("binding old=" .. old_status .. " new=" .. (new_status and "valid" or "invalid"))
    probe_stale_play("stale-play")
end

local function fail_replace()
    local path = project .. "pcm-broken.wav"
    local ok, message = pcall(audio.load, name, path)
    assert(not ok and type(message) == "string" and message:find("wag.audio.load", 1, true)
        and message:find(path, 1, true), "Broken WAV did not report its decode failure")
    record("failed-load rejected")
    assert(audio.lookup(name) == old and valid(old), "Failed decode invalidated A")
    record("binding old=valid")
end

local function sample(gain)
    local waveform = audio.waveform()
    assert(#waveform == 128, "Unexpected waveform point count")
    local lo, hi = math.huge, -math.huge
    for i = 1, #waveform do
        lo = math.min(lo, waveform[i])
        hi = math.max(hi, waveform[i])
    end
    local generation
    for label, peak in pairs(peaks) do
        if math.abs(lo - peak * gain) < 1e-4 and math.abs(hi - peak * gain) < 1e-4 then
            generation = label
        end
    end
    return generation, string.format("%.6f..%.6f", lo, hi)
end

function GameInit()
    local file = assert(io.open(project .. "audio-pcm-case.txt", "rb"))
    scenario = file:read("*a")
    file:close()
    assert(scenario == "control" or scenario == "pending-rebind" or scenario == "pending-reload"
        or scenario == "active-rebind" or scenario == "failed-rebind", "Unknown PCM case: " .. scenario)
    old = assert(audio.load(name, project .. "pcm-a.wav"))
    assert(valid(old) and audio.lookup(name) == old, "A was not registered")
    voice = assert(audio.play(old, { music = true, loop = true }), "No play ID for A")
    assert(audio.current_music() == nil, "Music was already installed during init")
    record("queued")

    if scenario == "pending-rebind" or scenario == "pending-reload" then replace() end
    if scenario == "failed-rebind" then fail_replace() end
end

function ExtFrameFunc()
    if not voice then return end
    ticks = ticks + 1
    local gain = phase == "baseline" and 1 or adjusted_gain
    local generation, range = sample(gain)
    local current = audio.current_music()
    if not generation or current ~= voice then
        if ticks == 180 then
            local status = current == voice and "original" or (current and "other" or "missing")
            record(phase .. " unobserved voice=" .. status .. " wave=" .. range)
            voice = nil
            wag.engine.exit()
        end
        return
    end

    record(phase .. " " .. generation .. " wave=" .. range)
    if phase == "baseline" then
        if scenario == "active-rebind" then replace() end
        audio.set_volume(voice, adjusted_gain)
        phase, ticks = "after-gain", 0
        return
    end
    record("done")
    voice = nil
    wag.engine.exit()
end
