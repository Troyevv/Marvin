"""One current edition per household profile, shared by authorized readers only."""
import hashlib
import json
import time

from marvin.core.link import encode

PREFIX = "server.briefing."
CUTOFF = "server.briefing_after."


def cached(db, profile):
    row = db.execute("SELECT value FROM local_preferences WHERE name=?", (PREFIX + profile,)).fetchone()
    return json.loads(row[0]) if row else None


def detach(db, device, profile):
    # A new owner must not inherit the previous owner's locally persisted edition.
    db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?,?)", (CUTOFF + device, str(time.time())))
    if profile and profile != "shared":
        current = cached(db, profile)
        if current and (current["device"] == device or device in current.get("sources", {})):
            db.execute("DELETE FROM local_preferences WHERE name=?", (PREFIX + profile,))


def accept(db, family, row, publication, tools):
    profile = family.group(row)["profile_id"]
    if (getattr(row, "kind", "windows") != "windows" or not profile
            or publication.profile_id != profile or family.generation != publication.generation):
        return
    current = cached(db, profile)
    if current and "sources" in current:
        return  # A reconnecting PC must never replace a server-issued edition.
    edition = publication.edition
    if edition is None:
        if current and current["device"] == row.device_id and current["credential"] == row.digest:
            db.execute("DELETE FROM local_preferences WHERE name=?", (PREFIX + profile,))
        return
    if not all(tools.get(name, {}).get("read") for name in ("dot_get_latest_briefing", "dot_get_context")):
        return
    cutoff = db.execute("SELECT value FROM local_preferences WHERE name=?", (CUTOFF + row.device_id,)).fetchone()
    if (cutoff and edition.generated <= float(cutoff[0]) or edition.generated > time.time() + 10
            or not 0 < edition.valid_until - edition.generated <= 86400
            or len({c.category for c in edition.cards}) != len(edition.cards)):
        return
    if current:
        old = current["edition"]
        if (edition.generated < old["generated"] or edition.generated == old["generated"]
                and (row.device_id != current["device"] or edition.briefing_id != old["briefing_id"])):
            return
    data = edition.model_dump(exclude_none=True)
    raw = encode(data)
    if len(raw) > 160000:
        return
    value = dict(device=row.device_id, credential=row.digest, edition=data, revision=hashlib.sha256(raw).hexdigest())
    if current != value:
        db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?,?)", (PREFIX + profile, json.dumps(value)))


def publish(db, profile, edition, sources, policy, receipt):
    raw = encode(edition)
    if len(raw) > 160000:
        raise ValueError("size_limit")
    value = dict(device=None, edition=edition, revision=hashlib.sha256(raw).hexdigest(),
                 sources=sources, policy=policy, receipt=receipt)
    db.execute("INSERT OR REPLACE INTO local_preferences VALUES (?,?)", (PREFIX + profile, json.dumps(value)))
    return value["revision"]


def withdraw(db, profile, device=None):
    item = cached(db, profile)
    if item and "sources" in item and (device is None or device in item["sources"]):
        db.execute("DELETE FROM local_preferences WHERE name=?", (PREFIX + profile,))


def deliver(db, family, viewer, clients, known, policy=None):
    profile = family.group(viewer)["profile_id"]
    current = cached(db, profile) if profile else None
    if current and "sources" in current:
        allowed = {r.device_id: r.digest for r in clients if family.group(r)["profile_id"] == profile}
        if (policy and current["policy"] == policy
                and all(allowed.get(k) == v for k, v in current["sources"].items())):
            revision = current["revision"]
            return dict(profile_id=profile, revision=revision,
                        **({} if known == revision else dict(edition=current["edition"])))
        return dict(profile_id=profile, revision=None)
    if current and any(row.device_id == current["device"] and row.digest == current["credential"]
                       and family.group(row)["profile_id"] == profile for row in clients):
        revision = current["revision"]
        return dict(profile_id=profile, revision=revision,
                    **({} if known == revision else dict(edition=current["edition"])))
    return dict(profile_id=profile, revision=None)
