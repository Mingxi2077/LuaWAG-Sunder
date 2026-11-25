local rng = require("Lumi.Basic.rng")
local checks, failures = 0, 0
local done = false
local MAX = 9007199254740991
local NAN = 0 / 0

local function check(name, ok, detail)
    checks = checks + 1
    if not ok then
        failures = failures + 1
        wag.log.info("rng-contract FAIL " .. name .. " " .. (detail or ""))
    end
end

local function same_state(h, lo, hi)
    local after_lo, after_hi = wag.rng.state(h)
    return lo == after_lo and hi == after_hi
end

local function run()
    local R = rng.new("main")
    local h = R.h
    local function reject(name, fn, expected_level)
        wag.rng.set_state(h, 0x89abcdef, 0xfedcba98)
        local lo, hi = wag.rng.state(h)
        local ok, err, rejected
        if expected_level then
            -- An actual terminate request ends the process, even under pcall.
            local original_fail = wag.fail
            local signal, level = {}, nil
            wag.fail = function(details)
                level = details.level
                error(signal, 0)
            end
            ok, err = pcall(fn)
            wag.fail = original_fail
            rejected = not ok and err == signal and level == expected_level
            if err == signal then err = "wag.fail level=" .. tostring(level) end
        else
            ok, err = pcall(fn)
            rejected = not ok and type(err) == "string" and #err > 0
        end
        check(name .. "/reject", rejected, "accepted=" .. tostring(ok) .. " result=" .. tostring(err))
        check(name .. "/unchanged", same_state(h, lo, hi))
    end

    local terminate = wag.log.level.terminate
    reject("chance/nan", function() return R:Chance(NAN) end, terminate)
    reject("range/nan-a", function() return R:Range(NAN, 1) end, terminate)
    reject("range/nan-b", function() return R:Range(0, NAN) end, terminate)

    local invalid_integers = {
        { "fraction", 0.5 }, { "negative-fraction", -0.5 },
        { "nan", NAN }, { "inf", math.huge }, { "negative-inf", -math.huge },
        { "over-exact", MAX + 1 }, { "under-exact", -MAX - 1 },
        { "over-int64", 2 ^ 63 }, { "under-int64", -(2 ^ 64) },
    }
    for _, case in ipairs(invalid_integers) do
        local name, value = case[1], case[2]
        reject("int/" .. name, function() return R:Int(value, value) end)
    end
    reject("int/lo-only", function() return R:Int(0.5, 10) end)
    reject("int/hi-only", function() return R:Int(-10, 0.5) end)
    reject("int/reversed", function() return R:Int(1, 0) end)
    reject("int/nil", function() return R:Int(nil, 0) end)
    reject("int/non-number", function() return R:Int("no", 0) end)

    local invalid_slots = {
        { "fraction", 0.5 }, { "negative-fraction", -0.5 }, { "last-fraction", 2.5 },
        { "negative", -1 }, { "over", 3 }, { "nan", NAN },
        { "inf", math.huge }, { "over-exact", MAX + 1 },
    }
    for _, case in ipairs(invalid_slots) do
        local value = case[2]
        reject("slot/" .. case[1], function() return wag.rng.new_stream(value) end)
    end

    local invalid_words = {
        { "fraction", 0.5 }, { "negative", -1 }, { "over-u32", 4294967296 },
        { "nan", NAN }, { "inf", math.huge }, { "negative-inf", -math.huge },
        { "over-exact", MAX + 1 },
    }
    for _, case in ipairs(invalid_words) do
        local name, value = case[1], case[2]
        reject("state/lo/" .. name, function() return R:SetState(value, 0) end)
        reject("state/hi/" .. name, function() return R:SetState(0, value) end)
    end

    local invalid_handles = {
        { "fraction", h + 0.5 }, { "negative", -1 }, { "zero", 0 },
        { "absent", 1000000 }, { "nan", NAN }, { "inf", math.huge },
        { "negative-inf", -math.huge }, { "over-exact", MAX + 1 },
    }
    local readers = {
        { "uint32", function(v) return wag.rng.uint32(v) end },
        { "int", function(v) return wag.rng.int(v, -10, 10) end },
        { "float", function(v) return wag.rng.float(v) end },
        { "state", function(v) return wag.rng.state(v) end },
        { "set-state", function(v) return wag.rng.set_state(v, 0, 0) end },
    }
    for _, reader in ipairs(readers) do
        for _, case in ipairs(invalid_handles) do
            local value = case[2]
            reject("handle/" .. reader[1] .. "/" .. case[1],
                   function() return reader[2](value) end)
        end
    end

    local function one_draw(name, fn, expected)
        R:SetState(0, 0)
        local value = fn()
        check(name .. "/value", value == expected, "got=" .. tostring(value))
        check(name .. "/one-draw", same_state(h, 0x7f4a7c15, 0x9e3779b9))
    end
    one_draw("int/ordinary", function() return R:Int(-10, 10) end, 6)
    one_draw("int/lua-wide", function() return R:Int(-MAX, MAX) end, 184964832153912)
    one_draw("int/low-singleton", function() return R:Int(-MAX, -MAX) end, -MAX)
    one_draw("int/high-singleton", function() return R:Int(MAX, MAX) end, MAX)
    one_draw("int/numeric-strings", function() return R:Int("-10", "10") end, 6)
    one_draw("uint32", function() return wag.rng.uint32(h) end, 0xe220a839)
    one_draw("float", function() return R:Float() end, 7956156453446585 / 9007199254740992)
    one_draw("sign", function() return R:Sign() end, 1)
    one_draw("bool", function() return R:Bool() end, false)
    one_draw("chance/zero", function() return R:Chance(0) end, false)
    one_draw("chance/one", function() return R:Chance(1) end, true)
    one_draw("pick", function() return R:Pick({ "one" }) end, "one")
    one_draw("range/equal", function() return R:Range(1, 1) end, 1)

    R:SetState(0xffffffff, 0xffffffff)
    check("state/max-words", same_state(h, 0xffffffff, 0xffffffff))
    R:SetState(0x89abcdef, 0xfedcba98)
    local lo, hi = R:State()
    local value = R:Int(-1000, 1000)
    R:SetState(lo, hi)
    check("state/roundtrip", R:Int(-1000, 1000) == value)
    R:SetState("0", "0")
    check("state/numeric-strings", same_state(h, 0, 0))

    -- This real state yields UINT64_MAX: Float reaches its largest legal value.
    local max_lo, max_hi = 0x7b2131ab, 0x31628af6
    R:SetState(max_lo, max_hi)
    check("float/max", R:Float() == 1 - 2 ^ -53)
    R:SetState(max_lo, max_hi)
    check("range/rounded-upper", R:Range(1, 2) == 2)
    R:SetState(max_lo, max_hi)
    local angle = R:Angle()
    check("angle/strict-upper", angle == 360 - 2 ^ -44 and angle < 360)

    R:SetState(0, 0)
    local empty = {}
    check("shuffle/empty-identity", R:Shuffle(empty) == empty)
    check("shuffle/empty-no-draw", same_state(h, 0, 0))
    R:Shuffle({ "one" })
    check("shuffle/singleton-no-draw", same_state(h, 0, 0))
    local pair = { "a", "b" }
    check("shuffle/pair-identity", R:Shuffle(pair) == pair)
    check("shuffle/pair-value", pair[1] == "a" and pair[2] == "b")
    check("shuffle/pair-one-draw", same_state(h, 0x7f4a7c15, 0x9e3779b9))
    R:SetState(2, 0)
    R:Shuffle(pair)
    check("shuffle/pair-swaps", pair[1] == "b" and pair[2] == "a")

    local A, B = rng.new(0), rng.new(0)
    local a_lo, a_hi = A:State()
    check("same-slot/initial", same_state(B.h, a_lo, a_hi))
    check("same-slot/handles", A.h ~= B.h)
    A:Float()
    check("same-slot/independent", same_state(B.h, a_lo, a_hi))
end

function ExtFrameFunc()
    if done then return end
    done = true
    local ok, err = pcall(run)
    if not ok then check("fixture", false, tostring(err)) end
    wag.log.info(string.format("rng-contract result checks=%d failures=%d", checks, failures))
    wag.engine.exit()
end
