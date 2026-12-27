"""Private device Link only. The mobile reviewer pins root authority independently of Core."""
import asyncio
import hashlib
import secrets
import time
from html import escape
from uuid import uuid4

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from marvin.core import phone_access as auth
from marvin.core.operations import canonical
from . import household
from .root_worker import Proof, RootGrant, SignedGrant, signing_bytes


def phones(devices, family):
    result = []
    for live in list(devices.sessions.values()):
        row = live.row
        point = getattr(live, "phone_point", None)
        profile = family.group(row)["profile_id"]
        if (point and profile and getattr(row, "kind", None) == "phone" and live.active and live.fresh()
                and devices.valid(row)):
            result.append(dict(device=row.device_id, profile=profile, label=live.label, point=point,
                               pin=auth.fingerprint(point), binding=hashlib.sha256(row.digest.encode()).hexdigest()))
    return result


def same(a,b):
    return bool(a and b and all(a[k] == b[k] for k in ("device","profile","point","binding")))


def identity(phone):
    return {k:phone[k] for k in ("device","profile","point","binding","pin")}


def settings(devices):
    family = devices.store.run(household.read)
    return dict(phones=phones(devices, family), approver=devices.store.run(auth.read))


def trust(devices, key, enable):
    saved = devices.store.run(auth.read)
    if enable:
        phone = next((p for p in settings(devices)["phones"] if p["pin"] == key), None)
        if saved or not phone:
            raise ValueError("conflict")
        devices.store.run(auth.write, identity(phone))
    elif saved and saved["pin"] == key:
        devices.store.run(auth.write, None)
        stop_owned(devices)
    devices.tickets.invalidate()


def forget(devices, device):
    old = devices.store.run(auth.read)
    if old and old["device"] == device:
        trust(devices,old["pin"],False)


def stop_owned(devices):
    shell = getattr(devices.app, "shell", None)
    if shell and getattr(devices, "phone_revision", None) == shell.revision:
        if shell.mode == "open":
            shell.change_session("close", 120)
        elif shell.root_access:
            shell.end_root("revoked")


def controls(state, csrf):
    hidden = f'<input type="hidden" name="csrf" value="{csrf}">'
    saved = state.get("approver")
    rows = ""
    if saved:
        pin = saved["pin"]
        rows = (f'<p>Подтверждения включены · <code>{escape(pin[:12])}</code></p><form method="post">{hidden}'
                f'<button name="remove" value="{escape(pin)}" class="danger">Отозвать доверие</button></form>')
    else:
        for p in state.get("phones", []):
            rows += (f'<details><summary>{escape(p["label"])} · {p["pin"][:12]}</summary>'
                     '<p>Сверьте код в разделе «Доступ» на телефоне. Он сможет читать команды, подтверждать их '
                     'и выдавать доступ вплоть до root на 2 часа.</p>'
                     f'<form method="post">{hidden}<label>Секрет владельца<input type="password" '
                     'name="password" required autocomplete="current-password"></label>'
                     f'<button class="primary" name="phone" value="{p["pin"]}">Доверять телефону</button></form></details>')
    return '<section><h2>Подтверждения с телефона</h2>' + (rows or
            '<p>В Marvin на личном телефоне откройте «Задачи → Доступ» и включите подтверждения.</p>') + '</section>'


def snapshot(devices, phone, generation):
    shell = devices.app.shell
    if not shell.unified or not shell.review_origin or not shell.admin_valid() or shell.state != "running":
        raise ValueError("unavailable")
    shell.current_permission()
    op = next((oid for oid in list(shell.connections) if shell.ops.get(oid).state == "awaiting_approval"), None)
    review = shell.root_review(op) if op else None
    binding = (phone["pin"], phone["binding"], generation, shell.revision, op, shell.root_active())
    ticket = devices.tickets
    if not ticket.current(binding):
        active = shell.root_active()
        until = int(shell.root_access[0].grant.expires) if active else (
            int(time.time()+shell.deadline-time.monotonic()) if shell.session and shell.mode == "open" else 0)
        data = dict(root=active, until=until, permanent=bool(shell.session and shell.mode in ("always","session")))
        choices = {}
        expires = None
        extra = None
        if review:
            request, command = review
            expires = request.plan.approve_by
            data.update(operation=op, command=canonical(command.model_dump(exclude_none=True)), deadline=expires)
            choices.update(once=signing_bytes(request.plan), deny=None)
        if active or until:
            choices["stop"] = None
        if not shell.session:
            choices["open"] = None
        if not active:
            key = Ed25519PrivateKey.generate()
            grant = RootGrant(device_id=shell.core.device_id, instance_id=shell.core.instance_id,
                              session=shell.session or uuid4().hex, nonce=secrets.token_urlsafe(32),
                              issued=int(time.time()), public_key=key.public_key().public_bytes_raw().hex(), pending=op)
            choices["root"] = grant.message()
            extra = (grant,key,shell.revision)
        ticket.issue(binding, devices.server, data, choices, expires=expires, extra=extra)
    return binding, review


def decide(devices, decision, phone, session):
    shell = devices.app.shell
    def check():
        family = devices.store.run(household.read)
        if (devices.sessions.get(phone["device"]) is not session or not same(phone, devices.store.run(auth.read))
                or not any(same(p,phone) for p in phones(devices, family))):
            raise ValueError("permission_denied")
        devices.app.core.registry.check("server_read")
        return family

    with shell.access.lock:
        binding, review = snapshot(devices, phone, check().generation)
        signature, extra = devices.tickets.consume(binding,phone["point"],decision)
        proof = Proof(key_id=phone["pin"], signature=signature)
        if decision.choice in ("once","deny"):
            shell.decide_root(review[0],proof if decision.choice == "once" else None, phone=True)
            return
        if decision.choice == "stop":
            if shell.mode == "open":
                shell.change_session("close",120)
            else:
                shell.end_root("revoked")
            return
        if decision.choice == "open":
            shell.change_session("open",120)
            devices.phone_revision = shell.revision
            return
        grant,key,revision = extra
        permit = SignedGrant(grant=grant, owner=proof)
    shell.verify_grant(permit)
    with shell.access.lock:
        if check().generation != binding[2]:
            raise ValueError("permission_denied")
        shell.open_root(permit,key,revision)
        devices.phone_revision = shell.revision


async def submit(devices, live, frame):
    if getattr(live.row,"kind",None) != "phone":
        return
    if frame.phone_point:
        try:
            auth.fingerprint(frame.phone_point)
        except ValueError:
            live.phone_point = None
            return
    live.phone_point = frame.phone_point
    decision = frame.phone_decision
    if not decision:
        return
    result = live.phone_result = dict(ticket=decision.ticket, ok=False)
    family = devices.store.run(household.read)
    phone = next((p for p in phones(devices, family) if p["device"] == live.row.device_id), None)
    if not phone or family.generation != frame.measurement_generation or devices.sessions.get(live.row.device_id) is not live:
        return
    if decision.target == devices.server:
        if same(phone, devices.store.run(auth.read)) and getattr(devices.app,"shell",None):
            try:
                await asyncio.to_thread(decide, devices, decision, phone, live)
                result["ok"] = True
            except (ValueError, KeyError, OSError, TimeoutError):
                return
    elif (peer := devices.sessions.get(decision.target)) and for_phone(peer, phone, family):
        if not getattr(peer,"phone_action",None):
            peer.phone_action = (phone, live.session, decision, family.generation, time.monotonic()+15)
            live.phone_result = None


def for_phone(pc, phone, family):
    packet = getattr(pc,"pc_review",None)
    return (getattr(pc.row,"kind","windows") == "windows" and pc.active and pc.fresh() and packet
            and family.group(pc.row)["profile_id"] == phone["profile"] and packet.get("pin") == phone["pin"]
            and packet.get("generation") == family.generation and packet.get("device") == phone["device"])


def poll(devices, live, frame, family):
    row = live.row
    group = family.group(row)["profile_id"]
    kind = getattr(row,"kind","windows")
    if not group or kind not in ("windows","phone"):
        live.pc_review = live.phone_action = None
        return {}
    candidates = [p for p in phones(devices,family) if p["profile"] == group]
    if kind == "windows":
        live.pc_review = frame.pc_review if frame.measurement_generation == family.generation else None
        result = dict(phones=candidates)
        if pending := getattr(live,"phone_action",None):
            phone, session, decision, generation, end = pending
            client = devices.sessions.get(phone["device"])
            if (not client or client.session != session or generation != family.generation or time.monotonic() >= end
                    or not any(same(phone,p) for p in candidates) or not for_phone(live,phone,family)):
                live.phone_action = None
            elif live.pc_review.get("answered") == decision.ticket:
                client.phone_result = dict(ticket=decision.ticket, ok=live.pc_review.get("accepted") is True)
                live.phone_action = None
            else:
                result["decision"] = decision.model_dump()
        return result
    phone = next((p for p in candidates if p["device"] == row.device_id), None)
    if not phone:
        return {}
    cards = {}
    if same(phone, devices.store.run(auth.read)) and getattr(devices.app,"shell",None):
        try:
            with devices.app.shell.access.lock:
                snapshot(devices,phone,family.generation)
                cards[devices.server] = devices.tickets.view
        except (ValueError, KeyError, OSError):
            pass
    for target,pc in list(devices.sessions.items()):
        if for_phone(pc, phone, family) and isinstance(pc.pc_review.get("view"),dict) and devices.valid(pc.row):
            cards[target] = pc.pc_review["view"]
    return dict(cards=cards, receipt=getattr(live,"phone_result",None))
