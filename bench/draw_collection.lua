-- Run as Luminosa/Project/main.lua in an isolated Windows package with --diagnostics.
local count = 950000
local capacity = 32767
local warmup = 60
local samples = 180
local rendered = 0
local rows = {}

function GameInit()
    wag.space.set_window_size(640, 360)
    wag.space.set_viewport {
        render = { l = 0, b = 0, w = 640, h = 360 },
        strategy = "stretch",
    }
    wag.time.set_target_fps(60)

    -- 2x2 opaque white BMP, with two padded rows of 24-bit pixels.
    local path = "Luminosa/Project/bench_pixel.bmp"
    local bmp = assert(io.open(path, "wb"))
    assert(bmp:write(string.char(
        66, 77, 70, 0, 0, 0, 0, 0, 0, 0, 54, 0, 0, 0,
        40, 0, 0, 0, 2, 0, 0, 0, 2, 0, 0, 0, 1, 0, 24, 0,
        0, 0, 0, 0, 16, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        0, 0, 0, 0, 0, 0, 0, 0,
        255, 255, 255, 255, 255, 255, 0, 0,
        255, 255, 255, 255, 255, 255, 0, 0)))
    assert(bmp:close())
    local img = wag.image.load_from_file("bench_pixel", path)
    local w, h = wag.image.size(img)
    assert(w == 2 and h == 2)

    wag.container.register_class(1, {})
    local spec = { class = 1, img = img }
    local pool
    for i = 0, count - 1 do
        if i % capacity == 0 then
            pool = wag.container.new_pool("draw-collection")
        end
        spec.x = 1 + 2 * (i % 320)
        spec.y = 1 + 2 * (math.floor(i / 320) % 180)
        wag.container.spawn(pool, spec)
    end
    assert(wag.container.count_live_all() == count)
end

function MainRenderFunc(info)
    local begin = os.clock()
    wag.draw.emit_containers()
    local elapsed_ms = (os.clock() - begin) * 1000
    rendered = rendered + 1
    if rendered > warmup then
        local w, h = wag.space.get_frame_size()
        rows[#rows + 1] = { info.frame, w, h, elapsed_ms }
    end
    if rendered == warmup + samples then
        wag.engine.exit()
    end
end

function GameExit()
    assert(#rows == samples, "Incomplete draw collection samples")
    local csv = assert(io.open("draw-collection.csv", "w"))
    assert(csv:write("frame,width,height,collection_ms\n"))
    for _, row in ipairs(rows) do
        assert(csv:write(string.format("%d,%d,%d,%.0f\n", unpack(row))))
    end
    assert(csv:close())
end
