// Same queue and permission checks as the portal, on a Unix socket for the
// authenticated device link. No HTTP handler, extra history or proxy tokens.
import {createHash} from 'node:crypto';
import {chmodSync, lstatSync, unlinkSync} from 'node:fs';
import {createServer} from 'node:net';
import {richResponse} from './phone-rich.mjs';

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const digest = /^[a-f0-9]{64}$/;
const actions = {
  sync: [], list: [], read: ['thread'], send: ['thread', 'text', 'model', 'request'],
  cancel: ['thread', 'id', 'request'], approve: ['thread', 'id', 'request', 'ticket'],
  deny: ['thread', 'id', 'request', 'ticket'],
};
const common = ['version', 'action', 'device', 'profile', 'assignment', 'since'];
const hash = s => createHash('sha256').update(s).digest('hex');
const size = data => Buffer.byteLength(JSON.stringify(data));
const text = (s, limit) => typeof s === 'string' && s.length <= limit && s.trim() && !/\p{Cs}/u.test(s);
const short = (s, n) => typeof s === 'string' ? s.slice(0, n).replace(/\p{Cs}/gu, '�') : '';
const active = j => ['queued', 'running', 'waiting'].includes(j.status);
const matches = (pattern, s) => typeof s === 'string' && pattern.test(s);
const error = code => ({version: 1, error: code});
const maxReply = 255 * 1024; // Leave room for the link scope, version hash and framing.

function valid(r) {
  if (r?.version !== 1 || typeof r.action !== 'string' || !Object.hasOwn(actions, r.action) ||
      !matches(uuid, r.device) || !matches(uuid, r.profile) || !matches(digest, r.assignment) ||
      !Number.isSafeInteger(r.since) || r.since < 0) return false;
  const keys = actions[r.action];
  return Object.keys(r).every(k => common.includes(k) || keys.includes(k)) &&
    (!keys.includes('request') || matches(uuid, r.request)) &&
    (!keys.includes('id') || matches(uuid, r.id)) &&
    (!keys.includes('ticket') || matches(digest, r.ticket)) &&
    (!keys.includes('thread') || matches(uuid, r.thread)) &&
    (r.action !== 'send' || (text(r.text, 6000) && (r.model === undefined || text(r.model, 160))));
}

// Used by the portal too. A "direct" diagnostic is still a member's private
// job. A phone that loses its owner role loses access to privileged history.
export function phoneJobAllowed(job, peer, owner, since) {
  if (!job.peer?.startsWith('member-')) return job.peer === peer || owner(peer);
  // A→B→A on a handset invalidates prior local turns. It must not hide
  // unrelated work (e.g. the owner's desktop approval) on that handset.
  if (job.peer === peer && since != null && !(job.createdAt > since)) return false;
  if (job.readOnly) return job.peer === peer;
  return owner(peer) && owner(job.peer);
}

function inventory(modelSnapshot) {
  let list = [], refresh, until = 0;
  return async wait => {
    if (Date.now() >= until && !refresh) {
      refresh = Promise.resolve().then(() => modelSnapshot(AbortSignal.timeout(2000))).then(snapshot => {
        list = snapshot.models.filter(m => text(m.id, 160) && text(m.name, 160)).slice(0, 100)
          .map(m => ({id: m.id, name: m.name, group: short(m.group, 120),
            blocked: !!m.blocked, loaded: !!m.loaded}));
        until = Date.now() + 30000;
      }).catch(() => {
        list = [];
        until = Date.now() + 5000;
      }).finally(() => { refresh = undefined; });
    }
    if (wait && refresh) await refresh;
    return list;
  };
}

function bodyFor(r, history, validate) {
  const body = {model: r.model ?? 'auto', context: '', messages: [{role: 'user', content: r.text}]};
  // Submit complete, verified turns only. The queue caps a turn at 15
  // messages and 48,000 bytes, including serialized metadata.
  for (const row of history) {
    if (row.kind !== 'chat' || row.direct || row.status !== 'done' || !text(row.answer, 6000) ||
        !text(row.question, 6000)) continue;
    const pair = [{role: 'user', content: row.question}, {role: 'assistant', content: row.answer}];
    if (body.messages.length >= 15 || size(body) + size(pair) > 47900) break;
    body.messages.unshift(...pair);
  }
  body.messages = validate(body);
  return body;
}

function pendingFor(queue, peer, scope, rows) {
  const plans = new Map();
  for (const p of queue.mobileDecision({action: 'pending'}, peer).items) {
    const row = rows.find(j => j.id === p.id && j.status === 'waiting');
    const a = row?.approval;
    if (!a || p.title !== a.title || p.detail !== a.detail || p.expires !== a.expires ||
        !text(p.title, 32000) || !(p.detail === '' || text(p.detail, 32000)) || !text(p.decision, 256) ||
        !Number.isSafeInteger(p.expires) || p.expires <= Date.now() ||
        (a.command != null && !text(a.command, 32000))) continue;
    // The real decision token stays inside this process. Bind the phone's
    // confirmation to the complete presentation, identity and expiry.
    const visible = {title: p.title, detail: p.detail, command: a.command ?? '', expires: p.expires};
    const ticket = hash(JSON.stringify([peer, scope, p.id, row.threadId, visible, p.decision]));
    plans.set(p.id, {approval: {...visible, ticket}, decision: p.decision});
  }
  return plans;
}

function stepsFor(events) {
  const steps = new Map();
  for (const {step} of events) {
    if (step?.id == null || !step.label || !step.state) continue;
    steps.set(step.id, {label: short(step.label, 160), state: short(step.state, 32), detail: short(step.detail, 320)});
  }
  return [...steps.values()].slice(-100);
}

function jobFor(row, plan) {
  const events = row.events || [];
  const answer = events.filter(e => typeof e.text === 'string').map(e => e.text).join('');
  return {
    id: row.id, thread: row.threadId, status: row.status,
    question: short(row.question, 6000), answer: short(answer || row.answer, 32000),
    phase: short(row.phase, 320), created: row.createdAt, at: row.updatedAt,
    model: short(row.selectedModel || row.model, 160),
    error: short(row.error, 1200),
    can_cancel: row.status !== 'waiting' && !!row.canCancel,
    steps: stepsFor(events), approval: plan?.approval, rich_response: richResponse(events),
  };
}

function view(home, r, peer, owner) {
  const {jobs, canManage} = home.queue.request(peer, undefined, undefined, r.since);
  if (owner !== canManage) throw Object.assign(Error(), {code: 403});
  const rows = jobs.filter(j => j.kind === 'chat' ? j.readOnly === !owner :
    owner && ['incident', 'schedule'].includes(j.kind));
  const plans = owner ? pendingFor(home.queue, peer, r.assignment, rows) : new Map();
  return {rows, plans};
}

function present(queue, peer, owner, {rows, plans}, models, thread) {
  const notices = [], threads = new Map();
  for (const j of rows) {
    const pending = plans.has(j.id);
    if (pending || ['done', 'failed'].includes(j.status)) {
      notices.push({id: j.id, thread: j.threadId, type: pending ? 'approval' : 'answer',
        at: pending ? j.updatedAt : j.finishedAt || j.updatedAt});
    }
    if (!models) continue;
    const t = threads.get(j.threadId);
    if (!t || j.updatedAt > t.at) {
      threads.set(j.threadId, {thread: j.threadId, title: short(j.question, 120),
        at: j.updatedAt, status: j.status});
    } else t.title = short(j.question, 120);
  }
  notices.sort((a, b) => a.type === b.type ? b.at - a.at : a.type === 'approval' ? -1 : 1);
  const out = {version: 1, owner, notices: notices.slice(0, 100)};
  if (!models) return out;
  out.models = [];
  out.threads = [];
  if (thread) {
    out.thread = thread;
    out.jobs = [];
    // The portal may queue a later turn before a decision is made. Bring
    // unresolved decisions to the end of the transcript for the decision bar.
    const turns = rows.filter(j => j.threadId === thread)
      .sort((a, b) => Number(plans.has(b.id)) - Number(plans.has(a.id)));
    for (const row of turns) {
      if (out.jobs.length === 32) { out.truncated = true; break; }
      const job = jobFor(queue.request(peer, row.id), plans.get(row.id));
      const room = maxReply - size(out) - 128;
      if (size(job) > room && !out.jobs.length) {
        // Never shorten the plan that is being signed.
        out.truncated = true;
        delete job.rich_response;
        job.steps = job.steps.slice(-4);
        while (job.answer && size(job) > room) job.answer = short(job.answer, job.answer.length >> 1);
      }
      if (size(job) > room) { out.truncated = true; break; }
      out.jobs.unshift(job);
    }
    if (!out.jobs.length) return error(threads.has(thread) ? 'unavailable' : 'stale');
  }
  let room = maxReply - size(out) - 64;
  const ordered = [...threads.values()].sort((a, b) => b.at - a.at);
  for (const [target, source] of [[out.threads, ordered], [out.models, models]]) {
    for (const item of source) {
      const bytes = size(item) + 1;
      if (target.length === 100 || room < bytes) { out.truncated = true; break; }
      target.push(item);
      room -= bytes;
    }
  }
  return out;
}

export function createPhoneChat(home, {modelSnapshot, validate}) {
  const catalogue = inventory(modelSnapshot);
  const requests = new Set();
  let seen;
  home.lab.phoneChatOnline = () => {
    const phone = home.lab.phone();
    return !!phone && phone.binding === seen?.binding && phone.device_id === seen?.device &&
      Date.now() - seen.at < 60000;
  };
  return async r => {
    let mutated = false;
    try {
      if (!valid(r)) return error('invalid');
      const binding = hash(r.device + '/' + r.profile);
      const peer = 'member-' + binding;
      const owner = home.owner(peer);
      const manual = r.action === 'send' && r.model !== undefined && r.model !== 'auto';
      const models = r.action === 'sync' ? null : await catalogue(r.action === 'list' || manual);
      // Synchronous from authorization through mutation and reply. No model
      // generation, device discovery or network await inside this section.
      const phone = home.lab.phone();
      if (owner !== home.owner(peer) || owner !== (phone?.device_id === r.device && phone.binding === binding)) {
        return error('forbidden');
      }
      let data = view(home, r, peer, owner);
      let thread = r.thread;
      if (r.request) {
        const key = peer + '/' + r.request;
        if (requests.has(key)) return error('unknown');
        const {rows, plans} = data;
        let change;
        if (r.action === 'send') {
          if (manual && !models.some(m => m.id === r.model && !m.blocked)) return error('unavailable');
          const previous = rows.filter(j => j.threadId === thread);
          if (previous.some(active)) return error('busy');
          const body = bodyFor(r, previous, validate);
          change = () => home.queue.request(peer, undefined, {threadId: thread, body, readOnly: !owner});
        } else {
          if (!owner && r.action !== 'cancel') return error('forbidden');
          const row = rows.find(j => j.id === r.id);
          if (!row || (thread && thread !== row.threadId)) return error('stale');
          thread = row.threadId;
          if (r.action === 'cancel') {
            if (!row.canCancel || row.status === 'waiting') return error('stale');
            change = () => home.queue.request(peer, 'cancel', {id: row.id});
          } else {
            const plan = plans.get(row.id);
            if (!plan || plan.approval.ticket !== r.ticket) return error('stale');
            change = () => home.queue.mobileDecision({action: r.action, id: row.id, decision: plan.decision}, peer);
          }
        }
        // Suppress duplicate IPC deliveries in this process. Neither the
        // caller nor this adapter retries an ambiguous request on restart.
        requests.add(key);
        if (requests.size > 512) requests.delete(requests.values().next().value);
        mutated = true;
        change();
        data = view(home, r, peer, owner);
      }
      const result = present(home.queue, peer, owner, data, models, thread);
      if (owner && !result.error) seen = {binding, device: r.device, at: Date.now()};
      return mutated && result.error ? error('unknown') : result;
    } catch (e) {
      const code = {400: 'invalid', 403: 'forbidden', 404: 'stale', 409: 'busy', 429: 'busy'}[e?.code];
      return error(code || (mutated ? 'unknown' : 'unavailable'));
    }
  };
}

export function acceptPhoneRequest(socket, handle) {
  let buffer = Buffer.alloc(0), finished = false;
  const reply = obj => {
    const data = JSON.stringify(obj);
    socket.end((Buffer.byteLength(data) > maxReply ? JSON.stringify(error('unknown')) : data) + '\n');
  };
  socket.on('error', () => socket.destroy());
  socket.setTimeout(5000, () => socket.destroy());
  socket.on('data', async chunk => {
    if (finished) return;
    buffer = Buffer.concat([buffer, chunk]);
    const end = buffer.indexOf(10);
    if (end < 0 && buffer.length <= 49152) return;
    finished = true;
    if (end !== buffer.length - 1 || end > 49152) return reply(error('invalid'));
    let request;
    try {
      request = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(buffer.subarray(0, end)));
    } catch { return reply(error('invalid')); }
    try { reply(await handle(request)); } catch { reply(error('unknown')); }
  });
  socket.once('end', () => { if (!finished) reply(error('invalid')); });
}

export async function attachPhoneChat(home) {
  if (home.queue?.request?.length !== 4) throw Error('Phone chat requires the staged portal queue');
  const path = '/run/marvin-agent/chat.sock';
  const dir = lstatSync('/run/marvin-agent');
  const old = lstatSync(path, {throwIfNoEntry: false});
  if (!dir.isDirectory() || dir.uid !== process.getuid() || (dir.mode & 0o7777) !== 0o2710 ||
      (old && (!old.isSocket() || old.uid !== dir.uid || old.gid !== dir.gid))) throw Error('Invalid socket path');
  const handle = createPhoneChat(home, await import('./assistant.mjs'));
  if (old) unlinkSync(path);
  const server = createServer({allowHalfOpen: true}, socket => acceptPhoneRequest(socket, handle));
  server.maxConnections = 16;
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(path, () => {
      try {
        const meta = lstatSync(path);
        if (!meta.isSocket() || meta.uid !== dir.uid || meta.gid !== dir.gid) throw Error('Invalid socket owner');
        chmodSync(path, 0o660);
        resolve(server);
      } catch (e) { server.close(); reject(e); }
    });
  });
}
