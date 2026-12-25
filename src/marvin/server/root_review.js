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
    document.getElementById("public").textContent = pub;
    statusLine.textContent = "Отпечаток ключа · " + keyId;
    const registration = document.getElementById("register");
    if (registration) {
        const panel = registration.closest("details");
        if (panel.dataset.trusted?.split(" ").includes(keyId)) {
            panel.hidden = true;
            statusLine.textContent = "Этот браузер уже привязан. Отпечаток ключа · " + keyId;
        } else {
            registration.elements.point.value = pub;
            registration.hidden = false;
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
start().catch(fail);
