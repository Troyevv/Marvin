# Passive QA timings in disposable packages only, no fields from the profile.
def qa_event(stage, **fields):
    root = os.environ.get("MARVIN_QA_PANEL_TRACE")
    if not root:
        return
    line = dict(stage="qa."+stage, monotonic_ns=time.monotonic_ns(), pid=os.getpid(), **fields)
    with (Path(root) / ("qa-%s.jsonl" % os.getpid())).open("a",encoding="utf-8") as f:
        f.write(json.dumps(line)+"\n")

if os.environ.get("MARVIN_QA_PANEL_TRACE"):
    qa_event("site")
    if "marvinapp" in str(sys.executable).lower():
        from marvin.ui.panel import RuntimePanel
        from marvin.updates import transaction as txn
        real_request = RuntimePanel.request
        real_display = RuntimePanel.display
        real_spawn = txn.spawn_worker
        def qa_request(self,op,*args,**kwargs):
            if op=="status" and getattr(self,"return_after_update",False):
                qa_event("status_request",visible=self.window.isVisible(),journal=txn.JOURNAL.exists())
            return real_request(self,op,*args,**kwargs)
        def qa_display(self,data):
            if getattr(self,"return_after_update",False):
                qa_event("status_reply",modules="modules" in data,probe="nonce" in data,journal=txn.JOURNAL.exists())
            return real_display(self,data)
        def qa_spawn(*args,**kwargs):
            qa_event("spawn_begin")
            child=real_spawn(*args,**kwargs)
            qa_event("spawn_return",worker_pid=child.pid)
            return child
        RuntimePanel.request=qa_request
        RuntimePanel.display=qa_display
        txn.spawn_worker=qa_spawn
