local audio = wag.audio
local name = "ownership"
local path_a = "Luminosa/Project/ownership-a.wav"
local path_b = "Luminosa/Project/ownership-b.wav"
local old, music, marker
local phase, ticks = 0, 0

local function assert_old_music()
    local voice, handle = audio.current_music()
    assert(voice == music and handle == old and audio.is_active(music), "Old mixer voice changed")
end

function GameInit()
    local idle = assert(audio.load(name, path_b))
    old = assert(audio.load(name, path_a))
    assert(old ~= idle and audio.lookup(name) == old and audio.duration(idle) == nil)
    assert(audio.duration(old) == 256 / 44100)

    music = assert(audio.play(old, { music = true, loop = true }))
    marker = assert(audio.play(old))
    assert(music ~= marker and audio.is_active(music) and audio.is_active(marker))
    assert(audio.current_music() == nil, "Play was already visible to the mixer during init")
    wag.log.info("audio-ownership pending-visible-before-mixer")
end

function ExtFrameFunc()
    ticks = ticks + 1
    assert(ticks <= 300, "No mixer completion receipt in phase " .. phase)
    -- In this isolated queue, the short SE can finish only after the loop was applied.
    if audio.is_active(marker) then return end

    if phase == 0 then
        assert_old_music()
        audio.unload(name)
        assert(audio.lookup(name) == nil and audio.duration(old) == nil)
        local new = assert(audio.load(name, path_b))
        assert(new ~= old and audio.lookup(name) == new and audio.duration(old) == nil)
        assert(audio.duration(new) == 512 / 44100)
        marker = assert(audio.play(new))
        assert(audio.is_active(marker))
        phase = 1
        wag.log.info("audio-ownership detached-and-reloaded")
    elseif phase == 1 then
        assert_old_music()
        audio.stop(music)
        assert(audio.is_active(music), "Stop incorrectly used as a completion receipt")
        marker = music
        phase = 2
        wag.log.info("audio-ownership old-mixer-voice-survived")
    else
        assert(audio.current_music() == nil and not audio.is_active(music))
        audio.unload(name)
        wag.log.info("audio-ownership stop-received")
        wag.engine.exit()
    end
end
