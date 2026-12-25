"use strict";
const message = document.currentScript.dataset.message;
const statusLine = document.getElementById("status");
const enroll = document.getElementById("enroll");
const approve = document.getElementById("approve");
const hex = data => Array.from(new Uint8Array(data), x => x.toString(16).padStart(2, "0")).join("");
function requestResult(request) {
    return new Promise((resolve, reject) => {
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
    });
}
function fail() {
    statusLine.hidden = false;
    statusLine.textContent = "Ключ недоступен. Проверьте HTTPS и разрешение браузера хранить ключ на этом устройстве.";
}
async function start() {
    const open = indexedDB.open("marvin-owner", 1);
    open.onupgradeneeded = () => open.result.createObjectStore("keys");
    const db = await requestResult(open);
    const pair = await requestResult(db.transaction("keys").objectStore("keys").get("owner"));
    if (!pair) {
        statusLine.textContent = "У этого браузера пока нет ключа.";
        if (!enroll) return;
        // The separate reviewer has a standalone button without a disclosure.
        const panel = enroll.closest("details");
        if (panel) panel.open = true;
        enroll.disabled = false;
        enroll.onclick = async event => {
            if (!event.isTrusted) return;
            enroll.disabled = true;
            try {
                const keys = await crypto.subtle.generateKey({name:"ECDSA", namedCurve:"P-256"},
                                                            false, ["sign", "verify"]);
                const tx = db.transaction("keys", "readwrite");
                tx.objectStore("keys").add(keys, "owner");
                tx.oncomplete = () => location.reload();
                tx.onabort = fail;
            } catch { fail(); }
        };
        return;
    }
    if (enroll) enroll.hidden = true;
    const pub = hex(await crypto.subtle.exportKey("raw", pair.publicKey));
    const keyId = hex(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(pub)));
    const publicKey = document.getElementById("public");
    if (publicKey) publicKey.textContent = pub;
    statusLine.textContent = "Отпечаток ключа · " + keyId;
    const registration = document.getElementById("register");
    if (registration) {
        const panel = registration.closest("details");
        if (panel.dataset.trusted?.split(" ").includes(keyId)) {
            panel.hidden = true;
            statusLine.textContent = "Этот браузер уже привязан.";
            const row = document.querySelector('[data-pin="' + keyId + '"]');
            if (row) {
                for (const other of document.querySelectorAll(".pin .name")) other.textContent = "Другой браузер";
                row.querySelector(".name").textContent = "Этот браузер";
                row.querySelector(".verified").hidden = false;
                row.querySelector(".public code").textContent = pub;
                row.querySelector(".public").hidden = false;
                row.parentElement.prepend(row);
                statusLine.hidden = true;
            }
        } else {
            panel.open = true;
            registration.elements.point.value = pub;
            registration.hidden = false;
            statusLine.textContent = "Для подписи привяжите этот браузер.";
            return;
        }
    }
    if (!approve || !message) return;
    approve.disabled = false;
    approve.onclick = async event => {
        if (!event.isTrusted || !navigator.userActivation.isActive || document.visibilityState !== "visible") return;
        approve.disabled = true;
        try {
            const bytes = Uint8Array.from(atob(message), c => c.charCodeAt(0));
            const signature = await crypto.subtle.sign({name:"ECDSA", hash:"SHA-256"}, pair.privateKey, bytes);
            const form = document.getElementById("decision");
            form.elements.key_id.value = keyId;
            form.elements.signature.value = hex(signature);
            const choice = document.createElement("input");
            choice.name = "choice";
            choice.type = "hidden";
            choice.value = "approve";
            form.appendChild(choice);
            form.submit();
        } catch { fail(); }
    };
}
function countdown(timer) {
    const end = Date.now() + Number(timer.dataset.remaining) * 1000;
    const ctx = timer.querySelector("canvas").getContext("2d");
    const output = timer.querySelector("strong");
    const session = timer.closest(".session");
    const two = n => String(n).padStart(2, "0");
    let task;
    function tick() {
        clearTimeout(task);
        if (document.hidden) return;
        const left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
        output.textContent = [Math.floor(left / 3600), Math.floor(left / 60) % 60, left % 60].map(two).join(":");
        if (ctx) {
            ctx.clearRect(0, 0, 540, 540);
            ctx.save();
            ctx.translate(270, 270);
            ctx.strokeStyle = "#83b2d2";
            ctx.lineWidth = 2;
            for (let i = 0; i < 60; i++) {
                ctx.beginPath();
                ctx.moveTo(0, i % 5 ? -233 : -224);
                ctx.lineTo(0, -246);
                ctx.stroke();
                ctx.rotate(Math.PI / 30);
            }
            ctx.lineCap = "round";
            ctx.lineWidth = 14;
            ctx.strokeStyle = "#83d5ff";
            ctx.beginPath();
            ctx.arc(0, 0, 260, -Math.PI / 2, -Math.PI / 2 + 2 * Math.PI * left / 7200);
            ctx.stroke();
            ctx.restore();
        }
        if (left > 0) {
            task = setTimeout(tick, 1000);
        } else {
            session.querySelector(".live").hidden = true;
            session.querySelector(".expired").hidden = false;
            session.querySelector(".badge").classList.remove("good");
            session.querySelector(".badge").textContent = "Завершена";
        }
    }
    document.addEventListener("visibilitychange", tick);
    tick();
}
start().catch(fail);
for (const el of document.querySelectorAll("time[datetime]")) {
    el.textContent = new Date(el.dateTime).toLocaleString("ru-RU", {
        day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit", timeZoneName:"short"
    });
}
const timer = document.querySelector(".timer");
if (timer) countdown(timer);
window.addEventListener("pageshow", event => {
    if (event.persisted && document.querySelector("#pins")) location.reload();
});
