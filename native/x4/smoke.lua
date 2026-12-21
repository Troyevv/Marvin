-- Based on x4-mcp native/smoke (MIT). Stock Lua 5.1, no game or game assets.
local m = assert(package.loadlib("MarvinX4.dll", "luaopen_marvin_x4"))()
assert(not pcall(m.open, "192.0.2.1", 48765))
assert(not pcall(m.open, "127.0.0.1", 8765))
MarvinX4Pair = "smoke"
DebugError = print
local tick
function SetScript(_, f) tick = f end
dofile("mod/ui/json.lua")
dofile("mod/ui/transport.lua")
local deadline = m.ticks() + 8000
repeat
    tick()
    assert(m.ticks() < deadline, "timeout")
until MarvinX4.msgs_out >= 3
m.close()
print("smoke ok")
