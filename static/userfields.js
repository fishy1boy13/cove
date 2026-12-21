/* Custom fields shared by every record view.
   Pad.userfields.attach(entity, id, container) draws a "Custom fields" block (nothing when the
   entity has no definitions) and saves each input on change; .bulk(entity) loads all values. */
(function(){
const Pad = window.Pad;
const uf = Pad.userfields = {};
const cache = {};   // entity -> definitions; dropped after the Home tab edits them

uf.clearCache = () => { for (const k in cache) delete cache[k]; };

async function defs(entity, fresh){
  if (!fresh && cache[entity]) return cache[entity];
  const rows = await Pad.api('GET', '/api/userfields?entity=' + encodeURIComponent(entity));
  cache[entity] = rows || [];
  return cache[entity];
}

/* One input per field type. save(raw) receives the value the API expects (bool for bool, else text). */
function inputFor(f, value, save){
  const v = value == null ? '' : String(value);
  if (f.type === 'bool'){
    const cb = Pad.el('input', {type:'checkbox', 'aria-label': f.label});
    cb.checked = v === '1' || v === 'true';
    cb.addEventListener('change', () => save(cb.checked));
    return Pad.el('label', {class:'chip', style:'display:inline-flex;align-items:center;gap:8px;min-height:44px'},
      cb, f.label);
  }
  if (f.type === 'select'){
    const sel = Pad.el('select', {'aria-label': f.label},
      Pad.el('option', {value:''}, '—'),
      (f.options || []).map(o => Pad.el('option', {value:o}, o)));
    sel.value = v;
    sel.addEventListener('change', () => save(sel.value));
    return Pad.el('label', 'field', f.label, sel);
  }
  const type = f.type === 'number' ? 'number' : f.type === 'date' ? 'date' : 'text';
  const inp = Pad.el('input', {type, 'aria-label': f.label});
  if (type === 'number'){ inp.step = 'any'; inp.inputMode = 'decimal'; }
  inp.value = v;
  inp.addEventListener('change', () => save(inp.value));
  return Pad.el('label', 'field', f.label, inp);
}

uf.attach = async function(entity, id, container){
  if (!container || !entity || id == null) return;
  let fields = [];
  try { fields = await defs(entity); } catch(e){ return; }   // a broken fields API must not break the host view
  if (!fields.length) return;
  let values = {};
  try { values = await Pad.api('GET', '/api/userfields/values/' + entity + '/' + id); } catch(e){}
  for (const old of container.querySelectorAll(':scope > .uf-block')) old.remove();
  const block = Pad.el('div', 'uf-block');
  block.append(Pad.el('h3', null, 'Custom fields'));
  const status = Pad.el('div', 'sub', '');
  const save = async (name, raw) => {
    try {
      await Pad.api('PUT', '/api/userfields/values/' + entity + '/' + id, {[name]: raw});
      status.textContent = 'Saved';
    } catch(e){ status.textContent = ''; Pad.toast(e.message, true); }
  };
  for (const f of fields) block.append(inputFor(f, values[f.name], raw => save(f.name, raw)));
  block.append(status);
  container.append(block);
};

uf.bulk = function(entity){
  return Pad.api('GET', '/api/userfields/values/' + encodeURIComponent(entity));
};
})();
