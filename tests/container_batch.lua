local c = wag.container
local pool, first, second, foreign, sprite
local anchored = {}
local frame_probe = false
local current, pending = 0, {}
local max = 9007199254740991

local function row(h, x)
    return { h, x, 2, 3, 4, 0.25, 1, 1, 5, 0xFFFFFFFF, 0, 0, 0, 1, 7, 0, 0 }
end

local function batch(change)
    local flat = row(first, 91)
    local other = row(second, 92)
    for _, v in ipairs(other) do flat[#flat + 1] = v end
    change(flat)
    return flat
end

local function expect_at(h, x, group)
    pending[h] = true
    wag.collide.check_one(h, group, function(hits)
        assert(pending[h], "duplicate batch position-check callback for " .. h)
        assert(#hits == 2 and hits[1] == h and hits[2] == anchored[x],
            string.format("batch target %s did not meet the point at x=%d", h, x))
        pending[h] = nil
    end)
end
local cases = {
    { "nan-position", 19, 0/0 },
    { "infinite-speed", 21, math.huge },
    { "float-overflow", 23, 1e100 },
    { "nonnumeric-position", 19, "invalid" },
    { "fractional-color", 27, 1.5 },
    { "color-overflow", 27, 4294967296 },
    { "fractional-frame", 28, 0.5 },
    { "frame-overflow", 28, 65536 },
    { "fractional-blend", 29, 0.5 },
    { "motion-overflow", 30, 256 },
    { "visible-overflow", 31, 2 },
    { "fractional-layer", 32, 0.5 },
    { "layer-outside-exact-range", 32, max + 1 },
    { "fractional-vcolor", 33, 0.5 },
    { "fractional-tex-alpha", 34, 0.5 },
}

function GameInit()
    pool = c.new_pool("container-batch")
    c.register_class(1, {})
    local function point(x, group)
        return c.spawn(pool, { x = x, y = 2, visible = false, class = 1,
            group = group, collides = true, hit = { kind = "point" } })
    end
    first = point(11, 1)
    second = point(22, 1)
    anchored[11], anchored[22] = point(11, 2), point(22, 2)
    anchored[91], anchored[92] = point(91, 3), point(92, 3)
    local stale = point(0, 4)
    c.kill(stale)
    cases[#cases + 1] = { "stale-handle", 18, stale, "容器句柄无效" }
    local other_pool = c.new_pool("container-batch-other")
    foreign = c.spawn(other_pool, { x = 22, y = 2, visible = false, class = 1,
        group = 1, collides = true, hit = { kind = "point" } })
    local resolve = require("WagLib.resolve")
    local img = wag.image.load_from_file("batch-static", resolve.luminosa_dir() .. "/Project/sprite.bmp")
    assert(wag.image.frame_count(img) == 1)
    sprite = c.spawn(pool, { img = img, class = 1, visible = false })
end

function ExtFrameFunc()
    local missing = next(pending)
    assert(not missing, "missing batch position-check callback for " .. tostring(missing))
    current = current + 1
    local case = cases[current]
    if case then
        local flat = batch(function(values) values[case[2]] = case[3] end)
        local ok, err = pcall(c.write_batch, pool, 2, flat)
        -- Restore an accepted RED probe so every case gets its own observation.
        local pass = not ok and type(err) == "string" and err:find(case[4] or "write_batch", 1, true)
        if not pass then
            c.write(first, { x = 11, y = 2, vx = 0, vy = 0, rot = 0, sx = 1, sy = 1, z = 0,
                rgba = 0xFFFFFFFF, frame = 0, blend = 0, motion = 0, visible = false, vcolor = 0, tex_alpha = 0 })
            c.write(second, { x = 22, y = 2, vx = 0, vy = 0, rot = 0, sx = 1, sy = 1, z = 0,
                rgba = 0xFFFFFFFF, frame = 0, blend = 0, motion = 0, visible = false, vcolor = 0, tex_alpha = 0 })
        end
        expect_at(first, 11, 2)
        expect_at(second, 22, 2)
        wag.log.info("container-batch " .. case[1] .. " " .. (pass and "PASS" or "FAIL accepted"))
    elseif current == #cases + 1 then
        local good = batch(function() end)
        for _, n in ipairs({ -1, 1.5, 0 / 0, math.huge, math.floor(2147483647 / 17) + 1 }) do
            local ok, err = pcall(c.write_batch, pool, n, good)
            assert(not ok and tostring(err):find("行数", 1, true), tostring(err))
        end
        local short = row(first, 91)
        local ok, err = pcall(c.write_batch, pool, 2, short)
        assert(not ok and tostring(err):find("flat 长度不足", 1, true), tostring(err))
        ok, err = pcall(c.write_batch, 4294967295, 0, {})
        assert(not ok and tostring(err):find("容器池 id 不存在", 1, true), tostring(err))
        c.write_batch(pool, 0, good)
        expect_at(first, 11, 2)
        expect_at(second, 22, 2)
    elseif current == #cases + 2 then
        wag.log.info("container-batch count-and-pool PASS")
        local good = batch(function(values) values[35] = "outside n" end)
        c.write_batch(pool, 2, good)
        expect_at(first, 91, 3)
        expect_at(second, 92, 3)
    elseif current == #cases + 3 then
        wag.log.info("container-batch valid PASS")
        -- A valid pool is required. Each row still names its own target by handle.
        local mixed = batch(function(values)
            values[2] = 92
            values[18], values[19] = foreign, 91
        end)
        c.write_batch(pool, 2, mixed)
        expect_at(first, 92, 3)
        expect_at(foreign, 91, 3)
    else
        wag.log.info("container-batch handle-routed PASS")
        local fields = row(sprite, 0)
        fields[11] = 1
        c.write_batch(pool, 1, fields)
        frame_probe = true
    end
end

function MainRenderFunc()
    if not frame_probe then return end
    -- A representable frame is distinct from a frame that exists on this image.
    local ok, err = pcall(wag.draw.emit_containers)
    assert(not ok and tostring(err):find("容器引用了不存在的帧", 1, true), tostring(err))
    c.write_batch(pool, 1, row(sprite, 0))
    wag.draw.emit_containers()
    wag.log.info("container-batch frame-at-collect PASS")
    wag.engine.exit()
end
