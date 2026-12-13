"use strict";

const key = "marvin-review-iteration-2";
const MIB = 1048576;
const surface = document.querySelector("#surface");
const demo = document.querySelector("#demo");
const announcement = document.querySelector("#announcement");
const list = [
  {nr:161,title:"Повторное использование файлового анализа",goal:"Быстрее получать результаты по дочерним папкам.",change:"Использовать свежий доступный результат родительского сканирования.",branch:"codex/120-scan-locality",state:"open",ci:"pass",build:"ready",rev:"49048889b8c3",head:"0cfef7f8cfac",version:"0.1.0-acceptance.562",artifact:"16643508267",run:"49037802339",size:305501545,expires:"12.03.2027",checks:[
    ["reuse","Повторный запрос к дочерней папке использует пригодный результат."],
    ["revoke","После отзыва разрешения результат недоступен."]
  ]},
  {nr:143,title:"Состояния доступа к анализу",goal:"Объяснить причину недоступности результата.",change:"Разделить отсутствие разрешения и временный сбой.",branch:"codex/120-file-analysis",state:"open",ci:"pass",build:"ready",rev:"c70d725e2e5e",head:"8716d58df7a4",version:"0.1.0-acceptance.542",artifact:"16640746032",run:"49028865986",size:305491798,expires:"12.03.2027",checks:[]},
  {nr:163,title:"Согласие на подписку Dot",goal:"Развести согласие и срок аренды.",change:"Обновить представление разрешений и срока подписки.",branch:"fix/117-dot-consent",state:"open",ci:"queue",build:"waiting",rev:"9c995a6d96f4",head:"fd17b15f5c7b",version:"0.1.0-acceptance.577",artifact:"16645978132",run:"49043145858",size:305535899,expires:"12.03.2027",checks:[["consent","Согласие и срок аренды видны отдельно."]]},
  {nr:158,title:"Проверка запуска workflow",goal:"Подтвердить обработку вызова Webhook.",change:"Серверный PR. Для выбранного прогона Windows ZIP отсутствует.",branch:"codex/129-n8n-execution",state:"open",ci:"pass",build:"none",rev:"c419c7580f1b",head:"35f1827c0e28",run:"49042019938",checks:[]},
  {nr:156,title:"Регрессия окна подтверждения",goal:"Восстановить последовательность действий в Windows.",change:"Синхронизировать кадр и учесть отмену выбора.",branch:"fix/prerelease-62-qt-regressions",state:"draft",ci:"fail",build:"waiting",rev:"b99348e82f56",head:"5faafc7ee9fd",run:"49043146936",checks:[]}
];
const oldCache = {nr:139,title:"Скрытие устаревшего уведомления",rev:"193e287c2f17",head:"db0302f20ad1",version:"0.1.0-acceptance.538",size:305471221,state:"closed"};
const updated = {rev:"81a531bc4e18",head:"b72476c18a32",version:"0.1.0-acceptance.563",artifact:"демо-563",run:null};
const stages = {
  current:["Установлена актуальная версия","Проверка завершена. В выбранном канале подходящего обновления нет.","Можно продолжать работу."],
  offer:["Доступно обновление","Прочитайте изменения и скачайте пакет, когда удобно.","Можно продолжать работу."],
  check:["Проверяем выпускаемую версию","Ожидаем сведения о версии в выбранном канале.","Затем покажем доступный выпуск."],
  download:["Скачиваем обновление","Получаем пакет для выбранной версии.","Затем проверим подпись и файлы."],
  verify:["Проверяем пакет","Сверяем подпись, контрольную сумму и состав.","Затем подготовим возможность локального возврата."],
  prepared:["Пакет проверен","Файлы сохранены. Перезапуск начнётся после вашего подтверждения.","Можно продолжать работу и вернуться к обновлению позже."],
  stopping:["Завершаем рабочий Marvin","Ждём подтверждения завершения текущих задач и закрытия программы.","Затем сохраним рабочую копию профиля."],
  copying:["Сохраняем профиль","Готовим копию для переноса данных и локального возврата.","Затем установим проверенный пакет."],
  installing:["Устанавливаем новую версию","Применяем проверенный пакет. Продолжительность этапа пока неизвестна.","Затем проверим запуск установленной версии."],
  probe:["Проверяем запуск","Ждём подтверждения от новой версии и проверяем хранилища.","Затем проверим модули и подключения."],
  installed:["Пакет установлен","Marvin открылся. Модули и подключение ещё проверяются.","Вернитесь к результату из настроек."],
  done:["Обновление завершено","Профиль открыт, основные функции запущены, подключение проверено.","Можно вернуться к работе или открыть список изменений."],
  partial:["Marvin запущен частично","Пакет установлен. Для части функций нужна дополнительная проверка.","Рабочий профиль доступен. Посмотрите, какие компоненты ещё недоступны."],
  rollback:["Восстанавливаем предыдущую версию","Кандидат не подтвердил запуск. Возвращаем файлы и исходный профиль.","Затем проверим открытие предыдущей версии."],
  back:["Предыдущая версия восстановлена","Рабочий Marvin открыт с исходным профилем.","Можно вернуться к работе. Повтор блокированной версии недоступен."],
  unknown:["Проверяем состояние после перезапуска","Программа перезапущена. Последние подтверждённые сведения сохранены.","Дождитесь сверки, прежде чем повторять операцию."],
  stopped:["Загрузка прервана","Завершённого пакета нет. Установленная версия продолжает работу.","Скачайте пакет повторно. В макете загрузка начинается с нуля."],
  network:["Не удалось скачать пакет","Связь прервалась. Установленная версия продолжает работу.","Проверьте соединение и скачайте пакет ещё раз."],
  space:["Недостаточно места","Для подготовки нужно 1,2 ГиБ, свободно 690 МиБ. Рабочая версия сохранена.","Освободите место и повторите загрузку."],
  spaceStopped:["Недостаточно места для копии","Не хватило места после остановки Marvin. Пакет не применён.","Координатор пытается снова открыть исходную версию."],
  badFile:["Пакет отклонён","Проверка целостности не пройдена. Установленная версия сохранена.","Скачайте пакет повторно из выбранного канала."],
  recoveryFailed:["Не удалось подтвердить восстановление","Последняя подтверждённая операция сохранена. Состояние основной версии требует проверки.","Откройте ярлык «Восстановление Marvin» либо скопируйте диагностику."]
};
const uNext={check:"offer",download:"verify",verify:"prepared",stopping:"copying",copying:"installing",installing:"probe",probe:"installed",installed:"done",rollback:"back",spaceStopped:"back"};
const windowStages = ["stopping","copying","installing","probe","rollback","unknown","spaceStopped","recoveryFailed"];
const busyStages = ["check","download","verify","stopping","copying","installing","probe","rollback","spaceStopped","installed"];
const pStages = {
  downloading:["Скачиваем сборку","Текущий экземпляр работает. Затем проверим и распакуем архив."],
  verifying:["Проверяем и распаковываем сборку","Сверяем пакет с выбранной ревизией до остановки рабочего экземпляра."],
  ready:["Сборка подготовлена","Подтвердите запуск. Тест получит отдельную копию исходного профиля."],
  switching:["Переключаем экземпляр","Завершаем текущий экземпляр и готовим отдельную копию профиля."],
  launching:["Проверяем запуск тестовой сборки","Ждём ответа тестового Marvin. Затем станет доступна ручная проверка."],
  active:["Тестовый экземпляр запущен","Откройте чек-лист и запишите результат."],
  returning:["Возвращаем рабочий Marvin","Завершаем тест и проверяем открытие исходного профиля."],
  returned:["Рабочая версия запущена","Исходный профиль открыт. История и черновики доступны."],
  interrupted:["Тестовый экземпляр завершился","Черновик сохранён. Восстанавливаем рабочий Marvin."],
  reboot:["Сверяем состояние после перезагрузки","Тест не возобновится автоматически. Проверяем блокировки профиля и доступность основной версии."],
  launchFailed:["Тестовая сборка не подтвердила запуск","Результат проверки не записан. Проверьте возврат к рабочей версии или скопируйте диагностику."],
  returnFailed:["Возврат пока не подтверждён","Тест завершён, но готовность рабочего Marvin не подтверждена. Откройте штатный ярлык и повторите проверку."],
  failed:["Скачивание прервано","Новый пакет не готов. Предыдущий локальный пакет сохранён."],
  space:["Недостаточно места для подготовки","Освободите место и повторите. Текущий экземпляр и завершённые сборки сохранены."],
  blocked:["Переключение отложено","Рабочий Marvin занят обновлением. Подготовленный пакет сохранён."]
};
const pNext={downloading:"verifying",verifying:"ready",switching:"launching",launching:"active",returning:"returned",interrupted:"returning",reboot:"returning"};
const initial = () => ({
  tab:"update", theme:"covas", channel:"Preview", u:"offer", uSince:Date.now(), received:0, uHidden:false,
  changes:false, uDeferred:false, pendingRelease:false, position:{x:0,y:0}, recoverFrom:null,
  selected:161, filter:"", catalogStatus:"all", view:"catalog", offline:false, revision:0, planChanged:false, closed:{}, ciOverride:{},
  notices:[], seen:{}, cache:{[oldCache.rev]:{...oldCache,pin:false},"c70d725e2e5e":{...list[1],pin:false}},
  records:{}, job:null, active:null, hidden:false, confirm:null, reportKey:null, diagnostic:null, toast:""
});
let state = initial();
try {
  const raw=localStorage.getItem(key);
  if(raw) state={...state,...JSON.parse(raw)};
} catch {}
const esc=value=>String(value??"").replace(/[&<>"']/g,ch=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
const button=(label,action,style="",disabled=false)=>`<button type="button" class="${style}" data-action="${action}" ${disabled?"disabled":""}>${label}</button>`;
const tag=(label,style="")=>`<span class="badge ${style}">${label}</span>`;
const buttons=(...items)=>`<div class="action-row">${items.filter(Boolean).join("")}</div>`;
const callout=(title,body,tone="")=>`<div class="status-box ${tone}"><h3>${title}</h3><p>${body}</p></div>`;
const time=stamp=>Math.max(0,Math.floor((Date.now()-stamp)/1000));
const elapsed=stamp=>{const sec=time(stamp);return sec<60?`${sec} с`:`${Math.floor(sec/60)} мин ${String(sec%60).padStart(2,"0")} с`;};
const mib=bytes=>(bytes/MIB).toLocaleString("ru-RU",{minimumFractionDigits:1,maximumFractionDigits:1})+" МиБ";
const keyFor=pr=>`${pr.nr}/${pr.head}/${pr.rev}/${pr.artifact || pr.version}`;
const github=(path,text)=>`<a href="https://github.com/Troyevv/Marvin/${path}" target="_blank" rel="noopener">${text}</a>`;
const prev=()=>state.channel==="Preview"?"v0.1.0-preview.68":"v0.1.0";
const target=()=>state.channel==="Preview"?"v0.1.0-preview.69":"v0.1.1";
const progress=(name,value,max)=>`<progress aria-label="${name}" ${value===undefined?"":`value="${value}" max="${max}"`}></progress>`;

function save(){
  try{localStorage.setItem(key,JSON.stringify(state));}catch{}
}
function notice(id,text){
  if(state.seen[id])return;
  state.seen[id]=true;
  state.notices.unshift(text);
  state.notices=state.notices.slice(0,5);
}
function uTo(next){
  if(!next)return;
  state.uPrevious=state.u;
  if(["rollback","spaceStopped","recoveryFailed","network","space","badFile","partial"].includes(next))state.uErrorStage=state.u;
  state.u=next;
  state.uSince=Date.now();
  if(next==="download")state.received=0;
  if(next==="offer")notice("release-"+target(),`Основной Marvin · доступно ${target()}`);
}
function prFor(nr){
  let pr=list.find(row=>row.nr===nr) || list[0];
  if(nr===161&&state.revision)pr={...pr,...updated,ci:state.revision===2?"pass":"queue",build:state.revision===2?"ready":"waiting"};
  if(nr===161&&state.planChanged)pr={...pr,checks:[
    pr.checks[0],
    ["revoke","После отзыва разрешения результат и путь к папке недоступны."],
    ["restore","После повторного разрешения запрос возвращает актуальное состояние."]
  ]};
  if(state.ciOverride[nr])pr={...pr,ci:state.ciOverride[nr]==="buildError"?"pass":state.ciOverride[nr],build:state.ciOverride[nr]==="pass"?"ready":state.ciOverride[nr]==="buildError"?"error":"waiting"};
  return {...pr,state:state.closed[nr]||pr.state};
}
function protectedBuild(rev){
  return state.active?.rev===rev || (state.job?.previous===rev&&["switching","launching"].includes(state.job.phase)) || (state.job?.pr.rev===rev&&["downloading","verifying","ready","switching","launching","launchFailed","returning","returnFailed","blocked"].includes(state.job.phase));
}
function collect(){
  if(state.offline)return;
  Object.values(state.cache).forEach(build=>{
    const current=list.find(pr=>pr.nr===build.nr);
    const closed=["closed","merged"].includes(state.closed[build.nr] || build.state);
    const replaced=current&&prFor(build.nr).rev!==build.rev&&Boolean(state.cache[prFor(build.nr).rev]);
    if(!build.pin&&!protectedBuild(build.rev)&&(closed||replaced)){
      delete state.cache[build.rev];
      notice("clean-"+build.rev,`PR #${build.nr} · неиспользуемый ZIP удалён, записи приёмки сохранены.`);
    }
  });
}
function pTo(phase){
  if(!state.job||!phase)return;
  const job=state.job;
  job.previousPhase=job.phase;
  job.phase=phase;
  job.since=Date.now();
  if(phase==="ready"){
    state.cache[job.pr.rev]={...job.pr,pin:!!state.cache[job.pr.rev]?.pin};
    collect();
  }
  if(phase==="switching")state.active=null;
  if(phase==="active"){
    state.active={...job.pr};
    const currentPr=prFor(job.pr.nr);
    if(!state.offline&&keyFor(currentPr)===keyFor(job.pr))state.active.checks=currentPr.checks;
    state.hidden=false;
    state.view="catalog";
    state.selected=job.pr.nr;
    state.attempt=keyFor(job.pr);
    if(state.records[state.attempt]?.outcome){
      const stored=state.records[state.attempt];
      archiveResult(stored);
    }
    reconcilePlan(state.active);
    collect();
  }
  if(["returning","interrupted","launchFailed","returnFailed","reboot","returned"].includes(phase))state.active=null;
  if(phase==="returned"){
    collect();
    state.pendingRelease ||= state.u==="offer" || state.u==="prepared";
    uTo("check");
  }
}
function specific(pr){
  const id=keyFor(pr);
  if(!state.records[id])state.records[id]={pr:{...pr},check:{},notes:"",outcome:"",attempts:[]};
  return state.records[id];
}
function archiveResult(rec){
  if(!rec.outcome)return;
  rec.attempts ||= [];
  rec.attempts.unshift({outcome:rec.outcome,result:rec.result,date:rec.date,checks:rec.pr.checks});
  rec.outcome="";
  rec.date="";
  rec.result=null;
}
function reconcilePlan(pr){
  const rec=state.records[keyFor(pr)];
  if(!rec)return;
  const oldItems=new Map(rec.pr.checks);
  const sameItems=oldItems.size===pr.checks.length&&pr.checks.every(([id,text])=>oldItems.get(id)===text);
  if(sameItems)return;
  archiveResult(rec);
  rec.check=Object.fromEntries(pr.checks.filter(([id,text])=>oldItems.get(id)===text&&rec.check[id]).map(([id])=>[id,rec.check[id]]));
  rec.pr={...pr};
  rec.planChanged=true;
}
function lastResult(pr){
  return Object.values(state.records).find(rec=>rec.pr.nr===pr.nr&&rec.outcome&&keyFor(pr)!==keyFor(rec.pr));
}
function verdict(pr){
  const current=state.records[keyFor(pr)];
  if(state.offline&&(current?.outcome||current?.attempts?.length||lastResult(pr)))return tag("История · свежесть неизвестна","warn");
  if(current?.outcome)return tag(current.outcome,current.outcome==="Принято"?"good":"warn");
  if(current?.planChanged||lastResult(pr))return tag("Требуется повтор","warn");
  if(current)return tag("Черновик");
  return tag("Не проверен");
}
function resultSnapshot(rec){
  const check=rec.pr.checks.length?rec.pr.checks:[["manual","Ручная проверка"]];
  return {check:check.map(([id,label])=>({label,status:rec.check[id]?.status||"Не проверено",note:rec.check[id]?.note||""})),notes:rec.notes};
}
function finishCheck(outcome){
  if(!state.active)return;
  const rec=specific(state.active);
  const required=state.active.checks.length?state.active.checks:[["manual","Ручная проверка"]];
  if(outcome==="Принято"&&(!required.every(([id])=>rec.check[id]?.status==="Пройдено")||(!state.active.checks.length&&!rec.notes.trim())))return;
  if(outcome==="Нужны исправления"&&!rec.notes.trim()&&!Object.values(rec.check).some(item=>item.status==="Не пройдено"||item.note?.trim()))return;
  rec.outcome=outcome;
  rec.planChanged=false;
  rec.date=new Date().toLocaleString("ru-RU");
  rec.result=resultSnapshot(rec);
  state.toast="Итог записан. Тестовый экземпляр остаётся открыт.";
}
function uTone(){
  if(["done","prepared","installed","back"].includes(state.u))return "good";
  if(["badFile","recoveryFailed","network","space","spaceStopped","stopped"].includes(state.u))return "bad";
  if(["rollback","unknown","partial"].includes(state.u))return "warn";
  return "info";
}
function readiness(){
  if(!["installed","done","partial","back"].includes(state.u))return "";
  const pending=state.u==="installed";
  const partial=state.u==="partial";
  const rows=[
    ["Рабочий интерфейс и ядро","Готово","good"],
    ["Профиль и хранилища","Открыты","good"],
    ["Ранее включённые модули",pending?"Проверяются":partial?"Dot недоступен":"Готовы",pending||partial?"warn":"good"],
    ["Подключение ChatGPT",pending||state.u==="back"?"Проверяется":partial?"Не подтверждено":"Готово",pending||partial||state.u==="back"?"warn":"good"],
    ["Необязательный модуль","Выключен в настройках",""],
    ["Доп. подключение","Не настроено",""]
  ];
  return `<ul class="readiness">${rows.map(([k,v,c])=>`<li><span>${k}</span>${tag(v,c)}</li>`).join("")}</ul>`;
}
function updatePanel(){
  if(state.active)return `<div class="box"><h2>Обновление после тестовой сессии</h2><p>Идёт тест PR #${state.active.nr}. Marvin проверит доступные версии после подтверждённого возврата к основной версии.</p>${buttons(button("К тестовой сессии","screen-pr"))}</div>`;
  const [title,reason,next]=stages[state.u];
  const busy=busyStages.includes(state.u);
  const elapsedHtml=busy?`<small>На этапе <span data-clock="${state.uSince}">${elapsed(state.uSince)}</span></small>`:"";
  const action = {
    current:buttons(button("Проверить снова","u-check")),
    offer:buttons(button("Скачать и подготовить","u-download","primary"),button(state.changes?"Скрыть изменения":"Посмотреть изменения","u-notes"),button("Позже","u-defer")),
    download:buttons(button("Отменить загрузку","u-cancel")),
    prepared:buttons(button("Перезапустить и установить","u-install","primary"),button("Позже","u-defer")),
    installed:buttons(button("Что нового","u-notes")),
    done:buttons(button("Что нового","u-notes","primary")),partial:buttons(button("Повторить проверку готовности","u-recheck","primary"),button("Что нового","u-notes")),
    back:buttons(button("Проверить новые выпуски","u-check")),network:buttons(button("Повторить загрузку","u-download","primary")),
    stopped:buttons(button("Скачать заново","u-download","primary")),space:buttons(button("Повторить после очистки диска","u-download","primary")),
    badFile:buttons(button("Скачать пакет заново","u-download","primary")),
    unknown:buttons(button("Сверить состояние","u-reconcile","primary")),recoveryFailed:buttons(button("Проверить через ярлык восстановления","u-reconcile","primary"))
  }[state.u]||"";
  const copyDiagnostic=["rollback","back","partial","network","space","spaceStopped","badFile","recoveryFailed"].includes(state.u)?buttons(button("Скопировать диагностику","diag-copy-update")):"";
  const diagnostic=`<details><summary>Технические сведения</summary><dl class="meta"><dt>Канал</dt><dd>${state.channel}</dd><dt>Последний этап</dt><dd>${title}</dd><dt>Версии</dt><dd>${prev()} → ${target()}</dd></dl></details>`;
  const status=`<div class="status-box ${uTone()}"><div class="flow-title"><h2>${title}</h2>${elapsedHtml}</div><p>${reason}</p>
    ${state.u==="download"?progress("Скачано "+mib(state.received),state.received,305501545)+`<p>${mib(state.received)} из ${mib(305501545)}</p>`:busy&&state.u!=="installed"&&state.u!=="unknown"&&state.u!=="recoveryFailed"?progress(title):""}
    <p class="muted">${next}</p></div>`;
  const notes=state.changes?`<section class="box changelog"><h3>Изменения в ${target()}</h3><ul class="side-list"><li>Добавлена проверка повторного использования результатов анализа файлов.</li><li>Статус готовности модулей после обновления показан отдельно.</li></ul><small>Пример списка изменений до установки.</small></section>`:"";
  const installed=["installed","done","partial"].includes(state.u)?target():prev();
  const versions=`<div class="version-row"><div><small>Установлено</small><strong>${installed}</strong></div><span class="arrow" aria-hidden="true">→</span><div><small>Целевая версия</small><strong>${target()}</strong></div>${tag(state.channel)}</div>`;
  if(windowStages.includes(state.u)){
    if(state.uHidden)return `<p class="muted">Рабочее окно закрыто на время установки.</p><div class="box"><h2>Окно обновления свёрнуто</h2><p>${title} · ${elapsedHtml}</p>${buttons(button("Открыть прогресс","u-open","primary"))}</div>`;
    const group=["stopping","copying"].includes(state.u)?0:state.u==="installing"?1:2;
    return `<p class="muted">Рабочее окно закрыто на время установки.</p><section class="window progress-window" style="transform:translate(${state.position.x}px,${state.position.y}px)">
      <div class="winbar" id="drag-handle"><strong>Обновление Marvin</strong><div>${button("Свернуть","u-hide")}${button("Закрыть окно","u-hide")}</div></div>
      <div class="winbody">${versions}${["rollback","unknown","recoveryFailed","spaceStopped"].includes(state.u)?"":`<ol class="milestones" aria-label="Этапы установки">${["Подготовка профиля","Установка пакета","Проверка запуска"].map((label,index)=>`<li class="${index===group?"now":index<group?"past":""}" ${index===group?'aria-current="step"':""}><span aria-hidden="true">${index<group?"✓":index===group?"●":"○"}</span>${label}</li>`).join("")}</ol>`}
      ${status}${action}${copyDiagnostic}${diagnostic}</div></section><p class="hint">Свёрнутое окно можно открыть с панели задач. Закрытие окна оставляет операцию в работе.</p>`;
  }
  return `<div class="toolbar"><span class="muted">Настройки / Приложение</span><label>Канал <select id="channel" ${state.u!=="offer"?"disabled":""}><option ${state.channel==="Preview"?"selected":""}>Preview</option><option ${state.channel==="Stable"?"selected":""}>Stable</option></select></label></div>
    <div class="update-grid"><section class="box"><h2>Обновления</h2>${versions}${status}${state.uDeferred&&["offer","prepared"].includes(state.u)?"<p class='hint'>Карточка останется доступна в настройках.</p>":""}${readiness()}${action}${copyDiagnostic}${diagnostic}</section>
    ${notes||`<aside class="box"><h3>Перед обновлением</h3><p>Загрузка и проверка идут в фоне. Рабочий профиль сохраняется при подготовке и проверяется при запуске.</p><p>Marvin временно закроется только после вашего подтверждения.</p>${state.u!=="offer"?button("Список изменений","u-notes","link"):""}</aside>`}</div>`;
}
function ciLabel(pr){
  return state.offline?tag("Не обновлён","warn"):pr.ci==="pass"?tag("Пройден","good"):pr.ci==="queue"?tag("Ждёт воркера","warn"):tag("Ошибка CI","bad");
}
function buildLabel(pr){
  if(state.cache[pr.rev])return tag("Локальная","good");
  if(state.offline)return tag("Неизвестна","warn");
  if(pr.build==="ready")return tag("Готова","good");
  if(pr.build==="none")return tag("ZIP недоступен","warn");
  if(pr.build==="error")return tag("Сбой сборки","bad");
  return tag("Ожидается");
}
function freshness(pr){
  if(state.offline)return tag("Не подтверждена","warn");
  if(pr.build==="ready")return tag("Текущая","good");
  if(Object.values(state.cache).some(b=>b.nr===pr.nr&&b.rev!==pr.rev))return tag("В кеше прежняя","warn");
  return tag("Нет сборки");
}
function originLabel(pr){
  return state.offline?tag("Статус неизвестен","warn"):tag(({open:"Открыт",closed:"Закрыт",merged:"Слит",draft:"Черновик"})[pr.state]);
}
function canStage(pr){
  return state.offline?Boolean(state.cache[pr.rev]):pr.state!=="closed"&&pr.state!=="merged"&&pr.ci==="pass"&&pr.build==="ready";
}
function planChecks(pr){
  if(!pr.checks.length)return "<p>В описании PR нет раздела «Пользовательская приёмка». Доступна ручная проверка.</p>";
  return `<ul class="side-list">${pr.checks.map(([,text])=>`<li>${esc(text)}</li>`).join("")}</ul>`;
}
function jobPanel(){
  if(!state.job)return "";
  const {phase,pr,since}=state.job;
  if(phase==="active")return "";
  const [title,reason]=pStages[phase];
  const activeOp=Boolean(pNext[phase]);
  const canRetry=["failed","space"].includes(phase);
  const diagnostic=["launchFailed","interrupted","returnFailed"].includes(phase)?buttons(button("Скопировать диагностику","diag-copy-pr")):"";
  const ctrl=phase==="ready"||phase==="blocked"?buttons(button("Запустить тестовый экземпляр","p-launch","primary"),button("Отложить","p-dismiss")):
    ["returnFailed","launchFailed"].includes(phase)?buttons(button("Проверить возврат через ярлык","p-recover","primary")):
    canRetry?buttons(button("Повторить подготовку","p-retry","primary"),button("Закрыть сообщение","p-dismiss")):
    phase==="downloading"?buttons(button("Отменить скачивание","p-cancel")):"";
  return `<div class="status-box ${canRetry||["returnFailed","launchFailed"].includes(phase)?"bad":phase==="returned"?"good":"info"}"><small>PR #${pr.nr} · ${esc(pr.title)}</small><div class="flow-title"><h3>${title}</h3>${activeOp?`<small>На этапе <span data-clock="${since}">${elapsed(since)}</span></small>`:""}</div><p>${reason}</p>
    ${phase==="downloading"?progress("Получено "+mib(state.job.bytes),state.job.bytes,pr.size)+`<p>${mib(state.job.bytes)} из ${mib(pr.size)}</p>`:activeOp?progress(title):""}${ctrl}${diagnostic}</div>`;
}
function checkForm(){
  const active=state.active;
  const rec=specific(active);
  const fields=active.checks.length?active.checks:[["manual","Сценарии, проверенные вручную"]];
  const complete=fields.every(([id])=>rec.check[id]?.status==="Пройдено")&&(active.checks.length||rec.notes.trim());
  const hasIssue=rec.notes.trim()||Object.values(rec.check).some(item=>item.status==="Не пройдено"||item.note?.trim());
  const current=!state.offline&&keyFor(active)===keyFor(prFor(active.nr));
  const options=["Не проверено","Пройдено","Не пройдено"];
  return `<section class="box check-form"><div class="flow-title"><h2>Пользовательская проверка</h2>${tag(rec.outcome||"Черновик",rec.outcome==="Принято"?"good":"")}</div>
    ${current?"":callout("Проверка сохранится в истории",state.offline?"GitHub недоступен. Актуальность нельзя подтвердить.":"Доступна другая ревизия. Текущий тест продолжится с прежней сборкой.","warn")}
    ${rec.planChanged?callout("Чек-лист обновлён","Результаты неизменённых пунктов сохранены. Проверьте новые и изменённые пункты.","warn"):""}
    <p class="muted">${active.checks.length?"Источник: раздел «Пользовательская приёмка» в описании PR.":"Ручная проверка без чек-листа из PR. Укажите, какие сценарии прошли и что обнаружили."}</p>
    ${fields.map(([id,label])=>`<div class="check-item"><label for="check-${id}">${esc(label)}</label><select id="check-${id}" data-check="${id}" ${rec.outcome?"disabled":""}>${options.map((opt,i)=>`<option ${(rec.check[id]?.status===opt||!rec.check[id]?.status&&!i)?"selected":""}>${opt}</option>`).join("")}</select>
      <label for="note-${id}" class="inline-label">Замечание к пункту</label><textarea rows="2" id="note-${id}" data-note="${id}" ${rec.outcome?"readonly":""}>${esc(rec.check[id]?.note)}</textarea></div>`).join("")}
    <label for="qa-notes">Общие замечания</label><textarea id="qa-notes" rows="3" ${rec.outcome?"readonly":""}>${esc(rec.notes)}</textarea>
    <p class="hint">Черновик сохраняется автоматически.</p>
    ${rec.outcome ? buttons(button("Отчёт для Codex","report-active","primary")) : buttons(button("Завершить проверку · Принято","p-accept","primary",!complete),button("Завершить проверку · Нужны исправления","p-reject","",!hasIssue),button("Завершить без решения","p-undecided"))}
    </section>`;
}
function tech(pr){
  const items=[["Ветка",pr.branch],["Head",pr.head],["Проверяемая ревизия",pr.rev],["Версия сборки",pr.version],["Артефакт",pr.artifact],["Размер",pr.size?mib(pr.size):""],["Хранение в Actions",pr.expires]];
  return `<details class="technical"><summary>Технические сведения</summary><dl class="meta">${items.filter(([,v])=>v).map(([k,v])=>`<dt>${k}</dt><dd><code>${esc(v)}</code></dd>`).join("")}</dl><p>${pr.run?github("actions/runs/"+pr.run,"Проверки и запуск Actions"):""} ${github("pull/"+pr.nr+"/files","Изменения на GitHub")}</p></details>`;
}
function history(pr){
  const results=Object.values(state.records).filter(r=>r.pr.nr===pr.nr);
  if(!results.length)return "<p>Сохранённых проверок пока нет.</p>";
  return `<div class="history-list">${results.map(r=>`<div><strong>${r.outcome||"Черновик"}</strong> · ${esc(r.pr.version)} ${tag(state.offline?"Свежесть неизвестна":keyFor(r.pr)===keyFor(pr)?"Текущая ревизия":"Прежняя ревизия",state.offline||keyFor(r.pr)!==keyFor(pr)?"warn":"good")}
    <p class="muted">${esc(r.date||"В работе")}</p>${button("Открыть отчёт","report-"+encodeURIComponent(keyFor(r.pr)))}${r.attempts?.map((item,i)=>`<p>${esc(item.outcome)} · ${esc(item.date)} ${button("Предыдущий отчёт","past-"+i+"-"+encodeURIComponent(keyFor(r.pr)))}</p>`).join("")||""}</div>`).join("")}
    <p class="hint">История хранится без срока и отдельно от тестовых архивов.</p>
    ${state.confirm?.kind==="history-delete"?callout("Удалить историю PR #"+pr.nr+"?","Завершённые решения и сохранённые отчёты по PR будут удалены. Текущий черновик и локальные сборки сохранятся.","warn")+buttons(button("Удалить историю","history-delete-confirm","primary"),button("Отмена","p-no")):
    results.some(r=>r.outcome||r.attempts?.length)?buttons(button("Удалить историю PR…","history-delete")):""}</div>`;
}
function reportText(rec,attempt){
  const result=attempt?.result||rec.result||resultSnapshot(rec);
  const outcome=attempt?.outcome||rec.outcome||"Черновик";
  const lines=result.check.map(c=>`- ${c.label} — ${c.status}${c.note?" · "+c.note:""}`);
  return [`Приёмка PR #${rec.pr.nr} · ${rec.pr.title}`,`Проверенная ревизия: ${rec.pr.rev}`,`Head: ${rec.pr.head}`,`Версия сборки: ${rec.pr.version}`,`Актуальность: ${state.offline?"не подтверждена":keyFor(rec.pr)===keyFor(prFor(rec.pr.nr))?(attempt?"прежнее решение":"текущая"):"прежняя ревизия"}`,"","Результаты проверок",...lines,"",`Общие замечания: ${result.notes||"нет"}`,`Итог: ${outcome}`].join("\n");
}
function diagnosticText(kind){
  const pr=state.job?.pr;
  if(kind==="pr"&&pr){
    const [title,reason]=pStages[state.job.phase];
    return [
      "Диагностика Marvin · PR Testing (демонстрация)",
      "Время: "+new Date(state.job.since).toISOString(),
      "PR #"+pr.nr,
      "Проверенная ревизия: "+pr.rev,
      "Версия сборки: "+pr.version,
      "Стадия: "+title,
      "Предыдущая стадия: "+(pStages[state.job.previousPhase]?.[0]||"Не зафиксирована"),
      "Подтверждённый исход: "+(state.job.phase==="launchFailed"?"Готовность тестовой сборки не подтверждена.":"Готовность основной версии не подтверждена."),
      "Следующее действие: "+reason
    ].join("\n");
  }
  const [title,reason,next]=stages[state.u];
  return [
    "Диагностика Marvin · обновление (демонстрация)",
    "Время: "+new Date(state.uSince).toISOString(),
    "Канал: "+state.channel,
    "Исходная версия: "+prev(),
    "Целевая версия: "+target(),
    "Стадия: "+title,
    "Последняя стадия перед сбоем: "+(stages[state.uErrorStage]?.[0]||"Не зафиксирована"),
    "Подтверждённый исход: "+reason,
    "Следующее действие: "+next
  ].join("\n");
}
function diagnosticPanel(){
  if(!state.diagnostic)return "";
  return `<section class="box report-box"><h2>Диагностический отчёт</h2><label class="sr-only" for="diagnostic-text">Текст диагностики</label><textarea rows="9" id="diagnostic-text" readonly>${esc(state.diagnostic)}</textarea>
    ${buttons(button("Скопировать текст","diag-copy-text","primary"),button("Закрыть отчёт","diag-close"))}</section>`;
}
function reportPanel(){
  if(!state.reportKey)return "";
  const r=state.records[state.reportKey.id];
  if(!r)return "";
  return `<section class="box report-box"><h2>Отчёт для передачи Codex</h2><label class="sr-only" for="copy-report">Текст отчёта</label><textarea rows="13" id="copy-report" readonly>${esc(reportText(r,r.attempts?.[state.reportKey.attempt]))}</textarea>
  ${buttons(button("Скопировать отчёт","report-copy","primary"),button("Закрыть отчёт","report-close"))}</section>`;
}
function cachePanel(){
  const local=Object.values(state.cache);
  return `<section class="box"><h2>Локальные сборки</h2><p>Свободные незакреплённые пакеты очищаются автоматически при подтверждённых условиях. История проверок сохраняется.</p><p class="muted">${local.length} · ${mib(local.reduce((sum,r)=>sum+r.size,0))}</p>
    ${local.map(r=>`<div class="cache-row"><div><strong>PR #${r.nr} · ${esc(r.title)}</strong><p class="muted">${r.version} · ${mib(r.size)}</p><div class="labels">${r.pin?tag("Закреплена","info"):""}${protectedBuild(r.rev)?tag("Используется","warn"):""}${state.offline?tag("Свежесть не подтверждена","warn"):""}</div></div>
    <div>${button(r.pin?"Открепить":"Закрепить","pin-"+r.rev)}${button("Удалить…","remove-"+r.rev,"",r.pin||protectedBuild(r.rev))}
    ${state.offline&&!protectedBuild(r.rev)&&r.checks?button("Запустить сохранённую…","cached-"+r.rev,"primary"):""}</div></div>`).join("")||"<p>Сохранённых архивов нет.</p>"}
    ${state.confirm?.kind==="remove"?callout("Удалить локальный архив?",`Освободится ${mib(state.cache[state.confirm.rev]?.size||0)}. Записи приёмки сохранятся.`,"warn")+buttons(button("Удалить архив","p-remove","primary"),button("Отмена","p-no")):""}
    ${state.confirm?.kind==="prepare"?confirmPanel():""}</section>`;
}
function confirmPanel(){
  const c=state.confirm;
  if(!c)return "";
  if(c.kind==="prepare")return callout(c.historical?"Запустить ранее проверенную сборку?":"Подготовить эту сборку?",c.historical?`GitHub не отвечает. Актуальность PR #${c.pr.nr} и сборки ${c.pr.version} неизвестна. Итог сохранится в истории.`:`PR #${c.pr.nr} · ${c.pr.title}. Подготовка идёт в фоне. Вы подтвердите запуск отдельным действием.`,"warn")+buttons(button(c.historical?"Подготовить историческую сборку":"Подготовить сборку","p-prepare","primary"),button("Отмена","p-no"));
  if(c.kind==="return")return callout("Вернуться к основной версии?","Тестовый экземпляр будет закрыт. Черновик и зафиксированное решение сохранятся.","warn")+buttons(button("Подтвердить возврат","p-return","primary"),button("Продолжить тест","p-no"));
  return "";
}
const catalogFilters={all:"Все PR",ready:"Готовы к приёмке",waiting:"Ожидают сборку",repeat:"Требуют повторной проверки",done:"Приёмка завершена"};
function filterMatches(pr){
  const stored=state.records[keyFor(pr)];
  const currentResult=Boolean(stored?.outcome);
  const repeat=Boolean(stored?.planChanged||(!currentResult&&lastResult(pr)));
  if(state.catalogStatus==="ready")return !state.offline&&canStage(pr)&&!currentResult;
  if(state.catalogStatus==="waiting")return !state.offline&&!["closed","merged"].includes(pr.state)&&(pr.ci==="queue"||pr.build==="waiting"&&pr.ci!=="fail");
  if(state.catalogStatus==="repeat")return repeat;
  if(state.catalogStatus==="done")return currentResult;
  return true;
}
function prPanel(){
  const selected=prFor(state.selected);
  const active=state.active;
  const view=state.view;
  const updating=windowStages.includes(state.u);
  const cacheLink=button(view==="cache"?"Каталог PR":"Локальные сборки","p-cache");
  const controls=`<div class="toolbar"><span class="muted">Настройки / Приложение</span><div>${cacheLink}${button("Обновить сведения","p-refresh")}</div></div>`;
  const showActive=active?`<div class="test-banner"><div><strong>Тестовый режим · PR #${active.nr}</strong><p>${esc(active.title)} · ${active.version}${state.hidden?" · окно приёмки закрыто":""}</p></div><div>${state.hidden?button("Открыть приёмку","p-show","primary"):button("Закрыть окно приёмки","p-hide")}${button("Вернуться к основной версии…","p-confirm-return")}</div></div>`:"";
  const waiting=active?'<p class="inline-label">Проверка обновлений основной версии начнётся после возврата.</p>':"";
  const liveInfo=state.offline?callout("GitHub недоступен","Последние сведения сохранены. В «Локальных сборках» можно выбрать ранее проверенный ZIP.","warn"):"";
  const rows=list.map(item=>prFor(item.nr)).filter(pr=>`#${pr.nr} ${pr.title}`.toLowerCase().includes(state.filter.toLowerCase())&&filterMatches(pr));
  const table=rows.length?`<div class="table-wrap"><table class="pr-table"><thead><tr><th scope="col">Pull request</th><th scope="col">PR</th><th scope="col">CI</th><th scope="col">Сборка</th><th scope="col">Актуальность</th><th scope="col">Приёмка</th></tr></thead><tbody>${rows.map(r=>`<tr class="${r.nr===state.selected?"chosen":""}"><td><button class="pick" type="button" data-action="pr-${r.nr}" aria-pressed="${r.nr===state.selected}"><strong>#${r.nr} · ${r.title}</strong></button></td><td>${originLabel(r)}</td><td>${ciLabel(r)}</td><td>${buildLabel(r)}</td><td>${freshness(r)}</td><td>${verdict(r)}</td></tr>`).join("")}</tbody></table></div>`:"<p class='muted'>Нет PR с выбранными условиями.</p>";
  const why=state.offline?"Статус в GitHub не подтверждён.":selected.ci==="queue"?"CI ждёт свободного воркера. Запуск будет доступен после успешных проверок и готовности ZIP.":selected.ci==="fail"?"CI завершился ошибкой. Откройте технические сведения для перехода к проверкам.":selected.build==="none"?"CI пройден, но Windows ZIP отсутствует. Запустить этот PR сейчас нельзя.":selected.build==="error"?"Проверки прошли, упаковка завершилась ошибкой. Дождитесь нового пакета.":"Сборка соответствует текущей ревизии и готова к подготовке.";
  const occupied=state.job&&["downloading","verifying","switching","launching","returning"].includes(state.job.phase);
  const details=`<section class="box"><h2>PR #${selected.nr} · ${selected.title}</h2><p><strong>${selected.goal}</strong></p><p>${selected.change}</p><div class="status-box"><p>${why}</p></div>
    <h3>Что проверить</h3>${planChecks(selected)}
    ${lastResult(selected)?callout("Прежний итог сохранён",state.offline?"Актуальность не подтверждена.":"Новая ревизия требует повторной проверки.","warn"):""}
    ${(!state.confirm&&(!active||keyFor(active)!==keyFor(selected))&&canStage(selected))?buttons(button("Подготовить сборку…","p-confirm-prep","primary",occupied||updating)):""}
    ${view!=="cache"&&state.confirm?.kind==="prepare"?confirmPanel():""}${tech(selected)}
    <details><summary>История приёмки</summary>${history(selected)}</details></section>`;
  const displayChecks=active&&!state.hidden&&active.nr===state.selected&&view==="catalog";
  const noticeList=state.notices.length?`<details class="notices"><summary>Уведомления · ${state.notices.length}</summary><ul class="side-list">${state.notices.map(n=>`<li>${esc(n)}</li>`).join("")}</ul></details>`:"";
  if(active&&state.hidden)return showActive+waiting+(state.confirm?.kind==="return"?confirmPanel():"")+jobPanel();
  return controls+showActive+waiting+liveInfo+noticeList+jobPanel()+(state.confirm?.kind==="return"?confirmPanel():"")+
    (view==="cache"?cachePanel():`<div class="pr-grid v2-pr"><section class="box"><h2>Приёмка pull request</h2><label class="sr-only" for="pr-filter">Поиск по названию и номеру</label><input id="pr-filter" type="search" value="${esc(state.filter)}" placeholder="Номер или название PR"><label class="catalog-filter" for="catalog-status">Фильтр <select id="catalog-status">${Object.entries(catalogFilters).map(([id,label])=>`<option value="${id}" ${state.catalogStatus===id?"selected":""}>${label}</option>`).join("")}</select></label>${table}</section>${details}</div>`)+(displayChecks?checkForm():"")+reportPanel();
}
function demoPanel(){
  const update=state.tab==="update";
  return `<p>${update?"Продвигайте фоновые этапы. Секундомер показывает реальное время в текущем состоянии макета. Значения байтов демонстрационные.":"Продвигайте подготовку и смену экземпляра. События CI, GitHub и сбои воспроизводятся без внешних действий."}</p>`+
    (update?buttons(button("Следующий этап","du-next","primary",!uNext[state.u]),button("Получить следующий блок","du-bytes","",state.u!=="download"),
      button("Сбой запуска","du-crash"),button("Частичная готовность","du-partial"),button("Прервать скачивание","du-stop"),button("Нет сети","du-network"),
      button("Мало места","du-space"),button("Повреждённый пакет","du-bad"),button("Перезагрузка","du-reboot"),button("Сбой восстановления","du-recovery-fail"),button("Вернуть окно в центр","du-center"),button("Сбросить макет","reset")):
    buttons(button("Следующий этап","dp-next","primary",!pNext[state.job?.phase]),button("Получить следующий блок","dp-bytes","",state.job?.phase!=="downloading"),
      button("Изменить чек-лист #161","dp-plan", "",state.planChanged||state.offline),button("Новая ревизия #161","dp-new"),button("Сборка #161 готова","dp-ready","",!state.revision),button("Ошибка CI #163","dp-ci-fail"),button("Сбой упаковки #163","dp-build-fail"),button("Сборка #163 готова","dp-ci-ready"),
      button(state.offline?"Восстановить связь GitHub":"Отключить GitHub","dp-offline"),button("Статус #161 стал «Слит»","dp-merge"),button("Статус #143 стал «Закрыт»","dp-close"),button("Сбой теста","dp-crash","",!state.active),
      button("Перезагрузка","dp-reboot","",!state.active&&!state.job),button("Сбой запуска теста","dp-launch-fail","",state.job?.phase!=="launching"),button("Сбой возврата","dp-return-fail","",state.job?.phase!=="returning"),button("Сбой скачивания","dp-fail","",!state.job),button("Мало места","dp-space","",!state.job),button("Подготовить пример нового выпуска","dp-update"),button("Сбросить макет","reset")));
}
function startJob(pr,phase, historical=false){
  state.job={pr:{...pr},phase,since:Date.now(),bytes:0,historical,previous:null};
}
function recoverUpdate(){
  state.uHidden=false;
  uTo(["stopping","copying","installing","probe","rollback","spaceStopped","recoveryFailed"].includes(state.recoverFrom||state.u)?"rollback":"stopped");
}
const transitions={
  "screen-update":()=>{state.tab="update";state.confirm=null;state.diagnostic=null;},
  "screen-pr":()=>{state.tab="pr";state.confirm=null;state.diagnostic=null;},
  "u-notes":()=>{state.changes=!state.changes;},
  "u-defer":()=>{state.uDeferred=true;},
  "u-download":()=>{if(!state.active){state.uDeferred=false;uTo("download");}},
  "u-cancel":()=>uTo("stopped"),
  "u-check":()=>uTo("check"),
  "u-install":()=>{if(!state.active){state.uHidden=false;uTo("stopping");}},
  "u-recheck":()=>uTo("installed"),
  "u-hide":()=>{state.uHidden=true;},
  "u-open":()=>{state.uHidden=false;},
  "u-reconcile":recoverUpdate,
  "du-next":()=>{if(state.u==="check"){const next=state.pendingRelease?"offer":"current";state.pendingRelease=false;uTo(next);}else uTo(uNext[state.u]);},
  "du-bytes":()=>{state.received=Math.min(305501545,state.received+61*MIB);},
  "du-crash":()=>{state.uHidden=false;uTo("rollback");},
  "du-partial":()=>uTo("partial"),
  "du-stop":()=>uTo("stopped"),
  "du-network":()=>uTo("network"),
  "du-space":()=>uTo(windowStages.includes(state.u)?"spaceStopped":"space"),
  "du-bad":()=>uTo("badFile"),
  "du-reboot":()=>{state.recoverFrom=state.u;state.uHidden=false;uTo("unknown");},
  "du-recovery-fail":()=>uTo("recoveryFailed"),
  "du-center":()=>{state.position={x:0,y:0};},
  "p-cache":()=>{state.view=state.view==="catalog"?"cache":"catalog";state.confirm=null;},
  "p-refresh":()=>{collect();state.toast=state.offline?"GitHub недоступен. Локальные сборки сохранены.":"Каталог синхронизирован.";},
  "p-confirm-prep":()=>{const pr=prFor(state.selected);state.confirm={kind:"prepare",pr,historical:state.offline};},
  "p-prepare":()=>{const c=state.confirm;if(c?.kind!=="prepare")return;startJob(c.pr,state.cache[c.pr.rev]?"verifying":"downloading",c.historical);state.confirm=null;},
  "p-launch":()=>{
    if(!state.job)return;
    if(windowStages.includes(state.u)){pTo("blocked");return;}
    const pr=state.job.pr;
    if(!state.job.historical&&!state.offline&&keyFor(pr)!==keyFor(prFor(pr.nr))){
      state.toast="Ревизия изменилась. Выберите текущую сборку или ранее проверенную архивную копию.";
      state.job=null;
      return;
    }
    state.job.previous=state.active?.rev || null;
    pTo("switching");
  },
  "p-cancel":()=>pTo("failed"),
  "p-dismiss":()=>{state.job=null;},
  "p-retry":()=>{state.job.bytes=0;pTo("downloading");},
  "p-hide":()=>{state.hidden=true;state.confirm=null;},
  "p-show":()=>{state.hidden=false;state.view="catalog";state.selected=state.active.nr;},
  "p-confirm-return":()=>{state.confirm={kind:"return"};},
  "p-return":()=>{if(state.active){startJob(state.active,"returning");pTo("returning");}state.confirm=null;},
  "p-recover":()=>pTo("returning"),
  "history-delete":()=>{state.confirm={kind:"history-delete",nr:state.selected};},
  "history-delete-confirm":()=>{
    const nr=state.confirm?.nr;
    if(!nr)return;
    for(const [id,rec] of Object.entries(state.records)){
      if(rec.pr.nr!==nr)continue;
      if(rec.outcome)delete state.records[id];
      else rec.attempts=[];
    }
    state.reportKey=null;
    state.confirm=null;
    state.toast="История удалена. Локальные сборки и незавершённый черновик сохранены.";
  },
  "p-no":()=>{state.confirm=null;},
  "p-accept":()=>finishCheck("Принято"),
  "p-reject":()=>finishCheck("Нужны исправления"),
  "p-undecided":()=>finishCheck("Без решения"),
  "p-remove":()=>{const rev=state.confirm?.rev;if(rev&&state.cache[rev]&&!protectedBuild(rev)&&!state.cache[rev].pin)delete state.cache[rev];state.confirm=null;},
  "report-active":()=>{state.reportKey={id:keyFor(state.active)};},
  "report-close":()=>{state.reportKey=null;},
  "diag-close":()=>{state.diagnostic=null;},
  "dp-next":()=>pTo(pNext[state.job?.phase]),
  "dp-bytes":()=>{if(state.job)state.job.bytes=Math.min(state.job.pr.size,state.job.bytes+55*MIB);},
  "dp-plan":()=>{
    state.planChanged=true;
    const pr=prFor(161);
    reconcilePlan(pr);
    if(state.active&&keyFor(state.active)===keyFor(pr))state.active.checks=pr.checks;
    state.selected=161;
    notice("plan-"+pr.rev,"PR #161 · чек-лист изменился. Проверьте новые и изменённые пункты.");
  },
  "dp-new":()=>{
    if(state.revision)return;
    state.revision=1;
    state.selected=161;
    notice("new-"+updated.rev,"PR #161 · появилась новая ревизия. Прежняя проверка остаётся в истории.");
  },
  "dp-ready":()=>{if(state.revision){state.revision=2;notice("ready-"+updated.rev,"PR #161 · сборка новой ревизии готова к подготовке.");}},
  "dp-ci-fail":()=>{state.ciOverride[163]="fail";notice("ci-fail-163","PR #163 · CI завершился ошибкой.");},
  "dp-build-fail":()=>{state.ciOverride[163]="buildError";notice("build-fail-163","PR #163 · упаковка тестовой сборки завершилась ошибкой.");},
  "dp-ci-ready":()=>{state.ciOverride[163]="pass";notice("ready-163","PR #163 · тестовая сборка готова.");},
  "dp-offline":()=>{state.offline=!state.offline;state.confirm=null;if(!state.offline)collect();},
  "dp-merge":()=>{state.closed[161]="merged";collect();},
  "dp-close":()=>{state.closed[143]="closed";collect();},
  "dp-crash":()=>{if(state.active){startJob(state.active,"interrupted");pTo("interrupted");}},
  "dp-reboot":()=>{if(state.active){startJob(state.active,"reboot");pTo("reboot");}else if(state.job)pTo(state.job.phase==="downloading"?"failed":"reboot");},
  "dp-launch-fail":()=>pTo("launchFailed"),
  "dp-return-fail":()=>pTo("returnFailed"),
  "dp-fail":()=>pTo("failed"),
  "dp-space":()=>pTo("space"),
  "dp-update":()=>{state.pendingRelease=true;if(!state.active)uTo("check");},
  reset:()=>{const {tab,theme}=state;state={...initial(),tab,theme};}
};
function bindDrag(){
  const handle=document.querySelector("#drag-handle");
  if(!handle)return;
  const win=handle.closest(".window");
  handle.addEventListener("pointerdown",event=>{
    if(event.button!==0||event.target.closest("button"))return;
    const start={x:event.clientX-state.position.x,y:event.clientY-state.position.y};
    handle.setPointerCapture(event.pointerId);
    const move=point=>{
      state.position={x:Math.max(0,Math.min(125,point.clientX-start.x)),y:Math.max(0,Math.min(100,point.clientY-start.y))};
      win.style.transform=`translate(${state.position.x}px,${state.position.y}px)`;
    };
    handle.addEventListener("pointermove",move);
    handle.addEventListener("lostpointercapture",()=>{handle.removeEventListener("pointermove",move);save();},{once:true});
  });
}
function render(action){
  const expanded=[...surface.querySelectorAll("details[open] summary")].map(node=>node.textContent.split(" · ")[0]);
  document.documentElement.dataset.theme=state.theme;
  document.querySelector("#theme").textContent=state.theme==="covas"?"Тема MARVIN":"Тема COVAS";
  document.querySelectorAll(".tabs button").forEach(tab=>{
    if(tab.dataset.action===`screen-${state.tab}`)tab.setAttribute("aria-current","page");
    else tab.removeAttribute("aria-current");
  });
  surface.innerHTML=(state.tab==="update"?updatePanel():prPanel())+diagnosticPanel()+
    (state.toast?`<p role="status" class="toast">${esc(state.toast)}</p>`:"");
  demo.innerHTML=demoPanel();
  surface.querySelectorAll("details summary").forEach(node=>{if(expanded.includes(node.textContent.split(" · ")[0]))node.parentElement.open=true;});
  bindDrag();
  if(action){
    const next=[...document.querySelectorAll("button[data-action]")].find(el=>el.dataset.action===action&&!el.disabled);
    if(next)next.focus({preventScroll:true});
    else{
      const h2=surface.querySelector("h2");
      if(h2){h2.tabIndex=-1;h2.focus({preventScroll:true});}
    }
  }
  save();
}
async function copyReport(action){
  const diagnostic=action.startsWith("diag-");
  const openedNow=diagnostic&&action!=="diag-copy-text";
  if(openedNow){
    state.diagnostic=diagnosticText(action.endsWith("pr")?"pr":"update");
    render(action);
  }
  const textarea=document.querySelector(diagnostic?"#diagnostic-text":"#copy-report");
  if(!textarea)return;
  try{
    await navigator.clipboard.writeText(textarea.value);
    state.toast=diagnostic?"Диагностика скопирована.":"Отчёт скопирован. Его можно вставить в Codex вручную.";
    render(diagnostic?"diag-copy-text":"report-copy");
    if(openedNow)document.querySelector("#diagnostic-text")?.scrollIntoView({block:"nearest"});
  }catch{
    textarea.focus();
    textarea.select();
    state.toast="Текст выделен. Используйте Ctrl+C или команду «Копировать».";
    const message=surface.querySelector(".toast")||document.createElement("p");
    message.className="toast";
    message.setAttribute("role","status");
    message.textContent=state.toast;
    surface.append(message);
  }
  save();
}
document.addEventListener("click",event=>{
  const el=event.target.closest("button");
  if(!el||el.disabled)return;
  const action=el.dataset.action;
  state.toast="";
  if(el.id==="theme")state.theme=state.theme==="covas"?"marvin":"covas";
  else if(action==="report-copy"||action?.startsWith("diag-copy-")){void copyReport(action);return;}
  else if(transitions[action])transitions[action]();
  else if(/^pr-\d+$/.test(action||"")){
    state.selected=Number(action.slice(3));state.confirm=null;state.reportKey=null;
  }else if(action?.startsWith("pin-")){
    const cached=state.cache[action.slice(4)];
    if(cached){cached.pin=!cached.pin;collect();}
  }else if(action?.startsWith("remove-")){
    state.confirm={kind:"remove",rev:action.slice(7)};
  }else if(action?.startsWith("cached-")){
    const pr=state.cache[action.slice(7)];
    if(pr)state.confirm={kind:"prepare",pr,historical:true};
  }else if(action?.startsWith("report-")){
    state.reportKey={id:decodeURIComponent(action.slice(7))};
  }else if(action?.startsWith("past-")){
    const match=action.match(/^past-(\d+)-(.+)$/);
    state.reportKey={id:decodeURIComponent(match[2]),attempt:Number(match[1])};
  }else return;
  const status=state.tab==="update"?stages[state.u][0]:state.job?pStages[state.job.phase][0]:`PR #${state.selected}`;
  announcement.textContent=status;
  render(action);
});
function setCheck(id,patch){
  const rec=specific(state.active);
  rec.check[id]={...(rec.check[id]||{}),...patch};
  save();
}
document.addEventListener("change",e=>{
  const control=e.target;
  if(control.id==="catalog-status"){
    state.catalogStatus=control.value;
    const valid=list.map(item=>prFor(item.nr)).filter(filterMatches);
    if(valid.length&&!valid.some(pr=>pr.nr===state.selected)){state.selected=valid[0].nr;state.confirm=null;state.reportKey=null;}
    render();
    document.getElementById("catalog-status")?.focus();
    return;
  }
  if(control.id==="channel"){state.channel=control.value;state.changes=false;render();return;}
  if(control.dataset.check&&state.active){
    setCheck(control.dataset.check,{status:control.value});
    render();
    document.getElementById(control.id)?.focus({preventScroll:true});
  }
});
document.addEventListener("input",e=>{
  const control=e.target;
  if(control.id==="pr-filter"){
    state.filter=control.value;
    render();
    const input=document.getElementById("pr-filter");
    input.focus({preventScroll:true});
    input.setSelectionRange(input.value.length,input.value.length);
  }
  if(!state.active)return;
  const rec=specific(state.active);
  if(control.id==="qa-notes")rec.notes=control.value;
  else if(control.dataset.note)setCheck(control.dataset.note,{note:control.value});
  else return;
  const reject=surface.querySelector('[data-action="p-reject"]');
  if(reject)reject.disabled=!rec.notes.trim()&&!Object.values(rec.check).some(item=>item.status==="Не пройдено"||item.note?.trim());
  const accept=surface.querySelector('[data-action="p-accept"]');
  if(accept&&!state.active.checks.length)accept.disabled=rec.check.manual?.status!=="Пройдено"||!rec.notes.trim();
  save();
});
setInterval(()=>{
  document.querySelectorAll("[data-clock]").forEach(node=>{
    const value=elapsed(Number(node.dataset.clock));
    if(node.textContent!==value)node.textContent=value;
  });
},500);
render();
