cards => cards.map(card => {
    const text = el => el?.innerText.trim() || "";
    const get = selector => text(card.querySelector(selector));
    const all = selector => Array.from(card.querySelectorAll(selector));
    const bar = el => {
        const fill = el?.querySelector(":scope > span");
        return fill ? Math.round(parseFloat(fill.style.width)) : undefined;
    };
    const badge = card.querySelector(".card-header .badge,.ed-location-card > .badge");
    const tone = el => el?.classList.contains("badge-success") ? "success" : el?.classList.contains("badge-warning") ? "warning" : "neutral";
    const data = {title:get("h2"), subtitle:get(".card-header p"), badge:text(badge), tone:tone(badge)};
    if (card.matches(".module-kpi")) {
        data.value = get(".module-kpi-value");
        data.detail = text(card.lastElementChild);
    }
    if (card.matches(".ed-location-card,.module-ship")) {
        data.category = get(".eyebrow");
        data.value = get("h2");
        data.subtitle = get("p");
    }
    data.stats = all(".module-ship-stats strong,.module-session-summary strong").map(text);
    data.fields = all("dd").map(el=>({text:text(el), label:text(el.previousElementSibling)}));
    for (const el of all(".module-storage-row,.module-health-bars > div")) {
        data.fields.push({label:text(el.querySelector("span")),text:text(el.querySelector("strong")),percent:bar(el.querySelector(".progress"))});
    }
    data.callout = get(".callout,.info-callout,.module-warning");
    data.cards = all(".module-coverage-grid > div").map(el=>({title:text(el.querySelector("span")),detail:text(el.querySelector("strong")),foot:text(el.querySelector(".badge"))}));
    data.columns = all("thead th").map(text);
    data.weights = all("thead th").map(el=>el.getBoundingClientRect().width);
    data.rows = all("tbody tr").map(tr=>Array.from(tr.cells).map(td=>{
        const badge=td.querySelector(".badge"), detail=td.querySelector(".small"), strong=td.querySelector("strong"), action=td.querySelector("button"), progress=td.querySelector(".progress");
        if (badge) return {text:text(badge),badge:true,tone:tone(badge)};
        if (action) return {text:text(action),action:true};
        if (progress) return {text:text(td),percent:bar(progress)};
        return strong && detail ? {text:text(strong),detail:text(detail)} : text(td);
    }));
    data.missions=all(".module-mission").map(el=>({title:text(el.querySelector("h3")), detail:text(el.querySelector("p")),percent:bar(el.querySelector(".progress")),reward:text(el.querySelector(".module-mission-right strong")),deadline:text(el.querySelector(".module-mission-right > span")),progress:text(el.querySelector(".module-mission-progress > span"))}));
    if (card.matches(".module-disk")) {
        const title=get("strong"), path=title.match(/\(([A-Z]:)\)/)[1];
        const bytes=el=>Math.round(parseFloat(text(el).replace(/\s/g,"").replace(",","."))*2**30);
        const used=bytes(card.lastElementChild.firstElementChild), free=bytes(card.lastElementChild.lastElementChild);
        data.drive={title,path,detail:get("p"),type:"NTFS",system:path==="C:",label:title.slice(0,title.indexOf(" (")),overviewLabel:path==="C:"?"Система":"Игры",percent:bar(card.querySelector(".progress")),used,free,total:used+free};
    }
    if (card.matches(".module-note")) data.note={title:get("h3"),category:get(".badge"),detail:get("p"),foot:get(".module-note-footer")};
    if (card.querySelector(".module-path-input")) data.path=card.querySelector(".module-path-input").value;
    return data;
})
