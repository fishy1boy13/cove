/* Home tab: what needs attention at the top, then batteries, equipment and custom field setup.
   Sections collapse (their state is remembered) and every change re-renders the tab from the API. */
(function(){
const Pad = window.Pad;

const ENTITIES = [['product', 'Products'], ['recipe', 'Recipes'], ['chore', 'Chores'], ['equipment', 'Equipment'], ['battery', 'Batteries']];
const TYPES = ['text', 'number', 'date', 'bool', 'select'];

/* --------------------------------------------------------------- small helpers
   A collapsible .pad section: returns {det, body, badge}; put content in body. */
function section(id, title, count){
  const badge = Pad.el('span', 'badge', count == null ? '' : String(count));
  const body = Pad.el('div');
  const det = Pad.el('details', {class:'pad', 'data-sec':id, style:'margin:14px 0',
      open: Pad.setting('home.open.' + id, true) !== false},
    Pad.el('summary', {class:'group', style:'cursor:pointer;display:flex;align-items:center;justify-content:space-between;gap:8px'},
      Pad.el('span', null, title), badge),
    body);
  det.addEventListener('toggle', () => Pad.setSetting('home.open.' + id, det.open));
  return {det, body, badge};
}
const empty = text => Pad.el('div', 'empty', text);
const formField = (label, input) => Pad.el('label', 'field', label, input);

function grow(title, sub){
  const g = Pad.el('div', 'grow', Pad.el('div', {style:'font-weight:600'}, title));
  if (sub) g.append(Pad.el('div', 'sub', sub));
  return g;
}

function plural(n, word){ return n + ' ' + word + (n === 1 ? '' : 's'); }

/* Read a picked file as base64 (the data part of a data URL). */
function fileBase64(file){
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => { const s = String(r.result || ''); res(s.slice(s.indexOf(',') + 1)); };
    r.onerror = () => rej(new Error('Could not read the file'));
    r.readAsDataURL(file);
  });
}

function slug(text){
  let s = String(text).toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
  if (/^\d/.test(s)) s = 'f_' + s;
  return s.slice(0, 31);
}

/* ------------------------------------------------------------------- batteries */
function chargedText(b){
  if (!b.last_charged) return 'never charged';
  if (b.days_since === 0) return 'charged today';
  if (b.days_since === 1) return 'charged 1 day ago';
  return 'charged ' + b.days_since + ' days ago';
}

function batteryRow(b){
  const bits = [b.kind, b.location].filter(Boolean).join(' · ');
  const g = grow(b.name, [bits, plural(b.charge_cycles || 0, 'cycle'), chargedText(b)].filter(Boolean).join(' · '));
  if (b.due) g.append(Pad.el('span', 'badge bad', 'Due'));
  const charge = Pad.el('button', {class:'btn green', type:'button'}, 'Charged');
  charge.addEventListener('click', async e => {
    e.stopPropagation();
    charge.disabled = true;
    try { await Pad.api('POST', '/api/batteries/' + b.id + '/charge', {}); Pad.toast('Charged ' + b.name); Pad.show(); }
    catch(err){ charge.disabled = false; Pad.toast(err.message, true); }
  });
  g.addEventListener('click', () => batteryModal(b));
  return Pad.el('div', 'row', g, charge);
}

async function loadBatteryLog(id, box){
  try {
    const rows = await Pad.api('GET', '/api/batteries/' + id + '/log');
    box.replaceChildren(...(rows.length
      ? rows.map(r => Pad.el('div', 'sub', (r.ts || '') + (r.note ? ' · ' + r.note : '')))
      : [Pad.el('div', 'sub', 'No charges logged yet.')]));
  } catch(e){ box.replaceChildren(Pad.el('div', 'sub', e.message)); }
}

function batteryModal(b){
  const isNew = !b;
  const f = {
    name: Pad.el('input', {placeholder:'e.g. AA remote', 'aria-label':'Name'}),
    kind: Pad.el('input', {placeholder:'AA, AAA, 18650…', 'aria-label':'Kind'}),
    location: Pad.el('input', {placeholder:'Living room', 'aria-label':'Location'}),
    interval: Pad.el('input', {type:'number', min:'1', inputMode:'numeric', 'aria-label':'Remind every days'}),
    notes: Pad.el('textarea', {rows:'2', 'aria-label':'Notes'}),
  };
  if (b){
    f.name.value = b.name || ''; f.kind.value = b.kind || ''; f.location.value = b.location || '';
    f.interval.value = b.interval_days == null ? '' : b.interval_days; f.notes.value = b.notes || '';
  }
  const body = Pad.el('div', null,
    formField('Name', f.name), formField('Kind', f.kind), formField('Location', f.location),
    formField('Remind every N days (optional)', f.interval), formField('Notes', f.notes));
  let logBox = null;
  if (b){ logBox = Pad.el('div'); body.append(Pad.el('h3', null, 'Charge log'), logBox); }

  const actions = [];
  if (b) actions.push({label:'Delete', onClick: async close => {
    if (!await Pad.confirm('Delete ' + b.name + '?')) return;
    try { await Pad.api('DELETE', '/api/batteries/' + b.id); close(); Pad.show(); }
    catch(e){ Pad.toast(e.message, true); }
  }});
  actions.push({label: isNew ? 'Add' : 'Save', primary:true, onClick: async close => {
    const name = f.name.value.trim();
    if (!name){ Pad.toast('Name is required', true); return; }
    const payload = {name, kind:f.kind.value.trim(), location:f.location.value.trim(),
      interval_days: f.interval.value === '' ? null : Number(f.interval.value), notes:f.notes.value.trim()};
    try {
      if (isNew) await Pad.api('POST', '/api/batteries', payload);
      else await Pad.api('PUT', '/api/batteries/' + b.id, payload);
      close(); Pad.show();
    } catch(e){ Pad.toast(e.message, true); }
  }});
  actions.push({label:'Cancel', ghost:true, onClick: close => close()});
  Pad.modal({title: isNew ? 'Add battery' : 'Battery: ' + b.name, body, actions});
  if (b) loadBatteryLog(b.id, logBox);
}

/* ------------------------------------------------------------------- equipment */
function uploadInput(e){
  const inp = Pad.el('input', {type:'file', accept:'.pdf,.png,.jpg,.jpeg,.webp,.txt',
    'aria-label':'Upload manual for ' + e.name, style:'max-width:180px;font-size:12px;padding:6px'});
  inp.addEventListener('change', async () => {
    const file = inp.files && inp.files[0];
    if (!file) return;
    try {
      const data = await fileBase64(file);
      await Pad.api('POST', '/api/equipment/' + e.id + '/file', {filename:file.name, data_base64:data});
      Pad.toast('Manual uploaded'); Pad.show();
    } catch(err){ Pad.toast(err.message, true); inp.value = ''; }
  });
  return inp;
}

function equipmentRow(e){
  const g = grow(e.name, [e.model, e.location].filter(Boolean).join(' · '));
  const meta = Pad.el('div', {style:'display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:4px'});
  if (e.warranty_until){
    const d = e.warranty_days_left;
    if (d != null && d < 0) meta.append(Pad.el('span', 'badge bad', 'Warranty ended'));
    else if (e.warranty_soon) meta.append(Pad.el('span', 'badge warn', 'Warranty ' + plural(d, 'day')));
    else meta.append(Pad.el('span', 'sub', 'Warranty to ' + Pad.fmtDate(e.warranty_until)));
  }
  if (e.manual_url) meta.append(Pad.el('a', {class:'link', href:e.manual_url, target:'_blank', rel:'noopener'}, 'Manual'));
  if (e.file) meta.append(Pad.el('a', {class:'link', href:e.file, target:'_blank', rel:'noopener'}, 'Manual file'));
  if (!e.file) meta.append(uploadInput(e));
  if (meta.childNodes.length) g.append(meta);
  const row = Pad.el('div', 'row', g);
  row.style.flexWrap = 'wrap';
  g.addEventListener('click', ev => { if (!ev.target.closest('a,input,button,label')) equipmentModal(e); });
  return row;
}

function equipmentModal(e){
  const isNew = !e;
  const f = {
    name: Pad.el('input', {'aria-label':'Name', placeholder:'e.g. Dishwasher'}),
    location: Pad.el('input', {'aria-label':'Location', placeholder:'Kitchen'}),
    model: Pad.el('input', {'aria-label':'Model'}),
    serial: Pad.el('input', {'aria-label':'Serial'}),
    purchased: Pad.el('input', {type:'date', 'aria-label':'Purchased'}),
    warranty: Pad.el('input', {type:'date', 'aria-label':'Warranty until'}),
    manual: Pad.el('input', {type:'url', 'aria-label':'Manual link', placeholder:'https://…'}),
    notes: Pad.el('textarea', {rows:'2', 'aria-label':'Notes'}),
  };
  if (e){
    f.name.value = e.name || ''; f.location.value = e.location || ''; f.model.value = e.model || '';
    f.serial.value = e.serial || ''; f.purchased.value = e.purchased || ''; f.warranty.value = e.warranty_until || '';
    f.manual.value = e.manual_url || ''; f.notes.value = e.notes || '';
  }
  const body = Pad.el('div', null,
    formField('Name', f.name), formField('Location', f.location), formField('Model', f.model),
    formField('Serial', f.serial), Pad.el('div', 'grid2', formField('Purchased', f.purchased), formField('Warranty until', f.warranty)),
    formField('Manual link', f.manual), formField('Notes', f.notes));

  const actions = [];
  if (e) actions.push({label:'Delete', onClick: async close => {
    if (!await Pad.confirm('Delete ' + e.name + '?')) return;
    try { await Pad.api('DELETE', '/api/equipment/' + e.id); close(); Pad.show(); }
    catch(err){ Pad.toast(err.message, true); }
  }});
  actions.push({label: isNew ? 'Add' : 'Save', primary:true, onClick: async close => {
    const name = f.name.value.trim();
    if (!name){ Pad.toast('Name is required', true); return; }
    const payload = {name, location:f.location.value.trim(), model:f.model.value.trim(), serial:f.serial.value.trim(),
      purchased:f.purchased.value || null, warranty_until:f.warranty.value || null,
      manual_url:f.manual.value.trim(), notes:f.notes.value.trim()};
    try {
      if (isNew) await Pad.api('POST', '/api/equipment', payload);
      else await Pad.api('PUT', '/api/equipment/' + e.id, payload);
      close(); Pad.show();
    } catch(err){ Pad.toast(err.message, true); }
  }});
  actions.push({label:'Cancel', ghost:true, onClick: close => close()});
  Pad.modal({title: isNew ? 'Add equipment' : 'Equipment: ' + e.name, body, actions});
}

/* --------------------------------------------------------------- custom fields */
async function saveOrder(list){
  await Promise.all(list.map((f, i) => f.sort === i ? null : Pad.api('PUT', '/api/userfields/' + f.id, {sort:i})));
}

function fieldRow(f, i, fields, reload){
  const up = Pad.el('button', {class:'link', type:'button', 'aria-label':'Move up', onclick: async () => {
    if (i === 0) return;
    const list = fields.slice(); [list[i - 1], list[i]] = [list[i], list[i - 1]];
    try { await saveOrder(list); reload(); } catch(e){ Pad.toast(e.message, true); }
  }}, '↑');
  const down = Pad.el('button', {class:'link', type:'button', 'aria-label':'Move down', onclick: async () => {
    if (i === fields.length - 1) return;
    const list = fields.slice(); [list[i + 1], list[i]] = [list[i], list[i + 1]];
    try { await saveOrder(list); reload(); } catch(e){ Pad.toast(e.message, true); }
  }}, '↓');
  const del = Pad.el('button', {class:'link', type:'button', style:'color:var(--tomato)', onclick: async () => {
    if (!await Pad.confirm('Delete the field "' + f.label + '" and its values?')) return;
    try {
      await Pad.api('DELETE', '/api/userfields/' + f.id);
      if (Pad.userfields) Pad.userfields.clearCache();
      reload();
    } catch(e){ Pad.toast(e.message, true); }
  }}, 'Delete');
  const sub = [f.name, f.type].concat(f.options && f.options.length ? [f.options.join(', ')] : []).join(' · ');
  return Pad.el('div', 'row',
    Pad.el('div', 'grow', Pad.el('div', {style:'font-weight:600'}, f.label), Pad.el('div', 'sub', sub)),
    Pad.el('div', {style:'display:flex;align-items:center;gap:6px'}, up, down, del));
}

function addFieldForm(entity, reload){
  const label = Pad.el('input', {placeholder:'Label, e.g. Warranty months', 'aria-label':'Field label'});
  const type = Pad.el('select', {'aria-label':'Field type'}, TYPES.map(t => Pad.el('option', {value:t}, t)));
  const options = Pad.el('input', {placeholder:'Options, comma separated', 'aria-label':'Options', hidden:true});
  type.addEventListener('change', () => { options.hidden = type.value !== 'select'; });
  const add = Pad.el('button', {class:'btn green', type:'button'}, 'Add field');
  add.addEventListener('click', async () => {
    const text = label.value.trim();
    if (!text){ Pad.toast('Label is required', true); return; }
    const name = slug(text);
    if (!name){ Pad.toast('Use letters or numbers in the label', true); return; }
    add.disabled = true;
    try {
      await Pad.api('POST', '/api/userfields', {entity, name, label:text, type:type.value,
        options: type.value === 'select' ? options.value.split(',').map(s => s.trim()).filter(Boolean) : []});
      if (Pad.userfields) Pad.userfields.clearCache();
      label.value = ''; options.value = '';
      add.disabled = false;
      reload();
    } catch(e){ add.disabled = false; Pad.toast(e.message, true); }
  });
  return Pad.el('div', {style:'margin-top:12px;display:grid;gap:8px'}, label, type, options, add);
}

async function customFieldsSection(){
  const {det, body, badge} = section('userfields', 'Custom fields');
  let entity = Pad.setting('home.ufEntity', 'product');
  if (!ENTITIES.some(([id]) => id === entity)) entity = 'product';
  const sel = Pad.el('select', {'aria-label':'Custom field entity'}, ENTITIES.map(([id, label]) => Pad.el('option', {value:id}, label)));
  sel.value = entity;
  const content = Pad.el('div');
  const load = async () => {
    content.replaceChildren(Pad.el('div', 'empty', 'Loading…'));
    const fields = await Pad.api('GET', '/api/userfields?entity=' + entity);
    badge.textContent = String(fields.length);
    if (!fields.length) content.replaceChildren(empty('No custom fields on ' + entity + ' yet.'));
    else {
      const pad = Pad.el('div', 'pad');
      fields.forEach((f, i) => pad.append(fieldRow(f, i, fields, () => load().catch(e => Pad.toast(e.message, true)))));
      content.replaceChildren(pad);
    }
    content.append(addFieldForm(entity, () => load().catch(e => Pad.toast(e.message, true))));
  };
  sel.addEventListener('change', () => {
    entity = sel.value; Pad.setSetting('home.ufEntity', entity);
    load().catch(e => Pad.toast(e.message, true));
  });
  body.append(Pad.el('div', {style:'padding:12px 16px'}, sel, content));
  await load();
  return det;
}

/* ------------------------------------------------------------------------ render */
function alertCard(icon, n, label, onclick){
  return Pad.el('button', {class:'card', type:'button', onclick},
    Pad.el('div', {style:'padding:12px'},
      Pad.el('div', {style:'font-size:22px;line-height:1.2'}, icon),
      Pad.el('div', {style:'font:600 26px/1.1 Fraunces,Georgia,serif'}, String(n)),
      Pad.el('div', 'sub', label)));
}

async function render(box){
  const alerts = await Pad.api('GET', '/api/home/alerts');
  Pad.setHeader('Home', alerts.total, alerts.total === 1 ? 'alert' : 'alerts');

  const openSection = id => {
    const det = document.querySelector('details[data-sec="' + id + '"]');
    if (det){ det.open = true; det.scrollIntoView({behavior:'smooth', block:'start'}); }
  };
  const cards = [];
  if (alerts.batteries_due.length) cards.push(alertCard('🔋', alerts.batteries_due.length, 'batteries due', () => openSection('batteries')));
  if (alerts.warranties.length) cards.push(alertCard('🧾', alerts.warranties.length, 'warranties ending', () => openSection('equipment')));
  if (alerts.chores_due) cards.push(alertCard('🧹', alerts.chores_due, 'chores due', () => Pad.open('chores')));
  if (alerts.expiring_products) cards.push(alertCard('⏳', alerts.expiring_products, 'food expiring', () => Pad.open('stock')));
  if (alerts.low_products) cards.push(alertCard('📉', alerts.low_products, 'low stock', () => Pad.open('stock')));
  box.append(cards.length ? Pad.el('div', 'cards', cards) : empty('All clear. Nothing needs attention.'));

  const [batteries, equipment] = await Promise.all([
    Pad.api('GET', '/api/batteries'),
    Pad.api('GET', '/api/equipment'),
  ]);

  const bat = section('batteries', 'Batteries', batteries.length);
  if (!batteries.length) bat.body.append(empty('No batteries tracked yet.'));
  else batteries.forEach(b => bat.body.append(batteryRow(b)));
  bat.body.append(Pad.el('div', {style:'padding:12px 16px'},
    Pad.el('button', {class:'btn ghost', type:'button', onclick: () => batteryModal(null)}, '+ Add battery')));
  box.append(bat.det);

  const eq = section('equipment', 'Equipment', equipment.length);
  if (!equipment.length) eq.body.append(empty('No equipment yet.'));
  else equipment.forEach(e => eq.body.append(equipmentRow(e)));
  eq.body.append(Pad.el('div', {style:'padding:12px 16px'},
    Pad.el('button', {class:'btn ghost', type:'button', onclick: () => equipmentModal(null)}, '+ Add equipment')));
  box.append(eq.det);

  try { box.append(await customFieldsSection()); }
  catch(e){ box.append(Pad.el('p', 'msg', 'Custom fields: ' + e.message)); }
}

Pad.registerTab({id:'home', title:'Home', icon:'🏠', order:65, render});
})();
