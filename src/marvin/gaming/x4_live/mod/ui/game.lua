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

-- LucidPaths/x4-llm-copilot ambient.lua, MIT. Keep the bounded read
-- functions, not its pipe, agent, or free-form chat interface.
local OFFERS_PER_STATION_CAP = 5
local function component_position(component64)
    local ok, pos = pcall(function()
        return C.GetObjectPositionInSector(component64)
    end)
    if ok and pos ~= nil then
        return { x = tonumber(pos.x), y = tonumber(pos.y), z = tonumber(pos.z), source = "C.GetObjectPositionInSector" }
    end
    ok, pos = pcall(function()
        return GetComponentData(component64, "position")
    end)
    if ok and type(pos) == "table" then
        return { x = tonumber(pos.x), y = tonumber(pos.y), z = tonumber(pos.z), source = "GetComponentData(position)" }
    end
    return nil
end

local function distance_between(a, b)
    if a == nil or b == nil or a.x == nil or a.y == nil or a.z == nil or b.x == nil or b.y == nil or b.z == nil then
        return nil
    end
    local dx = a.x - b.x
    local dy = a.y - b.y
    local dz = a.z - b.z
    return math.sqrt((dx * dx) + (dy * dy) + (dz * dz))
end

local function limited_offers(offers, station64, station_name, sector64, distance_m, distance_km)
    local result = {}
    local count = 0
    for _, offer in ipairs(offers or {}) do
        if count >= OFFERS_PER_STATION_CAP then
            break
        end
        count = count + 1
        if type(offer) == "table" then
            offer.station = offer.station or tostring(station64)
            offer.stationname = offer.stationname or station_name
            offer.stationsectorid = offer.stationsectorid or tostring(sector64)
            offer.distance_m = distance_m
            offer.distance_km = distance_km
        end
        table.insert(result, offer)
    end
    return result, count
end

local function inventory(row, out, requested)
    local container = ConvertStringTo64Bit(row.ship_id or row.station_id)
    local n = C.GetNumCargoTransportTypes(container, true)
    assert(n <= 8)
    local buf = ffi.new("StorageInfo[?]", n)
    n = C.GetCargoTransportTypes(buf, n, container, true, false)
    row.storage = Json.array({})
    for i=0,n-1 do
        table.insert(row.storage, {transport=ffi.string(buf[i].transport),
            capacity_m3=tonumber(buf[i].capacity), free_m3=tonumber(buf[i].capacity-buf[i].spaceused)})
    end
    -- x4-mcp cookbook/cargo_manifest. A bound on FFI buffers as well as output.
    n = C.GetNumCargo(container, "")
    assert(n <= 512)
    buf = ffi.new("UIWareInfo[?]", n)
    local amounts, reserved, keys = {}, {}, {}
    for i=0,C.GetCargo(buf,n,container,"")-1 do
        local ware = ffi.string(buf[i].ware)
        amounts[ware] = tonumber(buf[i].amount)
        table.insert(keys, ware)
    end
    if requested and not amounts[requested] then table.insert(keys, 1, requested) end
    n = C.GetNumContainerWareReservations2(container, false, false, true)
    assert(n <= 512)
    buf = ffi.new("WareReservationInfo2[?]", n)
    for i=0,C.GetContainerWareReservations2(buf,n,container,false,false,true)-1 do
        local ware = ffi.string(buf[i].ware)
        reserved[ware] = (reserved[ware] or 0) + tonumber(buf[i].amount)
    end
    table.sort(keys)
    local count = 0
    for _, ware in ipairs(keys) do
        if count < 6 or ware == requested then
            local transport, volume = GetWareData(ware, "transport", "volume")
            local entry = {schema_id=row.ship_id and "x4.cargo.v1" or "x4.station_stock.v1",
                container_id=row.ship_id or row.station_id, ware_id=ware, transport=transport,
                quantity=amounts[ware] or 0, volume_m3=volume, reserved=reserved[ware] or 0}
            if row.station_id then
                entry.buy_rule = tonumber(C.GetContainerTradeRuleID(container, "buy", ware))
                entry.sell_rule = tonumber(C.GetContainerTradeRuleID(container, "sell", ware))
            end
            table.insert(out, entry)
            count = count + 1
        end
    end
end

local function production(station, out, requested)
    local modules = GetProductionModules(ConvertStringTo64Bit(station)) or {}
    for i, module in ipairs(modules) do
        if i > 512 then break end
        if i <= 4 or id(module) == requested then
            local d = GetProductionModuleData(module)
            local name, macro, hacked, works, paused = GetComponentData(module, "name", "macro",
                "ishacked", "isfunctional", "ispausedmanually")
            local spec = GetLibraryEntry(GetMacroData(macro, "infolibrary"), macro)
            local reason = hacked and "hacked" or paused and "manual" or not works and "damaged"
                or d.state == "waitingforresources" and "resources"
                or d.state == "waitingforstorage" and "storage" or "unknown"
            local row = {schema_id="x4.production_module.v1", station_id=station, module_id=assert(id(module)),
                name=name or macro, paused=paused, state=d.state, cause=reason, products=Json.array({}),
                inputs=Json.array({}), remaining_s=d.remainingcycletime}
            for _, p in ipairs(spec.products or {}) do
                for _, current in ipairs(d.products or {}) do
                    if p.ware == current.ware then
                        table.insert(row.products, {ware_id=p.ware, quantity=p.amount})
                        row.cycle_s = p.cycle
                        for _, r in ipairs(p.resources or {}) do
                            table.insert(row.inputs, {ware_id=r.ware, quantity=r.amount})
                        end
                    end
                end
            end
            table.insert(out, row)
        end
    end
end

local function offers(ship, stations, out, requested)
    if not ship then return end
    local trader = ConvertStringToLuaID(ship)
    local function collect(key, exchange, distance)
        local station = ConvertStringToLuaID(key)
        local name = GetComponentData(station,"name")
        local source = exchange and GetWareExchangeTradeList(trader, station) or nil
        if not exchange then source = GetTradeList(station, trader) end
        local selected = {}
        for _, o in ipairs(source or {}) do
            if (not requested or requested == o.ware) and not o.ismissionoffer and not o.isshady
               and o.amount and o.amount > 0 and id(o.id) and (o.isbuyoffer or o.isselloffer) then
                table.insert(selected,o)
                if #selected == OFFERS_PER_STATION_CAP then break end
            end
        end
        local capped = limited_offers(selected, key, name, "", distance)
        for _, o in ipairs(capped) do
            local transport, volume = GetWareData(o.ware,"transport","volume")
            local price = tonumber(o.price)
            if price and (price < 0 or price % 1 ~= 0) then price = nil end
            table.insert(out, {schema_id="x4.trade_offer.v1", offer_id=id(o.id), station_id=key, ship_id=ship,
                name=name, side=o.isbuyoffer and "sell" or "buy", exchange=exchange,
                ware_id=o.ware, quantity=o.amount, transport=transport, volume_m3=volume, unit_price=price,
                available=CanTradeWith(o.id, trader, o.minamount or 1) == true})
        end
    end
    for _, station in ipairs(stations) do collect(station,true) end
    local occupied = C.GetPlayerOccupiedShipID()
    if not id(occupied) then return end
    local sector, radar, docked = GetComponentData(occupied, "sectorid", "maxradarrange", "isdocked")
    local dock = docked and id(C.GetContextByClass(occupied, "container", false))
    local pos = component_position(occupied)
    local seen = {}
    local function nearby(key)
        if not key or seen[key] then return end
        seen[key] = true
        local uid = ConvertStringTo64Bit(key)
        local own, known, tradable = GetComponentData(uid,"isplayerowned","isradarvisible","canhavetradeoffers")
        if not own and tradable and C.IsKnownToPlayer(uid) then
            local distance = distance_between(pos, component_position(uid))
            if key == dock or known or (distance and radar and distance <= radar) then collect(key,false,distance) end
        end
    end
    nearby(dock)
    if id(sector) then
        for i, station in ipairs(GetContainedStations(ConvertStringTo64Bit(id(sector)), true) or {}) do
            if i > 12 or #out >= 17 then break end
            nearby(id(station))
        end
    end
end

local function sample(args)
    local ships, stations = selection(args)
    local fleet, sites = Json.array({}), Json.array({})
    for _, key in ipairs(ships) do
        table.insert(fleet, property(key, true))
        for _, order in ipairs(orders(key)) do table.insert(fleet, order) end
    end
    for _, key in ipairs(stations) do table.insert(sites, property(key, false)) end
    local economy, control = Json.array({}), Json.array({})
    local incomplete = false
    local function read(fn, ...)
        if not pcall(fn, ...) then incomplete = true end
    end
    for i=1,#fleet do
        if fleet[i].schema_id == "x4.ship.v1" then read(inventory, fleet[i], fleet, args.ware) end
    end
    for i=1,#sites do
        local station = sites[i]
        read(inventory, station, sites, args.ware)
        read(production, station.station_id, sites, args.module)
    end
    for i, rule in ipairs(Helper.traderuleOptions or {}) do
        if i > 8 then break end
        if tonumber(rule.id) and tonumber(rule.id) > 0 then
            table.insert(sites,{schema_id="x4.rule.v1", rule_id=tonumber(rule.id), name=rule.text or tostring(rule.id)})
        end
    end
    read(offers, ships[1], stations, economy, args.ware)
    for _, entries in ipairs({fleet, sites, economy}) do
        for _, row in ipairs(entries) do
            if #control >= 126 then incomplete=true; break end
            if row.module_id then
                local copy = {}
                for k,v in pairs(row) do if k ~= "remaining_s" then copy[k] = v end end
                table.insert(control,copy)
            else table.insert(control,row) end
        end
    end
    local st = M.state()
    table.insert(economy, {schema_id="x4.ambient.v1", game_seconds=st.game_time,
        frame_ms=M.native.ticks(), paused=st.paused, incomplete=incomplete, balance=GetPlayerMoney(),
        ships=tonumber(C.GetNumAllFactionShips("player")), stations=tonumber(C.GetNumAllFactionStations("player"))})
    return {campaign=world, fleet=fleet, stations=sites, economy=economy, control=control, incomplete=incomplete}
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
    local current = sample(last.args)
    if not valid() or current.incomplete or not equal(last.rows, current.control) then return {status="rejected"} end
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
