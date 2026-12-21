local ffi_ok, ffi = pcall(require, "ffi")
local C = ffi_ok and ffi.C or nil

-- The game declares most of its API itself, and those declarations are global
-- to the Lua state. These few are repeated here because a chunk cannot rely on
-- which of the game's menu files have loaded yet.
if ffi_ok then
	pcall(ffi.cdef, [[ typedef uint64_t UniverseID; ]])
	pcall(ffi.cdef, [[ UniverseID GetPlayerID(void); ]])
	pcall(ffi.cdef, [[ uint32_t GetNumAllFactionShips(const char* factionid); ]])
	pcall(ffi.cdef, [[ uint32_t GetAllFactionShips(UniverseID* result, uint32_t resultlen, const char* factionid); ]])
	pcall(ffi.cdef, [[ uint32_t GetNumAllFactionStations(const char* factionid); ]])
 pcall(ffi.cdef, [[ uint32_t GetAllFactionStations(UniverseID* result, uint32_t resultlen, const char* factionid); ]])
	pcall(ffi.cdef, [[ bool IsKnownToPlayer(UniverseID componentid); ]])
end

--------------------------------------------------------------------------------
-- Plumbing
--------------------------------------------------------------------------------

-- IDs reach Lua in two shapes and both must end up as the same digit string,
-- or a commander reference never matches the id it points at. The enumerators
-- return 64-bit cdata, printed by LuaJIT as "1234ULL"; GetComponentData
-- returns engine Lua ids, printed as "ID: 1234".
local function norm(v)
	local t = type(v)
	if t == "number" or t == "string" or t == "boolean" then return v end
	if v == nil then return nil end

	local s = tostring(v)
	if t == "cdata" then
		return s:match("^(-?%d+)U?LL$") or s
	end
	if t == "userdata" then
		return s:match("^ID:%s*(%d+)$") or s
	end
	return s
end

local function id_str(uid)
	if uid == nil then return nil end
	local s = norm(uid)
	if type(s) == "number" then return string.format("%d", s) end
	return s
end

-- GetComponentData wants an engine Lua id; the enumerators hand back cdata.
local function to_luaid(uid)
	local ok, v = pcall(ConvertStringToLuaID, id_str(uid))
	if ok then return v end
	return uid
end

-- Read several component fields at once. select("#") rather than a table
-- constructor: a nil in the middle of the results would truncate the list and
-- shift every following value onto the wrong key.
local function comp_data(luaid, keys)
	local out = {}
	local function grab(...)
		local n = select("#", ...)
		for i = 1, n do
			out[keys[i]] = norm((select(i, ...)))
		end
	end
	local ok = pcall(function() grab(GetComponentData(luaid, unpack(keys))) end)
	if not ok then
		for _, k in ipairs(keys) do
			local ok2, v = pcall(GetComponentData, luaid, k)
			if ok2 then out[k] = norm(v) end
		end
	end
	return out
end

-- The game's enumerators all share one shape: a count function, and a fill
-- function taking (buffer, length, arg).
local function enum(count_fn, list_fn, arg)
	if C == nil then return {} end
	local ok, n = pcall(count_fn, arg)
	if not ok or n == nil or tonumber(n) == 0 then return {} end
	n = math.min(32, tonumber(n))
	local buf = ffi.new("UniverseID[?]", n)
	local ok2, got = pcall(list_fn, buf, n, arg)
	if not ok2 then return {} end
	local out = {}
	for i = 0, math.min(n, tonumber(got)) - 1 do
		out[#out + 1] = buf[i]
	end
	return out
end

-- Fixed recipes from x4-mcp: player_ships, player_stations, ship_orders,
-- dock_at. Never adjust an existing queue or expose the recipe loader.
local M, Json = MarvinX4, MarvinX4Json
local world, active, last, pending
local issued = {}
RegisterEvent("MarvinX4World", function(_, key)
    if type(key) == "string" and key:match("^m%d+_%d+$") then world = key end
end)
RegisterEvent("MarvinX4Reload", function()
    world, active, last, pending, issued = nil, nil, nil, nil, {}
    if M.native then M.native.close() end
end)

local function id(v)
    local s = id_str(v)
    if s and s:match("^[1-9]%d*$") and #s <= 20 then return s end
end

local function orders(key)
    local ship = ConvertStringTo64Bit(key)
    local n = tonumber(C.GetNumOrders(ship))
    assert(n <= 24)
    local out = Json.array({})
    if n > 0 then
        local buf = ffi.new("Order3[?]", n)
        assert(tonumber(C.GetOrders3(buf, n, ship)) == n)
        for i = 1, n do
            local params = GetOrderParams(ship, i)
            local oid = assert(id(C.GetOrderID(ship, i)))
            out[i] = {schema_id="x4.ship_order.v1", ship_id=key, order_id=oid, index=i,
                order=ffi.string(buf[i-1].orderdef), state=ffi.string(buf[i-1].state),
                target=params and params[1] and id(params[1].value), marvin=issued[oid] == key}
        end
    end
    return out
end

local function property(key, ship)
    local lid = ConvertStringToLuaID(key)
    local d = comp_data(lid, {"name", "idcode", "sector", "sectorid", "isplayerowned",
                             "assignment", "pilot", "isdocked", "class"})
    assert(d.isplayerowned == true and d.name)
    local row = {name=d.name, code=d.idcode, owned=true, sector=d.sector, sector_id=id(d.sectorid)}
    if ship then
        row.schema_id, row.ship_id = "x4.ship.v1", key
        row.pilot, row.commander_id = id(d.pilot) ~= nil, id(GetCommander(lid))
        row.assignment, row.docked, row.ship_class = d.assignment, d.isdocked, d.class
    else
        row.schema_id, row.station_id = "x4.station.v1", key
    end
    return row
end

local function selection(args)
    local ships, stations = {}, {}
    local function choose(out, provided, count, list, class)
        if provided and #provided > 0 then
            for i=1, math.min(#provided, 2) do
                local key = assert(id(provided[i]))
                assert(C.IsComponentClass(ConvertStringTo64Bit(key), class))
                out[i] = key
            end
        else
            local ids = enum(count, list, "player")
            for i=1, math.min(#ids, 2) do out[i] = assert(id(ids[i])) end
        end
    end
    choose(ships, args.ships, C.GetNumAllFactionShips, C.GetAllFactionShips, "ship")
    choose(stations, args.stations, C.GetNumAllFactionStations, C.GetAllFactionStations, "station")
    return ships, stations
end

local function sample(args)
    local ships, stations = selection(args)
    local fleet, sites = Json.array({}), Json.array({})
    for _, key in ipairs(ships) do
        table.insert(fleet, property(key, true))
        for _, order in ipairs(orders(key)) do table.insert(fleet, order) end
    end
    for _, key in ipairs(stations) do table.insert(sites, property(key, false)) end
    local control = Json.array({})
    for _, entries in ipairs({fleet, sites}) do
        for _, row in ipairs(entries) do table.insert(control, row) end
    end
    return {campaign=world, fleet=fleet, stations=sites, economy=Json.array({}), control=control}
end

local function equal(a,b)
    if type(a) ~= "table" then return a == b end
    if type(b) ~= "table" then return false end
    for k,v in pairs(a) do if not equal(v,b[k]) then return false end end
    for k in pairs(b) do if a[k] == nil then return false end end
    return true
end

M.ops.sample = function(args, session)
    assert(M.state().loaded)
    if not world then AddUITriggeredEvent("MarvinX4", "World", "") end
    if active ~= session then issued, pending, active = {}, nil, session end
    local data = sample(args)
    last = {rows=data.control, args=args, world=world, token=args.token}
    return data
end

local function append(ship, target, name, extra)
    local uid = ConvertStringTo64Bit(ship)
    if not C.IsOrderSelectableFor(name, uid) then return nil end
    local idx = C.CreateOrder(uid, name, false)
    assert(idx > 0)
    SetOrderParam(uid, idx, 1, nil, ConvertStringToLuaID(target))
    if extra then extra(uid, idx) end
    C.EnableOrder(uid, idx)
    return assert(id(C.GetOrderID(uid, idx)))
end

local function execute(effect, rows, check)
    local a, key = effect.arguments, effect.subject
    local station = a.station_id
    if effect.effect ~= "x4_queue_dock" or not rows[key].pilot or not rows[station]
       or not rows[station].station_id or not IsDockingPossible(ConvertStringTo64Bit(key),
            ConvertStringTo64Bit(station), nil, true) then return nil end
    local before = orders(key)
    check()
    local oid = append(key, station, "DockAndWait")
    if oid then return {order_id=oid, before=before, target=station, name="DockAndWait"} end
end

M.ops.action = function(args, session, deadline)
    local function valid()
        return active == session and last and world and world == last.world and args.token == last.token
            and args.campaign == world and M.native.ticks() <= deadline and not M.state().paused
    end
    if not valid() or not equal(last.rows, sample(last.args).control) then return {status="rejected"} end
    local rows = {}
    for _, row in ipairs(last.rows) do rows[row.order_id and "o_" .. row.order_id or row.ship_id or row.station_id] = row end
    local result = execute(args.effect, rows, function() assert(valid()) end)
    last = nil
    if not result then return {status="rejected"} end
    result.ship, result.op = args.effect.subject, args.operation_id
    pending = result
    return {status="accepted"}
end

M.ops.verify = function(args, session)
    local p = pending
    assert(session == active and p and p.op == args.operation_id)
    local queue = orders(p.ship)
    local tail = queue[#queue]
    if #queue ~= #p.before + 1 or tail.order_id ~= p.order_id or tail.target ~= p.target
       or tail.order ~= p.name or tail.state == "failed" then return {status="unknown"} end
    for i, old in ipairs(p.before) do
        if queue[i].order_id ~= old.order_id then return {status="unknown"} end
    end
    issued[p.order_id] = p.ship
    pending = nil
    return {status="applied", evidence=p.order_id}
end
