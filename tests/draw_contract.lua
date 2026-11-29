local draw, image, c, space = wag.draw, wag.image, wag.container, wag.space
local resolve = require("WagLib.resolve")
local black, red, blue, gone, queued, crop, edge
local order_pool, retired, phase_tile
local step = 0
local render = { l = -320, b = -120, w = 640, h = 240 }

local function point(radius, layer)
    wag.light.add {kind="point", x=0, y=0, radius=radius, color=0xFF000000,
        intensity=1, layer=layer, reach="below", depth=0}
end

local function green_marker()
    wag.light.add{kind="point", x=160, y=60, radius=16, color=0xFF00FF00,
        intensity=1, layer=1, reach="below", depth=0}
end

local function load(name)
    return image.load_from_file(name, resolve.luminosa_dir() .. "/Project/" .. name .. ".bmp")
end

local function probe_emit_phase(phase)
    local ok, err = pcall(draw.emit_containers)
    if not ok then
        assert(tostring(err):find("emit_containers 在渲染相位之外被调用", 1, true), tostring(err))
    end
    wag.log.info("draw-contract " .. phase .. " emit " .. (ok and "accepted" or "rejected"))
end

local function expect_commit_error(id, reason)
    local ok, err = pcall(wag.light.commit, id)
    assert(not ok and tostring(err):find(reason, 1, true), id .. ": " .. tostring(err))
end

function GameInit()
    local probe = assert(package.loadlib(resolve.luminosa_dir() .. "/Project/input_batch_inject.dll",
        "luaopen_reload_sleep_probe"))
    local _, _, client = probe()
    draw_contract_client = client
    -- Both size requests take effect at frame end; only the probe's own window changes.
    space.set_window_size(640, 480)
    space.set_render_size(320, 120)
    space.set_viewport { render = render, strategy = "stretch" }
    space.set_present_mode("letterbox")
    space.set_present_filter("nearest")
    black, red, blue = load("black"), load("red"), load("blue")
    local green = load("green")
    wag.light.load_shader(resolve.luminosa_dir() .. "/Project")
    local pool = c.new_pool("draw-contract")
    c.register_class(1, {})
    probe_emit_phase("init")
    wag.light.band{id="init-empty", from=0, to=0}
    wag.light.commit("init-empty")
    expect_commit_error("init-empty", "已经 commit")
    local function spawn(x)
        return c.spawn(pool, { class = 1, img = green, x = x - 8, y = 8, sx = 8, sy = 16 })
    end
    gone, queued = spawn(40), spawn(80)
end

function MainFrameFunc()
    step = step + 1
    if step == 2 then
        local rw, rh = space.get_render_size()
        local fw, fh = space.get_frame_size()
        local ow, oh = space.get_output_size()
        wag.log.info(string.format("draw-contract geometry scene=%dx%d frame=%dx%d output=%dx%d %s %s",
            rw, rh, fw, fh, ow, oh, space.get_present_mode(), space.get_present_filter()))
    elseif step == 4 then
        -- The previous letterboxed output contains red above black. The target alone
        -- would give an 8x16 image, and using the new stretch box would crop elsewhere.
        crop = image.load_from_snapshot("upper-pair", 0, 40, 16, 32)
        local w, h = image.size(crop)
        wag.log.info(string.format("draw-contract crop=%dx%d %s %s", w, h,
            space.get_present_mode(), space.get_present_filter()))
    elseif step == 9 then
        -- Change only the logical viewport after frame start; no second request on frame 10.
        space.set_viewport { render={ l=-256, b=-120, w=640, h=240 }, strategy="stretch" }
    elseif step == 10 then
        space.set_viewport { render={l=0, b=0, w=320, h=120}, strategy="letterbox" }
        space.set_present_filter("nearest")
        space.set_render_size(640, 480)
    elseif step == 11 then
        space.set_window_size(640, 481)
        space.set_render_size(640, 481)
    elseif step == 14 then
        probe_emit_phase("logic")
        c.write(phase_tile, { x = 280 })
    elseif step == 24 then
        local stats = wag.light.stats()
        assert(stats.bands == 2 and stats.commits == 1 and stats.lights == 2,
            "sleep must preserve the preceding render state")
        expect_commit_error("spent", "已经 commit")
    elseif step == 25 then
        green_marker()
        expect_commit_error("carry", "渲染相位")
        expect_commit_error("carry", "渲染相位")
        assert(wag.light.stats().commits == 1)
    elseif step == 26 then
        expect_commit_error("carry", "渲染相位")
        wag.light.band{id="unselected", from=2, to=2}
        wag.light.commit("unselected")
        expect_commit_error("unselected", "已经 commit")
    elseif step == 27 then
        wag.light.band{id="lead", from=0, to=0}
        wag.light.commit("lead")
    elseif step == 28 then
        wag.light.band{id="sleep-empty", from=11, to=11}
        wag.light.commit("sleep-empty")
        expect_commit_error("sleep-empty", "已经 commit")
        assert(wag.light.stats().commits == 11)
    end
    if step == 4 or step == 5 or step == 6 then
        -- Center (312,112): the right and top edges coincide with logical render edges.
        -- Step 6 reads the SAME staged pixels after an intervening, uncaptured present.
        edge = image.load_from_snapshot("corner-" .. step, 312, 112, 16, 16)
        local w, h = image.size(edge)
        wag.log.info(string.format("draw-contract %s=%dx%d", ({[4]="letterbox corner",
            [5]="stretch corner", [6]="OBS stale stretch after letterbox"})[step], w, h))
    end
end

local function tile(h, x, layer, z)
    draw.draw_image(h, layer, z, x - 8, 8, 16, 16)
end

local function backdrop()
    draw.draw_image(blue, -2000, 0, -320, 120, 640, 240)
    draw.draw_image(red,  -1999, 0, -320, 120, 32, 240)
end

local function corner(upper, lower)
    draw.draw_image(upper, 0, 0, 304, 120, 16, 8)
    draw.draw_image(lower, 0, 0, 304, 112, 16, 8)
end

local function draw_order()
    backdrop()
    corner(red, black)
    draw.draw_image(black, -1000, -1000, -304, 64, 528, 128)
    draw.draw_image(red, 1, 0, -8, 56, 16, 16) -- The mirror of (0, 48) stays black.

    wag.light.band { id = "empty", from = 1, to = 2 }
    wag.light.band { id = "selected", from = 0, to = 0 }
    wag.light.add { kind = "point", x = 0, y = 0, radius = 1, color = 0xFF000000,
        intensity = 1, layer = 0, reach = "below", depth = 0 }

    -- The same pending light must survive the empty band and split the selected band.
    tile(blue, -40, 2, 0)
    tile(red,    0, 2, 0)
    wag.light.commit("empty")
    tile(red,  -40, 1, 0)
    tile(blue,   0, 1, 0)

    tile(blue, 160, 2, 0)
    tile(red,  200, 2, 0)
    local target = draw_contract_target()
    wag.light.commit("selected")
    draw_contract_target("warm light returns to scene", target)
    tile(red,  160, 1, 0)
    tile(blue, 200, 1, 0)

    -- The real Ext hook finishes -280. At -240 the probe queues Ext before Scene.
    tile(red, -280, 100, 100)
    draw_contract_as_ext(function() tile(red, -240, -100, -100) end)
    tile(blue, -240, 100, 100)

    tile(blue, -200, 2, -50)
    tile(red,  -200, 1,  50)
    tile(blue, -160, 1,  50)
    tile(red,  -160, 2, -50)

    tile(red,  -120, 1, 1)
    tile(blue, -120, 1, 2)
    tile(red,   -80, 1, 2)
    tile(blue,  -80, 1, 1)

    c.kill(gone)
    draw.emit_containers()
    c.write(queued, { x = 112, rgba = 0xFF808080 }) -- An extra draw at x=120 would be dark green.
    c.kill(queued)
    image.unload("green")
    assert(image.lookup("green") == nil)
end

local function draw_crop_and_alpha()
    backdrop()
    corner(black, red) -- Reverse the source colors: an older staged image is not equivalent.
    draw.draw_image(crop, 1, 0, 176, 96, 16, 32)
    draw.draw_image(edge, 1, 0, 232, 96, 32, 32)
    local function v(x, y)
        return { x=x, y=y, z=0, u=0, v=0, color=0x80FF0000 }
    end
    draw.draw_vertices(0, 1, 0, v(-176, 96), v(-144, 96), v(-144, 64), v(-176, 64))
end

local function draw_self_only()
    -- Same geometry twice: first allocation with matching spaces, then a warm pass
    -- with half-width light space. A light at x=96 must not move to x=192.
    wag.light.set_space(step == 6 and render or { l=-160, b=-120, w=320, h=240 })
    draw.draw_image(black, -1000, 0, -320, 120, 640, 240)
    draw.draw_image(blue, 5, 0,  80, 48, 32, 32) -- band member, centered at 96
    draw.draw_image(blue, 6, 0,  48, 48, 32, 32) -- inside light, outside band
    draw.draw_image(blue, 6, 0, 176, 48, 32, 32) -- wrong composite location
    if step == 7 then
        draw.draw_image(edge, 1, 0, 232, 96, 32, 32)
        -- A separate red batch inside the green self_only light. Its 24x8
        -- footprint rotates about (118,8) to cover [114,122] x [-4,20].
        local pool = c.new_pool("mask-container")
        local h = c.spawn(pool,{class=1,img=red,x=106,y=12,sx=12,sy=8,rot=math.pi/2,layer=5})
        draw.emit_containers()
        c.kill(h)
    end
    if step == 6 then
        -- Over the layer-6 blue strip, outside this light. Use separate script and container batches.
        local function v(x,y) return {x=x,y=y,z=0,u=0,v=0,color=0x80FF0000} end
        wag.draw.draw_vertices(0,7,0,v(176,40),v(188,40),v(188,24),v(176,24))
        local h = c.spawn(c.new_pool("mask-alpha"),{class=1,img=red,layer=7,
            x=196,y=40,sx=6,sy=16,rgba=0x80FFFFFF})
        wag.draw.emit_containers()
        c.kill(h)
    end
    wag.light.band { id="self", from=5, to=5 }
    wag.light.add { kind="point", x=96, y=32, radius=40, color=0xFF00FF00,
        intensity=1, layer=5, reach="self_only", depth=0 }
    local target = draw_contract_target()
    wag.light.commit("self")
    draw_contract_target(step == 6 and "cold mask returns to scene" or "warm mask returns to scene", target)
end

local function spawn_tile(img, left, layer, z)
    return c.spawn(order_pool, { class=1, img=img, x=left, y=68, sx=8, sy=16, layer=layer, z=z })
end

local function draw_program_barriers()
    local shader = draw.load_shader("contract-segment", resolve.luminosa_dir() .. "/Project/segment.fs")
    local function quad(img, layer, x, top, w, bottom, uvw)
        local function v(px, py, u, t)
            return {x=px, y=py, z=0, u=u, v=t, color=0xFFFFFF00}
        end
        draw.draw_vertices(img, layer, 0, v(x,top,0,0), v(x+w,top,uvw,0),
            v(x+w,bottom,uvw,1), v(x,bottom,0,1))
    end
    -- Same red texture, yellow vertex color and normal blending: only the program changes.
    quad(red, 1, 20,40,20,20,2)
    draw.set_state{vertex_color="Add"}
    quad(red, 2, 60,40,20,20,2)
    draw.reset_state("vertex_color")
    quad(red, 3, 100,40,20,20,2)
    -- Custom coordinates are frame pixels. Sample both UV halves in the upper letterbox bar.
    draw.set_state{shader=shader, shader_params={0,1,1,1}}
    quad(0, 4, 400,0,64,240,64)
    draw.set_state{shader_params={1,0,1,1}}
    quad(0, 5, 480,0,32,240,32)
    draw.set_state{shader=0}
    quad(red, 6, 150,40,20,20,2)
    draw.capture_snapshot()
end

local function draw_container_order()
    order_pool = c.new_pool("draw-order-and-reuse")
    draw.draw_image(black, -1000, 0, 0, 120, 320, 120)
    retired = spawn_tile(red, 160, 8, 4)
    draw.emit_containers()
    c.kill(retired)
    wag.light.band { id="container-cut", from=0, to=0 }
    wag.light.add { kind="point", x=160, y=60, radius=1, color=0xFF000000,
        intensity=1, layer=0, reach="below", depth=0 }
    wag.light.commit("container-cut")

    -- Each overlapping pair leaves a strip of the losing tile exposed.
    -- Allocate the winner first so FIFO would give the opposite result.
    spawn_tile(red,  40, 2, -4)
    spawn_tile(blue, 48, 1,  4)
    spawn_tile(blue, 96, 1,  4)
    spawn_tile(red, 104, 1, -4)
    spawn_tile(blue, 168, -2, -4)
    draw.emit_containers()
    phase_tile = spawn_tile(red, 256, 0, 0)
    draw.capture_snapshot()
end

function MainRenderFunc()
    if step == 2 then
        -- Isolate first allocation from the 15 legacy samples on the next frame.
        wag.light.band { id="cold", from=0, to=0 }
        wag.light.add { kind="point", x=0, y=0, radius=1, color=0xFF000000,
            intensity=1, layer=0, reach="below", depth=0 }
        local target = draw_contract_target()
        wag.light.commit("cold")
        draw_contract_target("cold light returns to scene", target)
        draw.draw_image(red, 1, 0, -16, 16, 32, 32)
    elseif step == 3 then
        draw_order()
    elseif step == 4 then
        draw_crop_and_alpha()
    elseif step == 5 then
        backdrop()
        draw.draw_image(edge, 1, 0, 232, 96, 32, 32)
    elseif step == 6 or step == 7 then
        draw_self_only()
    elseif step == 8 then
        -- Unlike the logic-phase crop above, a live scene FBO must survive this call.
        local target = draw_contract_target()
        image.load_from_snapshot("in-render", 96, 32, 16, 16)
        draw_contract_target("render-hook crop returns to scene", target)
        draw.draw_image(red, 1, 0, -16, 16, 32, 32)
    elseif step == 9 or step == 10 then
        -- The light space from frame 7 stays fixed. An unmasked green light makes
        -- misalignment visible as separate blue and green spots instead of black.
        draw.draw_image(black, -1, 0, -320, 120, 704, 240)
        tile(blue, 96, 0, 0)
        wag.light.band { id="viewport", from=0, to=0 }
        wag.light.add { kind="point", x=96, y=0, radius=12, color=0xFF00FF00,
            intensity=1, layer=0, reach="below", depth=0 }
        wag.light.commit("viewport")
    elseif step == 11 or step == 12 then
        local h = step == 11 and 480 or 481
        local fw, fh = space.get_frame_size()
        local ow, oh = space.get_output_size()
        assert(fw == 640 and fh == h and ow == fw and oh == fh, "light edge requires 1:1 output")
        -- Two light-map texels per world unit, exactly one per scene pixel.
        wag.light.set_space { l=0, b=-75, w=480, h=270 }
        draw.draw_image(black, -1, 0, 0, 120, 320, 120)
        for i, reach in ipairs({"below", "self_only"}) do
            local x = i == 1 and 80 or 240
            draw.draw_image(blue, i, 0, x-10, 80.05, 20, 20)
            wag.light.band { id=reach, from=i, to=i }
            wag.light.add { kind="point", x=x, y=70.05, radius=i == 1 and 10 or 20,
                color=0xFF00FF00, intensity=1, layer=i, reach=reach, depth=0 }
            wag.light.commit(reach)
        end
        draw.capture_snapshot()
    elseif step == 13 then
        draw_container_order()
    elseif step == 14 then
        local fresh = spawn_tile(blue, 240, 0, 0)
        -- Low 27 bits identify this fixture's physical pool and slot.
        assert(fresh ~= retired and fresh % 2^27 == retired % 2^27,
            "draw-order fixture expected the retired slot with a new generation")
        draw.draw_image(black, -1000, 0, 0, 120, 320, 120)
        draw.emit_containers()
        c.kill(phase_tile)
        draw.capture_snapshot()
    elseif step == 15 then
        -- No explicit commit: the default end-frame pass must update hot statistics too.
        for i = 1, 2 do
            wag.light.add { kind="point", x=i*40, y=0, radius=40, color=0xFF000000,
                intensity=1, layer=0, reach="below", depth=0 }
        end
    elseif step == 16 or step == 17 then
        -- Exactly fill one batch; the next quad must survive both capacity and state boundaries.
        for i = 1, 2048 do draw.draw_image(blue, 0, i, 0, 2, 2, 2) end
        draw.draw_image(step == 16 and blue or red, 0, 2049, 100, 70, 20, 20)
        draw.capture_snapshot()
    elseif step == 18 then
        -- Preserve the current complete internal key without adding public same-key promises.
        draw.draw_image(black, -1000, 0, 0, 120, 320, 120)
        local function translucent(x, color)
            local function v(a,b) return {x=a,y=b,z=0,u=0,v=0,color=color} end
            draw.draw_vertices(0,100,0,v(x,70),v(x+20,70),v(x+20,50),v(x,50))
        end
        translucent(20,0x80FF0000); translucent(20,0x800000FF)
        translucent(60,0x800000FF); translucent(60,0x80FF0000)
        draw.draw_image(blue,100,0,100,70,20,20)
        local pool = c.new_pool("sort-source")
        c.spawn(pool,{class=1,img=red,x=100,y=70,sx=10,sy=20,layer=100,z=0,blend=1})
        local function marker(img, x, z, rgba)
            c.spawn(pool,{class=1,img=img,x=x,y=108,sx=10,sy=16,layer=110,z=z,rgba=rgba})
        end
        -- Queue the public commands first. After sorting, the first blue run
        -- starts with a script, the last starts with a tinted container.
        draw.draw_image(blue,110,-5,108,108,20,16)
        draw.draw_image(blue,110,-4,120,108,20,16)
        draw.draw_image(blue,110,6,170,108,20,16)
        marker(blue,114,-4,0xFF404040)
        marker(red,20,0,0x80FFFFFF)
        marker(blue,24,0,0x80FFFFFF)
        marker(red,28,0,0x80FFFFFF)
        -- Same texture, opposite collection and z order, distinct vertex colors.
        marker(red,64,3,0xFF400000)
        marker(red,72,2,0xFFFFFFFF)
        marker(blue,162,6,0xFF404040)
        draw.emit_containers()
        draw.set_state{blend="Add"}
        draw.draw_image(red,100,0,140,70,20,20)
        draw.reset_state("blend")
        draw.draw_image(blue,100,0,140,70,20,20)
        draw.draw_image(red,100,0,180,70,20,20)
        draw.draw_image(blue,100,0,188,70,20,20)
        draw.draw_image(red,100,0,196,70,20,20)
        -- Late low key forces actual sorting even when the earlier keys are equal.
        draw.draw_image(black,-900,0,300,2,2,2)
        draw.capture_snapshot()
    elseif step == 19 then
        -- The current sorted input index crosses 16-bit, and batch boundaries, at distinct markers.
        local markers = {[2048]=20,[2049]=60,[65535]=100,[65536]=140,[3]=220,[2]=260}
        for i = 65538, 1, -1 do
            local x = markers[i]
            draw.draw_image(x and (i%2==0 and red or blue) or black,0,i,
                x or 0,x and 70 or 2,x and 20 or 2,x and 20 or 2)
        end
        wag.light.band{id="sort-cut",from=0,to=0}
        wag.light.add{kind="point",x=0,y=0,radius=1,color=0xFF000000,
            intensity=1,layer=0,reach="below",depth=0}
        wag.light.commit("sort-cut")
        -- A shorter, ordered segment must not consume indices retained from the first segment.
        draw.draw_image(blue,-10,0,180,70,20,20)
        draw.draw_image(red,-9,0,188,70,20,20)
        draw.capture_snapshot()
    elseif step == 23 then
        wag.light.band{id="spent", from=0, to=0}
        wag.light.commit("spent")
        wag.light.band{id="carry", from=1, to=1}
        point(40, 1)
        point(40, 1)
        draw_program_barriers()
    elseif step == 26 or step == 31 then
        local stats = wag.light.stats()
        assert(stats.bands == 0 and stats.commits == 0 and stats.lights == 0 and stats.fill_ratio == 0,
            "active render must start with its own band table and statistics")
        draw.draw_image(black, -1, 0, 0, 120, 320, 120)
        wag.light.band{id="restored", from=1, to=1}
        if step == 31 then green_marker() end -- Same scene, without the rejected commit.
        point(16, 1)
        wag.light.commit("restored")
        -- Cover half the retained green light after its one legal pass.
        draw.draw_image(blue, 0, 0, 140, 80, 20, 40)
        point(10, 1)
        draw.capture_snapshot()
    elseif step == 27 then
        for i=1,10 do
            local id = tostring(i)
            wag.light.band{id=id, from=i, to=i}
            if i == 1 then point(3600, i) end
            wag.light.commit(id)
        end
        local stats = wag.light.stats()
        assert(stats.commits == 10 and stats.fill_ratio > 19 and stats.fill_ratio < 20,
            "logic work crossed the render reset")
    elseif step == 29 then
        for layer=0,1 do
            local id = "fill-" .. layer
            wag.light.band{id=id, from=layer, to=layer}
            point(3600, layer)
            wag.light.commit(id)
        end
        for i=1,257 do point(2, 0) end
    elseif step == 30 then
        wag.light.band{id="explicit", from=0, to=0}
        for i=1,257 do point(2, 0) end
        wag.light.commit("explicit")
        for i=1,300 do point(2, 0) end
    end
end

function ExtRenderFunc()
    if step == 3 then tile(blue, -280, -100, -100) end
end

function OnRenderEnd()
    if step == 23 then draw_contract_bind_foreign_buffers() end
    if step >= 20 and step <= 22 then
        draw.draw_image(blue, 0, 0, 0, 70, 20, 20)
        if step == 22 then
            wag.light.add {kind="point",x=0,y=0,radius=1,color=0xFF000000,
                intensity=1,layer=0,reach="below",depth=0}
        end
        draw_contract_set_blend(step == 21)
    end
    if step == 2 or step == 3 or step == 4 or (step >= 6 and step <= 10) then
        draw.capture_snapshot()
        wag.log.info("draw-contract requested snapshot " .. step)
    end
    if step == 3 then
        space.set_present_mode("stretch")
        space.set_present_filter("linear")
    elseif step == 4 then
        space.set_present_mode("letterbox")
    elseif step == 6 then
        space.set_present_mode("stretch")
    end
end
