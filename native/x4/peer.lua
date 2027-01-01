-- Lua 5.1 synthetic X4 surface. Exercise shipped scripts, never a game install.
local C, events, scripts, output, input = {}, {}, {}, {}, {}
local ship, station, module = "18446744073709551614", "2", "11"
local ms, connected, paused, production, rule, transfer = 1000, false, false, false, 1, false
local amount = 6
local queue = {{id="99", orderdef="MoveWait", state="started"}}
local function same(a) return a end
local function zero() return 0 end
local function yes() return true end
local function noop() end
local function id() return 1 end
ConvertStringTo64Bit, ConvertStringToLuaID = same, same
GetPlayerMoney = function() return 500 end
GetCommander = noop
IsDockingPossible, CanTradeWith = yes, yes
Helper = {traderuleOptions={{id=1,text="Все"},{id=2,text="Свои"}}}
function GetComponentData(key, ...)
    local data = {assignedpilot="20", sectorid="5", isplayerowned=key~="98", name="Модуль",
        classid="ship_m", primarypurpose="trade", isfleetlead=key==ship, ispausedmanually=production, isfunctional=true}
    local result = {}
    for i=1,select("#",...) do result[i] = data[select(i,...)] end
    return unpack(result, 1, select("#",...))
end
function GetProductionModules() return {module} end
function GetProductionModuleData() return {state="waitingforresources",blueprintware="research",products={}} end
function GetLibraryEntry() return {products={}} end
GetMacroData = noop
function GetWareData(_, field)
    if field == "resources" then return {{ware="ore",amount=12}} end
    return "solid", 2
end
function C.GetAmountOfWareAvailable() return 3 end
function C.GetAllFactionShips(buf) buf[0]=ship; return 1 end
function GetFreeCargoAfterTradeOrders() return 10 end
function GetWareExchangeTradeList() return {[77]={ware="ore", id="77",amount=6,isselloffer=true}} end
function GetOrderParams(_,i) return {{value=queue[i].target}} end
function SetOrderParam(_,i,n,_,target) if n==1 then queue[i].target=target end end
function AddTradeToShipQueue()
    C.CreateOrder(ship,"TradePerform")
    table.insert(queue,1,{id="444",orderdef="Undock",state="started",enabled=true})
    transfer=true
end
C.GetCurrentGameTime = zero
C.GetPlayerID, C.GetNumAllFactionShips, C.GetNumAllFactionStations = id, id, id
C.GetNumCargoTransportTypes, C.GetCargoTransportTypes, C.GetPlayerOccupiedShipID = zero, zero, zero
C.GetNumCargo = id
function C.GetCargo(buf,_,key) buf[0]={ware="ore",amount=key==station and amount or 0}; return 1 end
function C.GetNumContainerWareReservations2(key) return transfer and key==station and 1 or 0 end
function C.GetContainerWareReservations2(buf,n)
    buf[0]={ware="ore", amount=2, reserverid=ship, tradedealid="72", isbuyreservation=false}
    return n
end
function C.GetContainerTradeRuleID(_,side) return side=="sell" and rule or 0 end
function C.SetContainerTradeRule(_,value) rule=value end
function C.PauseProductionModule(_,value) production=value end
function C.IsGamePaused() return paused end
function C.GetSubordinateGroupAssignment() return "" end
function C.GetOrders3(buf,n) for i=1,n do buf[i-1]=queue[i] end; return n end
function C.GetNumOrders(uid) return uid=="77" and 0 or #queue end
function C.GetOrderQueueCurrentIdx() return 1 end
function C.GetOrderID(_,i) return queue[i].id end
function C.CreateOrder(_,name)
    table.insert(queue,{id=tostring(100+#queue), orderdef=name,state="setup"})
    return #queue
end
function C.RemoveOrder(_,i,_,test) if not test then table.remove(queue,i) end; return true end
C.IsComponentClass, C.IsKnownToPlayer, C.IsOrderSelectableFor, C.EnableOrder = yes, yes, yes, noop
package.loaded.ffi = {C=C, cdef=noop, new=function() return {} end, string=same}
function RegisterEvent(name,fn) events[name]=fn end
function SetScript(name,fn) scripts[name]=fn end
function AddUITriggeredEvent() events.MarvinX4World(nil,"m123_456") end
DebugError=print
MarvinX4Pair="fixture"
dofile("mod/ui/json.lua")
if arg[1] == "native" then
    C.EnableOrder=function()
        table.insert(queue,1,{id="36918",orderdef="Undock",state="started",enabled=true})
        return true
    end
    dofile("mod/ui/transport.lua")
    dofile("mod/ui/game.lua")
    local m=assert(package.loadlib("MarvinX4.dll","luaopen_marvin_x4"))()
    local start=m.ticks()
    repeat
        scripts.onUpdate()
        local t=m.ticks()
        repeat until m.ticks()-t>=12
    until m.ticks()-start>=2800
    m.close()
    assert(#queue==3 and queue[1].id=="36918" and queue[2].id=="99" and queue[3].target==station)
    return
end
local json = MarvinX4Json
package.loadlib=function()
    return function() return {
        _VERSION="marvin-x4-1",ticks=function() return ms end, update=noop,
        state=function() return connected and "connected" or "disconnected" end,
        open=function() connected=true; return true end,close=function() connected=false;input={} end,
        send=function(s) local row=assert(json.decode(s)); if row.t=="resp" then output[row.seq]=row end; return true end,
        recv=function() return table.remove(input,1) end
    } end
end
dofile("mod/ui/transport.lua")
dofile("mod/ui/game.lua")
local seq=0
local function request(op,args,delay)
    seq=seq+1
    table.insert(input,json.encode({t="req",pair="fixture",v=1,session="s",seq=seq,
                    op=op, args=args or {},until_ms=ms+1900}))
    ms=ms+(delay or 16)
    scripts.onUpdate()
    return output[seq]
end
scripts.onUpdate()
assert(request("ping").ok)
assert(not request("eval").ok)
local function sample()
    local result=request("sample",{ships={ship},stations={station},token="t"})
    assert(result.ok and not result.data.incomplete)
    assert(result.data.fleet[1].ship_id==ship)
end
local page=request("sample",{ships={ship},stations={station},token="t",directory={kind="ships",start=0}})
assert(page.data.directory.items[1].key==ship)
local listed = page.data.directory.items[1]
assert(listed.lead and listed.ship_class=="ship_m" and listed.purpose=="trade")
local extra = request("sample",{ships={ship},stations={station},token="t",world="m123_456",inspect="control",
    target={addressed=true, ships={"77"}, stations={station}}})
assert(extra.ok and extra.data.targeted and extra.data.fleet[1].ship_id==ship)
assert(extra.data.details[1].ship_id=="77" and extra.data.details[1].docking[1].possible)
assert(extra.data.details[1].ship_class=="ship_m" and extra.data.details[1].purpose=="trade")
local isolated = request("sample",{ships={ship},stations={station},token="t",world="m123_456",inspect="fleet",
    read={addressed=true,ships={"77"}}})
assert(isolated.data.details[1].ship_id=="77" and not isolated.data.details[1].docking)
assert(isolated.data.control[1].ship_id==ship and not isolated.data.targeted)
local denied = request("sample",{ships={ship},stations={station},token="t",world="m123_456",inspect="control",
    target={addressed=true,ships={"98"}}})
assert(denied.ok and not denied.data.targeted and not denied.data.details)
local ingredient=page.data.stations[3].inputs[1]
assert(ingredient.quantity==12 and ingredient.available==3 and ingredient.shortfall==9)
-- Off-screen factories, a broken optional recipe and an HQ research module
-- which is not listed by GetProductionModules.
do
    local saved = {GetProductionModules,GetProductionModuleData,GetLibraryEntry,GetMacroData,
                   GetWareData,C.GetAmountOfWareAvailable,C.GetNumOrders}
    function C.GetNumResearchModules(uid) return uid == station and 1 or 0 end
    function C.GetResearchModules(buf) buf[0]="51"; return 1 end
    function GetProductionModules(uid)
        if uid == "30" then return {"40","41","42","43","44"} end
        if uid == "31" then error("temporarily unavailable") end
        return {}
    end
    function GetProductionModuleData(uid)
        if uid=="41" then error("in construction") end
        return {state="waitingforresources",products={{ware="metal"}},blueprintware=uid=="51" and "tech" or nil}
    end
    function GetMacroData() return "types" end
    function GetLibraryEntry() return {products={{ware="metal",amount=6,cycle=8,resources={{ware="ore",amount=9}}}}} end
    function GetWareData(ware,field)
        if ware == "tech" then return {{ware="chips",amount=15},{ware="energy",amount=4}},{} end
        return saved[5](ware,field)
    end
    function C.GetAmountOfWareAvailable(ware,uid)
        if ware=="chips" then assert(uid=="51"); return 0 end
        if ware=="energy" then error("unknown") end
        return 3
    end
    local function site(key,offset)
        local result = request("sample",{ships={ship},stations={station},token="t",world="m123_456",
            inspect="stations",read={addressed=true,stations={key},module_offset=offset}})
        assert(result.ok and result.data.details[1].station_id==key)
        return result.data
    end
    local factory=site("30")
    assert(factory.details[3].inputs[1].shortfall==6 and factory.issues[1]=="production")
    assert(factory.issues[2]=="more_modules" and site("30",4).details[3].module_id=="44")
    assert(site("31").issues[1]=="production")
    local hq=site(station)
    assert(hq.details[3].module_id=="51" and hq.details[3].inputs[1].shortfall==15)
    assert(hq.issues[1]=="availability" and not hq.details[3].inputs[2].shortfall)
    function C.GetNumOrders(uid) return uid=="77" and 30 or 0 end
    local partial=request("sample",{ships={ship},stations={station},token="t",world="m123_456",
        inspect="fleet",read={addressed=true,ships={"77"}}})
    assert(partial.data.details[1].ship_id=="77" and partial.data.issues[1]=="orders")
    local blocked=request("sample",{ships={ship},stations={station},token="t",world="m123_456",
        inspect="control",target={addressed=true,ships={"77"}}})
    assert(not blocked.data.targeted and not blocked.data.details)
    GetProductionModules,GetProductionModuleData,GetLibraryEntry,GetMacroData,
        GetWareData,C.GetAmountOfWareAvailable,C.GetNumOrders=unpack(saved)
    C.GetNumResearchModules=zero
end
-- acceptance.1164 observations: hull 13/15, no managers or ordinary stock,
-- budget 175666. Class, IDs, plan, reservations and blockers are test inputs.
do
    local saved = {GetComponentData,C.IsComponentClass,C.GetNumCargo,C.GetCargo,
        C.GetNumContainerWareReservations2,C.GetContainerWareReservations2,GetProductionModules}
    local sites = {
        ["60"]={idcode="TOS-444",hullpercent=13,realclassid=17,buildstorage="70",buildingprocessor="80"},
        ["61"]={idcode="BZY-999",hullpercent=15,buildstorage="71"},
        ["62"]={idcode="Empty",realclassid=17},
        ["63"]={idcode="Invalid",realclassid=17,buildstorage="72"},
        ["64"]={idcode="Wreck",realclassid=17,iswreck=true},
        ["65"]={idcode="Foreign",realclassid=17,isplayerowned=false},
        ["66"]={idcode="Ordinary",buildstorage="71"},
        ["70"]={allresources={"hullparts"},wantedmoney=200000},
        ["71"]={allresources={"claytronics"},money=175666},
        ["72"]={isplayerowned=false},
        ["80"]={ismissingresources=true}
    }
    function GetComponentData(uid,...)
        local d = sites[uid]
        if not d then return saved[1](uid,...) end
        local result = {}
        for i=1,select("#",...) do
            local field=select(i,...)
            if field=="isplayerowned" then result[i]=d.isplayerowned~=false
            elseif field=="name" then result[i]="Factory"
            else result[i]=d[field] end
        end
        return unpack(result,1,select("#",...))
    end
    function Helper.isComponentClass(class,wanted) return class==17 and wanted=="station" end
    function C.IsComponentClass(uid,class)
        if not sites[uid] then return saved[2](uid,class) end
        if class=="buildstorage" then return uid=="70" or uid=="71" or uid=="72" end
        return uid=="66" and (class=="station" or class=="container")
    end
    function C.GetAllFactionStations(buf) buf[0]="61"; return 1 end
    function GetAccountData(uid) if uid=="70" then return 175666 end end
    function C.GetCurrentBuildProgress(uid) return uid=="60" and 42.5 or -1 end
    C.GetNumStationModules=zero
    C.GetNumPlannedStationModules=id
    function C.DoesConstructionSequenceRequireBuilder(uid) return uid=="61" end
    C.IsBuildWaitingForSecondaryComponentResources=function() return false end
    C.GetNumAssignedConstructionVessels=zero
    function C.PrepareBuildSequenceResources2(map,uid,planned)
        assert(map==0 and planned)
        return uid=="60" and 1 or 0
    end
    function C.GetBuildSequenceResources(buf) buf[0]={ware="hullparts",amount=12}; return 1 end
    function C.GetNumCargo(uid,kind)
        if not sites[uid] then return saved[3](uid,kind) end
        if uid=="66" then return 0 end
        assert(kind=="stationbuilding")
        return uid=="70" and 1 or 0
    end
    function C.GetCargo(buf,n,uid,kind)
        if not sites[uid] then return saved[4](buf,n,uid,kind) end
        assert(uid=="70" and n==1 and kind=="stationbuilding")
        buf[0]={ware="hullparts",amount=4}
        return 1
    end
    function C.GetNumContainerWareReservations2(uid)
        if not sites[uid] then return saved[5](uid) end
        return uid=="70" and 2 or 0
    end
    function C.GetContainerWareReservations2(buf,n,uid)
        if not sites[uid] then return saved[6](buf,n,uid) end
        assert(uid=="70" and n==2)
        buf[0]={ware="hullparts",amount=3,isbuyreservation=false}
        buf[1]={ware="hullparts",amount=1,isbuyreservation=true}
        return 2
    end
    function GetProductionModules(uid)
        if uid=="66" then return nil end
        return saved[7](uid)
    end
    local function inspect(key,stream,trader)
        local args={ships={ship},stations={station},token="t",world="m123_456",inspect=stream}
        args[stream=="control" and "target" or "read"]={addressed=true,stations={key},ships=trader and {ship}}
        local result=request("sample",args)
        assert(result.ok and result.data.stations[1].station_id==station and not result.data.stations[1].construction)
        return result.data
    end
    local auto=request("sample",{ships={ship},token="t",world="m123_456"}).data
    assert(not auto.incomplete and auto.stations[1].station_id=="61" and not auto.construction)
    assert(#auto.control[1].docking==0)
    for _,row in ipairs(auto.control) do assert(row.station_id~="61") end
    for _,key in ipairs({"60","61"}) do
        local data=inspect(key,"stations")
        assert(data.details and data.details[1].code==sites[key].idcode,sites[key].idcode.." missing")
        local build=data.construction
        assert(build.has_manager==false and build.hull_percent==sites[key].hullpercent)
        assert(build.storage_id==sites[key].buildstorage and build.budget_credits==175666)
        local m=build.materials[1]
        if key=="60" then
            assert(build.current_progress_percent==42.5 and build.blockers[1]=="resources" and #build.blockers==1)
            assert(build.estimated_credits==200000 and m.ware_id=="hullparts" and m.required==12)
            assert(m.stored==4 and m.shortfall==8 and m.incoming==3 and m.outgoing==1)
        else
            assert(not build.current_progress_percent and build.blockers[1]=="no_builder")
            assert(m.ware_id=="claytronics" and m.stored==0 and not m.required and not m.shortfall)
        end
        local control=inspect(key,"control")
        assert(not control.targeted and #control.details==1 and control.details[1].station_id==key)
        assert(control.issues[#control.issues]=="read_only" and not control.construction)
        assert(not inspect(key,"control",true).details)
    end
    for _,key in ipairs({"62","63"}) do
        local b=inspect(key,"stations").construction
        assert(not b.storage_id and not b.budget_credits and #b.blockers==0)
    end
    for _,key in ipairs({"64","65","70"}) do assert(not inspect(key,"stations").details) end
    assert(inspect("66","stations").construction.storage_id=="71")
    local control=inspect("66","control")
    assert(control.targeted and not control.construction)
    C.GetCargo=function(buf,n,key)
        if key=="70" then return 0 end
        return saved[4](buf,n,key)
    end
    local partial=inspect("60","stations").construction.materials[1]
    assert(partial.required==12 and not partial.stored and not partial.shortfall)
    GetComponentData,C.IsComponentClass,C.GetNumCargo,C.GetCargo,C.GetNumContainerWareReservations2,
        C.GetContainerWareReservations2,GetProductionModules=unpack(saved)
end
local evidence
local function run(key,action,args,delay,before,after)
    local actionargs={token="t",campaign="m123_456", operation_id="op",
        effect={effect="x4_"..action,subject=key,arguments=args}}
    sample()
    if before then before() end
    local response=request("action",actionargs,delay)
    if not response then return "closed" end
    assert(response.ok,action)
    if response.data.status=="accepted" then
        if after then after() end
        local verify = request("verify",{operation_id="op"})
        assert(verify.ok,action)
        evidence = verify.data.evidence
        return verify.data.status
    end
    evidence = response.data.evidence
    return response.data.status
end
local dock = {station_id=station}
assert(page.data.control[1].docking[1].possible and not page.data.fleet[1].docking)
assert(run(ship,"queue_dock",dock,nil,function() IsDockingPossible=function() return false end end)=="rejected")
assert(evidence=="x4_dock_blocked" and #queue==1)
IsDockingPossible=function() error("unknown") end
assert(run(ship,"queue_dock",dock)=="rejected" and evidence=="x4_dock_unknown")
IsDockingPossible=yes
C.IsOrderSelectableFor=function() return false end
assert(run(ship,"queue_dock",dock)=="rejected" and evidence=="x4_order_locked")
C.IsOrderSelectableFor=yes
C.GetPlayerOccupiedShipID=function() return ship end
-- This test has no nearby radar data.
GetContainedStations=function() return {} end
C.GetContextByClass=zero
assert(run(ship,"queue_dock",dock)=="rejected" and evidence=="x4_occupied")
C.GetPlayerOccupiedShipID=zero
assert(run(ship,"cancel_pending_order",{order_id="99"})=="rejected" and evidence=="x4_cancel_locked")
assert(#queue==1 and queue[1].id=="99")
local group=C.GetSubordinateGroupAssignment
C.GetSubordinateGroupAssignment=function() return "defence" end
local assign={commander_id=station,assignment="trade",group=1}
assert(run(ship,"assign_commander",assign)=="rejected" and evidence=="x4_group")
C.GetSubordinateGroupAssignment=group
GetCommander=function(n) if n==station then return ship end end
assert(run(ship,"assign_commander",assign)=="rejected" and evidence=="x4_chain")
GetCommander=noop
assert(run(ship,"queue_dock",dock)=="applied" and queue[1].id=="99" and queue[2].target==station)
assert(run(ship,"cancel_pending_order",{order_id="101"})=="applied" and #queue==1)
assert(run(ship,"queue_move",{sector_id="5"})=="applied")
assert(run(ship,"assign_commander",{commander_id=station,assignment="trade",group=1})=="applied")
assert(run(module,"set_production_paused",{paused=true},nil,function() production=true end)=="rejected")
production=false
assert(run(module,"set_production_paused",{paused=true},nil,function()
    amount=7
    queue[1].state="started_elsewhere"
end)=="applied" and production)
queue[1].state="started"
amount=6
assert(run(module,"set_production_paused",{paused=false})=="applied" and not production)
-- Verify the opposite side and a second observed ware after changing a rule.
local cargo = C.GetCargo
local getrule = C.GetContainerTradeRuleID
C.GetNumCargo=function() return 2 end
C.GetCargo=function(buf,n,key)
    cargo(buf,n,key)
    buf[1]={ware="silicon",amount=5}
    return 2
end
local adjacent=-1
C.GetContainerTradeRuleID=function(uid,side,ware)
    if ware=="silicon" then return adjacent end
    return getrule(uid,side)
end
assert(run(station,"set_trade_rule",{ware_id="ore",side="sell",rule_id=2})=="applied" and rule==2)
assert(run(station,"set_trade_rule",{ware_id="ore",side="sell",rule_id=1},nil,nil,
           function() adjacent=2 end)=="unknown")
C.GetNumCargo,C.GetCargo,C.GetContainerTradeRuleID=id,cargo,getrule
assert(run(ship,"queue_transfer",{from_id=station,to_id=ship,ware_id="ore",quantity=2})=="applied")
assert(evidence==queue[#queue].id and evidence~="444")
assert(run(ship,"queue_transfer",{from_id=station,to_id=ship,ware_id="ore",quantity=2})=="rejected")
-- A second ship as defence commander, without promoting the new order.
queue = {}
local defence = {token="d",campaign="m123_456", operation_id="def",
    effect={effect="x4_assign_commander",subject=ship,arguments={commander_id="77",assignment="defence",group=2}}}
local pair=request("sample",{ships={ship,"77"},stations={station},token="d"})
assert(pair.ok and request("action",defence).data.status=="accepted")
assert(request("verify",{operation_id="def"}).data.status=="applied" and queue[1].target=="77")

-- 1108: X4 can insert Undock inside EnableOrder or before the next frame.
local function insert_undock()
    table.insert(queue,1,{id="36918",orderdef="Undock",state="started",enabled=true})
end
local function readqueue()
    return request("sample",{ships={ship},stations={station},token="t"}).data.fleet
end
local writes = 0
C.CreateOrder=function(_,name)
    writes=writes+1
    table.insert(queue,{id="36916",orderdef=name,state="setup",enabled=true})
    return #queue
end
for _,early in ipairs({true,false}) do
    queue={}
    C.EnableOrder=function() if early then insert_undock() end; return true end
    writes=0
    assert(run(ship,"queue_dock",dock,nil,nil,function() if not early then insert_undock() end end)=="applied")
    assert(writes==1 and evidence=="36916")
    local f=readqueue()
    assert(f[2].order=="Undock" and not f[2].marvin and not f[2].cancelable)
    assert(f[3].order=="DockAndWait" and f[3].marvin and f[3].cancelable and f[3].target==station)
    C.GetOrderQueueCurrentIdx=function() error("unknown") end
    assert(not readqueue()[3].cancelable)
    C.GetOrderQueueCurrentIdx=function() return 2 end
    assert(not readqueue()[3].cancelable)
    assert(run(ship,"cancel_pending_order",{order_id="36916"})=="rejected" and #queue==2)
    C.GetOrderQueueCurrentIdx=function() return 1 end
    assert(run(ship,"cancel_pending_order",{order_id="36916"})=="applied")
    assert(#queue==1 and queue[1].id=="36918")
end
C.EnableOrder=yes
for _,change in ipairs({
    function() queue[2].id="36917" end,
    function() queue[2].target="888" end,
    function() queue[2].state="failed" end,
    function() queue[2].enabled=false end,
    function() queue[2].orderdef="Wait" end,
    function() queue[1].target="888" end,
    function() queue[1].id="321" end,
    function() table.insert(queue,1,{id="42",orderdef="Wait",state="started"}) end,
    function() insert_undock(); table.insert(queue,1,{id="42",orderdef="Undock",state="started"}) end
}) do
    queue={{id="99", orderdef="MoveWait", state="started"}}
    assert(run(ship,"queue_dock",dock,nil,nil,change)=="unknown")
    for _,row in ipairs(readqueue()) do assert(not row.marvin) end
end
queue={{id="99", orderdef="MoveWait", state="started"}}
assert(run(ship,"queue_dock",dock,nil,nil,insert_undock)=="applied")
assert(readqueue()[4].marvin)
queue[3].target="900"
assert(not readqueue()[4].marvin)
queue[3].target=station
assert(not readqueue()[4].marvin)
local n=#queue
paused=true
assert(run(ship,"queue_dock",dock)=="rejected" and evidence=="x4_paused")
paused=false
assert(run(ship,"queue_dock",dock,1950)=="rejected" and evidence=="x4_deadline")
assert(run(ship,"queue_dock",dock,6000)=="closed")
scripts.onUpdate()
assert(#queue==n)
print("Synthetic queue, Undock, provenance, assignment, rules, production, transfer, pause and focus OK")
