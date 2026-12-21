/* Chores tab: repeating jobs, due first, one tick (with "done by") and a per-chore log. */
(function(){
const Pad = window.Pad;

const empty = text => Pad.el('div', 'empty', text);
const field = (label, input) => Pad.el('label', 'field', label, input);

function dueText(c){
  if (!c.next_due) return 'no due date';
  const d = c.days_until;
  if (d == null) return Pad.fmtDate(c.next_due);
  if (d < 0) return Pad.fmtDate(c.next_due) + ' · ' + (-d) + ' day' + (d === -1 ? '' : 's') + ' late';
  if (d === 0) return 'due today';
  if (d === 1) return 'due tomorrow';
  return 'due ' + Pad.fmtDate(c.next_due);
}

function choreRow(c){
  const tick = Pad.el('button', {class: 'tick', type: 'button', 'aria-label': 'Done: ' + c.name});
  tick.innerHTML = Pad.check;   // trusted constant SVG from core.js
  tick.addEventListener('click', () => doneChore(c));
  const late = c.days_until != null && c.days_until < 0;
  const sub = Pad.el('div', 'sub' + (late ? ' late' : ''),
    [c.assignee ? 'For ' + c.assignee : '', dueText(c)].filter(Boolean).join(' · '));
  const grow = Pad.el('div', 'grow', Pad.el('div', 'txt', c.name), sub);
  grow.addEventListener('click', () => choreModal(c));
  return Pad.el('div', 'row', tick, grow);
}

async function doneChore(c){
  const by = await Pad.prompt('Done by', Pad.setting('chore.by', c.assignee || ''));
  if (by === null) return;
  Pad.setSetting('chore.by', by);
  try {
    await Pad.api('POST', '/api/chores/' + c.id + '/done', {by});
    Pad.toast('Done: ' + c.name);
    Pad.show();
  } catch(e){ Pad.toast(e.message, true); }
}

function choreModal(c){
  const isNew = !c;
  const f = {
    name: Pad.el('input', {'aria-label': 'Chore name', placeholder: 'e.g. Water the plants'}),
    interval: Pad.el('input', {type: 'number', min: '1', inputmode: 'numeric', 'aria-label': 'Every days', value: '7'}),
    assignee: Pad.el('input', {'aria-label': 'Assignee', placeholder: 'Who usually does it'}),
  };
  if (c){
    f.name.value = c.name || '';
    f.interval.value = c.interval_days == null ? '' : c.interval_days;
    f.assignee.value = c.assignee || '';
  }
  const body = Pad.el('div', null, field('Name', f.name),
    Pad.el('div', 'grid2', field('Every N days', f.interval), field('Who', f.assignee)));
  const uf = Pad.el('div');
  if (c) body.append(uf);

  const actions = [];
  if (c) actions.push({label: 'Log', ghost: true, onClick: () => logModal(c)});
  if (c) actions.push({label: 'Delete', onClick: async close => {
    if (!await Pad.confirm('Delete ' + c.name + '?')) return;
    try { await Pad.api('DELETE', '/api/chores/' + c.id); close(); Pad.toast('Deleted'); Pad.show(); }
    catch(e){ Pad.toast(e.message, true); }
  }});
  actions.push({label: isNew ? 'Add' : 'Save', primary: true, onClick: async close => {
    const name = f.name.value.trim();
    if (!name) throw new Error('Name is required');
    const payload = {name, interval_days: Number(f.interval.value) || 1, assignee: f.assignee.value.trim()};
    if (isNew) await Pad.api('POST', '/api/chores', payload);
    else await Pad.api('PUT', '/api/chores/' + c.id, payload);
    close(); Pad.show();
  }});
  actions.push({label: 'Cancel', ghost: true, onClick: close => close()});

  Pad.modal({title: isNew ? 'Add chore' : 'Chore: ' + c.name, body, actions});
  if (c && Pad.userfields) Pad.userfields.attach('chore', c.id, uf).catch(() => {});
}

async function logModal(c){
  const box = Pad.el('div', 'pad', empty('Loading…'));
  Pad.modal({title: 'Log: ' + c.name, body: box, actions: [{label: 'Close', ghost: true, onClick: close => close()}]});
  try {
    const rows = await Pad.api('GET', '/api/chores/' + c.id + '/log');
    box.replaceChildren(...(rows.length
      ? rows.map(r => Pad.el('div', 'row', Pad.el('div', 'grow', r.by || 'Someone'), Pad.el('span', 'sub', r.ts || '')))
      : [empty('Nothing logged yet.')]));
  } catch(e){ box.replaceChildren(Pad.el('p', 'msg', e.message)); }
}

async function render(box){
  const chores = await Pad.api('GET', '/api/chores');
  const due = chores.filter(c => c.days_until != null && c.days_until <= 0).length;
  Pad.setHeader('Chores', due, 'due');

  box.append(Pad.el('div', 'actions',
    Pad.el('button', {class: 'btn green', type: 'button', onclick: () => choreModal(null)}, '+ Add chore')));

  if (!chores.length){ box.append(empty('No chores yet.')); return; }
  /* Due (and overdue) first, then the rest by how soon they are due. */
  const sorted = chores.slice().sort((a, b) => {
    const ad = a.days_until == null ? 1e9 : a.days_until, bd = b.days_until == null ? 1e9 : b.days_until;
    if ((ad <= 0) !== (bd <= 0)) return ad <= 0 ? -1 : 1;
    return ad - bd;
  });
  const pad = Pad.el('div', 'pad');
  for (const c of sorted) pad.append(choreRow(c));
  box.append(pad);
}

Pad.registerTab({id: 'chores', title: 'Chores', icon: '🧹', order: 70, render});
})();
