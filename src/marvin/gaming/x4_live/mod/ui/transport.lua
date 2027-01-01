--[[
  marvin_x4 -- persistent transport (Milestone 1).

  The tick comes from onUpdate rather than an MD cue as the original spec
  assumed. Two reasons. MD does not run in the main menu and freezes while the
  game is paused -- and pausing is exactly when the player walks off to ask the
  agent something. onUpdate runs in both cases.

  Known limitation, measured: onUpdate stalls while the game window is in the
  background, so replies are delayed until the player returns. If that has to
  be fixed, an MD cue can be added as a second tick source -- tick() is
  idempotent and safe to call from anywhere.

  Durability. The socket lives in C static state and survives a Lua reload, so
  initialisation force-closes it -- otherwise after a UI reload we would
  inherit somebody else's half-dead socket.

  Protocol: one compact JSON document per line.
      game -> host   {"t":"hello",...} | {"t":"hb",...} | {"t":"resp","seq":N,...}
      host -> game   {"t":"req","seq":N,"op":"...","args":{...}}
]]

-- Where to look for the native library, in order.
--
-- This list exists because the game's working directory is NOT the game folder
-- when X4 is started the normal way -- through Steam, GOG or a desktop
-- shortcut, cwd is "/" (or C:\). Any relative path then resolves against the
-- wrong place and the bridge silently never connects.
--
-- A bare filename is different: the OS loader searches the executable's own
-- directory first, whatever the working directory is. So the copy next to
-- X4.exe is the one that always works, and the relative paths are kept as a
-- fallback for setups where only the extension folder has it.
local DLL_CANDIDATES = {
	"MarvinX4.dll",
	".\\extensions\\marvin_x4\\MarvinX4.dll",
	"extensions\\marvin_x4\\MarvinX4.dll",
}
local ENTRY = "luaopen_marvin_x4"

local HOST     = "127.0.0.1"
local PORT     = 48765

local RECONNECT_INTERVAL = 2.0   -- seconds between connection attempts
local HEARTBEAT_INTERVAL = 1.0   -- seconds between heartbeats
local MAX_MSGS_PER_TICK  = 1     -- parse ceiling per frame, to protect the FPS

local Json = MarvinX4Json

local M = {
	native      = nil,
	load_error  = nil,
	last_try    = -1e9,
	last_hb     = -1e9,
	-- "disconnected" rather than "unknown": otherwise the very first tick
	-- mistakes a normal start for a dropped connection and lies to the log.
	last_state  = "disconnected",
	connects    = 0,
	last_open_error = nil,
	msgs_in     = 0,
	msgs_out    = 0,
	ops         = {},
}

local function log(fmt, ...)
	local ok, s = pcall(string.format, fmt, ...)
	if not ok then s = tostring(fmt) end
	pcall(DebugError, "[marvin_x4] " .. s)
end

local function now()
	if M.native then return M.native.ticks() / 1000 end
	local ok, t = pcall(getElapsedTime)
	if ok and type(t) == "number" then return t end
	return 0
end

--------------------------------------------------------------------------------
-- Game state for the heartbeat
--------------------------------------------------------------------------------

local C = nil
do
	local ok, ffi = pcall(require, "ffi")
	if ok then
		-- One cdef per pcall: the game may have declared some of these types
		-- before us, and a redefinition is an expected case, not an error.
		pcall(ffi.cdef, [[ typedef uint64_t UniverseID; ]])
		pcall(ffi.cdef, [[ UniverseID GetPlayerID(void); ]])
		pcall(ffi.cdef, [[ double GetCurrentGameTime(void); ]])
		pcall(ffi.cdef, [[ bool IsGamePaused(void); ]])
		C = ffi.C
	end
end

local function game_state()
	local st = { game_time = 0, paused = true, loaded = false }
	if C == nil then return st end
	local ok, v

	ok, v = pcall(function() return C.GetCurrentGameTime() end)
	if ok then st.game_time = tonumber(v) or 0 end

	ok, v = pcall(function() return C.IsGamePaused() end)
	if ok then st.paused = (v == true) end

	-- Savegame-loaded marker: in the main menu the player does not exist yet.
	ok, v = pcall(function() return C.GetPlayerID() end)
	if ok then st.loaded = (tonumber(v) or 0) ~= 0 end

	return st
end

--------------------------------------------------------------------------------
-- Sending
--------------------------------------------------------------------------------

local function send_table(t)
	if M.native == nil then return false end
	local ok, text = pcall(Json.encode, t)
	if not ok then
		log("encode failed: %s", tostring(text))
		return false
	end
	local sent, err = M.native.send(text)
	if not sent then
		log("send failed: %s", tostring(err))
		return false
	end
	M.msgs_out = M.msgs_out + 1
	return true
end

M.send = send_table

--------------------------------------------------------------------------------
-- Request handlers. Milestone 2 adds the state snapshot here.
--------------------------------------------------------------------------------

M.ops.ping = function(args)
	return { pong = true, echo = args }
end

M.ops.info = function()
	local st = game_state()
	return {
		native      = M.native and M.native._VERSION or nil,
		real_time   = now(),
		game_time   = st.game_time,
		paused      = st.paused,
		loaded      = st.loaded,
		connects    = M.connects,
		msgs_in     = M.msgs_in,
		msgs_out    = M.msgs_out,
	}
end

local pairing = MarvinX4Pair
MarvinX4Pair = nil
local session, last_seq, last_tick
M.state = game_state

local function handle_request(msg)
	if msg.t ~= "req" or msg.v ~= 1 or type(msg.seq) ~= "number" or msg.seq <= last_seq then return end
	if not session then
		if msg.op ~= "ping" or not pairing or msg.pair ~= pairing or type(msg.session) ~= "string" then
			M.native.close()
			return
		end
		session = msg.session
	end
	if msg.session ~= session then return end
	last_seq = msg.seq
	local seq = msg.seq
	local op  = msg.op
	local fn  = op and M.ops[op]

	if fn == nil then
		send_table({ t = "resp", seq = seq, ok = false,
			err = "unknown_op", detail = tostring(op) })
		return
	end

	if op == "action" then
		local st = game_state()
		local ms = M.native.ticks()
		if not st.loaded or st.paused or type(msg.until_ms) ~= "number" or ms > msg.until_ms or msg.until_ms > ms + 2000 then
			local reason = not st.loaded and "x4_world" or st.paused and "x4_paused" or "x4_deadline"
			send_table({t="resp", seq=seq, ok=true, data={status="rejected",evidence=reason}})
			return
		end
	end
	local ok, data = pcall(fn, msg.args or {}, session, msg.until_ms)
	if ok then
		send_table({ t = "resp", seq = seq, ok = true, data = data })
	else
		send_table({ t = "resp", seq = seq, ok = false,
			err = "op_failed", detail = "game_api" })
	end
end

local function handle_line(line)
	M.msgs_in = M.msgs_in + 1
	local msg, err = Json.decode(line)
	if msg == nil then
		log("undecodable JSON from host: %s", tostring(err))
		return
	end
	if type(msg) ~= "table" then
		log("expected an object, got %s", type(msg))
		return
	end
	if msg.t == "req" or msg.op ~= nil then
		handle_request(msg)
	end
	-- Other kinds are ignored for now: the host may send housekeeping.
end

--------------------------------------------------------------------------------
-- Connection
--------------------------------------------------------------------------------

local function ensure_native()
	if M.native ~= nil then return true end
	if M.load_error ~= nil then return false end   -- do not retry in a loop

	if package == nil or not package.loadlib then
		M.load_error = "package == nil: Protected UI Mode is on"
		log("ABORT: %s", M.load_error)
		return false
	end

	local loader, tried = nil, {}
	for _, path in ipairs(DLL_CANDIDATES) do
		local candidate, err = package.loadlib(path, ENTRY)
		if candidate ~= nil then
			loader = candidate
			log("loaded native library from %s", path)
			break
		end
		tried[#tried + 1] = path .. " (" .. tostring(err) .. ")"
	end

	if loader == nil then
		M.load_error = "no candidate path worked: " .. table.concat(tried, "; ")
		log("ABORT: %s", M.load_error)
		log("       Copy MarvinX4.dll next to X4.exe -- the game's working "
			.. "directory is not its install folder when launched normally.")
		return false
	end

	local ok, mod = pcall(loader)
	if not ok or type(mod) ~= "table" then
		M.load_error = tostring(mod)
		log("ABORT: %s did not return a table: %s", ENTRY, M.load_error)
		return false
	end

	M.native = mod
	log("native module loaded: %s", tostring(mod._VERSION))

	if mod._VERSION ~= "marvin-x4-1" then
		M.native = nil
		M.load_error = "incompatible"
		return false
	end
	-- The C-side socket outlives a Lua reload, so start from a clean slate.
	pcall(mod.close)
	return true
end

local function on_connected()
	session, last_seq = nil, 0
	M.connects = M.connects + 1
	log("connected to %s:%d (connection #%d)", HOST, PORT, M.connects)
	send_table({
		t       = "hello", v = 1,
		native  = M.native._VERSION,
		lua     = _VERSION,
		connect = M.connects,
	})
	M.last_hb = -1e9   -- heartbeat right away, without waiting out the interval
end

--------------------------------------------------------------------------------
-- Tick
--------------------------------------------------------------------------------

-- Every state transition goes through here. The logic used to be spread across
-- the tick, and a drop detected inside update() reached the log silently: the
-- "not connected" branch simply recorded the new state.
local function set_state(new)
	if new == M.last_state then return end
	local was = M.last_state
	M.last_state = new
	if new == "connected" then
		on_connected()
	elseif was == "connected" then
		log("connection lost")
	end
end

local function tick_inner()
	if not ensure_native() then return end

	local t = now()
	if last_tick and t - last_tick > 2 then
		M.native.close()
		session = nil
	end
	last_tick = t

	if M.native.state() == "disconnected" then
		set_state("disconnected")
		if t - M.last_try >= RECONNECT_INTERVAL then
			M.last_try = t
			-- Report a refused connect, but only when the reason changes.
			-- This used to be discarded entirely, which meant a bridge that
			-- never came up looked exactly like one that was simply idle --
			-- no socket, no message, nothing to go on.
			local ok, err = M.native.open(HOST, PORT)
			if not ok then
				local text = tostring(err)
				if text ~= M.last_open_error then
					M.last_open_error = text
					log("cannot reach %s:%d -- %s", HOST, PORT, text)
				end
			else
				M.last_open_error = nil
			end
			set_state(M.native.state())
		end
		return
	end

	M.native.update()
	set_state(M.native.state())
	if M.last_state ~= "connected" then return end

	local n = 0
	while n < MAX_MSGS_PER_TICK do
		local line = M.native.recv()
		if line == nil then break end
		n = n + 1
		handle_line(line)
	end

	if session and t - M.last_hb >= HEARTBEAT_INTERVAL then
		M.last_hb = t
		local st = game_state()
		send_table({
			t         = "hb",
			real_time = t, ticks = M.native.ticks(),
			game_time = st.game_time,
			paused    = st.paused,
			loaded    = st.loaded,
		})
	end
end

-- An error inside the tick must neither take down the UI nor flood the log:
-- report once per distinct message.
local last_err_text = nil
function M.tick()
	local ok, err = pcall(tick_inner)
	if not ok then
		local text = tostring(err)
		if text ~= last_err_text then
			last_err_text = text
			log("tick error: %s", text)
		end
	end
end

--------------------------------------------------------------------------------

MarvinX4 = M

SetScript("onUpdate", M.tick)
log("transport registered on onUpdate, target %s:%d", HOST, PORT)
