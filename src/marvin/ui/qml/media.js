.pragma library

// Artwork from the approved design. Player logic does not use this catalogue.
var badges = {spotify:{icon:"media-spotify",color:"#15d670"}}

function duration(ms) {
    if (!ms) return qsTranslate("media", "0 min")
    var h = Math.floor(ms/3600000), m = Math.floor(ms/60000)%60
    return (h ? h + qsTranslate("media", " h ") : "") + (h || m ? m + qsTranslate("media", " min") : Math.floor(ms/1000) + qsTranslate("media", " s"))
}
function clock(ms) {
    if (ms == null) return "—"
    var seconds = Math.max(0, Math.floor(ms/1000))
    return Math.floor(seconds/60) + ":" + String(seconds%60).padStart(2,"0")
}
function art(id) {
    if (!id) return ""
    if (id==="elite" || id==="forza") return Qt.resolvedUrl("media/"+id+".jpg")
    if (id !== "demo" && !/^[a-f0-9]{64}$/.test(id)) return ""
    return id === "demo" ? Qt.resolvedUrl("media/demo.jpg") : "image://media/" + id
}
function demo() {
    return {title:"Low Tide",artist:"Sable North",album:"Salt Atlas",playing:true,position:102000,
        cover:"demo", duration:268000, source:"example", sources:[{id:"example",label:"Spotify"}],
        caps:["pause","previous","next","seek","shuffle","repeat"], volume:68, shuffle:true,repeat:0,
        tones:{base:"#08212b",light:"#ff844c",glow:"#1778a1",accent:"#8bdcff"}}
}

function gameArt(row) {
    if (row?.name==="Elite Dangerous") return "elite"
    if (row?.name==="Forza Horizon 5") return "forza"
    return row?.cover||""
}
