-- Run with the platform's LuaJIT from the repository root.
package.path = "./runtime/Luminosa/?.lua;" .. package.path
local windows = package.config:sub(1, 1) == "\\"
local root = windows and "D:/package" or "/package"
local loaded_path
wag = {
    install_root = root,
    audio = {
        current_music = function() return nil end,
        load = function(_, path) loaded_path = path; return 1 end,
        unload = function() end,
    },
}
local audio = require("WagLib.audio")
local function check(dir, expected)
    audio.set_dir(dir)
    loaded_path = nil
    assert(audio.load("tone.wav") == 1)
    assert(loaded_path == expected .. "/tone.wav", tostring(loaded_path))
end
check(nil, root .. "/Luminosa/Project/audio")
check("music", root .. "/music")
check("/music", "/music")
for _, dir in ipairs({[[\music]], [[\\server\share]], "C:/music", [[C:\music]]}) do
    check(dir, windows and dir or root .. "/" .. dir)
end
print("PASS audio.set_dir native directory paths")
