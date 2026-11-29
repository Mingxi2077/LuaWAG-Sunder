local scene = {}
local draw = wag.draw.draw_image
local black, white, atlas
local alpha, x, y, vx, vy, age = {}, {}, {}, {}, {}, {}
local tick = -1

function scene.init(white_image)
    local project = "Luminosa/Project/"
    white = white_image
    black = wag.image.load_from_file("black", project .. "black.bmp")
    atlas = wag.image.load_from_file("atlas", project .. "mixed_layer/atlas.png")
    for k = 0, 2 do
        local name = "alpha" .. k
        alpha[k] = wag.image.load_from_file(name, project .. "mixed_layer/" .. name .. ".png")
    end
    wag.space.set_present_mode("stretch")
    wag.space.set_present_filter("nearest")
    for i = 0, 2047 do
        x[i], y[i] = (17*i)%640, (31*i)%360
        vx[i], vy[i], age[i] = 1+i%5, 1+i%3, i%64
    end
end

function scene.update()
    tick = tick + 1
    for i = 0, 2047 do
        local next_age = age[i] + 1
        if next_age == 64 then
            next_age = 0
            x[i], y[i] = (13*i + 7*tick)%640, (11*i + 3*tick)%360
        else
            x[i], y[i] = (x[i] + vx[i])%640, (y[i] + vy[i])%360
        end
        age[i] = next_age
    end
end

function scene.render()
    draw(black, -1, 0, 0, 360, 640, 360)
    if tick < 0 then return end
    for i = 0, 2047 do
        local row = math.floor(i/64)
        local left, top = 8*(i%64) + (i+tick)%4, 8*row + (row+tick)%4
        draw(atlas, 0, i, left, 360-top, 4, 4, 4*(i%8), 0, 4, 4)
    end
    for i = 0, 2047 do
        draw(white, 1, i, x[i], 360-y[i], 2, 2)
    end
    for i = 0, 127 do
        draw(alpha[i%3], 2, i, (37*i+3*tick)%544, 360-(19*i+tick)%296, 96, 64)
    end
end

return scene
