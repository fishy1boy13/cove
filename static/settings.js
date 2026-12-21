/* More tab: backend + offline info, install, aisle and location editors, data export/import/backup, global search, version. */
(function(){
const Pad = window.Pad;

/* A new service worker took over (sw.js posts this on activate): offer a reload. */
function updateToast(){
  if (document.getElementById('update-toast')) return;
  const box = document.getElementById('toasts');
  if (!box) return;
  const t = Pad.el('div', {class:'toast', id:'update-toast', style:'pointer-events:auto;display:flex;align-items:center;gap:10px'},
    'New version ready',
    Pad.el('button', {class:'link', type:'button', style:'color:inherit;padding:0', onclick: () => location.reload()}, 'Reload'));
  box.append(t);
  setTimeout(() => t.remove(), 15000);
}
if ('serviceWorker' in navigator) navigator.serviceWorker.addEventListener('message', e => { if (e.data && e.data.type === 'updated') updateToast(); });

function moveRow(row, dir){
  const sib = dir < 0 ? row.previousElementSibling : row.nextElementSibling;
  if (!sib) return;
  if (dir < 0) sib.before(row); else sib.after(row);
}

function aisleRow(a){
  const name = Pad.el('input', {class:'an', value:a.name || '', placeholder:'Aisle name', 'aria-label':'Aisle name'});
  const keywords = Pad.el('input', {class:'ak', value:a.keywords || '', placeholder:'keywords, comma separated', 'aria-label':'Aisle keywords', style:'margin-top:6px'});
  const row = Pad.el('div', 'row',
    Pad.el('div', 'grow',
      Pad.el('div', {style:'display:flex;gap:8px;align-items:center'}, name,
        Pad.el('button', {class:'btn small ghost', type:'button', 'aria-label':'Move up', onclick: () => moveRow(row, -1)}, '↑'),
        Pad.el('button', {class:'btn small ghost', type:'button', 'aria-label':'Move down', onclick: () => moveRow(row, 1)}, '↓'),
        Pad.el('button', {class:'btn small ghost', type:'button', 'aria-label':'Remove aisle', onclick: () => row.remove()}, '✕')),
      keywords));
  row.dataset.id = a.id || '';
  return row;
}

function locationRow(l){
  const name = Pad.el('input', {value:l.name, 'aria-label':'Location name'});
  const freezer = Pad.el('input', {type:'checkbox', style:'width:auto;height:auto;padding:0;margin:0;accent-color:var(--green)'});
  freezer.checked = !!l.is_freezer;
  return Pad.el('div', 'row',
    Pad.el('div', 'grow', name,
      Pad.el('label', {style:'display:flex;align-items:center;gap:6px;margin-top:6px;font-size:13px;color:var(--soft)'}, freezer, 'Freezer')),
    Pad.el('button', {class:'btn small ghost', type:'button', onclick: async () => {
      try { await Pad.api('PUT', '/api/locations/' + l.id, {name:name.value.trim(), is_freezer:freezer.checked}); Pad.toast('Location saved'); }
      catch(err){ Pad.toast(err.message, true); }
    }}, 'Save'),
    Pad.el('button', {class:'btn small ghost', type:'button', 'aria-label':'Delete location', onclick: async () => {
      if (!await Pad.confirm('Delete ' + l.name + '? Products keep their stock but lose the location.')) return;
      try { await Pad.api('DELETE', '/api/locations/' + l.id); Pad.show(); }
      catch(err){ Pad.toast(err.message, true); }
    }}, '✕'));
}

async function renderMore(box){
  Pad.setHeader('More', null, '');
  const health = await Pad.api('GET', '/api/health').catch(() => ({}));
  const qlen = Pad.queueLength();

  box.append(Pad.el('div', 'pad',
    Pad.el('div', 'row',
      Pad.el('div', 'grow', 'Offline queue', Pad.el('div', 'sub', qlen ? qlen + ' change(s) waiting to sync' : 'Everything is synced')),
      Pad.el('button', {class:'btn small green', type:'button', onclick: async () => { await Pad.flushQueue(); Pad.show(); }}, 'Sync now'))));

  if (Pad.install){
    const st = Pad.install.state();
    const label = {installed:'Installed', available:'Install', ios:'Add to Home Screen', unsupported:'Not supported here'}[st] || st;
    box.append(Pad.el('div', 'pad', Pad.el('div', 'row',
      Pad.el('div', 'grow', 'Install app', Pad.el('div', 'sub', st === 'installed' ? 'Running as an app' : 'Add Cove to your home screen')),
      st === 'installed' || st === 'unsupported' ? Pad.el('span', 'badge', label)
        : Pad.el('button', {class:'btn small green', type:'button', onclick: () => Pad.install.prompt()}, label))));
  }

  box.append(Pad.el('h2', null, 'Aisles'));
  const aislePad = Pad.el('div', 'pad');
  for (const a of await Pad.api('GET', '/api/aisles').catch(() => [])) aislePad.append(aisleRow(a));
  box.append(aislePad, Pad.el('div', 'actions',
    Pad.el('button', {class:'btn ghost', type:'button', onclick: () => aislePad.append(aisleRow({name:'', keywords:''}))}, 'Add aisle'),
    Pad.el('button', {class:'btn green', type:'button', onclick: async () => {
      const payload = [...aislePad.children].map((r, i) => ({
        id: r.dataset.id ? Number(r.dataset.id) : undefined,
        name: r.querySelector('.an').value.trim(), sort: i, keywords: r.querySelector('.ak').value.trim()
      })).filter(a => a.name);
      try { await Pad.api('PUT', '/api/aisles', payload); Pad.toast('Aisles saved'); Pad.show(); }
      catch(err){ Pad.toast(err.message, true); }
    }}, 'Save aisles')));

  box.append(Pad.el('h2', null, 'Locations'));
  const locPad = Pad.el('div', 'pad');
  for (const l of await Pad.api('GET', '/api/locations').catch(() => [])) locPad.append(locationRow(l));
  const newLoc = Pad.el('input', {placeholder:'New location name', 'aria-label':'New location name', style:'max-width:240px'});
  box.append(locPad, Pad.el('div', 'actions', newLoc,
    Pad.el('button', {class:'btn ghost', type:'button', onclick: async () => {
      const name = newLoc.value.trim(); if (!name) return;
      try { await Pad.api('POST', '/api/locations', {name}); Pad.show(); }
      catch(err){ Pad.toast(err.message, true); }
    }}, 'Add location')));

  box.append(Pad.el('h2', null, 'Data'));
  const file = Pad.el('input', {type:'file', accept:'.json,application/json', style:'display:none'});
  file.addEventListener('change', async () => {
    const f = file.files[0]; if (!f) return;
    file.value = '';
    let dump;
    try { dump = JSON.parse(await f.text()); } catch(e){ Pad.toast('That is not a JSON export', true); return; }
    if (!await Pad.confirm('Replace all data with ' + f.name + '?')) return;
    try { await Pad.api('POST', '/api/import', {dump, replace:true}); Pad.toast('Data imported'); Pad.show(); }
    catch(err){ Pad.toast(err.message, true); }
  });
  box.append(Pad.el('div', 'actions',
    Pad.el('button', {class:'btn ghost', type:'button', onclick: async () => {
      try {
        const dump = await Pad.api('GET', '/api/export');
        const a = Pad.el('a', {href:URL.createObjectURL(new Blob([JSON.stringify(dump, null, 2)], {type:'application/json'})),
                               download:'cove-' + Pad.today() + '.json'});
        document.body.append(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      } catch(err){ Pad.toast(err.message, true); }
    }}, 'Export JSON'),
    Pad.el('button', {class:'btn ghost', type:'button', onclick: () => file.click()}, 'Import JSON'),
    file,
    Pad.el('button', {class:'btn ghost', type:'button', onclick: async () => {
      try { const r = await Pad.api('POST', '/api/backup'); Pad.toast('Backed up to ' + r.path); }
      catch(err){ Pad.toast(err.message, true); }
    }}, 'Back up now')));

  box.append(Pad.el('h2', null, 'Search'));
  const q = Pad.el('input', {type:'search', placeholder:'Recipes, pantry, lists', 'aria-label':'Search everything'});
  const results = Pad.el('div');
  const run = Pad.debounce(async () => {
    const term = q.value.trim();
    results.replaceChildren();
    if (!term) return;
    let r;
    try { r = await Pad.api('GET', '/api/search?q=' + encodeURIComponent(term)); }
    catch(err){ results.append(Pad.el('p', 'msg', err.message)); return; }
    const pad = Pad.el('div', 'pad');
    const add = (href, label, sub) => pad.append(Pad.el('a', {class:'row', href, style:'text-decoration:none;color:inherit'},
      Pad.el('div', 'grow', label, sub ? Pad.el('div', 'sub', sub) : null)));
    for (const x of r.recipes || []) add('#recipes/' + x.id, x.title, 'Recipe');
    for (const x of r.products || []) add('#stock/' + x.id, x.name, 'Pantry' + (x.unit ? ' · ' + x.unit : ''));
    for (const x of r.tasks || []) add('#' + (x.list || 'shop'), x.content, x.list === 'todo' ? 'Shared to-do' : x.list === 'mine' ? 'My to-do' : 'Shopping');
    results.append(pad.childElementCount ? pad : Pad.el('div', 'empty', 'No matches'));
  }, 250);
  q.addEventListener('input', run);
  box.append(q, results);

  box.append(Pad.el('p', 'hint', health.version ? 'Cove ' + health.version : 'Cove'));
}

Pad.registerTab({id:'more', title:'Settings', icon:'⚙️', order:90, render:renderMore});
})();
