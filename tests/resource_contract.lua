local root = require("WagLib.resolve").luminosa_dir() .. "/Project/"
local font = require("Lumi.Basic.font")
local shader

function GameInit()
    local image = wag.image.load_from_file("replace-image", root .. "ok.bmp")
    local ok = pcall(wag.image.load_from_file, "replace-image", root .. "broken.bmp")
    local w, h = wag.image.size(image)
    assert(not ok and wag.image.lookup("replace-image") == image and w == 2 and h == 1)
    wag.log.info("resource-contract image decode failure kept name and 2x1 handle")

    local face = wag.font.load_ttf("replace-face", root .. "test.ttf", 16)
    ok = pcall(wag.font.load_ttf, "replace-face", root .. "missing.ttf", 32)
    assert(not ok and wag.font.metrics(face).pixel_size == 16)
    assert(wag.font.glyph(face, 65).advance > 0)
    assert(font.load("wrapped-face", root .. "test.ttf", 16))
    assert(font.load("wrapped-face", root .. "missing.ttf", 32) == false)
    assert(font.exists("wrapped-face") and font.metrics("wrapped-face").pixel_size == 16)
    wag.log.info("resource-contract font read failure kept native face and wrapper binding")

    shader = wag.draw.load_shader("replace-shader", root .. "ok.glsl")
end

function MainRenderFunc()
    wag.draw.set_state { shader = shader }
    local ok = pcall(wag.draw.load_shader, "replace-shader", root .. "missing.glsl")
    assert(not ok)
    local still_valid, message = pcall(wag.draw.set_state, { shader = shader })
    assert(not still_valid and tostring(message):find("shader", 1, true), tostring(message))
    local replacement = wag.draw.load_shader("replace-shader", root .. "ok.glsl")
    assert(replacement ~= shader)
    wag.draw.set_state { shader = replacement }
    wag.log.info("resource-contract shader read failure invalidated old handle; new handle usable")
    wag.engine.exit()
end
