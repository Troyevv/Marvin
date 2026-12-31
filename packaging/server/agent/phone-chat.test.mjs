import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {EventEmitter} from 'node:events';
import test from 'node:test';
import {acceptPhoneRequest, createPhoneChat, phoneJobAllowed} from './phone-chat.mjs';
import {richResponse} from './phone-rich.mjs';
import {transform, upgrade, withChatContext} from './integrate.mjs';

const hash = s => createHash('sha256').update(s).digest('hex');
const phone = () => ({version: 1, device: randomUUID(), profile: randomUUID(), since: 0, assignment: hash(randomUUID())});
const binding = f => hash(f.device + '/' + f.profile);
const peer = f => 'member-' + binding(f);
const send = (f, thread = randomUUID()) => ({...f, action: 'send', thread, text: 'Сообщение', request: randomUUID()});
const read = (f, thread) => ({...f, action: 'read', thread});
const decision = (f, job, action = 'approve') => ({...f, action, request: randomUUID(),
  id: job.id, thread: job.thread, ticket: job.approval.ticket});

// Synthetic queue with the same public shape as the portal. No real agent,
// user state, system commands or model calls are needed in CI.
function fixture(snapshot) {
  const main = phone(), family = phone(), jobs = [], calls = [];
  let selected = main;
  const owner = key => key === 'desktop' || (selected && key === peer(selected)) || false;
  const lab = {phone: () => selected && {device_id: selected.device, binding: binding(selected)}};
  const create = (options = {}) => {
    const row = {id: randomUUID(), threadId: randomUUID(), kind: 'chat', status: 'done', model: 'auto',
      question: 'Вопрос', answer: 'Ответ', createdAt: Date.now(), updatedAt: Date.now(),
      readOnly: false, peer: 'desktop', events: [], ...options};
    jobs.unshift(row);
    return row;
  };
  const queue = {
    request(key, path, input, since) {
      if (input) {
        calls.push({key, path, input});
        if (path === 'cancel') jobs.find(j => j.id === input.id).status = 'cancelled';
        else create({...input, peer: key, question: input.body.messages.at(-1).content,
          answer: '', status: 'queued', canCancel: true});
        return;
      }
      const allowed = jobs.filter(j => phoneJobAllowed(j, key, owner, since));
      if (path) return allowed.find(j => j.id === path);
      return {jobs: allowed, canManage: owner(key)};
    },
    mobileDecision(body, key) {
      assert.equal(owner(key), true);
      if (body.action === 'pending') return {items: jobs.filter(j => j.status === 'waiting' && owner(j.peer))
        .map(j => ({id: j.id, ...j.approval, decision: j.secret}))};
      const job = jobs.find(j => j.id === body.id);
      assert.equal(body.decision, job.secret);
      calls.push(body);
      job.status = body.action === 'approve' ? 'running' : 'cancelled';
    },
  };
  const chat = createPhoneChat({lab, owner, queue}, {
    modelSnapshot: snapshot || (async () => ({models: []})), validate: b => b.messages,
  });
  const pending = () => create({status: 'waiting', secret: randomUUID(), canCancel: true,
    approval: {title: 'Перезапустить?', detail: 'Будет прервано соединение.',
      command: 'restart sample', expires: Date.now() + 300000}});
  return {main, family, lab, chat, queue, create, pending, calls, select: f => { selected = f; }};
}

test('same-profile phones have separate histories and the former owner cannot read or cancel privileged work', async () => {
  const {main, family, chat, create, pending, select, calls} = fixture();
  family.profile = main.profile;
  const personal = create({peer: peer(family), readOnly: true, direct: true});
  const prior = create({peer: peer(main), canCancel: true, status: 'running'});
  const scheduled = create({kind: 'schedule', readOnly: true, peer: 'observer'});
  const waiting = pending();
  const ownerView = await chat({...main, action: 'list'});
  assert.equal(ownerView.owner, true);
  assert.equal(ownerView.threads.length, 3);
  assert(ownerView.threads.some(t => t.thread === scheduled.threadId));
  assert.equal((await chat(read(main, personal.threadId))).error, 'stale');
  assert.equal((await chat(read(family, waiting.threadId))).error, 'stale');
  assert.equal((await chat(read(family, personal.threadId))).jobs.length, 1);
  assert.equal((await chat(read({...family, since: personal.createdAt}, personal.threadId))).error, 'stale');
  const reassigned = {...main, since: waiting.createdAt, assignment: hash(randomUUID())};
  assert.equal((await chat(read(reassigned, prior.threadId))).error, 'stale');
  assert((await chat(read(reassigned, waiting.threadId))).jobs[0].approval);
  select(family);
  assert.equal((await chat(read(family, prior.threadId))).error, 'stale');
  assert.equal((await chat(read(main, prior.threadId))).error, 'stale');
  const cancel = {...main, action: 'cancel', request: randomUUID(), thread: prior.threadId, id: prior.id};
  assert.equal((await chat(cancel)).error, 'stale');
  assert.equal(calls.length, 0);
});

test('sync contains only notices, no text or tokens, browser delivery resumes after owner switch', async () => {
  const {main, family, chat, lab, select, pending} = fixture(() => assert.fail('no model polling'));
  const j = pending();
  assert.equal(lab.phoneChatOnline(), false);
  const sync = await chat({...main, action: 'sync'});
  assert.deepEqual(sync, {owner: true, version: 1,
    notices: [{id: j.id, thread: j.threadId, type: 'approval', at: j.updatedAt}]});
  assert.equal(lab.phoneChatOnline(), true);
  select(family);
  assert.equal(lab.phoneChatOnline(), false);
  assert.deepEqual((await chat({...main, action: 'sync'})).notices, []);
});

test('a decision is bound to one unchanged plan, one assignment and the current owner', async () => {
  const {main, family, chat, pending, select, calls, create} = fixture();
  const j = pending();
  create({threadId: j.threadId}); // A later turn must not hide a waiting plan.
  const reply = await chat(read(main, j.threadId));
  const job = reply.jobs.at(-1);
  assert.equal(job.approval.command, j.approval.command);
  assert.equal(job.can_cancel, false);
  assert(!JSON.stringify(reply).includes(j.secret));
  const confirm = decision(main, job);
  assert.equal((await chat({...confirm, assignment: hash('different')})).error, 'stale');
  assert.equal((await chat({...confirm, thread: randomUUID()})).error, 'stale');
  assert.equal((await chat({...confirm, ...family})).error, 'forbidden');
  select(family);
  assert.equal((await chat(confirm)).error, 'forbidden');
  select(main);
  j.approval.command += ' other';
  assert.equal((await chat(confirm)).error, 'stale');
  assert.equal(calls.length, 0);
  const fresh = decision(main, (await chat(read(main, j.threadId))).jobs.at(-1));
  assert.equal((await chat(fresh)).error, undefined);
  assert.equal((await chat(fresh)).error, 'unknown');
  assert.equal((await chat({...fresh, request: randomUUID()})).error, 'stale');
  assert.equal(calls.length, 1);
});

test('immediate refusal and expiry never approve a pending operation', async () => {
  const {main, chat, pending, calls} = fixture();
  const a = pending(), b = pending();
  const confirm = decision(main, (await chat(read(main, a.threadId))).jobs[0]);
  a.approval.expires = Date.now() - 1;
  assert.equal((await chat(confirm)).error, 'stale');
  const deny = decision(main, (await chat(read(main, b.threadId))).jobs[0], 'deny');
  assert.equal((await chat(deny)).jobs[0].status, 'cancelled');
  assert.deepEqual(calls.map(c => c.action), ['deny']);
});

test('submission uses only approved inputs and complete turns of the same member, with no replay', async () => {
  const {family, main, chat, create, calls} = fixture();
  const r = send(family);
  const old = () => create({peer: peer(family), readOnly: true, threadId: r.thread, answer: 'Я'.repeat(5000)});
  for (let i = 0; i < 12; i++) old();
  create({peer: peer(main), threadId: r.thread, answer: 'Личное'});
  for (const extra of [{control: {}}, {role: 'owner'}, {text: ' '}, {schedule: true}, {request: null}]) {
    assert.equal((await chat({...r, ...extra})).error, 'invalid');
  }
  const result = await chat(r);
  assert.equal(result.jobs.at(-1).status, 'queued');
  assert.equal((await chat(r)).error, 'unknown');
  assert.equal((await chat(send(family, r.thread))).error, 'busy');
  assert.equal(calls.length, 1);
  const {body, readOnly} = calls[0].input;
  assert.equal(readOnly, true);
  assert(body.messages.length > 1 && body.messages.length <= 15);
  assert.equal(body.model, 'auto');
  assert(Buffer.byteLength(JSON.stringify(body)) < 48000);
  assert(!JSON.stringify(body).includes('Личное'));
  const last = result.jobs.at(-1);
  const cancel = {...family, action: 'cancel', request: randomUUID(), thread: r.thread, id: last.id};
  assert.equal((await chat(cancel)).jobs.at(-1).status, 'cancelled');
});

test('model choices are cached, isolated from extra inventory fields and checked before manual selection', async () => {
  let count = 0;
  const {main, chat, calls} = fixture(async () => {
    count++;
    return {models: [{id: 'local/ok', name: 'A', port: 80, loaded: true},
      {id: 'local/paused', name: 'B', blocked: true}]};
  });
  const q = {...main, action: 'list'};
  const [a, b] = await Promise.all([chat(q), chat(q)]);
  assert.deepEqual(a.models, b.models);
  assert.equal(a.models[0].port, undefined);
  assert.equal((await chat({...send(main), model: 'local/paused'})).error, 'unavailable');
  assert.equal((await chat({...send(main), model: 'unknown'})).error, 'unavailable');
  await chat({...send(main), model: 'local/ok'});
  assert.equal(calls[0].input.body.model, 'local/ok');
  assert.equal(count, 1);
});

test('revocation during a slow model lookup prevents dispatch', async () => {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  const {main, chat, select, calls} = fixture(() => promise);
  const result = chat({...send(main), model: 'local/test'});
  select(null);
  resolve({models: [{id: 'local/test', name: 'Test'}]});
  assert.equal((await result).error, 'forbidden');
  assert.equal(calls.length, 0);
});

test('steps use the latest state, rich evidence preserves zero measurements but excludes raw logs', async () => {
  const {main, chat, create} = fixture();
  const row = create({selectedModel: 'local/model', events: [
    {step: {id: 5, state: 'running', label: 'Проверяю'}, thinking: 'private'},
    {step: {id: 5, state: 'ok', label: 'Проверено'}, card: {kind: 'system', title: 'Ресурсы',
      data: {cpuPercent: 0, cpuC: null}, series: {cpuPercent: [20, 5, null]}}},
    {card: {kind: 'services', title: 'Службы', data: {services: [{name: 'Образец', ok: false}]}}},
    {card: {kind: 'application', view: 'journal', title: 'Журнал', data: {rows: [{name: 'private'}]}}},
    {report: 'private', text: 'Часть '}, {text: 'ответа'},
  ]});
  const reply = await chat(read(main, row.threadId));
  const [job] = reply.jobs;
  assert(!JSON.stringify(reply).includes('private'));
  assert.equal(job.steps.length, 1);
  assert.equal(job.steps[0].state, 'ok');
  assert.equal(job.answer, 'Часть ответа');
  assert.equal(job.model, 'local/model');
  assert.deepEqual(job.rich_response.blocks.map(b => b.type), ['heading', 'metrics', 'chart', 'heading', 'table']);
  assert.equal(job.rich_response.blocks[1].items[0].value, 0);
  assert.equal(job.rich_response.blocks[1].items.length, 1);
  const full = richResponse(Array(100).fill(row.events[1]));
  assert(full.blocks.length <= 32 && Buffer.byteLength(JSON.stringify(full)) <= 16384);
});

test('bounded replies retain the whole pending command and explicitly flag shortened history', async () => {
  const {main, chat, pending, create} = fixture();
  const threadId = randomUUID();
  for (let i = 0; i < 110; i++) create({threadId, events: [{text: 'а'.repeat(32000)}]});
  const j = pending();
  j.threadId = threadId;
  j.approval.detail = 'б'.repeat(12000);
  const result = await chat(read(main, threadId));
  assert(result.truncated);
  assert(result.notices.length <= 100);
  assert.equal(result.jobs.at(-1).approval.detail, j.approval.detail);
  assert(Buffer.byteLength(JSON.stringify(result)) < 256 * 1024);
});

test('socket accepts one split UTF-8 frame, rejects extra frames and oversized input', async () => {
  const run = (...chunks) => new Promise(resolve => {
    const socket = Object.assign(new EventEmitter(), {setTimeout() {}, end: s => resolve(JSON.parse(s))});
    acceptPhoneRequest(socket, async r => r);
    for (const chunk of chunks) socket.emit('data', chunk);
  });
  const buf = Buffer.from('{"q":"я"}\n');
  assert.deepEqual(await run(buf.subarray(0, 7), buf.subarray(7)), {q: 'я'});
  assert.equal((await run(Buffer.concat([buf, buf]))).error, 'invalid');
  assert.equal((await run(Buffer.alloc(50000))).error, 'invalid');
  assert.equal((await run(Buffer.from([0xff, 10]))).error, 'invalid');
});

test('staging refuses unknown portal revisions and duplicate entry points', () => {
  const start = '  handle=assistantHandler(access,home);';
  assert.throws(() => transform('', ''));
  assert.throws(() => transform(start + start, ''));
  assert.throws(() => transform(start, ''));
  assert.throws(() => transform("import './phone-chat.mjs';", ''), /already/);
});

// Compile only these synthetic source fragments. Exercise the actual edits
// the operator stages, including the upgrade from the first phone release.
const loadFixture = source => import('data:text/javascript,' + encodeURIComponent(source));
const assistantFixture = `
export function options(state,tools){
  return {...(state.project?{num_ctx:state.projectContext}:{}),num_predict:800};
}
export async function check(response,path='chat'){
  const fail=(code,text)=>Error(text);
  if(!response.ok){await response.body?.cancel();throw fail(502,'Ollama не смогла выполнить запрос. Попробуйте другую модель.')}
  return response;
}`;
const previousJobs = `import {phoneJobAllowed} from './phone-chat.mjs';
export function dispatch(lab,deliver){
    const phone=lab?.phone?.()
    if(lab?.phoneChatOnline?.())return
    if(!phone)return
    const entry={attempts:0,next:0,verifyOnly:false},now=()=>0;
    function drop(j,mobile){
    mobile.delete(j.id)
    entry.controller?.abort()
    j.unconfirmed=true;
    }
    const tick=()=>{
    if(entry.controller||now()<entry.next)return
    entry.attempts++;
    entry.verifyOnly=deliver(phone,entry.verifyOnly ? 'verify' : 'notify');
    };
    tick();
    return {tick,drop};
}`;

test('old chat upgrades retain the first pending delivery across disconnect', async () => {
  const staged = upgrade(previousJobs, assistantFixture);
  assert.throws(() => upgrade(staged.jobs, staged.assistant));
  assert.throws(() => upgrade(previousJobs.repeat(2), assistantFixture));
  assert.throws(() => upgrade(previousJobs, 'unexpected source'));
  const {dispatch} = await loadFixture(staged.jobs.slice(staged.jobs.indexOf('\n')));
  const {main, chat, lab} = fixture();
  const sent = [];
  let now = 70000;
  const original = Date.now;
  try {
    Date.now = () => now;
    const sync = () => chat({...main, action: 'sync'});
    await sync();
    const early = dispatch(lab, () => assert.fail('unexpected delivery'));
    const job = {id: 'early'};
    const mobile = new Map([[job.id, {}]]);
    early.drop(job, mobile);
    assert.equal(mobile.size, 0);
    assert.equal(job.unconfirmed, undefined);
    const {tick} = dispatch(lab, (p, action) => {
      sent.push([p.device_id, action]);
      return sent.length > 1; // First preflight offline, then uncertain handoff.
    });
    now += 50000;
    await sync();
    now += 59999;
    tick();
    assert.deepEqual(sent, []);
    now++;
    tick();
    assert.deepEqual(sent, [[main.device, 'notify']]);
    // No new handoff if the native link returns after an offline preflight.
    await sync();
    tick();
    assert.equal(sent.length, 1);
    now += 60000;
    tick();
    // A status check after an uncertain handoff must not be suppressed.
    await sync();
    tick();
    assert.deepEqual(sent, [[main.device, 'notify'], [main.device, 'notify'], [main.device, 'verify']]);
  } finally {
    Date.now = original;
  }
});

test('tool turns have room for the v27 catalogue, other budgets survive', async () => {
  const {options, check} = await loadFixture(withChatContext(assistantFixture));
  const catalogue = Array(38).fill({});
  assert.deepEqual(options({}, catalogue), {num_ctx: 16384, num_predict: 800});
  assert.deepEqual(options({}, []), {num_predict: 800});
  for (const projectContext of [4096, 8192]) {
    assert.equal(options({project:true, projectContext}, catalogue).num_ctx, projectContext);
  }
  const context = 'request (8571 tokens) exceeds the available context size (8192 tokens)';
  const response = (status, error) => Response.json({error}, {status});
  await assert.rejects(check(response(400, context)), /контекст модели/);
  await assert.rejects(check(response(400, 'other')), /Ollama/);
  await assert.rejects(check(new Response('bad body', {status: 400})), /Ollama/);
  await assert.rejects(check(response(400, context), 'show'), /Ollama/);
  await assert.rejects(check(response(500, context)), /Ollama/);
  const stream = new Response('stream');
  assert.equal(await (await check(stream)).text(), 'stream');
});
