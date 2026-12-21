/* Shopping and To-do tabs: paper-pad rows with ticks, aisle groups for the shop list, offline-safe closes.
   To-do rows are numbered, and ticked ones move to a done list at #mine/done and #todo/done.
   Checked-off shopping is at #shop/done, one page per day. */
(function(){
const Pad = window.Pad;

const DONE_ICON = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6.5l1.5 1.5L7.5 5M3 12.5l1.5 1.5 3-3M3 18.5l1.5 1.5 3-3M11.5 6.5H21M11.5 12.5H21M11.5 18.5H21"/></svg>';
const BACK_ICON = '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 12H4M10 6l-6 6 6 6"/></svg>';

function headerCount(title, n){
  Pad.setHeader(title, n, n === 1 ? 'item' : 'items');
}

/* One ticked row: strike it, close the task (queued when offline) and drop it after the strike shows. */
function tickHandler(which, title, counter, stockBox){
  return async function(item, row){
    if (row.classList.contains('done')) return;
    row.classList.add('done');
    counter.n = Math.max(0, counter.n - 1);
    headerCount(title, counter.n);
    let res;
    try {
      const body = which === 'shop' ? {stock: stockBox.checked, at: new Date().toISOString()} : {at: new Date().toISOString()};
      res = await Pad.api('POST', '/api/lists/' + which + '/' + encodeURIComponent(item.id) + '/close', body, {queue:true});
    } catch(e){
      row.classList.remove('done');
      counter.n++;
      headerCount(title, counter.n);
      Pad.toast(e.message, true);
      return;
    }
    if (res && res.stocked) Pad.toast('Stocked ' + res.stocked.name);
    else if (res && res.queued) Pad.toast('Saved offline, will sync');
    else if (which !== 'shop') Pad.toast('Moved to done');
    setTimeout(() => dropRow(row), 500);
  };
}

/* Remove an aisle header once its last row is gone. */
function dropRow(row){
  const prev = row.previousElementSibling;
  const next = row.nextElementSibling;
  const list = row.parentElement;
  row.remove();
  if (list) renumber(list);
  if (prev && prev.classList.contains('group') && (!next || next.classList.contains('group'))) prev.remove();
}

/* To-do circles show the row's place in the list; close the gap after a tick. */
function renumber(list){
  list.querySelectorAll('.tick.num').forEach((t, i) => { t.textContent = i + 1; });
}

function makeRow(item, opts){
  const tick = Pad.el('button', {class: opts.num ? 'tick num' : 'tick', type:'button', 'aria-label':'Done: ' + item.content});
  if (opts.num) tick.textContent = opts.num;
  else tick.innerHTML = Pad.check;  // trusted constant SVG from core.js, never user text
  const grow = Pad.el('div', 'grow', Pad.el('div', 'txt', item.content));
  if (opts.showDue && item.due){
    const days = Pad.daysUntil(item.due);
    const text = days < 0 ? 'was due ' + Pad.fmtDate(item.due) : days === 0 ? 'due today' : Pad.fmtDate(item.due);
    grow.append(Pad.el('div', 'sub' + (days < 0 ? ' late' : ''), text));
  }
  const row = Pad.el('div', 'row', tick, grow);
  tick.addEventListener('click', () => opts.onTick(item, row));
  return row;
}

/* Undo on a done row: the item goes back on its list. onGone runs once the server has done it. */
function undoButton(which, item, onGone){
  const b = Pad.el('button', {class:'btn ghost', type:'button', 'aria-label':'Undo: ' + item.content, onclick: async () => {
    b.disabled = true;
    try {
      const r = await Pad.api('POST', '/api/lists/' + which + '/' + encodeURIComponent(item.id) + '/reopen');
      Pad.toast(r.unstocked ? 'Back on the list, out of the pantry' : 'Back on the list');
      onGone();
    } catch(e){ b.disabled = false; Pad.toast(e.message, true); }
  }}, 'Undo');
  return b;
}

/* Finished items, newest first, with the date and time each was ticked (shown in the phone's own time zone). */
async function donePage(box, which, title){
  Pad.setHeader(title + ': done', null, '');
  Pad.headerAction('Back to ' + title, BACK_ICON, () => Pad.open(which));
  const items = (await Pad.api('GET', '/api/lists/' + which + '/done')).items || [];
  Pad.setHeader(title + ': done', items.length, 'finished');
  const none = () => Pad.el('div', 'empty', 'Nothing finished yet.');
  if (!items.length){ box.append(none()); return; }
  let left = items.length;
  const list = Pad.el('div', 'pad', items.map(it => {
    const when = it.done_at ? 'Finished ' + new Date(it.done_at).toLocaleString([], {weekday:'short', month:'short', day:'numeric', year:'numeric', hour:'numeric', minute:'2-digit'})
      : 'Finish time not recorded';
    const row = Pad.el('div', 'row', Pad.el('div', 'grow', Pad.el('div', 'txt', it.content), Pad.el('div', 'sub', when)),
      undoButton(which, it, () => {
        row.remove();
        if (!box.isConnected) return;  // already on another page
        Pad.setHeader(title + ': done', --left, 'finished');
        if (!left) list.replaceWith(none());
      }));
    return row;
  }));
  box.append(list);
}

/* Checked-off shopping, one page per day that has items (newest day first, the phone's own time zone).
   Items from before finish times were recorded share one last page. */
let shopDay = null;  // the day being viewed, so a refresh on focus stays on it; the shopping list itself resets it
async function shopDonePage(box){
  Pad.setHeader('Checked off', null, '');
  Pad.headerAction('Back to Shopping', BACK_ICON, () => Pad.open('shop'));
  const items = (await Pad.api('GET', '/api/lists/shop/done')).items || [];
  const showNone = () => { Pad.setHeader('Checked off', 0, 'items'); box.replaceChildren(Pad.el('div', 'empty', 'Nothing checked off yet.')); };
  if (!items.length){ showNone(); return; }
  const days = new Map();
  for (const it of items){
    const day = it.done_at ? Pad.today(new Date(it.done_at)) : '';
    if (!days.has(day)) days.set(day, []);
    days.get(day).push(it);
  }
  let keys = [...days.keys()];
  let at = Math.max(0, keys.indexOf(shopDay));
  const older = Pad.el('button', {class:'btn ghost', type:'button', 'aria-label':'Older day', onclick: () => go(1)}, '‹');
  const newer = Pad.el('button', {class:'btn ghost', type:'button', 'aria-label':'Newer day', onclick: () => go(-1)}, '›');
  const label = Pad.el('div', {class:'daylabel', 'aria-live':'polite'});
  const list = Pad.el('div', 'pad');
  function go(step){ at += step; draw(); }
  function gone(day, it){
    const rest = days.get(day).filter(x => x !== it);
    if (rest.length) days.set(day, rest); else days.delete(day);
    if (!box.isConnected) return;  // already on another page
    const viewing = keys[at];
    keys = [...days.keys()];
    if (!keys.length){ showNone(); return; }
    at = days.has(viewing) ? keys.indexOf(viewing) : Math.min(at, keys.length - 1);  // an emptied day gives way to the next older one
    draw();
  }
  function draw(){
    const day = shopDay = keys[at], rows = days.get(day);
    headerCount('Checked off', rows.length);
    older.disabled = at === keys.length - 1;
    newer.disabled = at === 0;
    const name = !day ? 'Date not recorded' : Pad.fmtDate(day, {weekday:'short', month:'short', day:'numeric', year:'numeric'});
    label.replaceChildren(Pad.el('b', null, day === Pad.today() ? 'Today' : day === Pad.addDays(Pad.today(), -1) ? 'Yesterday' : name),
      Pad.el('div', 'sub', (day && day >= Pad.addDays(Pad.today(), -1) ? name + ' · ' : '') + 'page ' + (at + 1) + ' of ' + keys.length));
    list.replaceChildren(...rows.map(it => Pad.el('div', 'row', Pad.el('div', 'grow', it.content),
      it.done_at && Pad.el('div', 'sub', new Date(it.done_at).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'})),
      undoButton('shop', it, () => gone(day, it)))));
  }
  draw();
  box.append(Pad.el('div', 'daypager', older, label, newer), list);
}

function listTab(which){
  const shop = which === 'shop';
  const title = shop ? 'Shopping' : which === 'mine' ? 'My to-do' : 'Shared to-do';
  return async function(box, ctx){
    if (ctx.param === 'done') return shop ? shopDonePage(box) : donePage(box, which, title);
    if (shop) shopDay = null;
    Pad.headerAction(shop ? 'Checked-off list' : 'Done list', DONE_ICON, () => Pad.open(which, 'done'));
    const data = await Pad.api('GET', '/api/lists/' + which);
    const items = data.items || [];
    headerCount(title, items.length);

    const input = Pad.el('input', {type:'text', placeholder: shop ? 'Milk, eggs, apples' : 'What needs doing?', 'aria-label':'New item'});
    const date = shop ? null : Pad.el('input', {type:'date', 'aria-label':'Due date (optional)', style:'max-width:140px'});
    const form = Pad.el('form', 'add', input, date, Pad.el('button', {class:'btn green', type:'submit'}, 'Add'));
    form.addEventListener('submit', async e => {
      e.preventDefault();
      const names = input.value.split(',').map(s => s.trim()).filter(Boolean);  // the shop list takes one task per name
      if (!names.length) return;
      const body = {names};
      if (date && date.value) body.due = date.value;
      try { await Pad.api('POST', '/api/lists/' + which, body); }
      catch(err){ Pad.toast(err.message, true); return; }
      input.value = '';
      if (date) date.value = '';
      Pad.show();
      setTimeout(() => { const i = document.querySelector('form.add input'); if (i) i.focus(); }, 40);
    });
    box.append(form);
    if (data.backend === 'sheet'){
      box.append(Pad.el('div', {style:'margin:0 0 10px;font-size:13px;color:var(--soft)'},
        'Synced with your Google Sheet' + (data.note ? ' (' + data.note + ', may be out of date)' : '')));
    }

    let stockBox = null;
    if (shop){
      stockBox = Pad.el('input', {type:'checkbox', style:'width:auto;height:auto;padding:0;margin:0;accent-color:var(--green)'});
      stockBox.checked = Pad.setting('stockOnTick', true) !== false;
      stockBox.addEventListener('change', () => Pad.setSetting('stockOnTick', stockBox.checked));
      box.append(Pad.el('label', {style:'display:flex;align-items:center;gap:8px;margin:0 0 12px;font-size:14px;color:var(--soft)'},
        stockBox, 'Add to pantry when ticked'));
    }

    const counter = {n: items.length};
    const onTick = tickHandler(which, title, counter, stockBox);
    if (!items.length){
      box.append(Pad.el('div', 'empty', shop ? 'The shopping list is empty.' : 'Nothing to do.'));
    } else {
      const list = Pad.el('div', 'pad');
      let aisle = null;
      for (const [i, it] of items.entries()){
        if (shop && (it.aisle || 'Other') !== aisle){
          aisle = it.aisle || 'Other';
          list.append(Pad.el('div', 'group', aisle));
        }
        list.append(makeRow(it, {showDue: !shop, num: shop ? 0 : i + 1, onTick}));
      }
      box.append(list);
    }

    if (shop){
      const low = Pad.el('button', {class:'btn ghost', type:'button', onclick: async () => {
        low.disabled = true;
        try {
          const r = await Pad.api('POST', '/api/shopping/low');
          const n = (r.added || []).length;
          Pad.toast(n ? 'Added ' + n + ' low-stock item' + (n === 1 ? '' : 's') : 'Nothing is low');
          Pad.show();
        } catch(e){ Pad.toast(e.message, true); low.disabled = false; }
      }}, 'Add low-stock items');
      const scan = Pad.el('a', {class:'btn ghost', href:'#stock/scan', style:'display:inline-flex;align-items:center;text-decoration:none'}, 'Scan');
      box.append(Pad.el('div', 'actions', low, scan));
    }
  };
}

Pad.registerTab({id:'shop', title:'Shopping', icon:'🛒', order:10, render:listTab('shop')});
Pad.registerTab({id:'mine', title:'My to-do', icon:'🙋', order:19, render:listTab('mine')});
Pad.registerTab({id:'todo', title:'Shared to-do', icon:'✅', order:20, render:listTab('todo')});
})();
