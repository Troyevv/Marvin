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
    pcall(ffi.cdef, [[ bool HasResearched(const char* wareid); ]])
    pcall(ffi.cdef, [[ uint32_t GetAmountOfWareAvailable(const char* wareid, UniverseID productionmoduleid); ]])
    pcall(ffi.cdef, [[ uint32_t GetNumResearchModules(UniverseID containerid); ]])
    pcall(ffi.cdef, [[ uint32_t GetResearchModules(UniverseID* result, uint32_t resultlen, UniverseID containerid); ]])
    pcall(ffi.cdef, [[ float GetCurrentBuildProgress(UniverseID containerid); ]])
    pcall(ffi.cdef, [[ uint32_t GetNumStationModules(UniverseID stationid, bool includeconstructions, bool includewrecks); ]])
    pcall(ffi.cdef, [[ size_t GetNumPlannedStationModules(UniverseID defensibleid, bool includeall); ]])
    pcall(ffi.cdef, [[ bool DoesConstructionSequenceRequireBuilder(UniverseID containerid); ]])
    pcall(ffi.cdef, [[ bool IsBuildWaitingForSecondaryComponentResources(UniverseID containerid); ]])
    pcall(ffi.cdef, [[ uint32_t GetNumAssignedConstructionVessels(UniverseID containerid); ]])
    pcall(ffi.cdef, [[ uint32_t PrepareBuildSequenceResources2(UniverseID holomapid, UniverseID stationid, bool useplanned); ]])
    pcall(ffi.cdef, [[ uint32_t GetBuildSequenceResources(UIWareInfo* result, uint32_t resultlen); ]])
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
	if type(s) == "number" then
        if s >= 2^53 or s ~= math.floor(s) then return nil end
        return string.format("%.0f", s)
    end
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
    if type(key) == "string" and key:match("^m%d+_%d+$") then
        if key ~= world then last, pending, issued = nil, nil, {} end
        world = key
    end
end)
RegisterEvent("MarvinX4Reload", function()
    world, active, last, pending, issued = nil, nil, nil, nil, {}
    if M.native then M.native.close() end
end)

local function id(v)
    if type(v) == "boolean" then return end
    local s = id_str(v)
    if s and s:match("^[1-9]%d*$") and #s <= 20 then return s end
end

local function orders(key, verifying)
    local ship = ConvertStringTo64Bit(key)
    local n = tonumber(C.GetNumOrders(ship))
    -- Leave room to observe a new order and an X4-generated Undock.
    assert(n <= 26)
    local out, seen = Json.array({}), {}
    local marks = issued[key]
    if n > 0 then
        local buf = ffi.new("Order3[?]", n)
        assert(tonumber(C.GetOrders3(buf, n, ship)) == n)
        for i = 1, n do
            local params = GetOrderParams(ship, i)
            local oid = assert(id(C.GetOrderID(ship, i)))
            assert(not seen[oid])
            seen[oid] = true
            local name = ffi.string(buf[i-1].orderdef)
            local target = params and params[1] and id(params[1].value)
            local mark = marks and marks[oid]
            if mark and (name ~= mark.name or target ~= mark.target) then
                marks[oid], mark = nil, nil
            end
            out[i] = {schema_id="x4.ship_order.v1", ship_id=key, order_id=oid, index=i,
                order=name, state=ffi.string(buf[i-1].state), target=target, marvin=mark ~= nil}
            if verifying then out[i].enabled = buf[i-1].enabled end
            if mark and i > 1 and out[i].state == "setup" then
                local ok, allowed = pcall(function()
                    return tonumber(C.GetOrderQueueCurrentIdx(ship)) < i and
                        C.RemoveOrder(ship, i, false, true) == true
                end)
                out[i].cancelable = ok and allowed or false
            else
                out[i].cancelable = false
            end
        end
    end
    if marks then
        for oid in pairs(marks) do
            if not seen[oid] then marks[oid] = nil end
        end
        if not next(marks) then issued[key] = nil end
    end
    return out
end

-- Egosoft map: getPropertyOwnedFleetDataInternal uses classid, not "class".
local function ship_class(key, classid)
    for _, size in ipairs({"ship_xl","ship_l","ship_m","ship_s","ship_xs"}) do
        if classid == size then return size end
        if classid and Helper.isComponentClass then
            local ok, value = pcall(Helper.isComponentClass,classid,size)
            if ok and value then return size end
        end
    end
    local uid = ConvertStringTo64Bit(key)
    for _, size in ipairs({"ship_xl","ship_l","ship_m","ship_s","ship_xs"}) do
        if C.IsComponentClass(uid,size) then return size end
    end
end

local function property(key, ship)
    local lid = ConvertStringToLuaID(key)
    local d = comp_data(lid, ship and {"name", "idcode", "sector", "sectorid", "isplayerowned",
        "fleetname", "assignment", "assignedpilot", "isdocked", "classid", "primarypurpose", "subordinategroup"}
        or {"name", "idcode", "sector", "isplayerowned", "iswreck", "sectorid"})
    assert((d.isplayerowned == true or d.isplayerowned == 1) and d.iswreck ~= true and d.iswreck ~= 1)
    local row = {name=assert(d.name or d.idcode), code=d.idcode, owned=true, sector=d.sector, sector_id=id(d.sectorid)}
    if ship then
        row.schema_id, row.ship_id = "x4.ship.v1", key
        row.pilot, row.commander_id = id(d.assignedpilot) ~= nil, id(GetCommander(lid))
        row.fleet_name = d.fleetname
        row.assignment, row.docked = d.assignment, d.isdocked
        local group = tonumber(d.subordinategroup)
        if row.commander_id and group and group > 0 then row.subordinate_group = group end
        row.ship_class, row.purpose = ship_class(key,d.classid), d.primarypurpose
    else
        row.schema_id, row.station_id = "x4.station.v1", key
    end
    return row
end

-- Like the X4 map, recognize construction components by realclassid.
-- If the UI class table is unavailable, check exact membership in the same
-- player directory. Neither fallback grants a command target.
local function station_site(key)
    if C.IsComponentClass(ConvertStringTo64Bit(key),"buildstorage") then return false end
    local ok, match = pcall(function()
        local class = GetComponentData(ConvertStringToLuaID(key),"realclassid")
        return Helper.isComponentClass(class,"station")
    end)
    if ok and match then return true end
    local n = math.min(8192,tonumber(C.GetNumAllFactionStations("player")))
    if n == 0 then return false end
    local buf = ffi.new("UniverseID[?]",n)
    for i=0,math.min(n,tonumber(C.GetAllFactionStations(buf,n,"player")))-1 do
        if id(buf[i]) == key then return true end
    end
    return false
end

local function selection(args)
    local ships, stations, sites = {}, {}, {}
    local function choose(out, provided, count, list, class)
        if args.addressed and (not provided or #provided == 0) then return end
        if provided and #provided > 0 then
            for i=1, math.min(#provided, 2) do
                local key = assert(id(provided[i]))
                if C.IsComponentClass(ConvertStringTo64Bit(key), class) then
                    out[#out+1] = key
                elseif args.addressed and class == "station" and station_site(key) then
                    out[#out+1], sites[key] = key, true
                elseif args.addressed then
                    error("wrong object class")
                end
            end
        else
            local ids = enum(count, list, "player")
            for i=1, math.min(#ids, 2) do out[i] = assert(id(ids[i])) end
        end
    end
    choose(ships, args.ships, C.GetNumAllFactionShips, C.GetAllFactionShips, "ship")
    choose(stations, args.stations, C.GetNumAllFactionStations, C.GetAllFactionStations, "station")
    return ships, stations, sites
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

local function inventory(row, out, requested, issue)
    local container = ConvertStringTo64Bit(row.ship_id or row.station_id)
    local n = C.GetNumCargoTransportTypes(container, true)
    assert(n <= 8)
    local buf = n > 0 and ffi.new("StorageInfo[?]", n)
    if n > 0 then n = C.GetCargoTransportTypes(buf, n, container, true, false) end
    row.storage = Json.array({})
    for i=0,n-1 do
        table.insert(row.storage, {transport=ffi.string(buf[i].transport),
            capacity_m3=tonumber(buf[i].capacity), free_m3=tonumber(buf[i].capacity-buf[i].spaceused)})
    end
    -- x4-mcp cookbook/cargo_manifest. A bound on FFI buffers as well as output.
    n = C.GetNumCargo(container, "")
    assert(n <= 512)
    buf = n > 0 and ffi.new("UIWareInfo[?]", n)
    local amounts, reserved, keys = {}, {}, {}
    for i=0,(n > 0 and C.GetCargo(buf,n,container,"") or 0)-1 do
        local ware = ffi.string(buf[i].ware)
        amounts[ware] = tonumber(buf[i].amount)
        table.insert(keys, ware)
    end
    if requested and not amounts[requested] then table.insert(keys, 1, requested) end
    n = C.GetNumContainerWareReservations2(container, false, false, true)
    assert(n <= 512)
    buf = n > 0 and ffi.new("WareReservationInfo2[?]", n)
    for i=0,(n > 0 and C.GetContainerWareReservations2(buf,n,container,false,false,true) or 0)-1 do
        local ware = ffi.string(buf[i].ware)
        reserved[ware] = (reserved[ware] or 0) + tonumber(buf[i].amount)
    end
    if #keys > 6 then issue("more_stock") end
    table.sort(keys)
    local count = 0
    for _, ware in ipairs(keys) do
        if count < 6 or ware == requested then
            local transport, volume = GetWareData(ware, "transport", "volume")
            local entry = {schema_id=row.ship_id and "x4.cargo.v1" or "x4.station_stock.v1",
                container_id=row.ship_id or row.station_id, ware_id=ware, ware_name=GetWareData(ware,"name"), transport=transport,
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

-- Research uses a separate enumeration in Egosoft's station overview. Fetch
-- requirements for the active blueprint, never infer them from station cargo.
local function research_modules(container)
    local n = tonumber(C.GetNumResearchModules(container))
    if n == 0 then return {} end
    assert(n <= 512)
    local buf, result = ffi.new("UniverseID[?]",n), {}
    local got = tonumber(C.GetResearchModules(buf,n,container))
    assert(got == n)
    for i=0,got-1 do result[#result+1] = buf[i] end
    return result
end

local function recipe(row, d, macro, uid, research, requested, issue)
    local function resources(list)
        for _, r in ipairs(list or {}) do
            if #row.inputs < 12 or r.ware == requested then
                local ok, count = pcall(function() return tonumber(C.GetAmountOfWareAvailable(r.ware,uid)) end)
                if not ok or not count then issue("availability") end
                local amount = assert(tonumber(r.amount))
                local index = math.min(12,#row.inputs+1)
                if #row.inputs == 12 then row.truncated = true end
                row.inputs[index] = {ware_id=r.ware,ware_name=GetWareData(r.ware,"name"),quantity=amount,
                    available=ok and count or nil,shortfall=ok and count and math.max(0,amount-count) or nil}
            else row.truncated = true end
        end
    end
    if type(d.blueprintware) == "string" and d.blueprintware ~= "" then
        local list, precursors = GetWareData(d.blueprintware,"resources","researchprecursors")
        resources(list)
        if d.state == "waitingforresources" and type(precursors) == "table" then
            for _, ware in ipairs(precursors) do
                if GetWareData(ware,"ismissiononly") and not C.HasResearched(ware) then
                    row.cause = "mission"
                    break
                end
            end
        end
    elseif not research and d.state ~= "empty" then
        local spec = GetLibraryEntry(GetMacroData(macro,"infolibrary"),macro)
        for _, p in ipairs((spec or {}).products or {}) do
            for _, current in ipairs(d.products or {}) do
                if p.ware == current.ware then
                    if #row.products < 8 then
                        table.insert(row.products,{ware_id=p.ware,ware_name=GetWareData(p.ware,"name"),quantity=p.amount})
                    else row.truncated = true end
                    row.cycle_s = p.cycle
                    resources(p.resources)
                    break
                end
            end
        end
    end
    if row.cause == "resources" and #row.inputs == 0 then issue("recipe") end
    if row.truncated then issue("recipe_limit") end
end

local function production(station, out, args, issue)
    local container = ConvertStringTo64Bit(station)
    local ok, modules = pcall(GetProductionModules,container)
    if not ok or type(modules) ~= "table" then modules = {}; issue("production") end
    local found, research = pcall(research_modules,container)
    if not found then research = {}; issue("research") end
    local seen, offset = {}, args.module_offset or 0
    local function read(module, ordinal, isresearch)
        local key = assert(id(module))
        if seen[key] then return end
        seen[key] = true
        local uid = ConvertStringTo64Bit(key)
        local d = assert(GetProductionModuleData(uid))
        local name, macro, hacked, works, paused = GetComponentData(uid,"name","macro",
            "ishacked","isfunctional","ispausedmanually")
        assert(type(paused) == "boolean" and type(d.state) == "string" and (name or macro))
        local reason = hacked and "hacked" or paused and "manual" or not works and "damaged"
            or d.state == "waitingforresources" and "resources"
            or d.state == "waitingforstorage" and "storage" or "unknown"
        local row = {schema_id="x4.production_module.v1",station_id=station,module_id=key,ordinal=ordinal,
            name=name or macro,paused=paused,state=d.state,cause=reason,products=Json.array({}),
            inputs=Json.array({}),remaining_s=d.remainingcycletime}
        if not pcall(recipe,row,d,macro,uid,isresearch,args.ware,issue) then
            row.truncated = true
            issue("recipe")
        end
        table.insert(out,row)
    end
    -- Preserve normal production ordinals for Operations. Research may already
    -- occur in the production list, so deduplicate by exact 64-bit component ID.
    local all = modules or {}
    for i=offset+1,math.min(offset+4,#all) do
        if not pcall(read,all[i],i,false) then issue("production") end
    end
    if #all > offset+4 then issue("more_modules") end
    if args.module then
        for i=1,math.min(#all,512) do
            if id(all[i]) == args.module and not pcall(read,all[i],i,false) then issue("production") end
        end
    end
    for i,module in ipairs(research) do
        if i <= 4 or id(module) == args.module then
            if not pcall(read,module,nil,true) then issue("research") end
        else issue("research_limit") end
    end
end

local function offers(ship, stations, out, requested, own_only)
    if not ship then return end
    local trader = ConvertStringToLuaID(ship)
    local function collect(key, exchange, distance)
        local station = ConvertStringToLuaID(key)
        local name = GetComponentData(station,"name")
        local source = exchange and GetWareExchangeTradeList(trader, station) or nil
        if not exchange then source = GetTradeList(station, trader) end
        local selected = {}
        for _, o in pairs(source or {}) do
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
                ware_id=o.ware, ware_name=GetWareData(o.ware,"name"), quantity=o.amount, transport=transport, volume_m3=volume, unit_price=price,
                available=CanTradeWith(o.id, trader, o.minamount or 1) == true})
        end
    end
    for _, station in ipairs(stations) do collect(station,true) end
    if own_only then return end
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

-- Same pair and argument types as the map trade context. A negative result
-- says nothing about access, berth size or temporary occupation individually.
local function possible(ship, station)
    local ok, value = pcall(IsDockingPossible, ship, ConvertStringTo64Bit(station), nil, true)
    if ok and type(value) == "boolean" then return value end
end

local function dock_error(ship, station)
    local allowed = possible(ship, station)
    if allowed == nil then return "x4_dock_unknown" end
    if not allowed then return "x4_dock_blocked" end
end

-- Construction is an addressed stations projection only. Never put its
-- changing progress, accounts or reservations into the Operations snapshot.
local function optional(fn, ...)
    local ok, value = pcall(fn, ...)
    if ok then return value end
    return nil
end

local function units(value)
    local n = tonumber(value)
    if n and n >= 0 and n < 2^53 and n == math.floor(n) then return n end
end

local function percent(value)
    local n = tonumber(value)
    if n and n >= 0 and n <= 100 then return n end
end

local function flag(value)
    if value == true or value == 1 then return true end
    if value == false or value == 0 then return false end
end

-- Read each prepared buffer immediately, with no UI edits or yield between
-- count and fill. A partial buffer cannot establish that a ware is absent.
local function materials(build, station, storage, requested, issue)
    local function read(kind)
        local plan, reservations = kind == "build_plan", kind == "build_reservations"
        local n
        if plan then
            -- Saved sequence, outside the construction editor. Some versions
            -- need a live holomap. Do not treat an empty response as zero need.
            n = tonumber(C.PrepareBuildSequenceResources2(0,station,true))
            assert(n > 0)
        elseif reservations then
            n = tonumber(C.GetNumContainerWareReservations2(storage,false,false,true))
        else
            n = tonumber(C.GetNumCargo(storage,"stationbuilding"))
        end
        assert(n >= 0 and n <= 512)
        local counts = {}
        if n == 0 then return counts end
        local buf = ffi.new(reservations and "WareReservationInfo2[?]" or "UIWareInfo[?]",n)
        local got
        if plan then got = C.GetBuildSequenceResources(buf,n)
        elseif reservations then got = C.GetContainerWareReservations2(buf,n,storage,false,false,true)
        else got = C.GetCargo(buf,n,storage,"stationbuilding") end
        assert(tonumber(got) == n)
        for i=0,n-1 do
            local ware = ffi.string(buf[i].ware)
            assert(ware:match("^[%w_-]+$") and #ware <= 64)
            local amount = assert(units(buf[i].amount))
            local row = counts[ware] or {incoming=0,outgoing=0,amount=0}
            -- Buy reservation from the trader's perspective removes cargo.
            local key = reservations and (buf[i].isbuyreservation and "outgoing" or "incoming") or "amount"
            row[key] = assert(units(row[key]+amount))
            counts[ware] = row
        end
        return counts
    end
    local plan = optional(read,"build_plan")
    local cargo = optional(read,"build_cargo")
    local reservations = optional(read,"build_reservations")
    local known, keys = {}, {}
    local function add(ware)
        if not known[ware] and type(ware) == "string" and #ware <= 64 and ware:match("^[%w_-]+$") then
            known[ware], keys[#keys+1] = true, ware
        end
    end
    for _, list in ipairs({plan or {},cargo or {},reservations or {}}) do
        for ware in pairs(list) do add(ware) end
    end
    local resources = optional(GetComponentData,storage,"allresources")
    if type(resources) == "table" then
        for i=1,math.min(512,#resources) do add(resources[i]) end
        if #resources > 512 then issue("build_material_limit") end
    end
    if not plan and (#keys > 0 or #build.blockers > 0 or build.current_progress_percent
            or (build.planned_modules or 0) > 0) then issue("build_plan") end
    if not cargo then issue("build_cargo") end
    if not reservations then issue("build_reservations") end
    if #keys > 32 then issue("build_material_limit") end
    table.sort(keys)
    if #keys > 32 and known[requested] then
        for i=33,#keys do if keys[i] == requested then keys[32] = requested end end
    end
    for i=1,math.min(#keys,32) do
        local ware = keys[i]
        local row = {ware_id=ware}
        local name = optional(GetWareData,ware,"name")
        if type(name) == "string" and #name <= 128 then row.ware_name = name end
        if plan and plan[ware] then row.required = plan[ware].amount end
        if cargo then row.stored = cargo[ware] and cargo[ware].amount or 0 end
        if reservations then
            row.incoming = reservations[ware] and reservations[ware].incoming or 0
            row.outgoing = reservations[ware] and reservations[ware].outgoing or 0
        end
        if row.required and row.stored then row.shortfall = math.max(0,row.required-row.stored) end
        table.insert(build.materials,row)
    end
end

local function construction(b, station, requested, issue)
    local uid, lid = ConvertStringTo64Bit(station), ConvertStringToLuaID(station)
    b.hull_percent = percent(optional(GetComponentData,lid,"hullpercent"))
    local ok, manager = pcall(GetComponentData,lid,"tradenpc")
    if ok then b.has_manager = id(manager) ~= nil end
    b.current_progress_percent = percent(optional(function() return C.GetCurrentBuildProgress(uid) end))
    b.built_modules = units(optional(function() return C.GetNumStationModules(uid,false,false) end))
    b.planned_modules = units(optional(function() return C.GetNumPlannedStationModules(uid,false) end))
    b.builder_required = flag(optional(function() return C.DoesConstructionSequenceRequireBuilder(uid) end))
    b.waiting_for_secondary_resources = flag(optional(function() return C.IsBuildWaitingForSecondaryComponentResources(uid) end))
    local processor = optional(GetComponentData,lid,"buildingprocessor")
    if id(processor) then b.missing_resources = flag(optional(GetComponentData,processor,"ismissingresources")) end
    if b.missing_resources then table.insert(b.blockers,"resources") end
    if b.waiting_for_secondary_resources then table.insert(b.blockers,"secondary_resources") end

    local key = id(optional(GetComponentData,lid,"buildstorage"))
    if not key or key == station then issue("build_storage"); return end
    local storage = ConvertStringTo64Bit(key)
    if not C.IsComponentClass(storage,"buildstorage") or not flag(optional(GetComponentData,storage,"isplayerowned")) then
        issue("build_storage")
        return
    end
    b.storage_id = key
    local money = tonumber(optional(GetAccountData,storage,"money")) or tonumber(optional(GetComponentData,storage,"money"))
    if money and units(math.abs(money)) then b.budget_credits = money end
    b.estimated_credits = units(optional(GetComponentData,storage,"wantedmoney"))
    b.assigned_builders = units(optional(function() return C.GetNumAssignedConstructionVessels(storage) end))
    if b.builder_required and b.assigned_builders == 0 then table.insert(b.blockers,"no_builder") end
    materials(b,uid,storage,requested,issue)
end

local function slice(args)
    local ships, stations, unfinished = selection(args)
    if args.addressed and args.ware then
        local transport, volume = GetWareData(args.ware,"transport","volume")
        assert(transport and volume)
    end
    local fleet, sites = Json.array({}), Json.array({})
    local issues, noted = Json.array({}), {}
    local function issue(section)
        if not noted[section] then table.insert(issues,section); noted[section] = true end
    end
    local incomplete = false
    for _, key in ipairs(ships) do
        table.insert(fleet, property(key, true))
        local ok, queue = pcall(orders,key)
        if ok then
            for _, order in ipairs(queue) do table.insert(fleet, order) end
        else issue("orders"); incomplete = true end
    end
    for _, key in ipairs(stations) do table.insert(sites, property(key, false)) end
    local economy, control, containers = Json.array({}), Json.array({}), {}
    local function read(fn, ...)
        if not pcall(fn, ...) then
            issue(fn == inventory and "inventory" or fn == production and "production" or "offers")
            incomplete = true
        end
    end
    for i=1,#fleet do
        if fleet[i].schema_id == "x4.ship.v1" then read(inventory, fleet[i], fleet, args.ware, issue) end
    end
    for i=1,#sites do
        local station = sites[i]
        local uid = ConvertStringTo64Bit(station.station_id)
        if unfinished[station.station_id] or not C.IsComponentClass(uid,"station") or not C.IsComponentClass(uid,"container") then
            -- A site can exist before a usable station container. Its
            -- build storage must never stand in for the station warehouse.
            unfinished[station.station_id] = true
            if args.addressed then incomplete = true end
            issue("inventory")
            issue("production")
        else
            table.insert(containers,station.station_id)
            read(inventory, station, sites, args.ware, issue)
            read(production, station.station_id, sites, args, issue)
        end
    end
    for i, rule in ipairs(Helper and Helper.traderuleOptions or {}) do
        if i > 8 then break end
        if tonumber(rule.id) and tonumber(rule.id) > 0 then
            table.insert(sites,{schema_id="x4.rule.v1", rule_id=tonumber(rule.id), name=rule.text or tostring(rule.id)})
        end
    end
    if args.read_stream == "stations" or args.read_stream == "fleet" then
        -- These projections need no trade lookup, docking checks or control merge.
        local build
        if args.read_stream == "stations" and stations[1] then
            build = {blockers=Json.array({}),materials=Json.array({})}
            if not pcall(construction,build,stations[1],args.ware,issue) then issue("construction") end
        end
        return {fleet=fleet, stations=sites, issues=issues, construction=build}
    end
    if not args.addressed or args.ware and ships[1] and containers[1] then
        read(offers, ships[1], containers, economy, args.ware, args.addressed)
    end
    for _, entries in ipairs({fleet, sites, economy}) do
        for _, row in ipairs(entries) do
            if #control >= 126 then incomplete=true; break end
            if row.schema_id == "x4.ship.v1" then
                -- Cross-object details belong only to the independently permitted control slice.
                local copy, uid = {}, ConvertStringTo64Bit(row.ship_id)
                for k,v in pairs(row) do copy[k] = v end
                copy.occupied = id(C.GetPlayerOccupiedShipID()) == row.ship_id
                local ok, selectable = pcall(function() return C.IsOrderSelectableFor("DockAndWait", uid) end)
                if ok and type(selectable) == "boolean" then copy.dock_selectable = selectable end
                copy.docking = Json.array({})
                for _, target in ipairs(containers) do
                    table.insert(copy.docking, {station_id=target, possible=possible(uid,target)})
                end
                table.insert(control,copy)
            elseif row.module_id then
                local copy = {}
                for k,v in pairs(row) do if k ~= "remaining_s" and k ~= "inputs" then copy[k] = v end end
                copy.inputs=Json.array({})
                table.insert(control,copy)
            elseif not unfinished[row.station_id] then table.insert(control,row) end
        end
    end
    local st = M.state()
    local ok, balance = pcall(function() return ConvertMoneyString(GetPlayerMoney(),false,true) end)
    table.insert(economy, {balance_text=ok and balance or nil, schema_id="x4.ambient.v1", game_seconds=st.game_time,
        frame_ms=M.native.ticks(), paused=st.paused, incomplete=incomplete, balance=GetPlayerMoney(),
        ships=tonumber(C.GetNumAllFactionShips("player")), stations=tonumber(C.GetNumAllFactionStations("player"))})
    return {issues=issues,campaign=world, fleet=fleet, stations=sites, economy=economy, control=control, incomplete=incomplete}
end

-- Retain the owner's view. Only control gets a temporary additional target.
-- Rebuild the same union before execution. Never drop a main-view row to fit it.
local function merge(base, extra)
    local result, seen = Json.array({}), {}
    local function add(row)
        local k = row.container_id and "c_"..row.container_id.."_"..row.ware_id
            or row.order_id and "o_"..row.order_id or row.offer_id and "q_"..row.offer_id
            or row.rule_id and "r_"..row.rule_id or row.module_id or row.ship_id or row.station_id
        if not seen[k] then
            if row.docking then
                local copy = {}
                for field,value in pairs(row) do copy[field] = value end
                copy.docking = Json.array({})
                for _,check in ipairs(row.docking) do table.insert(copy.docking,check) end
                row = copy
            end
            seen[k] = row
            table.insert(result,row)
        elseif row.docking then
            local current = seen[k]
            for _,check in ipairs(row.docking) do
                local found = false
                for _,prev in ipairs(current.docking) do
                    if prev.station_id == check.station_id then found = true end
                end
                if not found then table.insert(current.docking,check) end
            end
        end
    end
    for _,row in ipairs(base) do add(row) end
    for _,row in ipairs(extra) do add(row) end
    return result
end

local function sample(args)
    local good, data = pcall(slice,args)
    if not good then
        -- A sold or invalid overview target must not suppress an independent read.
        data = {campaign=world, incomplete=true, fleet=Json.array({}), stations=Json.array({}),
                economy=Json.array({}), control=Json.array({})}
    end
    data.issues = nil
    if args.target and args.world == world then
        local ok, extra = pcall(slice,args.target)
        if ok and args.inspect == "control" and (extra.incomplete or data.incomplete)
                and not args.target.ships and not args.target.module and args.target.stations then
            local site = extra.stations[1]
            if site and site.station_id == args.target.stations[1] and site.owned then
                data.details, data.issues = Json.array({site}), extra.issues
                table.insert(data.issues,"read_only")
            end
        elseif ok and not extra.incomplete then
            local merged = merge(data.control,extra.control)
            if #merged <= 128 then
                data.control = merged
                data.targeted = true
                if args.inspect == "control" then data.details = extra.control end
            else data.limit = true end
        end
    end
    if args.inspect and args.inspect ~= "control" and args.world == world then
        args.read.read_stream = args.inspect
        local ok, extra = pcall(slice,args.read)
        -- A missing optional section must not erase a verified owned object.
        -- Never grant the same relaxation to a control snapshot.
        if ok then data.details, data.issues, data.construction = extra[args.inspect], extra.issues, extra.construction end
    end
    return data
end

local function equal(a,b)
    if type(a) ~= "table" then return a == b end
    if type(b) ~= "table" then return false end
    for k,v in pairs(a) do if not equal(v,b[k]) then return false end end
    for k in pairs(b) do if a[k] == nil then return false end end
    return true
end

-- Rotating ownership pages shared by the picker and authorized Gateway reads.
local function directory(args, data)
    local mode, start = args.kind, args.start
    local items = Json.array({})
    local function page(total, at)
        for i=start+1,math.min(start+24,total) do
            local ok, row = pcall(at,i)
            if ok and row then table.insert(items,row) end
        end
        return {kind=mode, start=start, total=total, items=items}
    end
    if mode == "ships" or mode == "stations" then
        local ship = mode == "ships"
        local count = ship and C.GetNumAllFactionShips or C.GetNumAllFactionStations
        local list = ship and C.GetAllFactionShips or C.GetAllFactionStations
        local total = tonumber(count("player"))
        local n = math.min(8192,total)
        if n == 0 then return page(0) end
        local buf = ffi.new("UniverseID[?]",n)
        n = math.min(n,tonumber(list(buf,n,"player")))
        local result = page(n,function(i)
            local key = assert(id(buf[i-1]))
            local lid = ConvertStringToLuaID(key)
            local name, code, sector, owned, fleet, classid, purpose, lead = GetComponentData(lid,
                "name","idcode","sector","isplayerowned","fleetname","classid","primarypurpose","isfleetlead")
            if not owned or not name then return end
            local row = {key=key,name=name,code=code,sector=sector}
            if ship then
                row.fleet, row.commander = fleet, id(GetCommander(lid))
                -- Map/property view: a parentless ship with subordinates is also
                -- a fleet leader, even without the fleet-unit flag.
                if not row.commander then
                    row.lead = lead == true or lead == 1
                    if not row.lead then
                        local ok, children = pcall(GetSubordinates, lid)
                        row.lead = ok and type(children) == "table" and #children > 0
                    end
                    if not row.lead then
                        local ok, count = pcall(function()
                            return C.GetNumControllableSubordinateFleetUnits(ConvertStringTo64Bit(key),-1)
                        end)
                        row.lead = ok and count > 0
                    end
                    if row.lead and (not fleet or fleet == "") then
                        local ok, name = pcall(function() return ffi.string(C.GetFleetName(ConvertStringTo64Bit(key))) end)
                        if ok then row.fleet = name end
                    end
                end
                row.ship_class, row.purpose = ship_class(key,classid), purpose
            end
            return row
        end)
        result.expected = total
        return result
    elseif mode == "ware" then
        local n = math.min(4096,tonumber(C.GetNumWares("economy",false,"","")))
        if n == 0 then return page(0) end
        local buf = ffi.new("const char*[?]",n)
        n = math.min(n,tonumber(C.GetWares(buf,n,"economy",false,"","")))
        return page(n,function(i)
            local key = ffi.string(buf[i-1])
            return {key=key,name=GetWareData(key,"name") or key}
        end)
    elseif mode == "module" then
        local groups, total = {}, 0
        for _, row in ipairs(data.stations) do
            if row.schema_id == "x4.station.v1" then
                local modules = GetProductionModules(ConvertStringTo64Bit(row.station_id)) or {}
                local count = math.min(#modules,512)
                table.insert(groups,{station=row,modules=modules,count=count})
                total=total+count
            end
        end
        return page(total,function(i)
            for _, group in ipairs(groups) do
                if i <= group.count then
                    local module = group.modules[i]
                    local name = GetComponentData(module,"name")
                    return {key=assert(id(module)),name=name,code=group.station.code,sector=group.station.sector,
                        station=group.station.station_id,ordinal=i}
                end
                i=i-group.count
            end
        end)
    end
end

M.ops.sample = function(args, session)
    assert(M.state().loaded)
    if not world then AddUITriggeredEvent("MarvinX4", "World", "") end
    if active ~= session then issued, pending, active = {}, nil, session end
    local data = sample(args)
    if args.directory then
        local ok, result = pcall(directory,args.directory,data)
        if ok then data.directory=result end
    end
    args.inspect, args.read = nil, nil
    last = {rows=data.control, args=args, world=world, token=args.token}
    return data
end

local function append(ship, target, name, extra)
    local uid = ConvertStringTo64Bit(ship)
    if not C.IsOrderSelectableFor(name, uid) then return nil, "x4_order_locked" end
    local idx = C.CreateOrder(uid, name, false)
    assert(idx > 0)
    SetOrderParam(uid, idx, 1, nil, ConvertStringToLuaID(target))
    if extra then extra(uid, idx) end
    -- Enabling can immediately insert Undock at idx. Capture the created
    -- order while idx still identifies it. Do not retry a write on uncertainty.
    local oid = id(C.GetOrderID(uid, idx))
    local enabled = C.EnableOrder(uid, idx)
    assert(oid and enabled ~= false)
    return oid
end

local function reservations(quote, key, quantity)
    local target = ConvertStringTo64Bit(quote.station_id)
    local n = C.GetNumContainerWareReservations2(target,false,false,true)
    assert(n <= 512)
    local buf = ffi.new("WareReservationInfo2[?]", n)
    local matches = 0
    for i=0,C.GetContainerWareReservations2(buf,n,target,false,false,true)-1 do
        if id(buf[i].reserverid) == key and ffi.string(buf[i].ware) == quote.ware_id
           and tonumber(buf[i].amount) == quantity and id(buf[i].tradedealid)
           and buf[i].isbuyreservation == (quote.side == "sell") then matches = matches + 1 end
    end
    return matches
end

local function exchange(effect, rows, check)
    local a, key = effect.arguments, effect.subject
    local transfer = effect.effect == "x4_queue_transfer"
    local ship = ConvertStringTo64Bit(key)
    local quote, quantity = nil, a.quantity
    if not quantity or quantity < 1 or quantity % 1 ~= 0 or quantity > 2147483647 then return end
    for _, row in pairs(rows) do
        if row.offer_id and row.ship_id == key and row.ware_id == a.ware_id and row.exchange == transfer then
            local match = (not transfer and row.offer_id == a.offer_id and a.side == row.side) or
                (transfer and (row.side == "buy" and a.to_id == key and a.from_id == row.station_id or
                row.side == "sell" and a.from_id == key and a.to_id == row.station_id))
            if match then
                if quote then return nil, "x4_exchange" end
                quote = row
            end
        end
    end
    if not quote or not quote.available or quantity > quote.quantity then return nil, "x4_exchange" end
    local problem = dock_error(ship, quote.station_id)
    if problem then return nil, problem end
    local trade = ConvertStringToLuaID(quote.offer_id)
    if not CanTradeWith(trade, ConvertStringToLuaID(key), quantity) then return nil, "x4_exchange" end
    if not transfer then
        local price = quote.unit_price
        if not price or (a.side == "buy" and (price > a.unit_price_limit or GetPlayerMoney() < price * quantity))
            or (a.side == "sell" and price < a.unit_price_limit) then return end
        -- X4's UI takes no limit. No build is qualified for a price guarantee yet.
        return nil
    end
    local src, dst = rows[a.from_id], rows[a.to_id]
    if not src or not dst or not src.owned or not dst.owned then return end
    local enough = false
    for _,row in pairs(rows) do
        if row.container_id == a.from_id and row.ware_id == a.ware_id and row.reserved
            and row.quantity - row.reserved >= quantity then enough=true end
    end
    if not enough then return nil, "x4_stock" end
    local free = GetFreeCargoAfterTradeOrders(ConvertStringToLuaID(a.to_id),a.ware_id)
    if not free or free < quantity then return nil, "x4_capacity" end
    if reservations(quote,key,quantity) ~= 0 then return nil, "x4_reserved" end
    local before = orders(key)
    if #before >= 24 then return nil, "x4_order_locked" end
    check()
    AddTradeToShipQueue(trade, ship, quantity, false)
    -- AddTradeToShipQueue returns no stable queue position. Require a
    -- single new trade order and the matching fresh reservation in verify.
    return {before=before, quote=quote, quantity=quantity}
end

local function execute(effect, rows, check)
    local a, key, op = effect.arguments, effect.subject, effect.effect
    local target, name, extra
    local subject = rows[key]
    if not subject then return end
    local uid = ConvertStringTo64Bit(key)
    if op == "x4_set_production_paused" then
        if not subject.module_id or not rows[subject.station_id] or type(a.paused) ~= "boolean"
           or subject.paused == a.paused then return end
        check()
        C.PauseProductionModule(uid, a.paused)
        return {module=key, paused=a.paused}
    elseif op == "x4_set_trade_rule" then
        if not subject.station_id or not rows["r_" .. tostring(a.rule_id)]
           or (a.side ~= "sell" and a.side ~= "buy") then return nil, "x4_rule" end
        for _,stock in pairs(rows) do
            if stock.container_id == key and stock.ware_id == a.ware_id then
                local other = a.side == "buy" and "sell" or "buy"
                local prior = C.GetContainerTradeRuleID(uid, other, a.ware_id)
                local adjacent = {}
                for _, otherstock in pairs(rows) do
                    if otherstock.container_id == key and otherstock.ware_id ~= a.ware_id then
                        adjacent[otherstock.ware_id] = {buy=otherstock.buy_rule, sell=otherstock.sell_rule}
                    end
                end
                check()
                C.SetContainerTradeRule(uid, a.rule_id, a.side, a.ware_id, true)
                return {rule=a, other=other, prior=prior, adjacent=adjacent}
            end
        end
        return nil, "x4_rule"
    end
    if not subject.ship_id then return nil, "stale_target" end
    if not subject.pilot then return nil, "x4_no_pilot" end
    if id(C.GetPlayerOccupiedShipID()) == key then return nil, "x4_occupied" end
    if op == "x4_queue_dock" then
        target, name = a.station_id, "DockAndWait"
        if not rows[target] or not rows[target].station_id or not rows[target].owned then
            return nil, "stale_target"
        end
        local problem = dock_error(uid, target)
        if problem then return nil, problem end
        if subject.dock_selectable == nil then return nil, "x4_dock_unknown" end
    elseif op == "x4_queue_move" then
        target, name = a.sector_id, "MoveToObject"
        local sector = ConvertStringTo64Bit(target)
        if not C.IsComponentClass(sector, "sector") or not C.IsKnownToPlayer(sector) then return end
    elseif op == "x4_assign_commander" then
        target, name = a.commander_id, "AssignCommander"
        local commander = rows[target]
        if not commander or not commander.owned or target == key or
            not ((a.assignment == "trade" and commander.station_id) or
                 (a.assignment == "defence" and commander.ship_id)) then return end
        local node = target
        for i=1,16 do
            if not node then break end
            if node == key or i == 16 then return nil, "x4_chain" end
            node = id(GetCommander(ConvertStringToLuaID(node)))
        end
        if not a.group or a.group < 1 or a.group > 10 or a.group % 1 ~= 0 then return end
        local group = ffi.string(C.GetSubordinateGroupAssignment(ConvertStringTo64Bit(target),a.group))
        if group ~= "" and group ~= a.assignment then return nil, "x4_group" end
        -- x4-mcp assign_subordinate_to_commander; do not promote the order.
        extra = function(ship, idx)
            SetOrderParam(ship, idx, 2, a.assignment, nil)
            SetOrderParam(ship, idx, 3, a.group, nil)
            SetOrderParam(ship, idx, 4, true, nil)
            SetOrderParam(ship, idx, 5, true, nil)
        end
    elseif op == "x4_cancel_pending_order" then
        local queue = orders(key)
        for i, order in ipairs(queue) do
            if order.order_id == a.order_id and order.marvin and order.cancelable
               and id(C.GetOrderID(uid,i)) == a.order_id then
                check()
                if not C.RemoveOrder(uid,i,false,false) then return nil, "x4_cancel_locked" end
                table.remove(queue,i)
                return {cancel=a.order_id, remaining=queue}
            end
        end
        return nil, "x4_cancel_locked"
    elseif op == "x4_queue_transfer" then
        return exchange(effect,rows,check)
    else return end
    local before = orders(key)
    if #before >= 24 then return nil, "x4_order_locked" end
    check()
    local oid, reason = append(key, target, name, extra)
    if oid then return {order_id=oid, before=before, target=target, name=name} end
    return nil, reason
end

local function index_rows(list)
    local rows = {}
    for i, row in ipairs(list) do
        local key = row.offer_id and "q_" .. row.offer_id or row.order_id and "o_" .. row.order_id
            or row.rule_id and "r_" .. tostring(row.rule_id) or row.container_id and "c_" .. i
            or row.module_id or row.ship_id or row.station_id
        assert(key and not rows[key])
        rows[key] = row
    end
    return rows
end

-- Only compare the evidence used by this particular intent. Re-read game-only
-- checks (permission to dock, capacity, group, cycle, etc.) in execute().
local function dependencies(effect, list)
    local op, key, a = effect.effect, effect.subject, effect.arguments
    local rows = index_rows(list)
    local subject = assert(rows[key])
    local function identity(v)
        return {v.schema_id, v.name, v.code, v.owned}
    end
    if op == "x4_set_production_paused" then
        return {identity(rows[subject.station_id]),subject.station_id,subject.name,subject.ordinal,
            subject.paused,subject.state,subject.cause,subject.products}
    end
    local out = {object=identity(subject), pilot=subject.pilot, commander=subject.commander_id,
                 assignment=subject.assignment, orders={}}
    if op == "x4_queue_dock" then
        out.target, out.class = identity(rows[a.station_id]), subject.ship_class
    elseif op == "x4_assign_commander" then
        out.group = subject.subordinate_group
        local commander = rows[a.commander_id]
        out.target, out.parent = identity(commander), commander.commander_id
    elseif op == "x4_set_trade_rule" then
        out.rule = rows["r_" .. tostring(a.rule_id)]
    elseif op == "x4_queue_transfer" then
        out.target = identity(rows[a.from_id == key and a.to_id or a.from_id])
    end
    for _, row in ipairs(list) do
        if row.order_id and row.ship_id == key then
            table.insert(out.orders, row)
        elseif op == "x4_queue_move" and row.sector_id == a.sector_id then
            out.sector = row.sector or true
        elseif op == "x4_set_trade_rule" and row.container_id == key and row.ware_id == a.ware_id then
            out.previous = row[a.side .. "_rule"]
            out.prior = rows["r_" .. tostring(out.previous)]
        elseif op == "x4_queue_transfer" and row.ware_id == a.ware_id then
            if row.container_id == a.from_id or row.container_id == a.to_id then
                out[row.container_id] = {row.quantity, row.reserved, row.volume_m3, row.transport}
            elseif row.exchange and row.ship_id == key and
                row.station_id == (a.from_id == key and a.to_id or a.from_id) and
                row.side == (a.to_id == key and "buy" or "sell") then
                assert(not out.quote)
                out.quote = row
                for _, hold in ipairs(rows[a.to_id].storage or {}) do
                    if hold.transport == row.transport then out.hold=hold end
                end
            end
        end
    end
    return out
end

M.ops.action = function(args, session, deadline)
    local function invalid()
        if active ~= session or not last or not world or world ~= last.world or args.token ~= last.token
            or args.campaign ~= world or not M.state().loaded then return "x4_world" end
        if M.native.ticks() > deadline then return "x4_deadline" end
        if M.state().paused then return "x4_paused" end
    end
    local function rejected(reason)
        last = nil
        return {status="rejected", evidence=reason or "x4_refused"}
    end
    local reason = invalid()
    if reason then return rejected(reason) end
    local current = sample(last.args)
    local ok, match = pcall(function()
        return equal(dependencies(args.effect, last.rows), dependencies(args.effect, current.control))
    end)
    reason = invalid()
    if reason then return rejected(reason) end
    if current.incomplete then return rejected("x4_incomplete") end
    if not ok or not match then return rejected("stale_target") end
    local rows = index_rows(current.control)
    local result, failure = execute(args.effect, rows, function() assert(not invalid()) end)
    if not result then return rejected(failure) end
    last = nil
    result.ship, result.op, result.world = args.effect.subject, args.operation_id, world
    pending = result
    return {status="accepted"}
end

-- Accept a single X4-generated Undock in addition to the new tail.
-- The old queue must still be present, in order, with the same targets.
local function added_order(p, queue)
    local prior, nextold, undock = {}, 1, false
    for _, old in ipairs(p.before) do prior[old.order_id] = true end
    local tail = queue[#queue]
    if not tail or prior[tail.order_id] or tail.enabled == false
       or tail.state == "failed" or tail.state == "disabled" then return end
    if p.quote then
        if (tail.order ~= "TradePerform" and tail.order ~= "Trade")
           or reservations(p.quote,p.ship,p.quantity) ~= 1 then return end
    elseif tail.order_id ~= p.order_id or tail.target ~= p.target or tail.order ~= p.name then
        return
    end
    for i=1,#queue-1 do
        local row, old = queue[i], p.before[nextold]
        if old and row.order_id == old.order_id and row.order == old.order and row.target == old.target then
            nextold = nextold + 1
        elseif row.order == "Undock" and not undock and not prior[row.order_id] then
            undock = true
        else
            return
        end
    end
    if nextold == #p.before + 1 then return tail end
end

M.ops.verify = function(args, session)
    local p = pending
    assert(session == active and p and p.op == args.operation_id and p.world == world and M.state().loaded)
    local function verified(ok, evidence)
        if not ok then return {status="unknown"} end
        pending = nil
        return {status="applied", evidence=evidence}
    end
    local uid = ConvertStringTo64Bit(p.ship)
    if p.module then
        return verified(GetComponentData(uid,"ispausedmanually") == p.paused, p.module)
    end
    if p.rule then
        local a = p.rule
        for ware, sides in pairs(p.adjacent) do
            for side, prior in pairs(sides) do
                if tonumber(C.GetContainerTradeRuleID(uid,side,ware)) ~= prior then
                    return {status="unknown"}
                end
            end
        end
        return verified(tonumber(C.GetContainerTradeRuleID(uid,a.side,a.ware_id)) == a.rule_id and
            C.GetContainerTradeRuleID(uid,p.other,a.ware_id) == p.prior, tostring(a.rule_id))
    end
    local queue = orders(p.ship, true)
    if p.cancel then
        if #queue ~= #p.remaining then return {status="unknown"} end
        for i, row in ipairs(queue) do
            local old = p.remaining[i]
            if row.order_id ~= old.order_id or row.order ~= old.order or row.target ~= old.target then
                return {status="unknown"}
            end
        end
        return verified(true, p.cancel)
    end
    local tail = added_order(p,queue)
    if not tail then return {status="unknown"} end
    issued[p.ship] = issued[p.ship] or {}
    issued[p.ship][tail.order_id] = {name=tail.order, target=tail.target}
    return verified(true, tail.order_id)
end
