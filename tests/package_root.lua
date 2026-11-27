local resolve = require("WagLib.resolve")
local project = resolve.luminosa_dir() .. "/Project/"
local frame, checked = 0, 0
local capture_frame
local images, crop_rgb = {}
-- Each entry draws two opaque tiles at (80, 120): {image, layer, z}.
-- Keep submission order fixed within each pair of frames and exchange only the key under test.
local order = {
    [6] = {"layer-a-high", {"a", 2, 0}, {"b", 1, 1}},
    [7] = {"layer-b-high", {"a", 1, 0}, {"b", 2, 1}},
    [8] = {"z-a-high",     {"b", 1, 0}, {"a", 1, 1}},
    [9] = {"z-b-high",     {"b", 1, 1}, {"a", 1, 0}},
}

function GameInit()
    -- The engine intentionally scrubs installation paths from its public log.
    local witness = assert(io.open("observed-root.txt", "wb"))
    assert(witness:write(wag.install_root))
    assert(witness:close())
    local suffix = package.config:sub(1, 1) == "\\" and ".dll" or ".so"
    local open_probe = assert(package.loadlib(project .. "package_root_probe" .. suffix, "luaopen_package_root_probe"))
    local driver, major, minor, core, vendor, renderer, version
    driver, major, minor, core, crop_rgb, vendor, renderer, version = open_probe()
    assert(core and (major > 3 or (major == 3 and minor >= 3)), "expected desktop GL 3.3+ core")
    wag.log.info(("package-root context %s %d.%d core"):format(driver, major, minor))
    wag.log.info("package-root vendor " .. vendor)
    wag.log.info("package-root renderer " .. renderer)
    wag.log.info("package-root version " .. version)
    images.a = wag.image.load_from_file("package-color", project .. "color.bmp")
    images.b = wag.image.load_from_file("order-blue", project .. "blue.bmp")
    local s = wag.space
    s.set_viewport{render={l=0, b=0, w=320, h=240}, strategy="stretch"}
    s.set_render_size(320, 240)
    s.set_present_mode("stretch")
    s.set_present_filter("nearest")
end

function ExtFrameFunc()
    frame = frame + 1
    local previous = order[frame - 1]
    if frame == 5 or previous then
        assert(capture_frame == frame - 1, "expected a snapshot from the preceding frame")
        local name = "package-root-pixel"
        -- Sample inside the solid region in scene units. The live window may have
        -- resized since the renderer sampled this frame's output geometry.
        local pixel = wag.image.load_from_snapshot(name, previous and 80 or 160, 120, 4, 4)
        local pw, ph = wag.image.size(pixel)
        local r, g, b = crop_rgb(pw, ph)
        local label = previous and ("order " .. previous[1]) or "rgb"
        wag.log.info(("package-root %s %d %d %d"):format(label, r, g, b))
        wag.image.unload(name)
        checked = checked + 1
    end
    if frame == 30 then wag.engine.exit() end
end

function MainRenderFunc()
    local pair = order[frame]
    if pair then
        for i = 2, 3 do
            local image, layer, z = unpack(pair[i])
            wag.draw.draw_image(images[image], layer, z, 48, 152, 64, 64)
        end
    else
        wag.draw.draw_image(images.a, 0, 0, 0, 240, 320, 240)
    end
    if frame == 4 or pair then
        capture_frame = frame
        wag.draw.capture_snapshot()
    end
end

function GameExit()
    assert(checked == 5 and frame == 30, "incomplete package-root run")
    wag.log.info("package-root exit")
end
