// Build files for staging against the installed portal. No in-place
// replacements, no service management, no credentials or state directory.
import {existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';

function once(source, pattern, patch) {
  if (source.split(pattern).length !== 2) throw Error('Portal source differs from the reviewed version');
  return source.replace(pattern, patch);
}

const oldSuppression = '\n    if(lab?.phoneChatOnline?.())return';

function delivery(jobs) {
  // Register the original recipient even while the native chat is online.
  // The queue already revisits pending entries, verifies the owner and TTL,
  // and drops them on decision. Never interrupt verification of a handoff.
  const gate = '    if(entry.controller||now()<entry.next)return';
  const paused = once(jobs, gate, gate + '\n    if(!entry.verifyOnly&&lab.phoneChatOnline?.())return');
  // A native answer before any attempt has no legacy receipt to record.
  const remove = '    mobile.delete(j.id)\n    entry.controller?.abort()';
  const result = once(paused, remove, remove + '\n    if(!entry.attempts)return');
  // Newer v27 queues defer signed decisions if another job is running.
  const hidden = 'if(approvedQueue.has(j.id))delete row.approval;';
  const queued = "if(approvedQueue.has(j.id)){delete row.approval;if(peer?.startsWith('member-')&&owner(peer))row.status='queued';}";
  if (jobs.includes(hidden)) return once(result, hidden, queued);
  if (jobs.includes('approvedQueue') && !jobs.includes(queued)) throw Error('Unknown approval queue');
  return result;
}

export function withChatContext(source) {
  // A short question with the full v27 catalogue already used 8571 tokens
  // on Qwen 4B. Request space for tool results on these turns only. Leave
  // explicit project budgets and the shared Ollama configuration alone.
  const previous = '...(state.project?{num_ctx:state.projectContext}:{})';
  const upgraded = '...(state.project?{num_ctx:state.projectContext}:tools.length?{num_ctx:16384}:{})';
  const originalError = 'if(!response.ok){await response.body?.cancel();throw fail(502,';
  const error = `if(!response.ok){
    if(response.status===400&&path==='chat'){
      const reason=await response.json().catch(()=>null);
      if(typeof reason?.error==='string'&&reason.error.includes('exceeds the available context size'))
        throw fail(502,'Запрос не помещается в контекст модели. Начните новый диалог или сократите сообщение.');
    }else await response.body?.cancel();
    throw fail(502,`;
  return once(once(source, previous, upgraded), originalError, error);
}

// For installations that already have the original v27 phone bridge.
export function upgrade(jobsSrc, assistantSrc) {
  if (!jobsSrc.startsWith("import {phoneJobAllowed} from './phone-chat.mjs';")) {
    throw Error('Expected the original phone chat queue');
  }
  return {jobs: delivery(once(jobsSrc, oldSuppression, '')), assistant: withChatContext(assistantSrc)};
}

export function transform(localSrc, jobsSrc, assistantSrc) {
  if (localSrc.includes('./phone-chat.mjs') || jobsSrc.includes('./phone-chat.mjs')) {
    throw Error('Phone chat is already integrated');
  }
  const boot = '  handle=assistantHandler(access,home);';
  const start = '  async function run(j,decision,signal){';
  const existing = 'j.peer===peer||canManage&&(j.direct||!j.peer?.startsWith(\'member-\')||owner(j.peer))';
  const local = "import {attachPhoneChat} from './phone-chat.mjs';\n" +
    once(localSrc, boot, boot + "\n  if(access&&!parallel)await attachPhoneChat(home).catch(()=>console.warn('Чат телефона недоступен.'));");
  let jobs = "import {phoneJobAllowed} from './phone-chat.mjs';\n" + delivery(jobsSrc);
  // Re-check the role before a queued message is dispatched, including a
  // recovered read. Never run a family message in the owner's context.
  jobs = once(jobs, start, start + "\n    if(j.peer?.startsWith('member-')&&owner(j.peer)===j.readOnly)throw denied();");
  jobs = once(jobs, 'const deniedCancel=(j,peer)=>!active(j)||j.executing||(!owner(peer)&&j.peer!==peer);',
    'const deniedCancel=(j,peer)=>!active(j)||j.executing||!phoneJobAllowed(j,peer,owner);');
  jobs = once(jobs, 'function request(peer,path,body){', 'function request(peer,path,body,since){');
  jobs = once(jobs, 'const allowed=j=>' + existing, 'const allowed=j=>phoneJobAllowed(j,peer,owner,since)');
  jobs = once(jobs, 'j.threadId===body.threadId&&(' + existing + ')',
    'j.threadId===body.threadId&&phoneJobAllowed(j,peer,owner)');
  return {local, jobs, assistant: withChatContext(assistantSrc)};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , source, output, flag] = process.argv;
  if (process.argv.length !== 4 && !(process.argv.length === 5 && flag === '--upgrade')) {
    throw Error('Usage: node integrate.mjs <source_dir> <out_dir> [--upgrade]');
  }
  const read = name => readFileSync(join(source, name + '.mjs'), 'utf8');
  const files = flag === '--upgrade' ? upgrade(read('jobs'), read('assistant')) :
    transform(read('local'), read('jobs'), read('assistant'));
  mkdirSync(output, {recursive: true});
  const target = name => join(output, name + '.mjs');
  if (realpathSync(source) === realpathSync(output) || Object.keys(files).some(k => existsSync(target(k)))) {
    throw Error('Use a separate output directory without existing portal files');
  }
  for (const [name, code] of Object.entries(files)) writeFileSync(target(name), code, {flag: 'wx'});
}
