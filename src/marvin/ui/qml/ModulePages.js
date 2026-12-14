.pragma library

// Presentation metadata only. Measurements and rows are supplied by the module.
function part(id, kind, title, options) { return Object.assign({id, kind, title}, options || {}); }
function table(id, title, columns, options) { return part(id, "table", title, Object.assign({columns}, options)); }
function kpi(id, title, icon) { return part(id, "kpi", title, {icon}); }
function groups(module, tab) {
const system = [
    [[kpi("cpu", qsTranslate("ModulePages", "Processor"), "cpu"), kpi("gpu", qsTranslate("ModulePages", "Graphics card"), "graphics-card"), kpi("ram", qsTranslate("ModulePages", "Memory"), "memory"), kpi("temperature", qsTranslate("ModulePages", "CPU temperature"), "thermometer")],
     [part("workstation","pairs",qsTranslate("ModulePages", "Workstation"),{labels:[qsTranslate("ModulePages", "Operating system"),qsTranslate("ModulePages", "Processor"),qsTranslate("ModulePages", "Graphics card"),qsTranslate("ModulePages", "Video memory"),qsTranslate("ModulePages", "Memory"),qsTranslate("ModulePages", "Storage")]}),
      part("health","pairs",qsTranslate("ModulePages", "System health"),{labels:[qsTranslate("ModulePages", "Uptime"),qsTranslate("ModulePages", "GPU temperature"),qsTranslate("ModulePages", "Network"),qsTranslate("ModulePages", "Last scan")],callout:true})]],
    [[table("files",qsTranslate("ModulePages", "Files to check"),[qsTranslate("ModulePages", "File / folder"),qsTranslate("ModulePages", "Size"),qsTranslate("ModulePages", "Last modified"),qsTranslate("ModulePages", "Access")])]],
    [[table("processes",qsTranslate("ModulePages", "Processes"),[qsTranslate("ModulePages", "Process"),"CPU",qsTranslate("ModulePages", "Memory", "alternative 1"),qsTranslate("ModulePages", "Category"),""],{search:qsTranslate("ModulePages", "Find process"),subtitle:qsTranslate("ModulePages", "Ending a process can cause loss of unsaved data."),rowAction:qsTranslate("ModulePages", "Finish")})]],
    [[table("startup",qsTranslate("ModulePages", "Start with Windows"),[qsTranslate("ModulePages", "Application"),qsTranslate("ModulePages", "Publisher"),qsTranslate("ModulePages", "Impact"),qsTranslate("ModulePages", "Status"),""],{subtitle:qsTranslate("ModulePages", "Takes effect at next Windows sign-in."),rowAction:qsTranslate("ModulePages", "Disable")})]],
    [[table("services",qsTranslate("ModulePages", "Windows services"),[qsTranslate("ModulePages", "Service"),qsTranslate("ModulePages", "Status"),qsTranslate("ModulePages", "Startup type"),qsTranslate("ModulePages", "Access"),""],{search:qsTranslate("ModulePages", "Find service"),rowAction:qsTranslate("ModulePages", "Stop")})],
     [table("scheduled",qsTranslate("ModulePages", "Task Scheduler"),[qsTranslate("ModulePages", "Task"),qsTranslate("ModulePages", "Schedule"),qsTranslate("ModulePages", "Next run"),qsTranslate("ModulePages", "Status")])]],
    [[table("applications",qsTranslate("ModulePages", "Installed apps"),[qsTranslate("ModulePages", "Application"),qsTranslate("ModulePages", "Publisher"),qsTranslate("ModulePages", "On disk"),qsTranslate("ModulePages", "Installed"),""],{search:qsTranslate("ModulePages", "Find application"),rowAction:qsTranslate("ModulePages", "Delete"),subtitle:qsTranslate("ModulePages", "Uninstall launches the application’s own uninstaller.")})]],
    [[kpi("adapter",qsTranslate("ModulePages", "Connection"),"plugs-connected"),kpi("speed",qsTranslate("ModulePages", "Link speed"),"gauge"),kpi("latency",qsTranslate("ModulePages", "Latency"),"pulse")],
     [table("network",qsTranslate("ModulePages", "Network interfaces"),[qsTranslate("ModulePages", "Adapter"),qsTranslate("ModulePages", "Status"),qsTranslate("ModulePages", "Local address"),qsTranslate("ModulePages", "Type")],{actions:[qsTranslate("ModulePages", "Check network")]})]],
    [[table("events",qsTranslate("ModulePages", "Windows events"),[qsTranslate("ModulePages", "Time"),qsTranslate("ModulePages", "Level"),qsTranslate("ModulePages", "Source"),qsTranslate("ModulePages", "Message")],{search:qsTranslate("ModulePages", "Find event"),filters:[qsTranslate("ModulePages", "All levels"),qsTranslate("ModulePages", "Errors"),qsTranslate("ModulePages", "Warnings"),qsTranslate("ModulePages", "Information")]})]]
];
const edgpt = [
    [[part("location","hero",qsTranslate("ModulePages", "Location"),{icon:"planet"})],
     [kpi("ship",qsTranslate("ModulePages", "Ship"),"rocket-launch"),kpi("credits",qsTranslate("ModulePages", "Credits"),"coins"),kpi("fuel",qsTranslate("ModulePages", "Fuel"),"gas-pump"),kpi("missionsCount",qsTranslate("ModulePages", "Missions"),"flag")],
     [part("lastSession","pairs",qsTranslate("ModulePages", "Last session"),{stats:[qsTranslate("ModulePages", "Time in game"),qsTranslate("ModulePages", "Credit change"),qsTranslate("ModulePages", "Jumps")],labels:[qsTranslate("ModulePages", "Start"),qsTranslate("ModulePages", "Last observation")]}),
      part("condition","vitals",qsTranslate("ModulePages", "Ship status"),{labels:[qsTranslate("ModulePages", "Hull"),qsTranslate("ModulePages", "Shields"),qsTranslate("ModulePages", "Fuel"),qsTranslate("ModulePages", "Cargo")]})]],
    [[table("fleet",qsTranslate("ModulePages", "Fleet"),[qsTranslate("ModulePages", "Ship"),qsTranslate("ModulePages", "Location"),qsTranslate("ModulePages", "Status", "alternative 1")]),table("cargo",qsTranslate("ModulePages", "Cargo"),[qsTranslate("ModulePages", "Commodity"),qsTranslate("ModulePages", "Quantity"),qsTranslate("ModulePages", "Type")])]],
    [[table("materials",qsTranslate("ModulePages", "Materials"),[qsTranslate("ModulePages", "Material"),qsTranslate("ModulePages", "Category"),qsTranslate("ModulePages", "Stock")],{search:qsTranslate("ModulePages", "Find material"),filters:[qsTranslate("ModulePages", "All"),qsTranslate("ModulePages", "Raw"),qsTranslate("ModulePages", "Manufactured"),qsTranslate("ModulePages", "Encoded")],subtitle:qsTranslate("ModulePages", "Commander storage · latest materials Journal")})]],
    [],
    [[kpi("timePlayed",qsTranslate("ModulePages", "Time in game"),"timer"),kpi("playtime",qsTranslate("ModulePages", "Sessions"),"clock-counter-clockwise"),kpi("balance",qsTranslate("ModulePages", "Credit change"),"coins")],
     [kpi("visited",qsTranslate("ModulePages", "Jumps", "alternative 1"),"planet"),kpi("distance",qsTranslate("ModulePages", "Hyperspace"),"rocket-launch")]],
    [],
    []
];
return (module === "system" ? system : edgpt)[tab] || []; }

function measurement(key, h, module, disks, drive, state) {
    const size = v => v == null ? "—" : (v / 1073741824).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"),"f",1) + qsTranslate("ModulePages", " GB");
    const temp = v => v == null ? "—" : Math.round(v) + " °C";
    const fields = values => values.map(text => ({text}));
    switch (key) {
    case "cpu":
    case "gpu": return {value: h[key] == null ? "—" : Math.round(h[key]) + " %", detail: h[key + "Name"]};
    case "ram": return {value:size(h.ramUsed), detail:qsTranslate("ModulePages", "Total ") + size(h.ramTotal)};
    case "temperature": return {value:temp(h.cpuTemp), detail:h.cpuTemp == null ? qsTranslate("ModulePages", "No sensor reading") : qsTranslate("ModulePages", "Sensor available")};
    case "workstation": return {badge:qsTranslate("ModulePages", "Local profile"), fields:fields([h.osName, h.cpuName, h.gpuName, size(h.vramTotal), size(h.ramTotal), disks.map(d => d.path).join(", ")])};
    case "health": return {fields:fields([h.uptime,temp(h.gpuTemp),"—","—"]), callout:state.helper?.message};
    case "disks": return {cards:disks.map(d => {
        const mount = d.path.replace(/\\$/, "");
        return Object.assign({}, d, {
            title: d.label ? d.label + " (" + mount + ")" : mount,
            detail: [d.type, d.system ? qsTranslate("ModulePages", "system") : ""].filter(Boolean).join(" · ")
        });
    })};
    default: return {};
    }
}
