-- Composed with draw_collection.lua by run_phase2_draw.py.
local flat, cycle = {}, {}
local pools, spec
local batch_rows, killed, rebuilt = 0, 0, 0
local rows = {}
local cycle_slots = {}

local function slot_key(handle)
    -- The benchmark checks actual slot reuse using the engine's 15 slot and 12 pool bits.
    return handle % 2^27
end

function GameInit()
    local img = init_image_and_class()
    local c = wag.container
    local capacity = 32767
    local pool_count = spread and 29 or math.ceil(count / capacity)
    pools = {}
    for i = 1, pool_count do
        pools[i] = c.new_pool("draw-collection")
    end
    if kind == "dynamic" then
        wag.image.define_frames(img, {
            { x = 0, y = 0, w = 2, h = 2 },
            { x = 0, y = 0, w = 1, h = 2 },
        })
    end
    spec = { class = 1, img = img }
    local foreign_rows = 0
    local next_slot, retire = {}, {}
    local hidden = { class = 1, visible = false }
    for i = 0, count - 1 do
        local pool_index = spread and (i % pool_count) or math.floor(i / capacity)
        local pool = pools[pool_index + 1]
        local target
        if survivor_layout == "spaced" then
            local survivors = math.ceil((count - pool_index) / pool_count)
            -- Spread survivors across the full slot range, including both endpoints.
            target = math.floor(math.floor(i / pool_count) * (capacity - 1) / (survivors - 1))
            for _ = next_slot[pool] or 0, target - 1 do
                retire[#retire + 1] = c.spawn(pool, hidden)
            end
            next_slot[pool] = target + 1
        end
        spec.visible = visible_stride > 0 and i % visible_stride == 0
        spec.x = 1 + 2 * (i % 320)
        spec.y = 1 + 2 * (math.floor(i / 320) % 180)
        if kind == "dynamic" then
            spec.frame = i % 2
            spec.rot = (i % 5) * 0.125
        end
        local handle = c.spawn(pool, spec)
        if target then
            assert(handle % 2^15 == target, "Survivor allocated to the wrong slot")
        end
        if kind == "dynamic" and i % 64 == 0 then
            local j = #flat
            -- handle, x, y, vx, vy, rot, sx, sy, z, rgba, frame, blend, motion, visible, layer, vcolor, tex_alpha
            flat[j+1], flat[j+2], flat[j+3] = handle, spec.x, spec.y
            flat[j+4], flat[j+5], flat[j+6] = 0, 0, spec.rot
            flat[j+7], flat[j+8], flat[j+9], flat[j+10] = 1, 1, 0, 0xFFFFFFFF
            flat[j+11], flat[j+12], flat[j+13], flat[j+14] = spec.frame, 0, 0, 1
            flat[j+15], flat[j+16], flat[j+17] = 0, 0, 0
            if pool_index > 0 then foreign_rows = foreign_rows + 1 end
        elseif kind == "churn" and i % 100 == 0 then
            cycle[#cycle + 1] = { pool = pool, handle = handle, x = spec.x, y = spec.y }
            cycle_slots[slot_key(handle)] = true
        end
    end
    if survivor_layout == "prefix" then
        for p, pool in ipairs(pools) do
            local survivors = math.ceil((count - (p - 1)) / pool_count)
            for _ = survivors + 1, capacity do retire[#retire + 1] = c.spawn(pool, hidden) end
        end
    end
    if survivor_layout ~= "" then
        assert(#retire + count == pool_count * capacity, "Expected full pools")
        assert(c.count_live_all() == pool_count * capacity, "Expected all slots live before retirement")
        for _, handle in ipairs(retire) do c.kill(handle) end
        assert(c.count_occupied_all() == pool_count * capacity, "Retired slots released before frame end")
        retire = nil
        collectgarbage("collect")
    end
    assert(c.count_live_all() == count, "Initial live count mismatch")
    local visible = visible_stride > 0 and math.ceil(count / visible_stride) or 0
    assert(c.count_renderable_all() == visible, "Initial renderable count mismatch")
    if kind == "dynamic" then
        assert(foreign_rows > 0 and foreign_rows < #flat / 17, "Expected a cross-pool batch")
    end
end

if kind == "dynamic" then
    function MainFrameFunc(info)
        local step = info.frame - 1
        local n = #flat / 17
        for j = 0, (n - 1) * 17, 17 do
            flat[j+11] = step % 2
            flat[j+6] = (step % 8) * 0.125
        end
        wag.container.write_batch(pools[1], n, flat)
        batch_rows = batch_rows + n
    end
elseif kind == "churn" then
    function MainFrameFunc(info)
        local c = wag.container
        if spread and info.frame == 2 then
            assert(c.count_occupied_all() == count - #cycle, "Frame-end recycling left occupied slots")
        end
        if info.frame > 1 then
            for _, row in ipairs(cycle) do
                assert(not c.alive(row.handle), "Old churn handle is still alive")
                spec.x, spec.y = row.x, row.y
                spec.visible = true -- The fixed churn sample consists of visible rows (indices divisible by 100).
                local handle = c.spawn(row.pool, spec)
                assert(handle ~= row.handle, "Churn handle did not change")
                if spread then
                    assert(cycle_slots[slot_key(handle)], "Churn did not reuse a slot from the recycled set")
                end
                row.handle = handle
                rebuilt = rebuilt + 1
            end
        end
        for _, row in ipairs(cycle) do
            c.kill(row.handle)
            killed = killed + 1
        end
    end
end

function MainRenderFunc(info)
    local begin = os.clock()
    wag.draw.emit_containers()
    local elapsed_ms = (os.clock() - begin) * 1000
    local w, h = wag.space.get_frame_size()
    rows[#rows + 1] = { info.frame, w, h, elapsed_ms, batch_rows, killed, rebuilt }
    batch_rows, killed, rebuilt = 0, 0, 0
    if #rows == warmup + samples then wag.engine.exit() end
end

function GameExit()
    assert(#rows == warmup + samples, "Incomplete phase 2 draw samples")
    local csv = assert(io.open("draw-collection.csv", "w"))
    assert(csv:write("frame,width,height,collection_ms,batch_rows,killed,rebuilt\n"))
    for _, row in ipairs(rows) do
        assert(csv:write(string.format("%d,%d,%d,%.0f,%d,%d,%d\n", unpack(row))))
    end
    assert(csv:close())
end
