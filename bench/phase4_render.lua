-- Composed by run_phase4_render.py; counters and GPU trace are collected outside Lua.
local draw, light, c = wag.draw, wag.light, wag.container
local white, blue, step = nil, nil, 0
local rows = {}
local mixed = kind == "mixed-layer" and require("Project.mixed_layer.scene")
if mixed then MainFrameFunc = mixed.update end
function GameInit()
    wag.space.set_window_size(640, 360)
    wag.space.set_render_size(640, 360)
    wag.space.set_viewport {render={l=0,b=0,w=640,h=360},strategy="stretch"}
    wag.time.set_target_fps(60)
    white = wag.image.load_from_file("white", "Luminosa/Project/white.bmp")
    if mixed then
        mixed.init(white)
        return
    end
    blue = wag.image.load_from_file("blue", "Luminosa/Project/blue.bmp")
    if kind == "light-bands" then light.load_shader("Luminosa/Project") end
    c.register_class(1, {})
    local order
    if kind:find("shuffled", 1, true) then
        order = {}
        for i = 1, count do order[i] = i - 1 end
        local seed = 1234567
        for i = count, 2, -1 do
            seed = (seed * 1664525 + 1013904223) % 4294967296
            local j = seed % i + 1
            order[i], order[j] = order[j], order[i]
        end
    end
    local pool, z_order = nil, 0
    for n = 0, count - 1 do
        if n % 32767 == 0 then pool = c.new_pool("render-trace") end
        local i = order and order[n+1] or (kind == "reverse" and count - 1 - n or n)
        local variant = kind:find("alternate", 1, true) and i % 2 or math.floor(i / (count/2))
        local tex = kind:find("texture", 1, true) and variant == 1 and blue or white
        local blend = kind:find("blend", 1, true) and variant or 0
        local item = {class=1, img=tex, x=1+2*(i%320), y=1+2*(math.floor(i/320)%180),
            z=i, blend=blend, rgba=0x80FFFFFF}
        c.spawn(pool, item)
        -- Fold the z values actually passed to spawn, across pool boundaries. Exact in a double.
        z_order = (z_order * 257 + item.z + 1) % 4294967296
    end
    assert(c.count_live_all() == count)
    local out = assert(io.open("render-input.csv", "w"))
    assert(out:write(string.format("case,count,z_order\n%s,%d,%.0f\n", kind, count, z_order)))
    assert(out:close())
end

function ExtFrameFunc()
    step = step + 1
    if kind == "pause" then
        if step == warmup + 2 then wag.engine.pause()
        elseif step == warmup + 5 then wag.engine.resume() end
    end
end

local function render(info)
    if mixed then mixed.render() else draw.emit_containers() end
    if kind == "light-bands" then
        light.band {id="empty",from=99,to=99}
        for i, reach in ipairs({"below", "self_only"}) do
            draw.draw_image(white, i, 0, i*80, 220, 32, 32)
            light.band {id=tostring(i),from=i,to=i}
            light.add {kind="point",x=i*80+16,y=204,radius=40,color=0xFF00FF00,
                intensity=1,layer=i,reach=reach,depth=0}
            if i == 1 then light.commit("empty") end
            light.commit(tostring(i))
        end
        draw.draw_image(blue, 3, 0, 320, 220, 32, 32)
    end
    local ow, oh = wag.space.get_output_size()
    local fw, fh = wag.space.get_frame_size()
    rows[#rows+1] = {step,info.frame,ow,oh,fw,fh}
    if step == total then wag.engine.exit() end
end
MainRenderFunc, PauseRenderFunc = render, render

function GameExit()
    assert(#rows == total, "Incomplete render workload")
    local out = assert(io.open("render-fixture.csv", "w"))
    assert(out:write("cpu_frame,logical_frame,output_w,output_h,frame_w,frame_h\n"))
    for _, row in ipairs(rows) do assert(out:write(string.format("%d,%d,%d,%d,%d,%d\n",unpack(row)))) end
    assert(out:close())
end
