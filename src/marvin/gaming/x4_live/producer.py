"""Private producer v1 for the paired X4 client. One writer, bounded incremental reads."""
from collections import deque
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sys
import threading
import itertools
import time
from uuid import uuid4

from ..protocol.actions import Receipt, rejection
from ..protocol.adapters import ADAPTERS
from ..protocol.collect import Hello, REQUESTS, X4Hello, X4Probe, batch_from
from ..protocol.domain import Event
from ..protocol.x4 import Construction, STREAMS, Transfer
from ..protocol.x4_guard import guard
from .bridge import GameBridge, GameNotConnected


def key(data):
    for field, prefix in (("offer_id", "q_"), ("order_id", "o_"), ("module_id", ""), ("rule_id", "r_")):
        if field in data:
            return prefix + str(data[field])
    if "container_id" in data:
        raw = data["container_id"] + ":" + data["ware_id"]
        return "c_" + hashlib.sha256(raw.encode()).hexdigest()[:32]
    return data.get("ship_id") or data.get("station_id") or "ambient"


class Feed:
    def __init__(self):
        self.rows = {}
        self.position = self.revision = 0
        self.last = None
        self.versions = {}
        self.changes = deque(maxlen=8)

    def matches(self, revision, effect):
        # Immutable, validated entity versions. Share unchanged entries between samples.
        # A missing baseline, interruption or observed change-and-back fails closed.
        if revision not in self.versions:
            return False
        try:
            expected = guard(effect, self.versions[revision].values())[0]
            return all(guard(effect, rows.values())[0] == expected
                       for rev, rows in self.versions.items() if rev > revision)
        except ValueError:
            return False

    def observe(self, rows, scope, complete):
        # In a Lua table assigning nil removes the key. The public wire
        # distinguishes an unknown price or balance from a confirmed zero.
        for row in rows:
            if row["schema_id"] == "x4.trade_offer.v1":
                row.setdefault("unit_price", None)
            elif row["schema_id"] == "x4.ambient.v1":
                row.setdefault("balance", None)
        fresh = {key(d): d for d in rows}
        if len(fresh) != len(rows):
            raise ValueError("duplicate")
        snapshot = self.last is None or bool(self.rows.keys() - fresh.keys()) or self.last.complete != complete
        changed = fresh if snapshot else {k: v for k, v in fresh.items() if self.rows.get(k) != v}
        if not changed and not snapshot:
            return
        if not changed:
            # Empty replacements need a new through position as well.
            self.position += 1
        timestamp = time.time_ns() // 1_000_000
        entries = [dict(kind="entity", version=1, position=self.position + i, subject=k,
                        occurred_ms=timestamp, data=d) for i, (k, d) in enumerate(changed.items(), 1)]
        through = self.position + len(entries)
        batch = batch_from(json.dumps(dict(**scope, through=through, snapshot=snapshot, complete=complete,
                                            revision=self.revision + 1, records=entries),
                                      ensure_ascii=False).encode())
        if scope["stream"] == "control":
            if not complete:
                self.versions.clear()
            else:
                prior = self.versions.get(self.revision, {})
                view = {} if snapshot else prior.copy()
                for entry in batch.records:
                    view[entry.subject] = entry
                self.versions[batch.revision] = view
                # 300s approval window at one observation per 550ms, plus re-anchors.
                if len(self.versions) > 600:
                    del self.versions[next(iter(self.versions))]
            details = []
            for k in sorted(self.rows.keys() | fresh.keys()):
                old, new = self.rows.get(k, {}), fresh.get(k, {})
                if old != new:
                    fields = sorted(f for f in old.keys() | new.keys() if old.get(f) != new.get(f))
                    details.append(dict(subject=k, schema=(new or old)["schema_id"], fields=fields))
            self.changes.append(dict(revision=batch.revision, count=len(details), changes=details[:8],
                                     snapshot=snapshot, complete=complete))
        self.last, self.rows = batch, fresh
        self.position, self.revision = through, batch.revision

    def event(self, data):
        if self.last.snapshot or len(self.last.records) >= 128:
            return False
        self.position += 1
        event = Event(kind="event", version=1, position=self.position, occurred_ms=time.time_ns() // 1_000_000,
                      subject="o_" + data["order_id"], data=data)
        self.last = self.last.model_copy(update=dict(records=[*self.last.records, event], through=self.position))
        return True

    def read(self, ack, snapshot):
        if ack == self.position and not snapshot:
            return self.last.model_copy(update=dict(snapshot=False, records=[]))
        if snapshot and not self.last.snapshot or ack is not None and ack < self.position - len(self.last.records):
            # Re-anchor when the one-batch replay window has expired.
            if not self.last.snapshot:
                scope = self.last.model_dump(exclude={"records","through","snapshot","revision","complete"})
                rows, complete = list(self.rows.values()), self.last.complete
                self.last = None
                self.observe(rows, scope, complete)
        return self.last


class Producer:
    def __init__(self, bridge, journal, focus, allowed):
        self.bridge, self.path, self.focus = bridge, journal, focus
        self.allowed = set(allowed).intersection(ADAPTERS["x4_live"].actions)
        self.allowed.discard("x4_queue_trade")  # no documented price guarantee
        self.pending = {}
        self.target = None
        self.target_until = 0
        self.directory = None
        self.cursors = {}
        self.send = None
        self.reported = 0
        self.session = self.campaign = None
        self.epoch = self.observed = 0
        self.feeds = {}
        self.receipts = json.loads(journal.read_text("utf8")) if journal.exists() else {}

    def report(self, page=None, failure=False):
        if not self.send or failure and time.monotonic() - self.reported < .8:
            return
        self.reported = time.monotonic()
        status = self.bridge.status()
        changes = list(self.feeds["control"].changes) if self.feeds else []
        selected = {name:[r[key] for r in self.feeds[stream].rows.values() if r["schema_id"] == schema]
                    for name, stream, key, schema in (("ships","fleet","ship_id","x4.ship.v1"),
                    ("stations","stations","station_id","x4.station.v1"))} if self.feeds else {}
        self.send(dict(session=self.bridge.session, epoch=self.epoch, directory=page, status=status, selected=selected,
                       changes=changes, failure=failure))

    def sample(self, probe=None):
        link = self.bridge
        link.require_ready()
        session = link.session
        if not probe and session == self.session and time.monotonic() - self.observed < .55:
            return
        token = uuid4().hex
        args = dict(self.focus, token=token, world=self.campaign)
        if self.target and session == self.session and time.monotonic() < self.target_until:
            args["target"] = self.target
        inspecting = probe and probe.session == session == self.session and probe.epoch == self.epoch
        if inspecting:
            args["inspect"] = probe.stream
            args["target" if probe.stream == "control" else "read"] = probe.x4.selection(probe.stream)
        if self.directory:
            kind = next(self.directory)
            args["directory"] = dict(kind=kind, start=self.cursors.get(kind, 0))
        data = link.call("sample", args, session=session)
        if link.session != session:
            raise ValueError("stale_target")
        campaign = data.get("campaign")
        if (session, campaign) != (self.session, self.campaign):
            self.pending.clear()
            self.target = None
            inspecting = False
            self.cursors.clear()
            self.epoch = max(self.epoch + 1, time.time_ns() // 1000)
            self.feeds = {name: Feed() for name in STREAMS}
            self.session, self.campaign = session, campaign
        if not data.get("targeted"):
            self.target = None
        elif inspecting and probe.stream == "control":
            self.target = args["target"]
            self.target_until = time.monotonic() + 600
        self.token = token
        for stream, feed in self.feeds.items():
            scope = dict(version=1, game="x4", producer="marvin_x4", stream=stream,
                         stream_epoch=self.epoch, session=session, campaign=campaign,
                         branch=session if campaign else None)
            feed.observe(data[stream], scope, bool(stream == "control" and campaign and data[stream] and not data.get("incomplete")))
        self.track()
        page = data.get("directory")
        if page and self.directory and page["kind"] == kind:
            offset = page["start"] + 24
            self.cursors[kind] = offset if offset < min(8192, page["total"]) else 0
        self.report(page)
        self.observed = time.monotonic()
        if probe:
            if not inspecting:
                return dict(x4_error="x4_world")
            if data.get("limit") and probe.stream == "control":
                return dict(x4_error="resource_limit")
            if data.get("details") is None:
                return dict(x4_error="x4_incomplete")
            if probe.stream == "control" and not data.get("targeted"):
                if "read_only" not in data.get("issues", []):
                    return dict(x4_error="x4_incomplete")
            details = [row.copy() for row in data["details"] if row["schema_id"] != "x4.ambient.v1"]
            issues = list(data.get("issues", []))
            for row in details:
                if row["schema_id"] == "x4.trade_offer.v1":
                    row.setdefault("unit_price", None)
                if (probe.stream == "stations" and row["schema_id"] == "x4.station.v1"
                        and row["station_id"] == probe.x4.station_id and "construction" in data):
                    try:
                        row["construction"] = Construction.model_validate(data["construction"])
                    except ValueError:
                        if "construction" not in issues:
                            issues.append("construction")
            return dict(x4_details=details, x4_issues=issues)

    def track(self):
        # A queue entry disappearing does not prove that cargo arrived.
        # Only report observed two-sided deltas. Unknown coverage stays unknown.
        feed = self.feeds["economy"]
        control = self.feeds["control"].rows
        for oid, (record, before) in list(self.pending.items()):
            if record["stage"] == "reserved":
                if feed.event(record):
                    record["stage"] = "unconfirmed"
                continue
            if "o_" + oid in control:
                continue
            amounts = self.amounts(record)
            qty = record["quantity"]
            stage = "unconfirmed"
            if None not in (*amounts, *before):
                diff = amounts[0] - before[0], amounts[1] - before[1]
                if record["side"] == "buy" and diff == (qty, -qty):
                    stage = "loaded"
                elif record["side"] == "sell" and diff == (-qty, qty):
                    stage = "delivered"
            if feed.event(record | dict(stage=stage, source="cargo_delta")):
                del self.pending[oid]

    def amounts(self, record):
        stock = {d["container_id"]: d["quantity"] for d in self.feeds["control"].rows.values()
                 if "container_id" in d and d["ware_id"] == record["ware_id"]}
        return stock.get(record["ship_id"]), stock.get(record["station_id"])

    def actions(self, stream):
        if stream != "control" or not self.campaign or self.bridge.paused or not self.feeds[stream].last.complete:
            return []
        return sorted(self.allowed)

    def save(self, request, status, revision=None, evidence=None):
        receipt = Receipt(operation_id=request.operation_id, digest=request.digest, status=status, revision=revision, evidence=evidence)
        self.receipts[request.operation_id] = receipt.model_dump()
        while len(self.receipts) > 256:
            del self.receipts[next(iter(self.receipts))]
        from .install import write_json
        write_json(self.path, self.receipts)
        return receipt

    def effect(self, route, req):
        old = self.receipts.get(req.operation_id)
        if old:
            if old["digest"] != req.digest:
                raise ValueError("conflict")
            return Receipt.model_validate(old)
        if route == "receipt":
            return Receipt(operation_id=req.operation_id, digest=req.digest, status="unknown", revision=None)

        def reject(reason):
            return self.save(req, "rejected", evidence=rejection(reason))

        if req.expires <= time.time():
            return reject("expired_plan")
        # No message capable of changing the game has been sent yet.
        try:
            self.sample()
        except (GameNotConnected, TimeoutError, OSError):
            return reject("x4_disconnected")
        except (KeyError, ValueError, RuntimeError):
            return reject("x4_incomplete")
        feed = self.feeds["control"]
        if req.epoch != self.epoch or (req.campaign, req.branch, req.session) != feed.last.world():
            return reject("x4_world")
        if self.bridge.paused:
            return reject("x4_paused")
        if not feed.last.complete:
            return reject("x4_incomplete")
        if req.effect.effect not in self.actions(req.stream):
            return reject("x4_unavailable")
        if not feed.matches(req.revision, req.effect):
            try:
                guard(req.effect, feed.versions[feed.revision].values())
            except ValueError as exc:
                return reject(str(exc))
            return reject("stale_target")
        unknown = self.save(req, "unknown")
        if req.expires <= time.time():
            return reject("expired_plan")
        args = dict(operation_id=req.operation_id, campaign=self.campaign,
                    token=self.token, expires=req.expires, effect=req.effect.model_dump(exclude_none=True))
        self.observed = 0
        result = self.bridge.call("action", args, session=req.session)
        if result.get("status") == "rejected":
            return reject(result.get("evidence"))
        if result.get("status") != "accepted":
            return unknown
        proof = self.bridge.call("verify", dict(operation_id=req.operation_id), session=req.session)
        if proof.get("status") != "applied" or not proof.get("evidence"):
            return unknown
        evidence = proof["evidence"]
        if self.bridge.session != req.session or self.epoch != req.epoch:
            return unknown
        # The paired game verified the effect. Persist that proof independently
        # of the next UI/telemetry read (which may stall, exceed a cap or fail).
        receipt = self.save(req, "applied", feed.revision, evidence)
        if isinstance(req.effect, Transfer):
            a = req.effect.arguments
            loading = req.effect.subject == a.to_id
            record = dict(schema_id="x4.transfer_event.v1", stage="reserved", order_id=evidence,
                          source="reservation", ship_id=req.effect.subject, ware_id=a.ware_id,
                          station_id=a.from_id if loading else a.to_id,
                          side="buy" if loading else "sell", quantity=a.quantity)
            if len(self.pending) < 64:
                self.pending[evidence] = record, self.amounts(record)
        return receipt

    def request(self, route, req):
        if req.game != "x4" or req.producer != "marvin_x4" or req.stream not in STREAMS:
            raise ValueError("wrong_target")
        if route in ("action", "receipt"):
            if req.stream != "control":
                raise ValueError("wrong_stream")
            return self.effect(route, req)
        if route == "hello":
            probe = isinstance(req, X4Probe)
            extra = self.sample(req if probe else None)
            feed = self.feeds[req.stream]
            reply = X4Hello if probe else Hello
            return reply(version=1, game="x4", game_version="900", producer=req.producer,
                         producer_version="1", stream=req.stream, stream_epoch=self.epoch,
                         first=feed.position - len(feed.last.records) + 1, last=feed.position,
                         session=self.session, facts_version=1, actions=self.actions(req.stream),
                         schemas=sorted(ADAPTERS["x4_live"].schemas), streams=list(STREAMS), **(extra or {}))
        self.bridge.require_ready()
        if req.epoch != self.epoch or self.bridge.session != self.session:
            raise ValueError("gap")
        return self.feeds[req.stream].read(req.ack, route == "snapshot")


class Handler(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            route = self.path.removeprefix("/v1/")
            size = int(self.headers["Content-Length"])
            if self.path != "/v1/" + route or route not in REQUESTS or not 0 < size <= 8192:
                raise ValueError("frame")
            raw = self.rfile.read(size)
            model = X4Probe if route == "hello" and "x4" in json.loads(raw) else REQUESTS[route]
            req = model.model_validate_json(raw)

            def sign(direction, body):
                prefix = f"{direction}\n{route}\n{req.nonce}\n".encode()
                return hmac.digest(self.server.secret, prefix + body, "sha256").hex()

            if not hmac.compare_digest(sign("request", raw), self.headers.get("X-Gaming-Signature", "")):
                raise ValueError("signature")
            if req.nonce in self.server.seen:
                raise ValueError("replay")
            self.server.seen.append(req.nonce)
            data = self.server.producer.request(route, req).model_dump_json().encode()
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, RecursionError):
            self.server.producer.report(failure=True)
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Gaming-Signature", sign("response", data))
        self.end_headers()
        self.wfile.write(data)


def main():
    config = json.loads(sys.stdin.buffer.readline())
    bridge = GameBridge(Path(config["root"]), config["pair"])
    with HTTPServer(("127.0.0.1", 48766), Handler) as server:
        server.secret = bytes.fromhex(config["secret"])
        server.seen = deque(maxlen=4096)
        server.producer = Producer(bridge, Path(config["journal"]), config["focus"], config["allowed"])
        if config.get("diagnostics"):
            def send(message):
                sys.stdout.buffer.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
                sys.stdout.buffer.flush()
            server.producer.send = send
            kinds = config.get("directory", [])
            server.producer.directory = itertools.cycle(kinds) if kinds else None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        sys.stdin.buffer.read(1)  # EOF on parent exit
        server.shutdown()
        bridge.close()


if __name__ == "__main__":
    main()
