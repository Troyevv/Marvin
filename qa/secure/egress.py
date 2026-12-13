"""Last-write experiment. Peer and connection are supplied by the trusted fixture.
No HTTP listener, tunnel integration, session persistence, payload queue or cache.
"""
from collections import Counter, deque
from dataclasses import dataclass
import json
import socket

from broker import check, RIGHTS


@dataclass(frozen=True, repr=False)
class Ticket:
    grant: object
    route: object
    method: str
    rpc_id: int
    retry: bool = False


class Outbox:
    def __init__(self, broker, sock, peer):
        self.b = broker
        self.pending = deque()
        self.events = Counter()
        self.bind(sock, peer)

    def bind(self, sock, peer):
        sock.setblocking(False)
        with self.b.access.lock:
            self.tx = sock
            self.peer = peer
            self.route = object()

    def enqueue(self, method, rpc_id):
        b = self.b
        with b.access.lock:
            check(method in ('summary','C','D','F') and type(rpc_id) is int and 0 <= rpc_id < 2**31)
            check(len(self.pending)<8 and b.live and b.permit and b.permit[:2]==(b.sid,self.peer))
            check(b.access.generation(*RIGHTS)==b.binding0.permission)
            self.pending.append(Ticket(b.permit[2],self.route,method,rpc_id))

    def flush_one(self, *, pause=None, test_fault=None):
        # Single writer. Each attempt reconstructs an answer from the original ticket.
        b = self.b
        with b.access.lock:
            if not self.pending:
                return 'empty'
            ticket = self.pending.popleft()
            peer = self.peer
        result = 'blocked'

        def write(payload):
            nonlocal result
            # Called synchronously under the final LocalAccess + FileScope locks.
            body = json.dumps({'jsonrpc':'2.0','id':ticket.rpc_id,
                               'result':{'content':[{'type':'text','text':payload}]}},
                              separators=(',',':')).encode('ascii')
            frame = (b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n'
                     b'Cache-Control: no-store\r\nContent-Length: '+str(len(body)).encode()+
                     b'\r\n\r\n'+body)
            check(len(frame)<=32768 and self.route is ticket.route and self.peer==peer)
            check(b.permit and b.permit[2] is ticket.grant and b.p.poll() is None)
            try:
                # Lab faults are local test arguments, never read from a request.
                if test_fault=='busy':
                    raise BlockingIOError()
                n = self.tx.send(frame[:8] if test_fault=='partial' else frame)
            except BlockingIOError:
                if not ticket.retry and len(self.pending)<8:
                    self.pending.append(Ticket(ticket.grant,ticket.route,ticket.method,ticket.rpc_id,True))
                    result = 'retry'
                return
            except OSError:
                self.route=object()
                self.tx.close()
                return
            if n!=len(frame):
                # Bytes already accepted by the OS cannot be withdrawn. Never replay.
                self.route=object()
                self.tx.close()
                result='incomplete'
                return
            result='sent'

        try:
            check(self.route is ticket.route)
            b.publish(peer,b.sid,ticket.method,write,admitted=ticket.grant,before_commit=pause)
        except Exception:
            # Only a fixed local metric. Never echo OS messages, paths or response bytes.
            result='blocked'
        self.events[result]+=1
        return result
