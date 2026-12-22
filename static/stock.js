/* Pantry tab: products by location or type with quick stock taps, product detail,
   and the barcode scan mode (camera when the browser can, typed/USB code always). */
(function(){
const Pad = window.Pad;

/* Same canonical units as app/ingredients.py (_UNITS). The browser cannot import
   Python, so the list is repeated here; the values are the canonical unit strings. */
const UNITS = [
  ['', 'count'], ['g', 'g'], ['kg', 'kg'], ['oz', 'oz'], ['lb', 'lb'],
  ['ml', 'ml'], ['l', 'l'], ['tsp', 'tsp'], ['tbsp', 'tbsp'], ['cup', 'cup'],
  ['floz', 'fl oz'], ['pint', 'pint'], ['quart', 'quart'], ['gallon', 'gallon'],
  ['clove', 'clove'], ['can', 'can'], ['pinch', 'pinch'], ['slice', 'slice'], ['piece', 'piece'],
  ['bunch', 'bunch'], ['package', 'package'], ['stick', 'stick'], ['head', 'head'], ['dash', 'dash'],
];

/* Default store sections get a face; unknown types fall back to the generic jar. */
const TYPE_ICONS = {
  'Produce': '🥦', 'Meat & seafood': '🥩', 'Dairy & eggs': '🥛', 'Bakery': '🍞',
  'Frozen': '🧊', 'Canned & jarred': '🥫', 'Pasta, rice & grains': '🍚',
  'Baking & spices': '🧂', 'Oils & condiments': '🫙', 'Snacks': '🍿', 'Drinks': '🥤',
  'Household': '🧻', 'Personal care': '🧴', 'Other': '📦',
};
const VIEWS = [['type', 'By type'], ['item', 'By item'], ['brand', 'By brand'],
  ['location', 'By location'], ['name', 'A to Z'], ['expiry', 'Expiring first']];
const STEP = 'width:44px;height:44px;border-radius:50%;border:1.5px solid var(--green);background:none;color:var(--green);font:600 20px/1 Figtree,system-ui,sans-serif;cursor:pointer';

/* Filters live for this page load; the chosen view is remembered like every Pad.setting. */
const state = { q: '', loc: '', low: false, expiring: false };

const empty = text => Pad.el('div', 'empty', text);
const field = (label, input) => Pad.el('label', 'field', label, input);
const num = v => v === '' || v == null ? 0 : Number(v);

function typeIcon(type){ return TYPE_ICONS[type] || TYPE_ICONS.Other; }

/* Local thumbnail when the product has one, else the type emoji on a tinted square. */
function thumb(p, size){
  const s = size || 40;
  if (p && (p.thumb_url || p.image_url)){
    return Pad.el('img', {src: p.thumb_url || p.image_url, alt: '', loading: 'lazy',
      style: 'width:' + s + 'px;height:' + s + 'px;object-fit:cover;border-radius:10px;background:var(--tint);flex:none',
      onerror: e => { e.target.style.visibility = 'hidden'; }});
  }
  return Pad.el('div', {style: 'width:' + s + 'px;height:' + s + 'px;border-radius:10px;background:var(--tint);' +
    'display:grid;place-items:center;font-size:' + Math.round(s * .5) + 'px;flex:none'}, typeIcon(p && p.type));
}

function unitSelect(value, label){
  const s = Pad.el('select', {'aria-label': label || 'Unit'}, UNITS.map(([v, l]) => Pad.el('option', {value: v}, l)));
  s.value = value || '';
  return s;
}

function locationSelect(locs, value){
  const s = Pad.el('select', {'aria-label': 'Location'}, Pad.el('option', {value: ''}, 'None'),
    locs.map(l => Pad.el('option', {value: l.id}, l.name)));
  s.value = value == null ? '' : String(value);
  return s;
}

function typeSelect(aisles, value){
  const s = Pad.el('select', {'aria-label': 'Type'}, Pad.el('option', {value: ''}, 'None'),
    aisles.map(a => Pad.el('option', {value: a.id}, a.name)));
  s.value = value == null ? '' : String(value);
  return s;
}

function expiryBadge(iso){
  const d = Pad.daysUntil(iso);
  if (d < 0) return Pad.el('span', 'badge bad', 'Expired');
  if (d === 0) return Pad.el('span', 'badge warn', 'Expires today');
  if (d <= 5) return Pad.el('span', 'badge warn', 'Expires in ' + d + 'd');
  return Pad.el('span', 'badge', Pad.fmtDate(iso));
}

function badgesFor(p){
  const out = [];
  if (p.low) out.push(Pad.el('span', 'badge warn', 'Low'));
  if (p.next_expiry) out.push(expiryBadge(p.next_expiry));
  return out;
}

function qtyText(p){ return Pad.fmtQty(p.qty) + (p.unit ? ' ' + p.unit : ''); }

/* Items that still lack a photo, brand, sizes or nutrition, with quick fixes. */
function renderIncomplete(rows, reload){
  const wrap = Pad.el('div');
  if (!rows.length){ wrap.append(empty('Nothing is missing details. Nice.')); return wrap; }
  const all = Pad.el('button', {class: 'btn small green', type: 'button'}, 'Look up all (' + rows.length + ')');
  all.addEventListener('click', async () => {
    all.disabled = true;
    try {
      const j = await Pad.api('POST', '/api/catalog/enrich', {limit: 100});
      for (let i = 0; i < 120; i++){
        const st = await Pad.api('GET', '/api/catalog/jobs/' + j.job_id);
        all.textContent = 'Looking up… ' + (st.done || 0) + '/' + (st.total || rows.length);
        if (st.state !== 'running') break;
        await new Promise(r => setTimeout(r, 2000));
      }
      Pad.toast('Lookup finished'); reload();
    } catch(e){ Pad.toast(e.message, true); all.disabled = false; }
  });
  wrap.append(Pad.el('div', {style: 'display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-bottom:10px'}, all,
    Pad.el('span', 'sub', 'Barcode items fill in fully. Name-only items get a photo if one is found.')));
  const pad = Pad.el('div', 'pad');
  for (const p of rows){
    const lookup = Pad.el('button', {class: 'btn small ghost', type: 'button'}, 'Look up');
    lookup.addEventListener('click', async () => {
      lookup.disabled = true; lookup.textContent = '…';
      try {
        const j = await Pad.api('POST', '/api/products/' + p.id + '/enrich', {});
        for (let i = 0; i < 30; i++){
          await new Promise(r => setTimeout(r, 1500));
          const st = await Pad.api('GET', '/api/catalog/jobs/' + j.job_id);
          if (st.state !== 'running') break;
        }
        reload();
      } catch(e){ Pad.toast(e.message, true); lookup.disabled = false; lookup.textContent = 'Look up'; }
    });
    const fine = Pad.el('button', {class: 'link', type: 'button', title: 'Stop listing this item'}, 'Fine as is');
    fine.addEventListener('click', async () => {
      try { await Pad.api('PUT', '/api/products/' + p.id, {details_ok: true}); reload(); }
      catch(e){ Pad.toast(e.message, true); }
    });
    pad.append(Pad.el('div', {class: 'row', style: 'flex-wrap:wrap'},
      Pad.el('a', {href: '#stock/' + p.id, style: 'display:flex;gap:12px;align-items:center;flex:1;color:inherit;text-decoration:none;min-width:200px'},
        thumb(p, 40),
        Pad.el('div', 'grow', Pad.el('div', {style: 'font-weight:600'}, p.name),
          Pad.el('div', {style: 'display:flex;gap:4px;flex-wrap:wrap;margin-top:2px'},
            p.missing.map(m => Pad.el('span', 'badge warn', m))))),
      Pad.el('div', {style: 'display:flex;gap:8px;align-items:center'}, lookup, fine)));
  }
  wrap.append(pad);
  return wrap;
}

/* ---------------------------------------------------------------- pantry list */
async function listView(box){
  const [locs, aisles] = await Promise.all([Pad.api('GET', '/api/locations'), Pad.api('GET', '/api/aisles')]);

  const search = Pad.el('input', {type: 'search', placeholder: 'Search pantry', 'aria-label': 'Search pantry'});
  search.value = state.q;
  search.addEventListener('input', Pad.debounce(() => { state.q = search.value.trim(); load(); }, 300));
  const add = Pad.el('button', {class: 'btn green', type: 'button', onclick: () => addProductModal(locs, aisles)}, '+ Add');
  const menu = Pad.el('button', {class: 'btn ghost', type: 'button', 'aria-label': 'Pantry tools', onclick: menuModal}, '⋯');
  box.append(Pad.el('div', {style: 'display:flex;gap:8px;margin-bottom:10px'}, search, add, menu));

  const locChips = [{btn: Pad.el('button', {class: 'chip', type: 'button'}, 'All'), id: ''}]
    .concat(locs.map(l => ({btn: Pad.el('button', {class: 'chip', type: 'button'}, l.name), id: String(l.id)})));
  const lowChip = Pad.el('button', {class: 'chip', type: 'button'}, 'Low');
  const expChip = Pad.el('button', {class: 'chip', type: 'button'}, 'Expiring');
  const incChip = Pad.el('button', {class: 'chip', type: 'button'}, 'Needs details');
  const view = Pad.el('select', {'aria-label': 'Sort pantry', style: 'max-width:170px'}, VIEWS.map(([v, l]) => Pad.el('option', {value: v}, l)));
  view.value = Pad.setting('stock.view', 'type');
  if (!VIEWS.some(([v]) => v === view.value)) view.value = 'type';

  const syncChips = () => {
    for (const c of locChips) c.btn.setAttribute('aria-pressed', state.loc === c.id);
    lowChip.setAttribute('aria-pressed', state.low);
    expChip.setAttribute('aria-pressed', state.expiring);
    incChip.setAttribute('aria-pressed', !!state.incomplete);
  };
  for (const c of locChips) c.btn.addEventListener('click', () => { state.loc = c.id; syncChips(); load(); });
  lowChip.addEventListener('click', () => { state.low = !state.low; syncChips(); load(); });
  expChip.addEventListener('click', () => { state.expiring = !state.expiring; syncChips(); load(); });
  incChip.addEventListener('click', () => { state.incomplete = !state.incomplete; syncChips(); load(); });
  view.addEventListener('change', () => { Pad.setSetting('stock.view', view.value); load(); });
  syncChips();

  box.append(Pad.el('div', 'chips', locChips.map(c => c.btn)));
  box.append(Pad.el('div', {style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px'},
    lowChip, expChip, incChip, Pad.el('span', {style: 'flex:1'}), view));

  const useBox = Pad.el('div');
  const listBox = Pad.el('div', 'stock-list');
  box.append(useBox, listBox);

  let seq = 0;
  async function load(){
    const my = ++seq;
    const qs = new URLSearchParams();
    if (state.q) qs.set('q', state.q);
    if (state.loc) qs.set('location', state.loc);
    if (state.low) qs.set('low', '1');
    if (state.expiring) qs.set('expiring', '1');
    if (state.incomplete) qs.set('incomplete', '1');
    listBox.replaceChildren(empty('Loading…'));
    try {
      let count;
      if (state.incomplete){
        const rows = await Pad.api('GET', '/api/products?' + qs + '&sort=name');
        if (my !== seq) return;
        count = rows.length;
        listBox.replaceChildren(renderIncomplete(rows, load));
      } else if (view.value === 'type'){
        const data = await Pad.api('GET', '/api/products/tree?' + qs);
        if (my !== seq) return;   // a newer filter won
        count = (data.types || []).reduce((n, t) => n + t.count, 0);
        listBox.replaceChildren(renderTree(data.types || []));
      } else {
        qs.set('sort', view.value);
        qs.set('group', view.value === 'name' || view.value === 'expiry' ? 'none' : view.value);
        const rows = await Pad.api('GET', '/api/products?' + qs);
        if (my !== seq) return;
        count = rows.length;
        listBox.replaceChildren(renderFlat(rows, view.value));
      }
      let exp = [];
      try { exp = await Pad.api('GET', '/api/stock/expiring?days=5'); } catch(e){}
      if (my !== seq) return;
      renderUseUp(useBox, exp);
      try { const n = (await Pad.api('GET', '/api/products?incomplete=1')).length; incChip.textContent = n ? 'Needs details (' + n + ')' : 'Needs details'; } catch(e){}
      Pad.setHeader('Pantry', count, (count === 1 ? 'item' : 'items') + (exp.length ? ' · ' + exp.length + ' expiring' : ''));
    } catch(e){
      if (my === seq) listBox.replaceChildren(Pad.el('p', 'msg', e.message));
    }
  }
  load();
}

/* Expiring batches, one row per product (soonest first). */
function renderUseUp(box, rows){
  const seen = new Set(), items = [];
  for (const r of rows){ if (!seen.has(r.product_id)){ seen.add(r.product_id); items.push(r); } }
  if (!items.length){ box.replaceChildren(); return; }
  const pad = Pad.el('div', 'pad useup');
  for (const it of items.slice(0, 6)){
    const d = it.days_left;
    pad.append(Pad.el('div', {class: 'row', style: 'cursor:pointer', onclick: () => Pad.open('stock', it.product_id)},
      Pad.el('div', 'grow', Pad.el('div', {style: 'font-weight:600'}, it.name),
        Pad.el('div', 'sub', [it.location, Pad.fmtQty(it.qty) + ' ' + (it.unit || '')].filter(Boolean).join(' · '))),
      Pad.el('span', 'badge ' + (d < 0 ? 'bad' : 'warn'), d < 0 ? 'Expired' : d === 0 ? 'Today' : d + 'd')));
  }
  if (items.length > 6) pad.append(Pad.el('div', {class: 'sub', style: 'padding:8px 16px'}, '+' + (items.length - 6) + ' more'));
  box.replaceChildren(Pad.el('h2', {style: 'margin-top:0'}, 'Use it up'), pad);
}

function renderFlat(rows, view){
  if (!rows.length) return empty('Nothing matches.');
  const pad = Pad.el('div', 'pad');
  let g;
  for (const p of rows){
    if (p.group != null && p.group !== g){
      g = p.group;
      pad.append(Pad.el('div', 'group',
        g || (view === 'brand' ? 'No brand' : view === 'location' ? 'No location' : 'Other')));
    }
    pad.append(productRow(p));
  }
  return pad;
}

function renderTree(types){
  if (!types.length) return empty('The pantry is empty.');
  const wrap = Pad.el('div');
  for (const t of types){
    const items = Pad.el('div');
    for (const it of t.items){
      const prods = Pad.el('div', {style: 'padding-left:12px'},
        it.products.map(p => productRow(p, {quick: false})));
      const badges = Pad.el('div', {style: 'display:flex;gap:4px;flex-wrap:wrap'},
        it.low ? Pad.el('span', 'badge warn', 'Low') : null,
        it.next_expiry ? expiryBadge(it.next_expiry) : null);
      items.append(Pad.el('details', {style: 'border-bottom:1px solid var(--rule)'},
        Pad.el('summary', {style: 'cursor:pointer;display:flex;align-items:center;gap:10px;padding:10px 16px;min-height:56px;flex-wrap:wrap'},
          thumb({type: t.type}, 36),
          Pad.el('div', 'grow', Pad.el('div', {style: 'font-weight:600'}, it.item),
            Pad.el('div', 'sub', Pad.fmtQty(it.qty) + (it.unit ? ' ' + it.unit : ''))),
          badges),
        prods));
    }
    wrap.append(Pad.el('details', {class: 'pad', open: true, style: 'margin-bottom:12px'},
      Pad.el('summary', {class: 'group', style: 'cursor:pointer'}, t.type + ' · ' + t.count),
      items));
  }
  return wrap;
}

/* One product row with − / + quick taps (flat view) and a tap to open the detail. */
function productRow(p, opt){
  opt = opt || {};
  const badgeBox = Pad.el('div', {style: 'display:flex;flex-wrap:wrap;gap:4px;margin-top:2px'}, badgesFor(p));
  const sub = [p.brand, p.size_text, p.location].filter(Boolean).join(' · ');
  const grow = Pad.el('div', 'grow',
    Pad.el('div', {style: 'font-weight:600'}, p.name),
    sub ? Pad.el('div', 'sub', sub) : null,
    badgeBox);
  const row = Pad.el('div', {class: 'row', style: 'cursor:pointer'}, thumb(p), grow);
  if (opt.quick !== false) row.append(stepper(p));
  else row.append(Pad.el('span', 'badge', qtyText(p)));
  row._update = d => {
    badgeBox.replaceChildren(...badgesFor(d));
    const b = row.querySelector('.stepper b');
    if (b) b.textContent = qtyText(d);
  };
  row.addEventListener('click', e => { if (!e.target.closest('button')) Pad.open('stock', p.id); });
  return row;
}

function stepper(p){
  const minus = Pad.el('button', {type: 'button', style: STEP, 'aria-label': 'Use one ' + p.name}, '−');
  const plus = Pad.el('button', {type: 'button', style: STEP, 'aria-label': 'Add one ' + p.name}, '+');
  minus.addEventListener('click', e => { e.stopPropagation(); quickAction(p, -1, minus); });
  plus.addEventListener('click', e => { e.stopPropagation(); quickAction(p, 1, plus); });
  return Pad.el('div', {class: 'stepper'}, minus,
    Pad.el('b', {style: 'min-width:3.2em;text-align:center;font-size:14px'}, qtyText(p)), plus);
}

async function quickAction(p, dir, btn){
  btn.disabled = true;
  try {
    const d = await Pad.api('POST', '/api/products/' + p.id + (dir > 0 ? '/purchase' : '/consume'), {qty: 1});
    const row = btn.closest('.row');
    if (row && row._update) row._update(d);
    else Pad.show();
  } catch(e){ Pad.toast(e.message, true); }
  finally { btn.disabled = false; }
}

/* ------------------------------------------------------------------ add form */
function fileBase64(file){
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => { const s = String(r.result || ''); res(s.slice(s.indexOf(',') + 1)); };
    r.onerror = () => rej(new Error('Could not read the file'));
    r.readAsDataURL(file);
  });
}

/* A hidden camera file input plus its button; onData gets the base64 payload. */
function photoTake(onData){
  const inp = Pad.el('input', {type: 'file', accept: 'image/*', capture: 'environment', 'aria-label': 'Photo file', style: 'display:none'});
  const btn = Pad.el('button', {class: 'btn ghost', type: 'button', onclick: () => inp.click()}, 'Take photo');
  inp.addEventListener('change', async () => {
    const f = inp.files && inp.files[0];
    if (!f) return;
    try { await onData(await fileBase64(f)); } catch(e){ Pad.toast(e.message, true); }
    inp.value = '';
  });
  return [btn, inp];
}

/* Item/brand autocomplete: local products then Open Food Facts, each match prefills. */
function suggestBox(target, onPick){
  const box = Pad.el('div', 'chips');
  target.addEventListener('input', Pad.debounce(async () => {
    const q = target.value.trim();
    if (q.length < 2){ box.replaceChildren(); return; }
    let rows = [];
    try { rows = await Pad.api('GET', '/api/catalog/suggest?q=' + encodeURIComponent(q)); } catch(e){ return; }
    box.replaceChildren(...rows.slice(0, 8).map(s => {
      const btn = Pad.el('button', {class: 'chip', type: 'button', style: 'display:inline-flex;align-items:center;gap:6px'});
      if (s.image_url) btn.append(Pad.el('img', {src: s.image_url, alt: '', style: 'width:24px;height:24px;border-radius:6px;object-fit:cover'}));
      btn.append(Pad.el('span', null, [s.item, s.brand, s.size_text].filter(Boolean).join(' · ')));
      btn.addEventListener('click', () => onPick(s));
      return btn;
    }));
  }, 400));
  return box;
}

function addProductModal(locs, aisles){
  const f = {
    name: Pad.el('input', {'aria-label': 'Product name', placeholder: 'e.g. Horizon 2% Milk'}),
    item: Pad.el('input', {'aria-label': 'Item'}),
    brand: Pad.el('input', {'aria-label': 'Brand'}),
    size: Pad.el('input', {'aria-label': 'Size'}),
    type: typeSelect(aisles, ''),
    qty: Pad.el('input', {type: 'number', inputmode: 'decimal', min: '0', step: 'any', value: '1', 'aria-label': 'Quantity'}),
    unit: unitSelect('', 'Unit'),
    loc: locationSelect(locs, ''),
    min: Pad.el('input', {type: 'number', min: '0', step: 'any', value: '0', 'aria-label': 'Min stock'}),
    bb: Pad.el('input', {type: 'date', 'aria-label': 'Best before'}),
    days: Pad.el('input', {type: 'number', min: '0', inputmode: 'numeric', 'aria-label': 'Default days'}),
    barcode: Pad.el('input', {inputmode: 'numeric', 'aria-label': 'Barcode'}),
  };
  const image = {url: '', b64: ''};
  const preview = Pad.el('div');
  const [photoBtn, photoInp] = photoTake(b64 => {
    image.b64 = b64;
    preview.replaceChildren(Pad.el('img', {src: 'data:image/jpeg;base64,' + b64, alt: '',
      style: 'width:100%;max-height:140px;object-fit:contain;background:var(--tint);border-radius:10px'}));
  });
  const pick = s => {
    if (s.item) f.item.value = s.item;
    if (s.brand) f.brand.value = s.brand;
    if (s.size_text) f.size.value = s.size_text;
    if (s.type_id != null) f.type.value = String(s.type_id);
    if (s.barcode && !f.barcode.value) f.barcode.value = s.barcode;
    if (s.image_url){ image.url = s.image_url; preview.replaceChildren(Pad.el('img', {src: s.image_url, alt: '', style: 'width:100%;max-height:140px;object-fit:contain;background:var(--tint);border-radius:10px'})); }
    if (!f.name.value.trim()) f.name.value = [s.brand, s.item, s.size_text].filter(Boolean).join(' ');
  };
  const body = Pad.el('div', null,
    field('Name', f.name),
    Pad.el('div', 'grid2', field('Item', f.item), field('Brand', f.brand)),
    suggestBox(f.item, pick), suggestBox(f.brand, pick),
    Pad.el('div', 'grid2', field('Size', f.size), field('Type', f.type)),
    Pad.el('div', 'grid2', field('Qty', f.qty), field('Unit', f.unit)),
    Pad.el('div', 'grid2', field('Location', f.loc), field('Min stock', f.min)),
    Pad.el('div', 'grid2', field('Best before', f.bb), field('Default days', f.days)),
    field('Barcode', f.barcode),
    Pad.el('div', 'actions', photoBtn, photoInp), preview);
  Pad.modal({title: 'Add product', body, actions: [
    {label: 'Add', primary: true, onClick: async close => {
      const name = f.name.value.trim();
      if (!name) throw new Error('Name is required');
      const payload = {name, item: f.item.value.trim(), brand: f.brand.value.trim(), size_text: f.size.value.trim(),
        unit: f.unit.value, location_id: f.loc.value ? Number(f.loc.value) : null,
        min_stock: num(f.min.value), type_id: f.type.value ? Number(f.type.value) : undefined,
        barcode: f.barcode.value.trim() || undefined, qty: num(f.qty.value),
        best_before: f.bb.value || undefined, default_best_before_days: f.days.value || undefined};
      if (image.url) payload.image_url = image.url;
      const p = await Pad.api('POST', '/api/products', payload);
      if (image.b64) await Pad.api('POST', '/api/products/' + p.id + '/photo', {data_base64: image.b64});
      close(); Pad.toast('Added ' + p.name); Pad.show();
    }},
    {label: 'Cancel', ghost: true, onClick: close => close()},
  ]});
}

/* Pantry tools menu: the catalog enrich job with a progress bar. */
function menuModal(){
  const bar = Pad.el('div', {style: 'height:100%;width:0;background:var(--green);transition:width .3s'});
  const status = Pad.el('div', 'sub', '');
  const btn = Pad.el('button', {class: 'btn green', type: 'button'}, 'Fill in photos and brands');
  const poll = async id => {
    if (!status.isConnected) return;
    try {
      const j = await Pad.api('GET', '/api/catalog/jobs/' + id);
      bar.style.width = (j.total ? Math.round(100 * j.done / j.total) : 100) + '%';
      status.textContent = j.state + ' · ' + j.done + '/' + j.total + ' · photos ' + j.filled.photo +
        ', brands ' + j.filled.brand + ', types ' + j.filled.type + ', items ' + j.filled.item;
      if (j.state === 'running') setTimeout(() => poll(id), 800);
      else { btn.disabled = false; Pad.show(); }
    } catch(e){ status.textContent = e.message; btn.disabled = false; }
  };
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      const r = await Pad.api('POST', '/api/catalog/enrich', {limit: 50});
      poll(r.job_id);
    } catch(e){ Pad.toast(e.message, true); btn.disabled = false; }
  });
  Pad.modal({title: 'Pantry tools', body: Pad.el('div', null,
    Pad.el('p', 'sub', 'Fills missing photos, brands, items and types from Open Food Facts. It runs in the background and can be slow on a big pantry.'),
    btn,
    Pad.el('div', {style: 'height:8px;background:var(--rule);border-radius:999px;overflow:hidden;margin:10px 0'}, bar),
    status), actions: [{label: 'Close', ghost: true, onClick: close => close()}]});
}

/* -------------------------------------------------------------- product detail */
const NUTRI_ROWS = [['calories', 'Calories', ''], ['fat', 'Total fat', ' g'], ['saturated_fat', 'Saturated fat', ' g'],
  ['cholesterol_mg', 'Cholesterol', ' mg'], ['sodium_mg', 'Sodium', ' mg'], ['carbs', 'Carbohydrates', ' g'],
  ['fiber', 'Fiber', ' g'], ['sugars', 'Sugars', ' g'], ['protein', 'Protein', ' g']];

function nutritionPanel(p){
  const n = p.nutrition || {};
  const wrap = Pad.el('div', {class: 'pad', style: 'padding:12px 16px;margin-bottom:10px'});
  const facts = [p.size_text ? 'Package: ' + p.size_text : '', p.serving_size ? 'Serving: ' + p.serving_size : ''].filter(Boolean);
  wrap.append(Pad.el('div', {style: 'display:flex;justify-content:space-between;align-items:center;gap:8px'},
    Pad.el('h3', {style: 'margin:0'}, 'Nutrition'),
    Pad.el('button', {class: 'btn small ghost', type: 'button', onclick: async e => {
      const b = e.currentTarget; b.disabled = true; b.textContent = 'Looking up…';
      try {
        const j = await Pad.api('POST', '/api/products/' + p.id + '/enrich', {});
        for (let i = 0; i < 30; i++){
          await new Promise(r => setTimeout(r, 1500));
          const st = await Pad.api('GET', '/api/catalog/jobs/' + j.job_id);
          if (st.state !== 'running') break;
        }
        Pad.show();
      } catch(err){ Pad.toast(err.message, true); b.disabled = false; b.textContent = 'Look up'; }
    }}, 'Look up')));
  if (facts.length) wrap.append(Pad.el('div', 'sub', facts.join(' · ')));
  const per = n.per_serving && Object.keys(n.per_serving).length ? 'per_serving' : (n.per_100g ? 'per_100g' : null);
  if (!per){
    wrap.append(Pad.el('div', 'sub', 'No nutrition yet. Scan or look up the barcode, or tap Look up.'));
    return wrap;
  }
  wrap.append(Pad.el('div', 'sub', per === 'per_serving' ? 'Per serving' : 'Per 100 g'
    + (n.grade ? ' · Nutri-Score ' + n.grade.toUpperCase() : '')));
  const vals = n[per];
  for (const [k, label, unit] of NUTRI_ROWS){
    if (vals[k] == null) continue;
    wrap.append(Pad.el('div', {style: 'display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--rule)'},
      Pad.el('span', null, label), Pad.el('b', null, Pad.fmtQty(vals[k]) + unit)));
  }
  return wrap;
}

async function detailView(box, id){
  let p;
  try { p = await Pad.api('GET', '/api/products/' + id); }
  catch(e){
    box.append(Pad.el('p', 'msg', e.message),
      Pad.el('button', {class: 'btn ghost', type: 'button', onclick: () => Pad.open('stock')}, '← Back to pantry'));
    return;
  }
  const [locs, aisles] = await Promise.all([Pad.api('GET', '/api/locations'), Pad.api('GET', '/api/aisles')]);
  Pad.setHeader('Pantry', null, 'product');
  box.append(Pad.el('button', {class: 'link', type: 'button', onclick: () => Pad.open('stock')}, '← Pantry'));

  box.append(Pad.el('div', {style: 'display:flex;gap:12px;align-items:center;margin:8px 0 10px'},
    thumb(p, 64),
    Pad.el('div', null,
      Pad.el('h2', {style: 'margin:0'}, p.name),
      Pad.el('div', 'sub', [p.brand, p.size_text, p.type, p.location].filter(Boolean).join(' · ')))));
  box.append(Pad.el('div', {style: 'display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px'},
    Pad.el('span', 'badge', qtyText(p)), badgesFor(p)));

  /* Package, serving and nutrition, then the recipes that use this item. */
  box.append(nutritionPanel(p));
  if ((p.recipes || []).length){
    box.append(Pad.el('h2', null, 'Used in recipes'));
    box.append(Pad.el('div', 'cards', p.recipes.map(r => {
      const img = r.thumb_url || r.image_url;
      return Pad.el('button', {class: 'card', type: 'button', onclick: () => Pad.open('recipes', r.id)},
        img ? Pad.el('img', {src: img, alt: '', loading: 'lazy'})
            : Pad.el('div', {style: 'aspect-ratio:4/3;display:grid;place-items:center;font-size:32px;background:var(--tint)'}, '📖'),
        Pad.el('div', 'ct', r.title));
    })));
  }

  /* Batch actions. */
  const act = (label, fn, ghost) => {
    const b = Pad.el('button', {class: 'btn' + (ghost ? ' ghost' : ''), type: 'button'}, label);
    b.addEventListener('click', async () => {
      b.disabled = true;
      try { await fn(); } catch(e){ Pad.toast(e.message, true); }
      finally { b.disabled = false; }
    });
    return b;
  };
  const consume = spoiled => act(spoiled ? 'Spoiled' : 'Consume', async () => {
    const v = await Pad.prompt(spoiled ? 'Spoiled: how many?' : 'How many?', '1');
    if (v === null) return;
    await Pad.api('POST', '/api/products/' + p.id + '/consume', {qty: Number(v), spoiled});
    Pad.toast(spoiled ? 'Discarded' : 'Used'); Pad.show();
  }, true);
  const open = act('Open', async () => {
    await Pad.api('POST', '/api/products/' + p.id + '/open', {});
    Pad.toast('Marked opened'); Pad.show();
  }, true);
  const transfer = act('Transfer', () => transferModal(p, locs), true);
  const adjust = act('Adjust', async () => {
    const v = await Pad.prompt('New total quantity', String(p.qty));
    if (v === null) return;
    await Pad.api('POST', '/api/products/' + p.id + '/adjust', {qty: Number(v)});
    Pad.toast('Adjusted'); Pad.show();
  }, true);
  const shop = act('Add to shopping', async () => {
    await Pad.api('POST', '/api/lists/shop', {content: p.name});
    Pad.toast('Added to shopping');
  }, true);
  const del = act('Delete', async () => {
    if (!await Pad.confirm('Delete ' + p.name + '?')) return;
    await Pad.api('DELETE', '/api/products/' + p.id);
    Pad.toast('Deleted'); Pad.open('stock');
  });
  box.append(Pad.el('div', 'actions', consume(false), open, transfer, adjust, consume(true), shop, del));

  /* Batches. */
  box.append(Pad.el('h2', null, 'Batches'));
  const entries = Pad.el('div', 'pad');
  if (!(p.entries || []).length) entries.append(empty('No stock batches.'));
  for (const e of p.entries || []){
    const loc = (locs.find(l => l.id === e.location_id) || {}).name || '';
    entries.append(Pad.el('div', 'row',
      Pad.el('div', 'grow',
        Pad.el('div', {style: 'font-weight:600'}, Pad.fmtQty(e.qty) + (p.unit ? ' ' + p.unit : '')),
        Pad.el('div', 'sub', [e.best_before ? 'Best before ' + Pad.fmtDate(e.best_before) : 'No date', loc,
          e.price != null ? 'Price ' + e.price : ''].filter(Boolean).join(' · '))),
      e.opened ? Pad.el('span', 'badge warn', 'Opened') : null));
  }
  box.append(entries);

  /* Edit form. */
  const ef = {
    name: Pad.el('input', {'aria-label': 'Edit name', value: p.name || ''}),
    item: Pad.el('input', {'aria-label': 'Edit item', value: p.item || ''}),
    brand: Pad.el('input', {'aria-label': 'Edit brand', value: p.brand || ''}),
    size: Pad.el('input', {'aria-label': 'Edit size', value: p.size_text || ''}),
    serving: Pad.el('input', {'aria-label': 'Edit serving size', value: p.serving_size || '', placeholder: 'e.g. 1 cup (39 g)'}),
    type: typeSelect(aisles, p.type_id),
    unit: unitSelect(p.unit, 'Edit unit'),
    loc: locationSelect(locs, p.location_id),
    min: Pad.el('input', {type: 'number', min: '0', step: 'any', 'aria-label': 'Edit min stock', value: p.min_stock || 0}),
    days: Pad.el('input', {type: 'number', min: '0', inputmode: 'numeric', 'aria-label': 'Edit default days', value: p.default_best_before_days == null ? '' : p.default_best_before_days}),
    barcode: Pad.el('input', {inputmode: 'numeric', 'aria-label': 'Edit barcode', value: p.barcode || ''}),
    notes: Pad.el('textarea', {rows: '2', 'aria-label': 'Edit notes'}, p.notes || ''),
  };
  const save = Pad.el('button', {class: 'btn green', type: 'button'}, 'Save changes');
  save.addEventListener('click', async () => {
    save.disabled = true;
    try {
      await Pad.api('PUT', '/api/products/' + p.id, {
        name: ef.name.value.trim(), item: ef.item.value.trim(), brand: ef.brand.value.trim(),
        size_text: ef.size.value.trim(), serving_size: ef.serving.value.trim(), type_id: ef.type.value ? Number(ef.type.value) : null,
        aisle_id: ef.type.value ? Number(ef.type.value) : null,
        unit: ef.unit.value, location_id: ef.loc.value ? Number(ef.loc.value) : null,
        min_stock: num(ef.min.value), default_best_before_days: ef.days.value === '' ? null : Number(ef.days.value),
        barcode: ef.barcode.value.trim(), notes: ef.notes.value,
      });
      Pad.toast('Saved'); Pad.show();
    } catch(e){ Pad.toast(e.message, true); save.disabled = false; }
  });
  box.append(Pad.el('h2', null, 'Edit'),
    Pad.el('div', null,
      field('Name', ef.name),
      Pad.el('div', 'grid2', field('Item', ef.item), field('Brand', ef.brand)),
      Pad.el('div', 'grid2', field('Package size', ef.size), field('Serving size', ef.serving)),
      field('Type', ef.type),
      Pad.el('div', 'grid2', field('Unit', ef.unit), field('Location', ef.loc)),
      Pad.el('div', 'grid2', field('Min stock', ef.min), field('Default best-before days', ef.days)),
      field('Barcode', ef.barcode), field('Notes', ef.notes)),
    Pad.el('div', 'actions', save));

  /* Photo. */
  const candBox = Pad.el('div');
  const [takeBtn, takeInp] = photoTake(async b64 => {
    await Pad.api('POST', '/api/products/' + p.id + '/photo', {data_base64: b64});
    Pad.toast('Photo saved'); Pad.show();
  });
  const findBtn = Pad.el('button', {class: 'btn ghost', type: 'button', onclick: () => findPhoto(p, candBox)}, 'Find photo');
  const removeBtn = p.image_url ? Pad.el('button', {class: 'btn ghost', type: 'button', onclick: async () => {
    try { await Pad.api('DELETE', '/api/products/' + p.id + '/photo'); Pad.toast('Photo removed'); Pad.show(); }
    catch(e){ Pad.toast(e.message, true); }
  }}, 'Remove photo') : null;
  box.append(Pad.el('h2', null, 'Photo'),
    Pad.el('div', 'actions', takeBtn, takeInp, findBtn, removeBtn), candBox);

  /* History. */
  box.append(Pad.el('h2', null, 'History'));
  const log = Pad.el('div', 'pad');
  if (!(p.log || []).length) log.append(empty('No history yet.'));
  for (const r of p.log || []){
    log.append(Pad.el('div', 'row',
      Pad.el('span', 'badge' + (r.action === 'spoil' ? ' bad' : ''), r.action),
      Pad.el('div', 'grow', [r.qty != null ? Pad.fmtQty(r.qty) : '', r.note || ''].filter(Boolean).join(' · ')),
      Pad.el('span', 'sub', r.ts || '')));
  }
  box.append(log);

  /* Custom fields from the home lane, when that module is loaded. */
  if (Pad.userfields){
    const uf = Pad.el('div');
    box.append(uf);
    Pad.userfields.attach('product', p.id, uf).catch(() => {});
  }
}

function transferModal(p, locs){
  const q = Pad.el('input', {type: 'number', min: '1', step: 'any', value: '1', 'aria-label': 'Transfer qty'});
  const loc = locationSelect(locs, p.location_id);
  Pad.modal({title: 'Transfer ' + p.name, body: Pad.el('div', null,
    field('How many', q), field('To location', loc)), actions: [
    {label: 'Transfer', primary: true, onClick: async close => {
      if (!loc.value) throw new Error('Pick a location');
      await Pad.api('POST', '/api/products/' + p.id + '/transfer', {qty: num(q.value), location_id: Number(loc.value)});
      close(); Pad.show();
    }},
    {label: 'Cancel', ghost: true, onClick: close => close()},
  ]});
}

async function findPhoto(p, box){
  box.replaceChildren(Pad.el('div', 'sub', 'Searching Open Food Facts and Wikimedia…'));
  try {
    const rows = await Pad.api('GET', '/api/products/' + p.id + '/photo-candidates');
    if (!rows.length){ box.replaceChildren(Pad.el('div', 'sub', 'No photo found.')); return; }
    box.replaceChildren(Pad.el('div', 'cards', rows.map(c => {
      const btn = Pad.el('button', {class: 'card', type: 'button'},
        Pad.el('img', {src: c.thumb || c.url, alt: '', loading: 'lazy'}),
        Pad.el('div', 'ct', c.source + (c.credit ? ' · ' + c.credit : '')));
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        try {
          await Pad.api('POST', '/api/products/' + p.id + '/photo', {url: c.url, credit: c.credit});
          Pad.toast('Photo set'); Pad.show();
        } catch(e){ Pad.toast(e.message, true); btn.disabled = false; }
      });
      return btn;
    })));
  } catch(e){ box.replaceChildren(Pad.el('p', 'msg', e.message)); }
}

/* ---------------------------------------------------------------------- scan */
const SCAN_MODES = [['in', 'Stock in'], ['out', 'Use up'], ['open', 'Mark opened'], ['lookup', 'Look up']];

const SCAN_FORMATS = ['ean_13', 'ean_8', 'upc_a', 'upc_e', 'code_128', 'qr_code'];

const within = (ms, promise) => Promise.race([promise, new Promise((_, no) => setTimeout(() => no(new Error('no answer')), ms))]);

async function nativeDetector(){
  if (!('BarcodeDetector' in window)) return null;
  try {
    const supported = await within(1500, window.BarcodeDetector.getSupportedFormats());
    const formats = SCAN_FORMATS.filter(f => supported.includes(f));
    return formats.includes('ean_13') ? new window.BarcodeDetector({formats}) : null;
  } catch(e){ return null; }
}

/* Same API on ZXing (WebAssembly, served from here). Always used too: a browser's own detector can be present and find nothing. */
let bundledLib = null;
function bundledDetector(){
  bundledLib = bundledLib || new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = '/vendor/barcode/barcode-detector.js';
    s.onload = () => {
      window.BarcodeDetectionAPI.prepareZXingModule({overrides: {locateFile: f => '/vendor/barcode/' + f}});
      resolve(window.BarcodeDetectionAPI);
    };
    s.onerror = () => { s.remove(); bundledLib = null; reject(new Error('could not load the barcode reader')); };
    document.head.append(s);
  });
  return bundledLib.then(lib => new lib.BarcodeDetector({formats: SCAN_FORMATS}));
}

async function scanView(box){
  let aisles = [];
  try { aisles = await Pad.api('GET', '/api/aisles'); } catch(e){}

  let mode = 'in', stream = null, timer = null, stopped = false, audioCtx = null;
  const last = {};

  const status = Pad.el('div', 'sub', 'Starting camera…');
  const video = Pad.el('video', {playsinline: true, muted: true, autoplay: true, hidden: true,
    style: 'width:100%;max-height:42vh;background:#000;border-radius:12px;object-fit:cover;display:block'});
  video.muted = true;   // the attribute alone does not mute a scripted video, and Chrome blocks unmuted autoplay when nothing was tapped yet
  const logBox = Pad.el('div', {style: 'margin-top:12px'});

  const qtyB = Pad.el('b', {style: 'min-width:2em;text-align:center'}, '1');
  const qtyMinus = Pad.el('button', {type: 'button', style: STEP, 'aria-label': 'Less'}, '−');
  const qtyPlus = Pad.el('button', {type: 'button', style: STEP, 'aria-label': 'More'}, '+');
  qtyMinus.addEventListener('click', () => { qtyB.textContent = String(Math.max(1, Number(qtyB.textContent) - 1)); });
  qtyPlus.addEventListener('click', () => { qtyB.textContent = String(Number(qtyB.textContent) + 1); });
  const bb = Pad.el('input', {type: 'date', 'aria-label': 'Best before', style: 'max-width:170px'});

  const chips = SCAN_MODES.map(([m, label]) => {
    const c = Pad.el('button', {class: 'chip', type: 'button'}, label);
    c.setAttribute('aria-pressed', m === mode);
    c.addEventListener('click', () => {
      mode = m;
      chips.forEach(([el, mm]) => el.setAttribute('aria-pressed', mm === mode));
    });
    return [c, m];
  });

  const codeInput = Pad.el('input', {type: 'text', inputmode: 'numeric', placeholder: 'Type or scan a barcode', 'aria-label': 'Barcode'});
  const form = Pad.el('form', 'add', codeInput, Pad.el('button', {class: 'btn green', type: 'submit'}, 'Go'));
  form.addEventListener('submit', e => {
    e.preventDefault();
    const c = codeInput.value.trim();
    if (!c) return;
    codeInput.value = '';
    handleCode(c);
    codeInput.focus();
  });

  box.append(
    Pad.el('button', {class: 'link', type: 'button', onclick: () => Pad.open('stock')}, '← Pantry'),
    Pad.el('h2', {style: 'margin:4px 0 4px'}, 'Scan'),
    status,
    video,
    Pad.el('div', 'chips', chips.map(c => c[0])),
    Pad.el('div', {style: 'display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px'},
      Pad.el('div', {class: 'stepper'}, qtyMinus, qtyB, qtyPlus), bb),
    form, logBox);

  function beep(){
    try { if (navigator.vibrate) navigator.vibrate(50); } catch(e){}
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      audioCtx = audioCtx || new AC();
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.frequency.value = 880; g.gain.value = 0.06;
      o.connect(g); g.connect(audioCtx.destination);
      o.start(); o.stop(audioCtx.currentTime + 0.08);
    } catch(e){}
  }

  function addLog(kind, text){
    const row = Pad.el('div', 'row',
      Pad.el('span', 'badge' + (kind === 'warn' ? ' warn' : kind === 'bad' ? ' bad' : ''), kind === 'ok' ? 'OK' : kind === 'warn' ? '!' : '✗'),
      Pad.el('div', 'grow', text),
      Pad.el('span', 'sub', new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'})));
    logBox.prepend(row);
    return row;
  }

  function rescan(code){ last[code] = 0; handleCode(code); }

  async function handleCode(code){
    code = String(code || '').trim();
    if (!code) return;
    const now = Date.now();
    if (last[code] && now - last[code] < 2500) return;   // one barcode, one action per 2.5 s
    last[code] = now;
    let res;
    try {
      res = await Pad.api('POST', '/api/stock/scan', {code, mode, qty: Number(qtyB.textContent) || 1,
        best_before: bb.value || undefined});
    } catch(e){ addLog('bad', code + ': ' + e.message); return; }
    if (res.result === 'done'){
      beep();
      const p = res.product || {}, q = Number(qtyB.textContent) || 1;
      const text = res.action === 'out' ? '−' + q + ' ' + p.name
        : res.action === 'open' ? 'Opened ' + p.name
        : res.action === 'in' ? '+' + q + ' ' + p.name
        : p.name + ' · ' + Pad.fmtQty(p.qty) + ' ' + (p.unit || '') + ' in stock';
      addLog('ok', text + (res.ticked ? ', ticked off your list' : ''));
    } else if (res.result === 'empty'){
      addLog('warn', (res.product || {}).name + ' is out of stock');
    } else if (res.result === 'unknown'){
      const draft = res.draft || {};
      const row = addLog('warn', 'Unknown ' + code + (draft.name ? ': ' + draft.name : ''));
      const act = Pad.el('button', {class: 'link', type: 'button'}, 'Create or link');
      act.addEventListener('click', () => unknownModal(draft, code));
      row.querySelector('.grow').append(' ', act);
      if (!document.querySelector('.modal')) unknownModal(draft, code);   // one open form at a time
    }
  }

  /* Unknown barcode: create with the OFF draft, or attach it to a product found by search. */
  function unknownModal(draft, code){
    const name = Pad.el('input', {value: draft.name || '', 'aria-label': 'Product name', placeholder: 'Product name'});
    const brand = Pad.el('input', {value: draft.brand || '', 'aria-label': 'Brand'});
    const size = Pad.el('input', {value: draft.size_text || '', 'aria-label': 'Size'});
    const unit = unitSelect(draft.unit || '', 'Unit');
    const type = typeSelect(aisles, draft.type_id == null ? '' : draft.type_id);
    const img = (draft.thumb_url || draft.image_url)
      ? Pad.el('img', {src: draft.thumb_url || draft.image_url, alt: '',
          style: 'width:100%;max-height:150px;object-fit:contain;background:var(--tint);border-radius:10px'})
      : null;
    const search = Pad.el('input', {placeholder: 'Search products to attach…', 'aria-label': 'Search products'});
    const results = Pad.el('div', 'chips');
    search.addEventListener('input', Pad.debounce(async () => {
      const q = search.value.trim();
      if (!q){ results.replaceChildren(); return; }
      let rows = [];
      try { rows = await Pad.api('GET', '/api/products?q=' + encodeURIComponent(q)); } catch(e){ return; }
      results.replaceChildren(...rows.slice(0, 12).map(p => {
        const b = Pad.el('button', {class: 'chip', type: 'button'}, p.name + (p.barcode ? ' · ' + p.barcode : ''));
        b.addEventListener('click', async () => {
          try {
            await Pad.api('PUT', '/api/products/' + p.id, {barcode: code});
            Pad.toast('Code attached to ' + p.name);
            mo.close(); rescan(code);
          } catch(e){ Pad.toast(e.message, true); }
        });
        return b;
      }));
    }, 250));
    const body = Pad.el('div', null, img,
      field('Name', name),
      Pad.el('div', 'grid2', field('Brand', brand), field('Size', size)),
      Pad.el('div', 'grid2', field('Unit', unit), field('Type', type)),
      Pad.el('h3', null, 'Attach to an existing product'), search, results);
    const mo = Pad.modal({title: 'Unknown barcode ' + code, body, actions: [
      {label: 'Create product', primary: true, onClick: async close => {
        const nm = name.value.trim();
        if (!nm) throw new Error('Name is required');
        const p = await Pad.api('POST', '/api/products', {name: nm, barcode: code,
          brand: brand.value.trim(), size_text: size.value.trim(), unit: unit.value,
          type_id: type.value ? Number(type.value) : undefined,
          item: draft.item || undefined, image_url: draft.image_url || undefined});
        close(); Pad.toast('Created ' + p.name); rescan(code);
      }},
      {label: 'Cancel', ghost: true, onClick: close => close()},
    ]});
    return mo;
  }

  async function startCamera(){
    if (!window.isSecureContext){
      status.textContent = 'Camera needs HTTPS or localhost. Use the code field below.';
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia){
      status.textContent = 'No camera here. Use the code field below.';
      return;
    }
    const readers = [];
    let problem = '';
    const ownReady = bundledDetector().then(d => { readers.push({name: 'Cove', det: d, fails: 0}); }, e => { problem = e.message; });
    const native = await nativeDetector();
    if (native) readers.unshift({name: 'browser', det: native, fails: 0});
    if (stopped) return;
    try {
      stream = await navigator.mediaDevices.getUserMedia({audio: false,
        video: {facingMode: {ideal: 'environment'}, width: {ideal: 1920}, height: {ideal: 1080}}});   // the 640x480 default blurs thin bars
      if (stopped){ stream.getTracks().forEach(t => t.stop()); return; }
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
    } catch(e){
      status.textContent = 'Camera: ' + e.message + '. Use the code field below.';
      return;
    }
    status.textContent = 'Point the camera at a barcode';
    const began = Date.now();
    let found = false;
    const loop = async () => {
      if (!readers.length) await ownReady;
      for (const r of readers.slice()){
        if (stopped) return;
        try {
          const codes = await within(4000, r.det.detect(video));
          if (stopped) return;
          r.fails = 0;
          if (codes.length){
            if (!found){ found = true; status.textContent = 'Point the camera at a barcode'; }
            handleCode(codes[0].rawValue);
            break;
          }
        } catch(e){
          problem = e.message;
          if (e.message === 'no answer' || ++r.fails >= 3) readers.splice(readers.indexOf(r), 1);   // one bad frame is normal
        }
      }
      if (stopped) return;
      if (!readers.length){
        status.textContent = 'Barcode reader failed: ' + problem + '. Use the code field below.';
        return;
      }
      if (!found && Date.now() - began > 8000)
        status.textContent = 'Nothing read yet. Try more light, and hold the phone about 20 cm (8 in) away. Camera '
          + video.videoWidth + '×' + video.videoHeight + ', reader: ' + readers.map(r => r.name).join(' + ') + (problem ? ' (' + problem + ')' : '');
      timer = setTimeout(loop, 300);
    };
    loop();
  }
  startCamera();
  setTimeout(() => codeInput.focus(), 60);

  return () => {
    stopped = true;
    if (timer) clearTimeout(timer);
    if (stream) stream.getTracks().forEach(t => t.stop());
  };
}

/* --------------------------------------------------------------------- routes */
async function render(box, ctx){
  const param = ctx && ctx.param;
  if (param === 'scan') return scanView(box);
  if (param) return detailView(box, param);
  return listView(box);
}

Pad.registerTab({id: 'stock', title: 'Pantry', icon: '🥫', order: 50, render});
})();
