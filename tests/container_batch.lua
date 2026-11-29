local c = wag.container
local pool, first, second, foreign, sprite, stale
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

local edge_rows, filler
local large_extras = {}
local anchor_group = { [11] = 2, [22] = 2, [91] = 3, [92] = 3 }
local columns = {
    "handle", "x", "y", "vx", "vy", "rot", "sx", "sy", "z",
    "rgba", "frame", "blend", "motion", "visible", "layer", "vcolor", "tex_alpha",
}

local function edge_batch(position)
    local flat = {}
    for i = 1, 35 do
        local target = edge_rows[i] or filler
        for _, value in ipairs(row(target.h, target[position])) do
            flat[#flat + 1] = value
        end
    end
    return flat
end

local function expect_edges(position)
    for _, target in pairs(edge_rows) do
        local x = target[position]
        expect_at(target.h, x, anchor_group[x])
    end
    local x = filler[position]
    expect_at(filler.h, x, anchor_group[x])
end

local function check_weak_error(name, x_type)
    local was_running = collectgarbage("isrunning")
    collectgarbage("stop")
    local flat = batch(function(values)
        values[2] = x_type == "table" and {} or math.huge
        values[17] = {}
        values[3], values[19] = 0, 22
        setmetatable(values, { __mode = "v" })
    end)
    local seen_x, seen_tail
    local ok, err = xpcall(function()
        c.write_batch(pool, 2, flat)
    end, function(message)
        -- Observe the failing C call's stack before xpcall unwinds it.
        collectgarbage("collect")
        seen_x, seen_tail = type(flat[2]), type(flat[17])
        return message
    end)
    collectgarbage(was_running and "restart" or "stop")
    assert(not ok and type(err) == "string" and err:find("第 1 行的 x", 1, true), tostring(err))
    local result = "PASS"
    if seen_x ~= x_type or seen_tail ~= "nil" then
        result = string.format("FAIL flat[2]=%s flat[17]=%s", seen_x, seen_tail)
    end
    wag.log.info("container-batch " .. name .. " " .. result)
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
    { "nan-layer", 32, 0/0, "第 2 行的 layer" },
    { "positive-infinite-layer", 32, math.huge, "第 2 行的 layer" },
    { "negative-infinite-layer", 32, -math.huge, "第 2 行的 layer" },
    { "layer-outside-exact-range", 32, max + 1 },
    { "layer-below-exact-range", 32, -max - 1, "第 2 行的 layer" },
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
    stale = point(0, 4)
    c.kill(stale)
    cases[#cases + 1] = { "stale-handle", 18, stale, "容器句柄无效" }
    local other_pool = c.new_pool("container-batch-other")
    foreign = c.spawn(other_pool, { x = 22, y = 2, visible = false, class = 1,
        group = 1, collides = true, hit = { kind = "point" } })
    -- The preceding cases leave first, second and foreign at 11, 92 and 91.
    edge_rows = {
        [16] = { h = first, before = 11, after = 92 },
        [17] = { h = second, before = 92, after = 11 },
        [32] = { h = point(22, 1), before = 22, after = 91 },
        [33] = { h = foreign, before = 91, after = 22 },
    }
    filler = { h = point(11, 1), before = 11, after = 22 }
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
        local expected = case[4] or ("第 2 行的 " .. columns[case[2] - 17])
        local pass = not ok and type(err) == "string" and err:find(expected, 1, true)
        if not pass then
            c.write(first, { x = 11, y = 2, vx = 0, vy = 0, rot = 0, sx = 1, sy = 1, z = 0,
                rgba = 0xFFFFFFFF, frame = 0, blend = 0, motion = 0, visible = false, vcolor = 0, tex_alpha = 0 })
            c.write(second, { x = 22, y = 2, vx = 0, vy = 0, rot = 0, sx = 1, sy = 1, z = 0,
                rgba = 0xFFFFFFFF, frame = 0, blend = 0, motion = 0, visible = false, vcolor = 0, tex_alpha = 0 })
        end
        expect_at(first, 11, 2)
        expect_at(second, 22, 2)
        wag.log.info("container-batch " .. case[1] .. " " .. (pass and "PASS" or (ok and "FAIL accepted" or "FAIL " .. tostring(err))))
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

        local ordered = batch(function(values)
            values[10], values[11], values[17], values[18] = -1, false, 2, stale
        end)
        ok, err = pcall(c.write_batch, pool, 2, ordered)
        assert(not ok and tostring(err):find("第 1 行的 rgba", 1, true)
            and tostring(err):find("0..4294967295 内的整数", 1, true), tostring(err))
        ordered[10], ordered[11] = false, -1
        ok, err = pcall(c.write_batch, pool, 2, ordered)
        assert(not ok and tostring(err):find("第 1 行的 rgba", 1, true)
            and tostring(err):find("一个数", 1, true), tostring(err))
        wag.log.info("container-batch first-invalid-field PASS")

        good[31] = nil
        local indexed = false
        setmetatable(good, { __index = function()
            indexed = true
            return 1
        end })
        ok, err = pcall(c.write_batch, pool, 2, good)
        assert(not indexed, "write_batch called __index for a missing field")
        assert(not ok and tostring(err):find("第 2 行的 visible", 1, true), tostring(err))
        wag.log.info("container-batch raw-hole PASS")
        expect_at(first, 11, 2)
        expect_at(second, 22, 2)
    elseif current == #cases + 2 then
        wag.log.info("container-batch count-and-pool PASS")
        local good = batch(function(values)
            values[11] = -1 / math.huge
            assert(1 / values[11] == -math.huge, "frame input must be negative zero")
            values[15], values[32] = -max, max
            values[35] = "outside n"
        end)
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
    elseif current == #cases + 4 then
        wag.log.info("container-batch handle-routed PASS")
        local duplicate = batch(function(values)
            values[2], values[18], values[19] = 11, first, "91"
        end)
        local extras = {}
        for i = 1, 32 do extras[i] = i end
        for _, bad in ipairs({false, "2"}) do
            duplicate[34] = bad
            local ok, err = pcall(c.write_batch, pool, 2, duplicate, unpack(extras))
            assert(not ok and tostring(err):find("第 2 行的 tex_alpha", 1, true), tostring(err))
        end
        expect_at(first, 92, 3)
    elseif current == #cases + 5 then
        local duplicate = batch(function(values)
            values[2], values[18], values[19] = 11, first, "91"
        end)
        assert(select("#", c.write_batch(pool, 2, duplicate, "extra")) == 0)
        assert(duplicate[19] == "91")
        expect_at(first, 91, 3)
    elseif current == #cases + 6 then
        wag.log.info("container-batch duplicate-and-stack PASS")
        local fields = row(first, 11)
        for i = 1, #fields do fields[i] = tostring(fields[i]) end
        fields[2], fields[15] = "1.1e1", "-7.0"
        c.write_batch(pool, 1, fields)
        expect_at(first, 11, 2)
    elseif current == #cases + 7 then
        wag.log.info("container-batch numeric-strings PASS")
        check_weak_error("weak-type-error", "table")
        check_weak_error("weak-range-error", "number")
        expect_at(first, 11, 2)
        expect_at(second, 92, 3)
    elseif current == #cases + 8 then
        local was_running = collectgarbage("isrunning")
        collectgarbage("stop")
        local flat = edge_batch("after")
        local row33_base = 32 * 17
        flat[row33_base + 1] = stale
        flat[row33_base + 2] = {}
        local weak = setmetatable(flat, {__mode="v"})
        local seen_x
        local ok, err = xpcall(function() c.write_batch(pool,35,weak) end, function(message)
            collectgarbage("collect")
            seen_x = type(weak[row33_base + 2])
            return message
        end)
        collectgarbage(was_running and "restart" or "stop")
        assert(not ok and tostring(err):find("容器句柄无效",1,true), tostring(err))
        assert(seen_x == "nil", "row 33 x after error-handler GC: " .. tostring(seen_x))
        expect_edges("before")
        wag.log.info("container-batch block-failure-atomic PASS")
    elseif current == #cases + 9 then
        local flat = edge_batch("after")
        flat[16 * 17] = 2          -- Row 16, tex_alpha.
        flat[16 * 17 + 1] = stale  -- Row 17, handle.
        local ok, err = pcall(c.write_batch, pool, 35, flat)
        assert(not ok and tostring(err):find("第 16 行的 tex_alpha", 1, true), tostring(err))
        expect_edges("before")
        wag.log.info("container-batch block-error-order PASS")
    elseif current == #cases + 10 then
        local flat = edge_batch("after")
        for i = 1, #flat do flat[i] = tostring(flat[i]) end
        local co = coroutine.create(function()
            return select("#", c.write_batch(pool, 35, flat, "extra"))
        end)
        local original = _G.unpack
        _G.unpack = function() error("project unpack called") end
        local ok, count = coroutine.resume(co)
        _G.unpack = original
        assert(ok, tostring(count))
        assert(coroutine.status(co) == "dead", "write_batch yielded")
        assert(count == 0, "write_batch return count: " .. tostring(count))
        expect_edges("after")
        wag.log.info("container-batch block-input-isolation PASS")
    elseif current == #cases + 11 then
        -- This payload leaves little stack space on the tested LuaJIT builds.
        for i = 1, 7800 do large_extras[i] = i end
        local flat = edge_batch("before")
        flat[35 * 17] = false
        local ok, err = pcall(c.write_batch, pool, 35, flat, unpack(large_extras))
        assert(not ok and tostring(err):find("第 35 行的 tex_alpha", 1, true), tostring(err))
        expect_edges("after")
        wag.log.info("container-batch large-extras-atomic PASS")
    elseif current == #cases + 12 then
        local flat = edge_batch("before")
        assert(select("#", c.write_batch(pool, 35, flat, unpack(large_extras))) == 0)
        expect_edges("before")
        wag.log.info("container-batch large-extras-return PASS")
    else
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
