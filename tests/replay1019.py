"""Isolated Windows replay. Only Journal/Status files drive the product.
The UI observer samples QML properties and captures the HUD after presentation.
"""
import ctypes
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, UTC, timedelta
from pathlib import Path

assert os.name == 'nt' and os.environ.get('RUNNER_ENVIRONMENT') == 'github-hosted'
script = Path(__file__).resolve()
output = script.parents[1] / 'audit/result'
clock = time.monotonic


def peer():
    from PySide6.QtWidgets import QApplication, QWidget
    from PySide6.QtCore import QTimer
    import win32gui
    app = QApplication([])
    w = QWidget()
    w.setWindowTitle("Replay foreground fixture")
    w.resize(980, 650)
    w.show()
    def focus():
        if win32gui.GetForegroundWindow() != int(w.winId()):
            w.raise_()
            w.activateWindow()
            try:
                win32gui.SetForegroundWindow(int(w.winId()))
            except Exception:
                pass
        else:
            Path(sys.argv[2]).touch()
            return
    timer = QTimer()
    timer.timeout.connect(focus)
    timer.start(400)
    focus()
    app.exec()


def panel(*args):
    from marvin.ui import panel as ui
    init = ui.RuntimePanel.__init__
    def start(self, *a, **kw):
        init(self, *a, **kw)
        observe(self)
    ui.RuntimePanel.__init__ = start
    ui.run_panel(*args)


def observe(p):
    from PySide6.QtCore import QObject, QTimer, Qt
    host = p.flight_host
    field = host.field
    def child(key):
        return field.findChild(QObject, 'terminal' + key)
    arc = child('FieldArc')
    labels = {x: child('Hud' + x) for x in ('Count','Measure','Remaining','Species','Cue')}
    trace = (p.profile/'hud.jsonl').open('a', encoding='utf8')
    request = p.profile/'capture'
    last, last_at = None, 0
    def sample(frame=False):
        nonlocal last, last_at
        packet = p.terminal.packet
        keys = 'cycle_id source_time observation_seq quality reason count distances nearest remaining threshold fraction ready transport name'
        row = {k: packet.get(k) for k in keys.split()}
        row.update({k:v.property('text') for k,v in labels.items()})
        row.update(visible=field.isVisible(), exposed=field.isExposed(), command=host.command.isVisible(),
                   title=field.title(), ratio=arc.property('ratio'), theme=p.prefs.assistant,
                   active=host.state.view().get('active'), context=bool(p.terminal.context))
        now = clock()
        if frame or last != row or now-last_at > .45:
            print(json.dumps(dict(row, t=now, frame=frame)), file=trace, flush=True)
            last, last_at = row, now
        if not frame and request.exists() and field.isExposed():
            key = request.read_text().strip()
            if key.isalnum():
                request.unlink()
                field.grabWindow().save(str(output/(p.prefs.assistant+'-'+key+'.png')))
    p.observer = QTimer(p)
    p.observer.timeout.connect(sample)
    p.observer.start(40)
    field.frameSwapped.connect(lambda: sample(True), Qt.ConnectionType.QueuedConnection)
    sample()


def wait(fn, timeout):
    end = clock()+timeout
    while clock() < end:
        if fn():
            return True
        time.sleep(.025)
    return False


def stamp(t):
    return t.isoformat(timespec='microseconds').replace('+00:00','Z')


def distance(r, a, b):
    def unit(lat, lon):
        x,y = math.radians(lat), math.radians(lon)
        return math.cos(x)*math.cos(y), math.cos(x)*math.sin(y), math.sin(x)
    return 2*r*math.asin(math.dist(unit(*a),unit(*b))/2)


def replay(root, theme):
    from marvin.core import ipc
    from marvin.core.config import prepare_profile
    from marvin.core.component import MSI_SHA256
    from marvin.core.storage import Store
    profile, folder = root/theme, root/(theme+'logs')
    prepare_profile(profile)
    folder.mkdir()
    with closing(Store(profile,'core')) as store:
        store.run(lambda db: db.executemany('INSERT OR REPLACE INTO module_policy VALUES (?,?)',
                                            [('edgpt',1),('dot',0),('codex',0)]))
        store.run(lambda db: db.execute("INSERT OR REPLACE INTO local_preferences VALUES ('journal_folder',?)",
                                        (str(folder),)))
    (profile/'helper-install-declined').write_text(MSI_SHA256)
    (profile/'appearance.json').write_text(json.dumps(dict(assistant=theme, startHidden=True,
                                                           gameplayAnchor=4, animations=True)))
    def event(t, kind, **kw):
        with (folder/'Journal.replay.log').open('a',encoding='utf8') as f:
            print(json.dumps(dict(timestamp=stamp(t),event=kind,**kw)),file=f)
    def now():
        return datetime.now(UTC)
    event(now(),'Fileheader',gameversion='4.4.0.3',build='r330683/r0',part=1)
    event(now(),'NewCommander',FID='F-TEST',Name='Pilot')
    event(now(),'LoadGame',FID='F-TEST',Commander='Pilot',Ship='python',ShipID=42,Credits=10000)
    event(now(),'Location',StarSystem='Initial',SystemAddress=91,StarPos=[0,0,0])
    (folder/'Status.json').write_text(json.dumps(dict(timestamp=stamp(now()),event='Status',Flags=0)))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    proc=subprocess.Popen([sys.executable,'-I','-X','utf8','-B',script,'runtime','--profile',profile,'--port',str(port)])
    log=profile/'hud.jsonl'
    records=[]
    checks=[]
    errors=[]
    offset=0
    def latest():
        nonlocal offset
        if log.exists():
            with log.open('rb') as f:
                f.seek(offset)
                for line in f:
                    if line.endswith(b'\n'):
                        records.append(json.loads(line))
                        offset+=len(line)
        return records[-1] if records else {}
    def check(ok,*detail):
        if not ok:
            errors.append(detail)
            print(theme,'FAIL',*detail,flush=True)
    def capture(label):
        pending=profile/'pending'
        pending.write_text(label)
        pending.replace(profile/'capture')
        check(wait(lambda: (output/(theme+'-'+label+'.png')).exists(),1),label,'capture')
    def send(t,row):
        _,kind,*data=row
        if kind=='Discovery':
            a,b,name,entry=data
            event(t,'CodexEntry',BodyID=2,SystemAddress=address,System=system,Name=name,
                  Category='$Codex_Category_Biology;',SubCategory='$Codex_SubCategory_Organic_Structures;',
                  Latitude=a,Longitude=b,EntryID=entry)
        elif isinstance(kind,str):
            event(t,'ScanOrganic',SystemAddress=address,Body=2,ScanType=kind,
                  Genus=data[0],Species=data[1],Variant=data[2])
        else:
            b,flags,flags2=data
            payload=dict(timestamp=stamp(t),event='Status',BodyName=body,PlanetRadius=radius,
                         Flags=flags,Flags2=flags2,Latitude=kind,Longitude=b)
            path=folder/'Status.json'
            tmp=folder/'next.tmp'
            tmp.write_text(json.dumps(payload),encoding='utf8')
            for n in range(50):
                try:
                    tmp.replace(path)
                    break
                except PermissionError:
                    time.sleep(.01)
            else:
                raise RuntimeError('Status replacement')
    try:
        assert wait(lambda: latest().get('context') or proc.poll() is not None,35),latest()
        assert proc.poll() is None
        print(theme,'startup',latest(),flush=True)
        paths=json.loads(script.with_name('paths277.json').read_text())
        # Synthetic controls: change only the offset of discovery time relative to the scan.
        for delta in (-1,0):
            foot=[0.,0.,2097158,33041]
            paths.append(dict(radius=1e6,rows=[
                [0,*foot],[2+delta,'Discovery',0.,math.degrees(3/1e6),*paths[2]['rows'][1][4:]],
                [2,*foot],[2,*paths[2]['rows'][2][1:]],[3,*foot],[4,0.,math.degrees(501.5/1e6),*foot[2:]]]))
        for g,group in enumerate(paths):
            address=101+g
            system='Test '+str(g)
            body=system+' 2'
            radius,rows=group['radius'],group['rows']
            event(now(),'Location',SystemAddress=address,StarSystem=system,Body=body,BodyID=2,
                  BodyType='Planet',StarPos=[address,1,1])
            event(now(),'Scan',SystemAddress=address,BodyName=body,BodyID=2,
                  PlanetClass='Rocky body',Landable=True,Radius=radius)
            event(now(),'Disembark',SystemAddress=address,Body=body,BodyID=2,OnPlanet=True)
            time.sleep(1.35)
            anchors=[]
            start=now()
            for i,row in enumerate(rows):
                sec,kind,*data=row
                t=start+timedelta(seconds=sec*(.04 if g<2 else 1))
                if g==2 and i>=3:
                    t=start+timedelta(seconds=10+(sec-16)*.08+(71.76 if i>=7 else 0))
                time.sleep(max(0,(t-now()).total_seconds()))
                if g==2 and i==7:
                    time.sleep(max(0,78-(clock()-pause)))
                    last=latest()
                    held=records[marker:]
                    print(theme,'pause',clock()-pause,len(held),last,flush=True)
                    check(len(held)>100 and last.get('quality')=='held' and all(
                        q['visible'] and q['Measure']=='49' and q['quality'] in ('fresh','held')
                        and q['observation_seq']==seq for q in held),'stationary')
                    capture('pause')
                latest()
                index=len(records)
                send(t,row)
                if kind=='Discovery':
                    time.sleep(.25)
                    continue
                if kind=='Analyse':
                    anchors=[]
                    check(wait(lambda: not latest().get('visible') and not latest().get('count'),4),g,i,'analyse')
                    print(theme,g,i,'Analyse',latest()['visible'],flush=True)
                    continue
                if isinstance(kind,str):
                    ref={(0,3):2,(0,15):14,(0,24):23,(0,31):30,(0,40):39,(0,48):47,
                         (1,3):4,(1,12):11,(1,24):23,(2,2):1,(3,3):2,(4,3):2}[g,i]
                    # Stratum discovery is a reference for reproduction only. Test its provenance separately.
                    anchors.append(rows[ref][2:4] if g==2 else rows[ref][1:3])
                    taxon,threshold=next((x,y) for x,y in [('Tubus',800),('Tussock',200),('Fonticul',500),('Stratum',500)]
                                         if x in data[0])
                else:
                    pos=row[1:3]
                    target=t
                    if g==2 and i==6:
                        pause=clock()
                    if not anchors:
                        time.sleep(1.2)
                        continue
                count=len(anchors)
                def received():
                    q=latest()
                    return (q.get('visible') and q['exposed'] and q['count']==count and q['source_time']
                            and datetime.fromisoformat(q['source_time'])==target and taxon.lower() in q['Species'].lower())
                ok=wait(received,4 if isinstance(kind,str) else 1.4)
                time.sleep(.29)
                q=latest()
                if not ok:
                    check(False,g,i,'delivery',q)
                    if len(errors)>=4:
                        raise AssertionError('missing HUD')
                values=[distance(radius,pos,a) for a in anchors]
                expected=[math.floor(d) for d in values] if count<3 else []
                def compact(key):
                    return ''.join(q[key].split())
                check(q['theme']==theme and theme.upper() in q['title'] and not q['command'] and
                      compact('Count')==str(count)+'/3' and q['threshold']==threshold,g,i,'HUD',q)
                if expected:
                    nearest=min(expected)
                    check(q['distances']==expected and q['nearest']==nearest and compact('Measure')==str(nearest)
                          and q['ready']==(nearest>=threshold) and q['remaining']==max(0,threshold-nearest)
                          and compact('Remaining')==str(max(0,threshold-nearest))+'м'
                          and abs(q['ratio']-min(1,min(values)/threshold))<1e-5,g,i,'distance',expected,q)
                else:
                    check(q['quality']=='analysis' and compact('Measure')=='—',g,i,'third',q)
                checks.append(dict(group=g,index=i,expected=expected,**q))
                if isinstance(kind,str) or g>=2:
                    print(theme,g,i,q['Species'],q['Count'],expected,q['distances'],q['Measure'],q['quality'],q['ready'],flush=True)
                if isinstance(kind,str) or g>=3 and i==5 or g==2 and i in (3,7):
                    capture('g%di%d'%(g,i))
                if g==2 and i==6:
                    marker,seq=len(records),q['observation_seq']
                if g==2 and i==3:
                    steps=[x for x in records[index:] if x['frame'] and x['observation_seq']==q['observation_seq']]
                    ratios=[x['ratio'] for x in steps]
                    print(theme,'arc',[(round(x['t']-steps[0]['t'],3),x['ratio'],x['Measure']) for x in steps],flush=True)
                    check(len(set(ratios))>=3 and ratios==sorted(ratios) and
                          all(x['Measure']==q['Measure'] for x in steps),'arc')
        event(now(),'Shutdown')
        check(wait(lambda: not latest()['visible'],4),'shutdown')
    finally:
        try:
            ipc.request(profile,'shutdown')
            proc.wait(12)
        except Exception:
            proc.kill()
        latest()
        print(theme,len(checks),'checkpoints',len(errors),'errors',flush=True)
        (output/(theme+'.json')).write_text(json.dumps(dict(checks=checks,trace=records,errors=errors)),encoding='utf8')
    return len(errors)


def driver():
    from PySide6.QtCore import QCoreApplication
    app=QCoreApplication([])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        root=Path(temp)
        exe=Path(sys.executable)
        shutil.copytree(exe.parent,root/'fixture')
        alias=root/'fixture/EliteDangerous64.exe'
        shutil.copyfile(exe,alias)
        marker=root/'ready'
        peer_proc=subprocess.Popen([alias,'-I','-X','utf8','-B',script,'peer',marker])
        try:
            assert wait(marker.exists,20),'fixture foreground'
            failures=sum(replay(root,theme) for theme in ('marvin','covas'))
            assert not failures,failures
        finally:
            peer_proc.kill()
            peer_proc.wait()


if __name__=='__main__':
    if sys.argv[1]=='peer':
        peer()
    elif sys.argv[1]=='runtime':
        from marvin import runtime
        assert Path(runtime.__file__).is_relative_to(script.parents[1]/'bundle')
        runtime.run_panel=panel
        del sys.argv[1]
        runtime.main()
    else:
        driver()
