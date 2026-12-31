// RichResponse v1 is display-only. Project selected fields from the portal's
// evidence cards, never raw tool responses, logs, provider traces or actions.
const clip = (s, n) => s.length <= n ? s : s.slice(0, n - 1).replace(/[\uD800-\uDBFF]$/, '') + '…';
const number = n => Number.isFinite(n) && Math.abs(n) <= 1e15 ? n : null;
const value = v => typeof v === 'string' ? clip(v, 180) : number(v);
const state = v => v === true ? 'Да' : v === false ? 'Нет' : null;
const array = v => Array.isArray(v) ? v : [];

function metrics(items) {
  const fields = items.flatMap(([label, v, unit = '']) =>
    label && value(v) != null ? [{label: clip(label, 120), value: value(v), unit}] : []);
  return fields.length ? {type: 'metrics', items: fields.slice(0, 8)} : null;
}

function table(columns, rows, cells) {
  const data = array(rows).slice(0, 12).filter(Boolean).map(r => cells(r).map(value))
    .filter(row => row[0] != null);
  return data.length ? {type: 'table', columns, rows: data} : null;
}

function chart(samples) {
  const values = array(samples).slice(-31).map(number);
  if (values.filter(n => n !== null).length < 2) return null;
  return {
    type: 'chart', kind: 'line', title: 'Загрузка процессора по замерам', unit: '%',
    labels: values.map((_, i) => String(i + 1)), series: [{name: 'CPU', values}],
  };
}

function project({kind, data: d, series, view}) {
  switch (kind) {
    case 'system':
      return [metrics([
        ['CPU', d.cpuPercent, '%'], ['Память', d.memoryPercent, '%'],
        ['Диск', d.diskPercent, '%'], ['Свободно', d.diskFreeGiB, 'ГиБ'],
        ['Процессор', d.cpuC, '°C'], ['Накопитель', d.ssdC, '°C'],
      ]), chart(series?.cpuPercent)];
    case 'history':
      return [chart(d.cpuPercent)];
    case 'disk':
      return [metrics([
        ['Занято', d.usedGiB, 'ГиБ'], ['Свободно', d.freeGiB, 'ГиБ'],
        ['Всего', d.totalGiB, 'ГиБ'], ['Температура', d.temperatureC, '°C'],
      ])];
    case 'cpu': case 'memory': case 'cache': case 'activity':
      return [table(['Процесс', 'CPU, %', 'ОЗУ, МиБ', 'Кэш, МиБ'], d.rows,
        r => [r.name, r.cpuPercent, r.memoryMiB, r.cacheMiB])];
    case 'models':
      return [table(['Модель', 'Группа', 'Загружена', 'Память, ГиБ'], d.models,
        r => [r.name, r.group, state(r.loaded), r.memoryGiB])];
    case 'services':
      return [table(['Служба', 'Доступна', 'Состояние'], d.services, r => [r.name, state(r.ok), r.state])];
    case 'directory':
      return [table(['Служба', 'Тип', 'Состояние'], d.rows, r => [r.target, r.manager, r.state])];
    case 'service':
      return [metrics([['Состояние', d.state], ['Работает', state(d.running)],
        ['Проверка', d.health], ['Перезапуски', d.restarts]])];
    case 'application':
      if (view === 'journal') return [];
      return [metrics(Object.entries(d.facts || {})),
        table(['Показатель', 'Значение', 'Подробности'], d.rows, r => [r.name, r.value, r.detail])];
    default:
      return [];
  }
}

export function richResponse(events) {
  const blocks = [];
  // Keep recent observations together with their headings. Allow room for
  // default fields when the server validates and re-serializes the payload.
  let remaining = 15 * 1024;
  for (let i = events.length - 1; i >= 0 && blocks.length < 30; i--) {
    const card = events[i]?.card;
    if (!card?.data || typeof card.title !== 'string' || !card.title.trim()) continue;
    const group = project(card).filter(Boolean);
    if (!group.length) continue;
    group.unshift({type: 'heading', text: clip(card.title, 120), level: 3});
    const bytes = Buffer.byteLength(JSON.stringify(group));
    if (bytes > remaining) break;
    remaining -= bytes;
    blocks.unshift(...group);
  }
  return blocks.length ? {version: 1, blocks} : undefined;
}
