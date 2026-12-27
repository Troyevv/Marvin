"""Local trust for one personal phone. Server-mode console only. Elevated calls still use Windows UAC."""
import secrets
import time
from uuid import uuid4

from marvin.core import phone_access as auth
from marvin.core.operations import canonical
from marvin.core.storage import audit


class Phone:
    def __init__(self, store):
        self.store = store
        self.saved = store.run(auth.read)
        self.tickets = auth.Tickets()
        self.candidates = {}
        self.link = self.opened = self.answered = None
        self.accepted = False

    def panel(self):
        return dict(trusted=self.saved["pin"] if self.saved else "",
                    phones=[dict(label=p["label"],pin=key) for key,p in self.candidates.items()])

    def trust(self, key, enable):
        with self.store.lock:
            if enable:
                phone = self.candidates.get(key)
                if self.saved or not phone or time.monotonic() >= phone["end"]:
                    raise ValueError("conflict")
                saved = {k:v for k,v in phone.items() if k not in ("label","end")}
            else:
                if not self.saved or self.saved["pin"] != key:
                    raise ValueError("conflict")
                saved = None
                if self.link and self.opened:
                    self.link.gateway.commands.session_state(stop=self.opened)
            self.store.run(auth.write, saved)
            self.saved = saved
            self.tickets.invalidate()

    def clear(self):
        with self.store.lock:
            self.link = self.answered = None
            self.candidates = {}
            self.tickets.invalidate()

    def connect(self, link, candidates):
        self.link = link
        self.candidates = {}
        for p in candidates:
            if p["profile"] == link.share_profile and auth.fingerprint(p["point"]) == p["pin"]:
                self.candidates[p["pin"]] = dict(p, end=time.monotonic()+15, source=link.binding)

    def pending(self, db, commands, generation):
        ops = commands.module.jobs.operations
        for row in db.execute("""SELECT id,epoch FROM operations WHERE state='awaiting_approval'
                AND kind='windows_command' AND NOT EXISTS
                (SELECT 1 FROM operation_proposals WHERE operation_id=operations.id) ORDER BY rowid"""):
            op = ops._view(db,row[0])
            eligible = (commands.admin_sources.get(row[0]) == generation if op.plan.elevation
                        else op.plan.tunnel_generation == generation and op.plan.verification_code)
            if eligible and op.plan.expires > time.time():
                ops._authorize(db,op,row[1])
                return op

    def snapshot(self, link, commands):
        generation = link.command_generation
        if not commands._current(generation):
            raise ValueError("cancelled")
        epoch = commands.check()
        state = commands.session_state()
        active = commands.session
        if active and active.generation != generation:
            raise ValueError("conflict")
        pending = self.store.run(self.pending, commands, generation)
        binding = (generation, epoch, self.saved["pin"], link.measurement_generation,
                   pending.digest if pending else "", state.get("id"), state.get("revision"))
        if not self.tickets.current(binding):
            data = dict(until=int(active.expires) if active else 0)
            choices = {"stop":None} if active else {"open":None}
            end = None
            if pending:
                plan = pending.plan
                end = plan.expires
                if plan.elevation:
                    choices.pop("open",None)
                data.update(operation=plan.operation_id,deadline=end,
                            command=canonical(dict(plan.steps[0].model_dump(), elevated=plan.elevation)))
                choices.update(once=None,deny=None)
            self.tickets.issue(binding,link.device,data,choices,expires=end)
        return binding,pending

    def exchange(self, link, incoming=None):
        with self.store.lock:
            if incoming is not None:
                self.connect(link,incoming["phones"])
            saved = self.saved
            if not saved or self.link is not link:
                return {}
            phone = self.candidates.get(saved["pin"])
            if not phone or any(phone.get(k) != v for k,v in saved.items()) or phone["end"] <= time.monotonic():
                return {}
            commands = link.gateway.commands
            try:
                binding,pending = self.snapshot(link,commands)
                if incoming and incoming.get("decision"):
                    decision = auth.Decision.model_validate(incoming["decision"])
                    if decision.ticket != self.answered:
                        self.answered,self.accepted = decision.ticket,False
                        self.tickets.consume(binding,saved["point"],decision)
                        self.apply(commands,pending,decision.choice,link.command_generation)
                        self.accepted = True
                        self.snapshot(link,commands)
                return dict(device=saved["device"], pin=saved["pin"], generation=link.measurement_generation,
                            view=self.tickets.view,answered=self.answered,accepted=self.accepted)
            except ValueError:
                return {}

    def apply(self, commands, pending, choice, generation):
        if choice == "stop":
            commands.stop_session()
        elif pending:
            commands.module.jobs.operations.decide(pending.plan.operation_id, pending.digest, choice != "deny",
                                                   start_session=choice=="open", minutes=120)
            if choice == "open":
                self.opened = pending.plan.operation_id
        elif choice == "open":
            from marvin.system.commands import CommandSession
            if commands.session or not commands._current(generation):
                raise ValueError("conflict")
            active = CommandSession(uuid4().hex, f"{secrets.randbelow(1000000):06}", commands.check(),
                                    time.time()+7200,time.monotonic()+7200,generation)
            self.store.run(audit,"operation.session_started_phone",active.root)
            commands.session = active
            self.opened = active.root
        else:
            raise ValueError("invalid_argument")
