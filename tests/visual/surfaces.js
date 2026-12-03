// The archived React app exposes its context to its own rendered consumers. Only
// this isolated browser profile drives the provider, without rebuilding the HTML.
({kind, data, width}) => {
    const root = document.querySelector("main");
    const key = Object.keys(root).find(k=>k.startsWith("__reactFiber$"));
    for (let fiber=root[key]; fiber; fiber=fiber.return) {
        const context=fiber.memoizedProps?.value;
        if (!context?.patch || !context?.showOverlay) continue;
        if (kind === "answer") {
            context.patch(v=>({...v,settings:{...v.settings,overlayWidth:width},overlay:{...data.message,pinned:true}}));
        } else {
            const op=data.plan, expiresAt=Date.now()+600000;
            const plan={...op,kind:"registry",status:"awaiting_approval",expiresAt,effect:"Реестр Windows · текущий пользователь",target:"HKCU",targets:op.steps.map(s=>["Probe"+s.slot,"Нет значения → "+s.after]),steps:op.steps.map(s=>"Записать "+s.after+" и проверить Probe"+s.slot)};
            context.patch(v=>({...v,overlay:null,operations:[plan],modal:kind==="plan"?{type:"plan",operationId:op.id}:{type:"observation",kind:"screenshot",target:"Marvin R1.1 · Тестовое окно",expiresAt}}));
        }
        return true;
    }
    throw Error("The approved prototype provider was not found");
}
