/* Shopping and To-do tabs: paper-pad rows with ticks, aisle groups for the shop list, offline-safe closes. */
(function(){
const Pad = window.Pad;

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
      const body = which === 'shop' ? {stock: stockBox.checked} : undefined;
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
    setTimeout(() => dropRow(row), 500);
  };
}

/* Remove an aisle header once its last row is gone. */
function dropRow(row){
  const prev = row.previousElementSibling;
  const next = row.nextElementSibling;
  row.remove();
  if (prev && prev.classList.contains('group') && (!next || next.classList.contains('group'))) prev.remove();
}

function makeRow(item, opts){
  const tick = Pad.el('button', {class:'tick', type:'button', 'aria-label':'Done: ' + item.content});
  tick.innerHTML = Pad.check;  // trusted constant SVG from core.js, never user text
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

function listTab(which){
  const shop = which === 'shop';
  const title = shop ? 'Shopping' : which === 'mine' ? 'My to-do' : 'Shared to-do';
  return async function(box){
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
      for (const it of items){
        if (shop && (it.aisle || 'Other') !== aisle){
          aisle = it.aisle || 'Other';
          list.append(Pad.el('div', 'group', aisle));
        }
        list.append(makeRow(it, {showDue: !shop, onTick}));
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
