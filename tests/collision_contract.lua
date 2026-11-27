local objects = require("Lumi.Basic.object")
local container = wag.container
local cases = {}
local first_frame_callbacks = 21 -- 12 geometry, 4 lifecycle and 5 callback-mutation queries
local round, callbacks, failures = 0, 0, 0
local phase
local moving_group, target_group, far_group = 7, 8, 11
local killed, replaced, replacement, moving, target, saved_hits
local far_point

local function mark(name, ok)
    if not ok then failures = failures + 1 end
    wag.log.info(string.format("collision-contract %s ok=%s", name, tostring(ok)))
end

local function record_callback(name)
    callbacks = callbacks + 1
    if phase ~= "settling" then
        mark(name .. " unexpected-phase=" .. tostring(phase), false)
    end
end

local function is_ordered(hits, left, right)
    return #hits == 2 and hits[1] == left and hits[2] == right
end

local function report(name, left, right, hits)
    record_callback(name)
    local ordered = is_ordered(hits, left, right)
    if not ordered then failures = failures + 1 end
    wag.log.info(string.format("collision-contract %s pairs=%d ordered=%s",
        name, #hits / 2, tostring(ordered)))
end

local function report_empty(name, hits)
    record_callback(name)
    mark(name, #hits == 0)
end

local function rejects_old_source(h)
    local ok, err = pcall(wag.collide.check_one, h, target_group, function(hits)
        report_empty("old-registration-ran", hits)
    end)
    return not ok and type(err) == "string"
        and err:find("容器句柄无效", 1, true) ~= nil
        and err:match("handle=(%d+)") == string.format("%.0f", h)
end

function GameInit()
    objects.register(1, {})
    cases = {
        {
            name = "square", ga = 1, gb = 2,
            a = objects.new(1, {
                visible = false, x = 30.75, y = 10, rot = math.pi / 4, group = 1,
                hit = { kind = "rect", w = 2, h = 2 },
            }).handle,
            b = objects.new(1, {
                visible = false, x = 32, y = 10, group = 2,
                hit = { kind = "point" },
            }).handle,
        },
        {
            name = "ellipse", ga = 3, gb = 4,
            a = objects.new(1, {
                visible = false, x = 0, y = 0, group = 3,
                hit = { kind = "ellipse", rx = 8, ry = 1 },
            }).handle,
            b = objects.new(1, {
                visible = false, x = 4.75, y = 1.75, group = 4,
                hit = { kind = "ellipse", rx = 1, ry = 1 },
            }).handle,
        },
        {
            -- (100,432) is on the ellipse and (3,4) is its outward normal scaled to length 5.
            name = "ellipse-tangent", ga = 9, gb = 10,
            a = objects.new(1, {
                visible = false, x = 0, y = 0, group = 9,
                hit = { kind = "ellipse", rx = 260, ry = 468 },
            }).handle,
            b = objects.new(1, {
                visible = false, x = 103, y = 436, group = 10,
                hit = { kind = "ellipse", rx = 5, ry = 5 },
            }).handle,
        },
    }

    local pool = container.new_pool("collision-contract")
    local function reject_spawn(label, params, expected_error)
        local live, occupied = container.count_live(pool), container.count_occupied(pool)
        local ok, result = pcall(container.spawn, pool, params)
        mark(label, not ok and type(result) == "string"
            and result:find(expected_error, 1, true) ~= nil
            and container.count_live(pool) == live and container.count_occupied(pool) == occupied)
        -- Clean up the broken release's accepted object so other cases still run.
        if ok then container.kill(result) end
    end
    reject_spawn("disabled-with-hit-rejected",
        { class = 1, visible = false, collides = false, hit = { kind = "point" } }, "collides=false")
    reject_spawn("enabled-without-hit-rejected",
        { class = 1, visible = false, collides = true }, "collides=true")

    local function point(x, group)
        return container.spawn(pool, { x = x, y = 0, class = 1, group = group,
            visible = false, collides = true, hit = { kind = "point" } })
    end
    killed = point(128, 5)
    replaced = point(128, 6)
    moving = point(256, moving_group)
    target = point(128, target_group)
    far_point = point(224, far_group) -- cell 7; the target starts in cell 4 (cell size 32).
end

local function register_geometry()
    for _, case in ipairs(cases) do
        local c = case
        wag.collide.check(c.ga, c.gb, function(hits)
            report(c.name .. "-pair", c.a, c.b, hits)
        end)
        wag.collide.check(c.gb, c.ga, function(hits)
            report(c.name .. "-reverse", c.b, c.a, hits)
        end)
        wag.collide.check_one(c.a, c.gb, function(hits)
            report(c.name .. "-one", c.a, c.b, hits)
        end)
        wag.collide.check_one(c.b, c.ga, function(hits)
            report(c.name .. "-one-reverse", c.b, c.a, hits)
        end)
    end
end

function ExtFrameFunc()
    round = round + 1
    phase = "logic"
    if round == 1 then
        wag.collide.check(moving_group, target_group, function(hits)
            saved_hits = hits
            report("logic-read", moving, target, hits)
            -- Implementation regression only: these probes use the current request order.
            container.write(far_point, { x = 128 })
            container.set_hit(moving, { kind = "point" }) -- x=127; only the old rect reaches x=128.
        end)
        wag.collide.check_one(killed, target_group, function(hits)
            report_empty("stale-kill-empty", hits)
        end)
        wag.collide.check_one(replaced, target_group, function(hits)
            report_empty("stale-replace-empty", hits)
        end)
        wag.collide.check(far_group, target_group, function(hits)
            report_empty("impl-move-cached-pair", hits)
        end)
        wag.collide.check_one(far_point, target_group, function(hits)
            report("impl-move-one", far_point, target, hits)
        end)
        wag.collide.check(target_group, moving_group, function(hits)
            report("impl-shape-cached-pair", target, moving, hits)
        end)
        wag.collide.check_one(moving, target_group, function(hits)
            report_empty("impl-shape-current-source", hits)
        end)
        wag.collide.check_one(target, moving_group, function(hits)
            report("impl-shape-cached-target", target, moving, hits)
        end)
    elseif round == 2 then
        wag.collide.check_one(replacement, target_group, function(hits)
            report("paused-request-ran", replacement, target, hits)
        end)
        mark("pause-registered", wag.engine.get_state() == "paused")
    end
end

function MainFrameFunc()
    if round == 1 then
        container.kill(killed)
        replacement = container.replace(replaced, {})
        mark("old-handles-invalid", replacement ~= replaced and container.alive(replacement)
            and not container.alive(killed) and not container.alive(replaced))
        container.write(moving, { x = 127 })
        container.set_hit(moving, { kind = "rect", w = 4, h = 2 })

        register_geometry()
        wag.collide.check_one(replacement, target_group, function(hits)
            report("replacement-live", replacement, target, hits)
        end)
        wag.engine.pause()
        mark("first-logic-end", callbacks == 0)
        phase = "settling"
    elseif round == 3 then
        mark("old-kill-registration-rejected", rejects_old_source(killed))
        mark("old-replace-registration-rejected", rejects_old_source(replaced))
        container.kill(moving)
        mark("saved-handles", saved_hits ~= nil and is_ordered(saved_hits, moving, target)
            and not container.alive(moving))

        wag.collide.check_one(target, moving_group, function(hits)
            report_empty("after-kill-empty", hits)
        end)
        wag.collide.check_one(replacement, target_group, function(hits)
            report("resumed-live", replacement, target, hits)
        end)
        mark("resume-logic-end", wag.engine.get_state() == "normal" and callbacks == first_frame_callbacks)
        phase = "settling"
    end
end

function PauseFrameFunc()
    mark("paused-logic", round == 2 and callbacks == first_frame_callbacks)
    wag.engine.resume()
end

function OnRenderBegin()
    phase = "render"
    if round == 1 then
        mark("first-render-begin", callbacks == first_frame_callbacks)
    elseif round == 2 then
        mark("paused-render-begin", callbacks == first_frame_callbacks)
    elseif round == 3 then
        mark("resumed-render-begin", callbacks == first_frame_callbacks + 2)
    end
end

function OnRenderEnd()
    if round ~= 3 then return end
    wag.log.info(string.format("collision-contract summary callbacks=%d failures=%d",
        callbacks, failures))
    wag.engine.exit()
end
