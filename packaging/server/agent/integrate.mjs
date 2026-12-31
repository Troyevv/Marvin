// Build two files for staging against the installed portal. No in-place
// replacements, no service management, no credentials or state directory.
import {existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';

function once(source, pattern, patch) {
  if (source.split(pattern).length !== 2) throw Error('Portal source differs from the reviewed version');
  return source.replace(pattern, patch);
}

export function transform(localSrc, jobsSrc) {
  if (localSrc.includes('./phone-chat.mjs') || jobsSrc.includes('./phone-chat.mjs')) {
    throw Error('Phone chat is already integrated');
  }
  const boot = '  handle=assistantHandler(access,home);';
  const start = '  async function run(j,decision,signal){';
  const phone = '    const phone=lab?.phone?.()';
  const existing = 'j.peer===peer||canManage&&(j.direct||!j.peer?.startsWith(\'member-\')||owner(j.peer))';
  const local = "import {attachPhoneChat} from './phone-chat.mjs';\n" +
    once(localSrc, boot, boot + "\n  if(access&&!parallel)await attachPhoneChat(home).catch(()=>console.warn('Чат телефона недоступен.'));");
  let jobs = "import {phoneJobAllowed} from './phone-chat.mjs';\n" +
    once(jobsSrc, phone, phone + '\n    if(lab?.phoneChatOnline?.())return');
  // Re-check the role before a queued message is dispatched, including a
  // recovered read. Never run a family message in the owner's context.
  jobs = once(jobs, start, start + "\n    if(j.peer?.startsWith('member-')&&owner(j.peer)===j.readOnly)throw denied();");
  jobs = once(jobs, 'const deniedCancel=(j,peer)=>!active(j)||j.executing||(!owner(peer)&&j.peer!==peer);',
    'const deniedCancel=(j,peer)=>!active(j)||j.executing||!phoneJobAllowed(j,peer,owner);');
  jobs = once(jobs, 'function request(peer,path,body){', 'function request(peer,path,body,since){');
  jobs = once(jobs, 'const allowed=j=>' + existing, 'const allowed=j=>phoneJobAllowed(j,peer,owner,since)');
  jobs = once(jobs, 'j.threadId===body.threadId&&(' + existing + ')',
    'j.threadId===body.threadId&&phoneJobAllowed(j,peer,owner)');
  return {local, jobs};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , source, output] = process.argv;
  if (process.argv.length !== 4) throw Error('Usage: node integrate.mjs <source_dir> <out_dir>');
  const read = name => readFileSync(join(source, name + '.mjs'), 'utf8');
  const files = transform(read('local'), read('jobs'));
  mkdirSync(output, {recursive: true});
  const target = name => join(output, name + '.mjs');
  if (realpathSync(source) === realpathSync(output) || Object.keys(files).some(k => existsSync(target(k)))) {
    throw Error('Use a separate output directory without existing portal files');
  }
  for (const [name, code] of Object.entries(files)) writeFileSync(target(name), code, {flag: 'wx'});
}
