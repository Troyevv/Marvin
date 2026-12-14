import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: page
    required property var inspection
    readonly property string category: inspection.category
    readonly property var snapshot: inspection.result.snapshot || ({})
    readonly property var rows: inspection.result.items || []
    readonly property var sources: inspection.result.failed_attempt?.sources || snapshot.sources || []
    readonly property var h: panel.hardware
    readonly property var labels: ({physical:qsTranslate("SystemObservations", "Physical drives"), reliability:qsTranslate("SystemObservations", "Reliability metrics"), volumes:qsTranslate("SystemObservations", "Logical partitions"),
        lhm:qsTranslate("SystemObservations", "Marvin sensors · LibreHardwareMonitorLib"), nvtemp:qsTranslate("SystemObservations", "NVIDIA sensor"), iphelper:qsTranslate("SystemObservations", "Windows connection table"), adapter:qsTranslate("SystemObservations", "Network adapters"),
        board:qsTranslate("SystemObservations", "Motherboard"),bios:"BIOS",dimm:qsTranslate("SystemObservations", "Memory modules"),monitor:qsTranslate("SystemObservations", "Active monitors"),pnp:qsTranslate("SystemObservations", "PnP devices"),
        os:"Windows",computer:qsTranslate("SystemObservations", "System"),processor:qsTranslate("SystemObservations", "Processor"),display:qsTranslate("SystemObservations", "Display adapters"),dxgi:qsTranslate("SystemObservations", "Video memory"),service:qsTranslate("SystemObservations", "Services"),
        scheduled:qsTranslate("SystemObservations", "Scheduler"),event:qsTranslate("SystemObservations", "System log"),startup:qsTranslate("SystemObservations", "Startup"),ping:qsTranslate("SystemObservations", "Connectivity test"),tcp:"TCP",udp:"UDP"})
    readonly property var states: ({up:qsTranslate("SystemObservations", "Connected"),down:qsTranslate("SystemObservations", "Disabled"),disconnected:qsTranslate("SystemObservations", "Disabled"),notpresent:qsTranslate("SystemObservations", "Missing"),disabled:qsTranslate("SystemObservations", "Off"),
        dormant:qsTranslate("SystemObservations", "Waiting"),lowerlayerdown:qsTranslate("SystemObservations", "Offline"),unknown:qsTranslate("SystemObservations", "Unknown"),running:qsTranslate("SystemObservations", "Running"),stopped:qsTranslate("SystemObservations", "Stopped"),paused:qsTranslate("SystemObservations", "Paused"),
        startpending:qsTranslate("SystemObservations", "Starting"),stoppending:qsTranslate("SystemObservations", "Stopping"),ready:qsTranslate("SystemObservations", "Done"),queued:qsTranslate("SystemObservations", "Queued"),auto:qsTranslate("SystemObservations", "Automatic"),manual:qsTranslate("SystemObservations", "Manual"),
        success:qsTranslate("SystemObservations", "Responding"),timedout:qsTranslate("SystemObservations", "Timed out"),destinationhostunreachable:qsTranslate("SystemObservations", "Host unreachable"),established:qsTranslate("SystemObservations", "Installed"),
        listen:qsTranslate("SystemObservations", "Waiting"),listening:qsTranslate("SystemObservations", "Waiting"),bound:qsTranslate("SystemObservations", "Bound"),timewait:qsTranslate("SystemObservations", "Waiting to close"),closewait:qsTranslate("SystemObservations", "Closing"),
        synsent:qsTranslate("SystemObservations", "Request sent"),synrecv:qsTranslate("SystemObservations", "Request received"),synreceived:qsTranslate("SystemObservations", "Request received"),finwait1:qsTranslate("SystemObservations", "End"),finwait2:qsTranslate("SystemObservations", "End"),
        closing:qsTranslate("SystemObservations", "Closing"),closed:qsTranslate("SystemObservations", "Closed"),lastack:qsTranslate("SystemObservations", "Close acknowledgement"),deletetcb:qsTranslate("SystemObservations", "Complete")})
    function status(s) { return states[String(s||"").toLowerCase().replace(/[_ ]/g,"")] || (s ? qsTranslate("SystemObservations", "Other status") : "") }
    function metric(r, name) { return r?.metrics?.find(m => m.name === name)?.value ?? null }
    function rate(v) { return v == null ? "—" : (v / 1048576).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 2) + qsTranslate("SystemObservations", " MiB/s") }
    function group(r) {
        let path = String(r.sensor_group || r.name || "").toLowerCase()
        if (/cpu|amdzen|intelcpu|amdcpu/.test(path)) return qsTranslate("SystemObservations", "Processor")
        if (/gpu|nvidia|radeon/.test(path) || r.source==="nvtemp") return qsTranslate("SystemObservations", "Graphics card")
        if (/nvme|hdd|ssd/.test(path)) return qsTranslate("SystemObservations", "Drive")
        return qsTranslate("SystemObservations", "Motherboard and peripherals")
    }
    function sensorReason() {
        let reason = sources.find(s=>s.source==="lhm")?.issues?.[0] || cpu.cpuTempReason
        if (reason==="component_missing") return qsTranslate("SystemObservations", "Install the Marvin component for CPU and motherboard sensors.")
        if (reason==="driver_unavailable") return qsTranslate("SystemObservations", "PawnIO driver unavailable. Check driver status, version and image.")
        if (reason==="component_incompatible") return qsTranslate("SystemObservations", "Sensor component version incompatible with Marvin.")
        if (reason==="stale") return qsTranslate("SystemObservations", "CPU reading expired. Waiting for a new measurement.")
        if (reason==="access_denied") return qsTranslate("SystemObservations", "Windows denied hardware sensor access.")
        if (reason==="no_sensor") return qsTranslate("SystemObservations", "This hardware provided no CPU temperature reading.")
        return reason ? qsTranslate("SystemObservations", "CPU temperature unavailable. See diagnostics for details.") : qsTranslate("SystemObservations", "Waiting for CPU temperature.")
    }
    function startupOrigin(location) {
        const s = String(location||"").toLowerCase()
        if (s.startsWith("hklm") || s.includes("common startup")) return qsTranslate("SystemObservations", "All users")
        if (s.startsWith("hkcu") || s.startsWith("hku") || s.includes("startup")) return qsTranslate("SystemObservations", "Windows user")
        return qsTranslate("SystemObservations", "At Windows sign-in")
    }
    function role(r) { return ({system:"Windows",user:qsTranslate("SystemObservations", "User"),recovery:qsTranslate("SystemObservations", "Recovery"),service:qsTranslate("SystemObservations", "Reserved")})[r.volume_role] || qsTranslate("SystemObservations", "Unknown purpose") }
    function inkRole(r) { return ({system:Theme.blue,user:Theme.green,recovery:Theme.amber})[r.volume_role] || Theme.muted }
    function endpoint(addr,port) { return addr ? (addr.includes(":") ? "["+addr+"]" : addr) + (port==null?"":":"+port) : "—" }
    readonly property var saved: inspection.result.cpuReading || ({})
    readonly property var cpu: inspection.result.failed_attempt ? ({}) :
        saved.cpuTempMeasuredAt > (h.cpuTempMeasuredAt || 0) && !inspection.result.stale
            && (!inspection.result.monitoring || !h.measuredAt || h.measuredAt - saved.cpuTempMeasuredAt < 45) ? saved : h
    readonly property var cpuTemp: cpu.cpuTemp
    readonly property var gpuSensor: inspection.result.gpuReading || ({})
    readonly property var gpuTemp: h.gpuTemp ?? gpuSensor.gpuTemp
    function temperature(value) {
        return value == null ? "—" : Number(value.toFixed(2)).toLocaleString(Qt.locale(Qt.uiLanguage || "ru_RU"), "f", 2) + " °C"
    }
    function sensorLabel(label, time) {
        return label + (time ? " · " + Theme.observationTime(time) : "")
    }
    readonly property bool disk: category==="storage"
    readonly property var devices: rows.filter(r=>r.source==="physical")
    readonly property var volumes: rows.filter(r=>r.kind==="volume")
    readonly property bool thermal: category==="temperatures"
    objectName: "observations-"+category
    spacing: 10

    GridLayout {
        visible: page.thermal || page.category==="adapters" || page.category==="resources"
        Layout.fillWidth: true; columns: width < 450 ? 1 : 2; uniformCellWidths: true
        Repeater {
            model: !parent.visible ? [] : page.thermal ? [
                [page.sensorLabel(page.cpu.cpuTempSensor ? "CPU · "+page.cpu.cpuTempSensor : qsTranslate("SystemObservations", "CPU temperature"), page.cpu.cpuTempMeasuredAt*1000),page.temperature(page.cpuTemp),"cpu"],
                [page.sensorLabel(qsTranslate("SystemObservations", "GPU temperature"),page.h.gpuTemp!=null?page.h.measuredAt*1000:page.gpuSensor.gpuTempMeasuredAt*1000),page.temperature(page.gpuTemp),"graphics-card"]]
                : page.category==="adapters" ? [[qsTranslate("SystemObservations", "Total received"), page.rate(page.h.netRx),"download-simple"],[qsTranslate("SystemObservations", "Total sent"),page.rate(page.h.netTx),"arrow-square-out"]]
                : [[qsTranslate("SystemObservations", "RAM in use"),inspection.bytes(page.h.ramUsed),"memory"],[qsTranslate("SystemObservations", "Uptime"),page.h.uptime || "—","clock"]]
            SummaryCard { required property var modelData; Layout.fillWidth:true; title:modelData[0];value:modelData[1];glyph:modelData[2] }
        }
    }
    Loader { active:page.thermal;visible:active;Layout.fillWidth:true;sourceComponent:SensorComponent {} }
    Notice { Layout.fillWidth:true; visible:page.thermal && page.cpuTemp==null; message:page.sensorReason() }
    Repeater {
        model: page.thermal ? [...new Set(page.rows.map(r=>page.group(r)))] : []
        Card {
            id:sensorGroup
            required property string modelData
            Layout.fillWidth:true
            SectionTitle {
                title:sensorGroup.modelData; glyph:"thermometer"
                subtitle: Theme.observationTime(page.rows.find(r=>page.group(r)===sensorGroup.modelData)?.observed_at)
            }
            Repeater {
                model:page.rows.filter(r=>page.group(r)===sensorGroup.modelData)
                RowLayout { required property var modelData; Layout.fillWidth:true
                    Txt { Layout.fillWidth:true; text:modelData.name; color:Theme.muted }
                    Txt { text:(modelData.metrics||[]).map(inspection.measurement).join(" · ");strong:true }
                }
            }
        }
    }
    function value(v, unit = "") { return v == null || v === "" ? qsTranslate("SystemObservations", "Unspecified") : v + unit }
    function properties(r) {
        const d = r.dimm, p = r.pnp
        const vendor = [qsTranslate("SystemObservations", "Manufacturer"), r.manufacturer]
        switch (r.source) {
        case "computer": return [vendor]
        case "os": return [[qsTranslate("SystemObservations", "Version"), r.version]]
        case "board": return [vendor, [qsTranslate("SystemObservations", "Revision"), r.version]]
        case "bios": return [vendor, [qsTranslate("SystemObservations", "Version"), r.version], [qsTranslate("SystemObservations", "Release date"), r.bios_date]]
        case "processor": return [vendor, [qsTranslate("SystemObservations", "Socket"), r.socket]]
        case "monitor": return [[qsTranslate("SystemObservations", "Manufacturer code"), r.manufacturer], [qsTranslate("SystemObservations", "Model code"), r.monitor?.product_code],
                                [qsTranslate("SystemObservations", "Year manufactured"), r.monitor?.manufacture_year]]
        case "dimm": return [vendor, [qsTranslate("SystemObservations", "Bank"), d.bank], [qsTranslate("SystemObservations", "Form factor"), d.form_factor],
            [qsTranslate("SystemObservations", "Type"), d.memory_type], [qsTranslate("SystemObservations", "Data width"), d.data_width_bits, qsTranslate("SystemObservations", " bits")],
            [qsTranslate("SystemObservations", "Module speed"), d.speed_mt_s, qsTranslate("SystemObservations", " MT/s")], [qsTranslate("SystemObservations", "Configured"), d.configured_mt_s, qsTranslate("SystemObservations", " MT/s")]]
        case "pnp": return [[qsTranslate("SystemObservations", "Class"), p.device_class], [qsTranslate("SystemObservations", "Windows status"), p.status], [qsTranslate("SystemObservations", "Problem code"), p.problem_code], vendor]
        case "display": return [vendor, [qsTranslate("SystemObservations", "Driver"), r.version]]
        case "physical": return [[qsTranslate("SystemObservations", "Manufacturer"), r.physical?.manufacturer], [qsTranslate("SystemObservations", "Type"), r.physical?.media_type],
                                 [qsTranslate("SystemObservations", "Bus"), r.physical?.bus_type], [qsTranslate("SystemObservations", "Firmware"), r.physical?.firmware]]
        case "adapter": return [[qsTranslate("SystemObservations", "Model"), r.adapter?.model], [qsTranslate("SystemObservations", "Driver"), r.adapter?.driver_version],
                                [qsTranslate("SystemObservations", "Vendor"), r.adapter?.driver_provider]]
        default: return []
        }
    }
    component Fields: GridLayout {
        required property var fields
        Layout.fillWidth: true
        columns: width < 300 ? 1 : width < 540 ? 2 : width < 680 ? 3 : 4
        uniformCellWidths: true; columnSpacing: 14; rowSpacing: 8
        Repeater {
            model: parent.fields
            ColumnLayout {
                required property var modelData
                Layout.fillWidth: true; Layout.alignment: Qt.AlignTop; spacing: 2
                Txt { Layout.fillWidth:true; text:modelData[0]; size:13; color:Theme.muted }
                Txt { Layout.fillWidth:true; text:page.value(modelData[1],modelData[2] || "")
                    color:modelData[1] == null ? Theme.muted : Theme.text }
            }
        }
    }
    Repeater {
        model: page.category === "hardware" ? [...new Set(page.rows.map(r=>r.source))] : []
        Card {
            id: groupCard
            required property string modelData
            readonly property var records: page.rows.filter(r => r.source === modelData)
            Layout.fillWidth: true; pad: 16
            SectionTitle {
                Layout.fillWidth: true
                title: page.labels[groupCard.modelData] || groupCard.modelData
                glyph: ({processor:"cpu",monitor:"monitor",dimm:"memory",bios:"gear-six",pnp:"plugs-connected",
                         board:"stack",computer:"desktop",os:"desktop"})[groupCard.modelData] || "info"
            }
            Repeater {
                model: groupCard.records
                ColumnLayout {
                    required property var modelData
                    required property int index
                    readonly property var r: modelData
                    readonly property var driver: r.pnp
                    Layout.fillWidth: true; spacing: 8
                    Rectangle { visible:index > 0; Layout.fillWidth:true; implicitHeight:1; color:Theme.border }
                    Txt { visible:r.source !== "bios"; Layout.fillWidth:true; strong:true
                        text:(r.dimm ? (r.dimm.slot ? qsTranslate("SystemObservations", "Slot ") + r.dimm.slot : qsTranslate("SystemObservations", "Unknown slot")) + "   ·   " : "") + (r.name || qsTranslate("SystemObservations", "Model unspecified")) }
                    Txt { visible:!!text; Layout.fillWidth:true; color:Theme.blue; strong:true
                        text:(r.metrics || []).map(m => r.source === "processor" && m.name === "clock"
                            ? qsTranslate("SystemObservations", "Max frequency · ") + page.value(m.value,qsTranslate("SystemObservations", " MHz")) : inspection.measurement(m)).join("    ") }
                    Fields { fields: page.properties(r) }
                    Txt { visible:!!driver?.driver_reason; Layout.fillWidth:true; color:Theme.muted
                        text:visible ? qsTranslate("SystemObservations", "Driver · ") + inspection.reason(driver.driver_reason) : "" }
                    Fields {
                        visible:!!driver && !driver.driver_reason
                        fields:visible ? [[qsTranslate("SystemObservations", "Driver"), r.version], [qsTranslate("SystemObservations", "Vendor"),driver.driver_provider],
                            [qsTranslate("SystemObservations", "Driver date"),driver.driver_date], [qsTranslate("SystemObservations", "Signature reported by Windows"),
                            driver.signed == null ? null : driver.signed ? qsTranslate("SystemObservations", "Yes") : qsTranslate("SystemObservations", "No")]] : []
                    }
                }
            }
        }
    }
    component Partition: RowLayout {
        required property var volume
        Layout.fillWidth:true
        Glyph { symbol:"hard-drives";color:page.inkRole(volume) }
        ColumnLayout { Layout.fillWidth:true
            Txt { Layout.fillWidth:true;strong:true;text:(volume.drive_letter || qsTranslate("SystemObservations", "Partition without drive letter"))+"  ·  "+page.role(volume) }
            Txt { color:Theme.muted;text:inspection.bytes(page.metric(volume,"free"))+qsTranslate("SystemObservations", " free of ")+inspection.bytes(page.metric(volume,"capacity")) }
            Bar { Layout.fillWidth:true; visible:page.metric(volume,"capacity")>0 && page.metric(volume,"free")!=null
                value:visible ? 100*(1-page.metric(volume,"free")/page.metric(volume,"capacity")) : 0
                ink: value>=90 && ["system","user"].includes(volume.volume_role) ? Theme.danger : page.inkRole(volume) }
        }
    }
    Repeater {
        model:page.disk?page.devices:[]
        Card {
            id:device
            required property var modelData
            readonly property var extended: {
                const key = modelData.device_id
                if (!key || page.devices.filter(r=>r.device_id===key).length !== 1) return null
                const matches = page.rows.filter(r=>r.source==="reliability" && r.device_id===key)
                return matches.length === 1 ? matches[0] : null
            }
            Layout.fillWidth:true
            RowLayout {
                Layout.fillWidth:true
                Tile { glyph:"hard-drives"; ink:Theme.blue }
                SectionTitle { Layout.fillWidth:true;title:device.modelData.name || qsTranslate("SystemObservations", "Model unspecified");subtitle:inspection.bytes(page.metric(device.modelData,"capacity")) }
            }
            Fields { fields:page.properties(device.modelData) }
            StatusLabel { label:qsTranslate("SystemObservations", "Windows status · ")+({Healthy:qsTranslate("SystemObservations", "Healthy"),Warning:qsTranslate("SystemObservations", "Warning"),Unhealthy:qsTranslate("SystemObservations", "Unhealthy")})[device.modelData.health]
                visible:!!device.modelData.health && device.modelData.health!=="Unknown";ink:device.modelData.health==="Healthy"?Theme.green:Theme.amber;glyph:"shield-check" }
            Txt { visible:!device.modelData.health || device.modelData.health==="Unknown"; text:qsTranslate("SystemObservations", "Windows did not report status");color:Theme.muted }
            readonly property bool hasCounters: (extended?.metrics||[]).some(m=>m.value!=null)
            Txt { Layout.fillWidth:true; visible:!device.hasCounters
                text:(device.extended?.metrics||[]).some(m=>m.reason==="access_denied") ?
                    qsTranslate("SystemObservations", "Windows denied access to reliability counters for this drive.") : qsTranslate("SystemObservations", "Extended reliability metrics unavailable.")
                color:Theme.amber }
            Repeater { model:device.hasCounters ? device.extended.metrics : []; Txt { required property var modelData; Layout.fillWidth:true;text:inspection.measurement(modelData) } }
            Repeater { model:page.volumes.filter(r=>r.disk_number!=null && r.disk_number===device.modelData.disk_number)
                Partition { required property var modelData;volume:modelData } }
        }
    }
    Repeater {
        model:page.disk?page.volumes.filter(r=>r.disk_number==null || !page.devices.some(d=>d.disk_number===r.disk_number)):[]
        Card { required property var modelData;Layout.fillWidth:true; Partition { volume:modelData }
            Txt {text:qsTranslate("SystemObservations", "No matching physical drive");color:Theme.muted} }
    }
    Repeater {
        model:!page.disk && !page.thermal && page.category !== "hardware" ? page.rows : []
        Card {
            id:entry
            required property var modelData
            property var r:modelData
            readonly property bool adapter:r.kind==="adapter"
            readonly property bool conn:["tcp","udp"].includes(r.kind)
            readonly property bool event:r.kind==="event"
            readonly property string badge: event ? (["",qsTranslate("SystemObservations", "Critical"),qsTranslate("SystemObservations", "Error"),qsTranslate("SystemObservations", "Warning"),qsTranslate("SystemObservations", "Information"),qsTranslate("SystemObservations", "Verbose")][r.level]||"") : page.status(r.state)
            readonly property color ink: event ? (r.level<=2?Theme.danger:r.level===3?Theme.amber:Theme.blue) :
                ["Up","Running","Success","ESTABLISHED","Established"].includes(r.state) ? Theme.green : (r.state?Theme.muted:Theme.blue)
            readonly property string kindName: r.virtual===true?qsTranslate("SystemObservations", "Virtual adapter"):r.virtual===false?qsTranslate("SystemObservations", "Physical adapter"):qsTranslate("SystemObservations", "Network adapter")
            Layout.fillWidth:true;pad:12;spacing:6
            RowLayout {
                Layout.fillWidth:true
                Tile { glyph:entry.adapter ? (entry.r.virtual?"stack":({ethernet:"ethernet",wifi:"wifi",bluetooth:"bluetooth"})[entry.r.medium]||"plugs-connected")
                    : ({os:"desktop",computer:"monitor",cpu:"cpu",graphics:"graphics-card",memory:"memory",tcp:"link",udp:"link",ping:"pulse",service:"gear-six",scheduled_task:"clock",event:"flag",startup:"power",application:"package",process:"cpu"})[entry.r.kind]||"info";ink:entry.ink }
                ColumnLayout {
                    Layout.fillWidth:true;spacing:2
                    Txt { Layout.fillWidth:true;strong:true;wrapMode:Text.WrapAnywhere;text:entry.conn?page.endpoint(entry.r.local_address,entry.r.local_port):
                        entry.r.kind==="scheduled_task"?entry.r.name.split("\\").pop():entry.r.display_name||entry.r.name||qsTranslate("SystemObservations", "Model unspecified") }
                    Txt { Layout.fillWidth:true;visible:!!text;color:Theme.muted;size:13;wrapMode:Text.WrapAnywhere
                        text:entry.adapter?entry.kindName:entry.r.source==="display"?qsTranslate("SystemObservations", "Graphics card"):entry.conn ? entry.r.name+"   ·   PID "+(entry.r.pid??"—") :
                            entry.event?qsTranslate("SystemObservations", "Event ")+entry.r.event_id+"   ·   "+Theme.observationTime(entry.r.event_time):
                            entry.r.kind==="startup"?page.startupOrigin(entry.r.location):entry.r.kind==="ping"?(entry.r.name==="127.0.0.1"?qsTranslate("SystemObservations", "Local computer"):qsTranslate("SystemObservations", "Default gateway")):
                            [entry.r.manufacturer,entry.r.version,entry.r.publisher,page.status(entry.r.start_mode)].filter(Boolean).join(" · ") }
                }
                Badge {visible:!!entry.badge && page.width>450;text:entry.badge;ink:entry.ink}
            }
            Fields { visible:entry.adapter || entry.r.source==="display"; fields:visible?page.properties(entry.r):[] }
            StatusLabel { visible:!!entry.badge && page.width<=450;label:entry.badge;ink:entry.ink }
            Txt { visible:entry.conn && !!entry.r.remote_address;Layout.fillWidth:true;text:qsTranslate("SystemObservations", "Destination   ")+page.endpoint(entry.r.remote_address,entry.r.remote_port);color:Theme.muted }
            Txt {visible:entry.adapter && entry.r.state==="Up";Layout.fillWidth:true;text:qsTranslate("SystemObservations", "Link speed   ")+(page.metric(entry.r,"link_speed")==null?"—":page.metric(entry.r,"link_speed")+qsTranslate("SystemObservations", " Mbps"))}
            Txt {visible:entry.adapter && entry.r.state==="Up";Layout.fillWidth:true;text:qsTranslate("SystemObservations", "Receive   ")+page.rate(page.h.interfaces?.[entry.r.name]?.rx)+qsTranslate("SystemObservations", "     Send   ")+page.rate(page.h.interfaces?.[entry.r.name]?.tx);color:Theme.muted}
            Repeater {model:entry.adapter?[]:entry.r.metrics||[]; Txt { required property var modelData; Layout.fillWidth:true;text:inspection.measurement(modelData);color:Theme.muted } }
        }
    }
    Repeater {
        model: page.category==="hardware" ? page.sources.filter(s=>!s.rows && (!inspection.query || s.source===inspection.group)) : []
        Txt { required property var modelData; Layout.fillWidth:true; color:Theme.muted
            text:(page.labels[modelData.source] || modelData.source) + " · " +
                (modelData.issues.map(inspection.reason).join(", ") || qsTranslate("SystemObservations", "no entries")) }
    }
    Txt { visible:!!page.snapshot.completed_at && !page.rows.length && !page.thermal
            && !page.sources.some(s=>s.source===inspection.group && !s.rows);Layout.fillWidth:true;color:Theme.muted
        text:page.snapshot.status==="unavailable"?qsTranslate("SystemObservations", "Could not get readings. See diagnostics for details."):inspection.query?qsTranslate("SystemObservations", "No entries match selected criteria."):qsTranslate("SystemObservations", "Source returned no entries.") }
    Disclosure {
        Layout.fillWidth:true;visible:page.sources.length>0;title:qsTranslate("SystemObservations", "Source diagnostics")
        Repeater { model:page.sources; Txt {required property var modelData;Layout.fillWidth:true;wrapMode:Text.WrapAnywhere
            text:(page.labels[modelData.source]||modelData.source)+"   ·   "+(modelData.issues.length?modelData.issues.map(inspection.reason).join(", "):qsTranslate("SystemObservations", "Available"))+
                ((modelData.native_codes||[]).length?"   "+modelData.native_codes.join(", "):"");color:modelData.issues.length?Theme.amber:Theme.muted } }
        Repeater {model:page.disk?page.rows:[];Txt {required property var modelData;Layout.fillWidth:true;wrapMode:Text.WrapAnywhere;text:modelData.device_id||"";color:Theme.muted}}
    }
}
