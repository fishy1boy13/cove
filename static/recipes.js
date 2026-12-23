/* Recipes tab: browse, detail, edit, import and cook mode.
   Backend contract: API.md "Recipes" (app/recipes.py, app/scraper.py). Imported titles, steps and notes are
   untrusted, so they only ever go into text nodes, never innerHTML. */
(function(){
const Pad = window.Pad;
const el = Pad.el;
const SLOTS = ['breakfast', 'lunch', 'dinner', 'snack'];

/* One-shot filters set by another view (a chip tap, a finished import) before the list renders. */
const pending = {};

/* ------------------------------------------------------------------ helpers */

function field(label, input){ return el('label', 'field', label, input); }
function lines(text){ return String(text || '').split('\n').map(s => s.trim()).filter(Boolean); }
function splitList(text){ return String(text || '').split(/[,\n]/).map(s => s.trim()).filter(Boolean); }
function uniq(a){ return a.filter((x, i) => a.indexOf(x) === i); }
function host(url){ try { return new URL(url).hostname.replace(/^www\./, ''); } catch(e){ return ''; } }
function safeUrl(u){
  if (!u) return '';
  try { const x = new URL(u, location.origin); return (x.protocol === 'http:' || x.protocol === 'https:') ? x.href : ''; }
  catch(e){ return ''; }
}
/* Local photos are stored as <name>.jpg with a <name>.t.jpg thumbnail beside them. */
function thumbUrl(url){
  return url && /\/img\/.*\.(jpe?g|png|webp)$/i.test(url) ? url.replace(/\.(jpe?g|png|webp)$/i, '.t.$1') : url;
}
function photoEl(url, cls, alt){
  const ph = () => el('div', {class: 'rc-ph ' + (cls || ''), 'aria-hidden': 'true'}, '📖');
  if (!url) return ph();
  return el('img', {src: url, alt: alt || '', class: cls || '', loading: 'lazy',
    onerror: e => e.target.replaceWith(ph())});
}
function starsText(rating){
  const n = Math.round(rating || 0);
  return n ? '★'.repeat(n) + '☆'.repeat(5 - n) : '';
}
function starRow(rating, onRate){
  const box = el('div', {class: 'rc-stars', role: 'group', 'aria-label': 'Rating'});
  const draw = v => {
    box.replaceChildren();
    for (let i = 1; i <= 5; i++){
      const on = i <= Math.round(v || 0);
      const b = el('button', {type: 'button', class: 'rc-star' + (on ? '' : ' off'), 'data-testid': 'star-' + i,
        'aria-label': i + ' star' + (i === 1 ? '' : 's')}, on ? '★' : '☆');
      b.addEventListener('click', () => onRate(i));
      box.append(b);
    }
  };
  draw(rating);
  return {node: box, draw};
}
function coverageBadge(have, total){
  if (total == null) return null;
  const all = have >= total;
  return el('span', {class: 'badge' + (all ? '' : ' warn'), 'data-testid': 'coverage',
    title: have + ' of ' + total + ' ingredients in stock'}, have + '/' + total);
}
function chip(label, on, fn, extra){
  const attrs = Object.assign({class: 'chip', type: 'button', 'aria-pressed': on ? 'true' : 'false', onclick: fn}, extra || {});
  return el('button', attrs, label);
}
function action(label, fn, tid, cls){
  return el('button', {class: 'btn ' + (cls || ''), type: 'button', 'data-testid': tid, onclick: async e => {
    const b = e.currentTarget;
    b.disabled = true;
    try { await fn(); } catch(err){ Pad.toast(err.message, true); } finally { b.disabled = false; }
  }}, label);
}
function go(tab, param){
  const target = '#' + tab + (param != null ? '/' + param : '');
  if (location.hash === target) Pad.show(); else Pad.open(tab, param);
}
function refreshCurrent(){ if (Pad.current && Pad.current.id === 'recipes') Pad.show(); }

/* How much of a recipe to make. The API works in servings, so amount x the recipe's own servings is what gets sent. */
const SCALES = [0.5, 1, 1.5, 2, 3, 4, 5, 6, 7, 8];
function scaleSelect(value, label, onchange){
  const s = el('select', {'aria-label': label, 'data-testid': 'scale', style: 'width:auto;min-width:92px;min-height:44px', onchange},
    SCALES.map(n => el('option', {value: String(n)}, n + 'x')));
  s.value = String(value);
  return s;
}

/* Ingredient line with the quantity scaled to the chosen amount. */
function ingLine(i, factor){
  const q = i.qty == null ? '' : Pad.fmtQty(i.qty * factor);
  return [q, i.unit || '', i.name || ''].filter(Boolean).join(' ') + (i.note ? ' · ' + i.note : '');
}
function parseSteps(text){
  const t = String(text || '').trim();
  if (!t) return [];
  const blocks = t.split(/\n\s*\n/).map(s => s.trim()).filter(Boolean);
  return blocks.length > 1 ? blocks : t.split('\n').map(s => s.trim()).filter(Boolean);
}
function fileBase64(file){
  return new Promise((res, rej) => {
    const fr = new FileReader();
    fr.onload = () => res(String(fr.result).split(',')[1] || '');
    fr.onerror = () => rej(new Error('Could not read that file'));
    fr.readAsDataURL(file);
  });
}

/* Small style sheet for the bits the shared style.css does not have. It ships inside this file. */
const CSS = `
.rc-ph{aspect-ratio:4/3;background:var(--tint);display:grid;place-items:center;font-size:32px;color:var(--soft)}
.rc-ph.rc-detail-photo{aspect-ratio:auto;min-height:180px;border-radius:14px}
.rc-detail-photo{width:100%;max-height:320px;object-fit:cover;border-radius:14px;background:var(--tint);display:block}
.rc-stars{display:inline-flex;align-items:center}
.rc-star{width:44px;height:44px;border:0;background:none;font-size:26px;line-height:1;color:var(--amber);cursor:pointer;padding:0}
.rc-star.off{color:var(--soft)}
.rc-ing{display:flex;gap:10px;align-items:flex-start;padding:9px 16px;border-bottom:1px solid var(--rule);min-height:44px}
.rc-ing:last-child{border-bottom:0}
.rc-ing .grow{flex:1}
.rc-have{color:var(--green);font-weight:700;flex:none;width:1.2em;text-align:center}
.rc-part{color:var(--amber);font-weight:700;flex:none;width:1.2em;text-align:center}
.rc-need{color:var(--tomato);font-weight:700;flex:none;width:1.2em;text-align:center}
.rc-steps{list-style:none;margin:0;padding:0;counter-reset:step}
.rc-steps li{counter-increment:step;display:flex;gap:12px;margin:0 0 12px;align-items:flex-start}
.rc-steps li::before{content:counter(step);flex:none;width:28px;height:28px;border-radius:50%;background:var(--green);color:#fff;display:grid;place-items:center;font-weight:700;font-size:14px}
.rc-spin{width:22px;height:22px;border:3px solid var(--rule);border-top-color:var(--green);border-radius:50%;animation:rc-spin .8s linear infinite;display:inline-block;vertical-align:middle;flex:none}
@keyframes rc-spin{to{transform:rotate(360deg)}}
.rc-progress{height:10px;background:var(--tint);border-radius:999px;overflow:hidden;margin:8px 0}
.rc-progress>div{height:100%;background:var(--green);transition:width .3s}
.rc-cook{position:fixed;inset:0;z-index:60;background:var(--bg);color:var(--ink);display:flex;flex-direction:column;gap:10px;padding:calc(env(safe-area-inset-top,0px) + 10px) 16px calc(env(safe-area-inset-bottom,0px) + 10px)}
.rc-cook .rc-step{flex:1;display:grid;place-items:center;text-align:center;font-size:clamp(22px,5vw,30px);line-height:1.35;font-weight:600;overflow:auto;padding:10px 0}
.rc-cook-bar{display:flex;gap:8px;align-items:center}
.rc-cook-bar .btn{flex:1}
.rc-draft-photo{max-width:220px;border-radius:12px;display:block;margin:6px 0}
`;
const style = document.createElement('style');
style.textContent = CSS;
document.head.append(style);

/* ------------------------------------------------------------------ list */

async function listView(box){
  const st = {q: '', tag: '', category: '', fav: false, can: false, sort: 'title', group: ''};
  if (pending.tag){ st.tag = pending.tag; delete pending.tag; }
  if (pending.category){ st.category = pending.category; delete pending.category; }
  let onlyIds = pending.ids ? new Set(pending.ids) : null;
  delete pending.ids;

  const search = el('input', {type: 'search', placeholder: 'Search recipes', 'aria-label': 'Search recipes'});
  const sortSel = el('select', {'aria-label': 'Sort recipes'},
    [['title', 'Title'], ['recent', 'Recent'], ['rating', 'Rating'], ['time', 'Time']].map(([v, t]) => el('option', {value: v}, t)));
  sortSel.value = st.sort;
  const groupSel = el('select', {'aria-label': 'Group recipes'},
    el('option', {value: ''}, 'No grouping'), el('option', {value: 'category'}, 'Group by category'));
  const newBtn = el('button', {class: 'btn green', type: 'button', onclick: newMenu}, '+ New');
  const chips = el('div', 'chips');
  const cards = el('div');
  box.append(
    el('div', {style: 'display:flex;gap:8px;align-items:center'}, search, newBtn),
    el('div', {style: 'display:flex;gap:8px;margin:8px 0'}, sortSel, groupSel),
    chips, cards);

  let tags = {tags: [], categories: []};
  try { tags = await Pad.api('GET', '/api/recipes/tags'); } catch(e){}

  function drawChips(){
    chips.replaceChildren();
    chips.append(chip('★ Favorites', st.fav, () => { st.fav = !st.fav; drawChips(); load(); }, {'data-testid': 'chip-fav'}));
    chips.append(chip('✓ Can make now', st.can, () => { st.can = !st.can; drawChips(); load(); }, {'data-testid': 'chip-can'}));
    for (const c of tags.categories || [])
      chips.append(chip(c.name + ' (' + c.count + ')', st.category.toLowerCase() === c.name.toLowerCase(),
        () => { st.category = st.category.toLowerCase() === c.name.toLowerCase() ? '' : c.name; drawChips(); load(); },
        {'data-testid': 'category-chip', 'data-name': c.name}));
    for (const t of tags.tags || [])
      chips.append(chip('#' + t.name, st.tag.toLowerCase() === t.name.toLowerCase(),
        () => { st.tag = st.tag.toLowerCase() === t.name.toLowerCase() ? '' : t.name; drawChips(); load(); },
        {'data-testid': 'tag-chip', 'data-name': t.name}));
  }

  function card(r){
    return el('button', {class: 'card', type: 'button', 'data-testid': 'recipe-card', 'data-id': r.id,
      onclick: () => go('recipes', r.id)},
      photoEl(thumbUrl(r.image_url), 'rc-card-img'),
      el('div', 'ct',
        el('div', null, r.title),
        el('div', 'sub', [starsText(r.rating), r.total_min ? r.total_min + ' min' : ''].filter(Boolean).join(' · ')),
        el('div', {style: 'display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;align-items:center'},
          coverageBadge(r.have, r.total),
          r.favorite ? el('span', {class: 'badge', title: 'Favorite'}, '♥') : null)));
  }

  function draw(rows){
    Pad.setHeader('Recipes', rows.length, rows.length === 1 ? 'recipe' : 'recipes');
    cards.replaceChildren();
    if (onlyIds){
      cards.append(el('div', 'chips', chip('Showing ' + rows.length + ' new recipe' + (rows.length === 1 ? '' : 's') + ' ×', true,
        () => { onlyIds = null; load(); }, {'data-testid': 'chip-new'})));
    }
    if (!rows.length){
      cards.append(el('div', 'empty', 'No recipes match. Tap + New to add one.'));
      return;
    }
    if (st.group === 'category'){
      const groups = new Map();
      for (const r of rows){
        const k = (r.categories && r.categories[0]) || 'Uncategorized';
        if (!groups.has(k)) groups.set(k, []);
        groups.get(k).push(r);
      }
      for (const [k, list] of [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0])))
        cards.append(el('h3', {style: 'margin:16px 0 8px'}, k), el('div', 'cards', list.map(card)));
    } else {
      cards.append(el('div', 'cards', rows.map(card)));
    }
  }

  async function load(){
    const p = new URLSearchParams();
    if (st.q) p.set('q', st.q);
    if (st.tag) p.set('tag', st.tag);
    if (st.category) p.set('category', st.category);
    if (st.fav) p.set('favorite', '1');
    if (st.can) p.set('can_make', '1');
    if (st.sort) p.set('sort', st.sort);
    let rows;
    try { rows = await Pad.api('GET', '/api/recipes?' + p.toString()); }
    catch(e){ cards.replaceChildren(el('div', 'empty', 'Could not load recipes: ' + e.message)); return; }
    if (onlyIds) rows = rows.filter(r => onlyIds.has(r.id));
    draw(rows);
  }

  search.addEventListener('input', Pad.debounce(() => { st.q = search.value.trim(); load(); }, 250));
  sortSel.addEventListener('change', () => { st.sort = sortSel.value; load(); });
  groupSel.addEventListener('change', () => { st.group = groupSel.value; load(); });
  drawChips();
  await load();
}

/* ------------------------------------------------------------------ new / import */

function newMenu(){
  Pad.modal({title: 'New recipe', body: el('div'),
    actions: [
      {label: 'Import from link', primary: true, onClick: c => { c(); linkImport(); }},
      {label: 'Paste text', onClick: c => { c(); textImport(); }},
      {label: 'Write by hand', onClick: c => { c(); openEdit({title: '', ingredients: [], steps: [], tags: [], categories: [], servings: 4}); }},
      {label: 'Import many', onClick: c => { c(); bulkImport(); }},
      {label: 'Pinterest boards', onClick: c => { c(); boardsModal(); }},
      {label: 'Cancel', ghost: true, onClick: c => c()},
    ]});
}

function spinnerModal(title, msg){
  const status = el('div', 'sub', msg);
  const mo = Pad.modal({title, body: el('div', {style: 'display:flex;gap:12px;align-items:center;min-height:44px'},
    el('span', 'rc-spin'), status)});
  return {close: mo.close, status};
}

function linkImport(prefill, auto){
  const url = el('input', {type: 'url', placeholder: 'https://example.com/recipe', 'aria-label': 'Recipe URL', value: prefill || ''});
  const run = async u => {
    const sp = spinnerModal('Importing', 'Fetching the page…');
    try { const draft = await Pad.api('POST', '/api/recipes/import', {url: u}); sp.close(); openEdit(draft); }
    catch(e){ sp.close(); Pad.toast(e.message, true); }
  };
  if (auto && prefill){ run(prefill); return; }
  Pad.modal({title: 'Import from link',
    body: el('div', null, field('Recipe URL', url),
      el('div', 'hint', 'Works with any recipe page and with Pinterest pins (pinterest.com or pin.it links). The photo is saved locally. You review the draft before it is saved.')),
    actions: [
      {label: 'Fetch', primary: true, onClick: async close => {
        const u = url.value.trim();
        if (!u) throw new Error('Paste a recipe URL');
        close(); run(u);
      }},
      {label: 'Cancel', ghost: true, onClick: close => close()},
    ]});
}

function textImport(){
  const ta = el('textarea', {'aria-label': 'Recipe text', placeholder: 'Paste the recipe text here…'});
  Pad.modal({title: 'Paste text', body: el('div', null, field('Recipe text', ta)),
    actions: [
      {label: 'Read it', primary: true, onClick: async close => {
        if (!ta.value.trim()) throw new Error('Paste some text first');
        close();
        const sp = spinnerModal('Reading', 'Pulling the recipe out of the text…');
        try { const draft = await Pad.api('POST', '/api/recipes/import-text', {text: ta.value}); sp.close(); openEdit(draft); }
        catch(e){ sp.close(); Pad.toast(e.message, true); }
      }},
      {label: 'Cancel', ghost: true, onClick: close => close()},
    ]});
}

/* Followed Pinterest boards: new pins are imported once a day and whenever the Recipes tab is opened. */
async function boardsModal(){
  const list = el('div', 'pad');
  const url = el('input', {type: 'url', placeholder: 'https://www.pinterest.com/name/board/', 'aria-label': 'Pinterest board to follow'});
  const draw = async () => {
    let rows = [];
    try { rows = await Pad.api('GET', '/api/recipes/boards'); } catch(e){ Pad.toast(e.message, true); }
    list.replaceChildren(...(rows.length ? rows.map(b => el('div', 'row',
      el('div', 'grow', el('div', {style: 'font-weight:600'}, b.name),
        el('div', 'sub', b.last_error ? b.last_error : (b.last_sync ? 'Synced ' + b.last_sync + ' · ' + b.total + ' imported' + (b.last_new ? ' (' + b.last_new + ' new)' : '') : 'First import running…'))),
      el('button', {class: 'link', type: 'button', onclick: async () => {
        if (!await Pad.confirm('Stop following ' + b.name + '? Saved recipes stay.')) return;
        try { await Pad.api('DELETE', '/api/recipes/boards/' + b.id); draw(); } catch(e){ Pad.toast(e.message, true); }
      }}, 'Stop'))) : [el('div', 'empty', 'No boards followed yet.')]));
  };
  Pad.modal({title: 'Pinterest boards', body: el('div', null,
      el('div', 'hint', 'Public boards only. New pins that have a recipe are imported automatically once a day and each time you open Recipes.'),
      list, field('Follow a board', url),
      el('button', {class: 'btn green', type: 'button', onclick: async e => {
        const b = e.currentTarget; b.disabled = true;
        try { await Pad.api('POST', '/api/recipes/boards', {url: url.value.trim()}); url.value = ''; Pad.toast('Following. Importing in the background.'); await draw(); }
        catch(err){ Pad.toast(err.message, true); }
        finally { b.disabled = false; }
      }}, 'Follow'),
      el('button', {class: 'btn ghost', type: 'button', style: 'margin-left:8px', onclick: async () => {
        try { await Pad.api('POST', '/api/recipes/boards/sync', {}); Pad.toast('Refreshing…'); setTimeout(draw, 5000); } catch(err){ Pad.toast(err.message, true); }
      }}, 'Refresh now')),
    actions: [{label: 'Close', ghost: true, onClick: c => c()}]});
  draw();
}

/* Quietly refresh followed boards when the tab opens; say so if something new arrived. */
async function syncBoardsOnOpen(){
  try {
    const before = await Pad.api('GET', '/api/recipes/boards');
    if (!before.length) return;
    const r = await Pad.api('POST', '/api/recipes/boards/sync', {if_older_min: 10});
    if (!r.started) return;
    const sum = rows => rows.reduce((n, b) => n + (b.total || 0), 0);
    const was = sum(before);
    for (let i = 0; i < 6; i++){
      await new Promise(res => setTimeout(res, 15000));
      if (!(Pad.current && Pad.current.id === 'recipes')) return;
      const now = sum(await Pad.api('GET', '/api/recipes/boards'));
      if (now > was){ Pad.toast((now - was) + ' new recipe' + (now - was === 1 ? '' : 's') + ' from Pinterest'); if (!location.hash.includes('/')) Pad.refresh(); return; }
    }
  } catch(e){}
}

/* A public Pinterest board: pick pins, import them through the normal job. */
async function pinterestBoard(url){
  const sp = spinnerModal('Pinterest', 'Reading the board…');
  let data;
  try { data = await Pad.api('POST', '/api/recipes/pinterest-board', {url}); }
  catch(e){ sp.close(); Pad.toast(e.message, true); return; }
  sp.close();
  const boxes = [];
  const grid = el('div', {style: 'display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:10px;max-height:55vh;overflow:auto'},
    data.pins.map(p => {
      const cb = el('input', {type: 'checkbox', disabled: p.saved, checked: p.recipe && !p.saved, style: 'width:auto'});
      boxes.push([cb, p]);
      return el('label', {style: 'display:block;font-size:12px;opacity:' + (p.saved ? .5 : 1)},
        el('img', {src: p.thumb, alt: '', loading: 'lazy', style: 'width:100%;aspect-ratio:3/4;object-fit:cover;border-radius:10px;background:var(--tint)'}),
        el('div', {style: 'display:flex;gap:6px;align-items:flex-start;margin-top:4px'}, cb,
          el('span', null, (p.saved ? '✓ ' : '') + (p.title || p.domain || 'Pin'))));
    }));
  Pad.modal({title: 'Pinterest: ' + data.board, body: el('div', null,
      el('div', 'hint', 'Pins with a recipe are pre-ticked. Each is imported from its source site.'), grid),
    actions: [
      {label: 'Import selected', primary: true, onClick: async close => {
        const urls = boxes.filter(([cb]) => cb.checked).map(([, p]) => p.url);
        if (!urls.length) throw new Error('Tick at least one pin');
        const r = await Pad.api('POST', '/api/recipes/import-urls', {urls});
        close(); jobModal(r.job_id);
      }},
      {label: 'Cancel', ghost: true, onClick: close => close()},
    ]});
}

function bulkImport(){
  const catUrl = el('input', {type: 'url', placeholder: 'https://en.wikibooks.org/wiki/Category:Recipes', 'aria-label': 'Category URL'});
  const limit = el('input', {type: 'number', min: '1', max: '100', value: '25', 'aria-label': 'Limit'});
  const urls = el('textarea', {'aria-label': 'Recipe links', placeholder: 'One recipe link per line'});
  const pinBoard = el('input', {type: 'url', placeholder: 'https://www.pinterest.com/name/board/', 'aria-label': 'Pinterest board link'});
  const mo = Pad.modal({title: 'Import many', body: el('div',
    el('h3', null, 'A whole category (MediaWiki)'),
    field('Category URL', catUrl),
    field('At most', limit),
    el('button', {class: 'btn ghost', type: 'button', onclick: async () => {
      if (!catUrl.value.trim()) return Pad.toast('Paste a category URL', true);
      try { const r = await Pad.api('POST', '/api/recipes/import-category', {url: catUrl.value.trim(), limit: Number(limit.value) || 25}); mo.close(); jobModal(r.job_id); }
      catch(e){ Pad.toast(e.message, true); }
    }}, 'Import category'),
    el('h3', null, 'A Pinterest board'),
    field('Board link', pinBoard),
    el('button', {class: 'btn ghost', type: 'button', onclick: () => {
      const u = pinBoard.value.trim();
      if (!u) return Pad.toast('Paste a board link, like pinterest.com/name/recipes', true);
      mo.close(); pinterestBoard(u);
    }}, 'Browse board'),
    el('h3', null, 'Or several links'),
    field('Recipe links', urls),
    el('button', {class: 'btn ghost', type: 'button', onclick: async () => {
      const list = lines(urls.value);
      if (!list.length) return Pad.toast('Paste at least one link', true);
      try { const r = await Pad.api('POST', '/api/recipes/import-urls', {urls: list}); mo.close(); jobModal(r.job_id); }
      catch(e){ Pad.toast(e.message, true); }
    }}, 'Import links'))});
}

function jobModal(jobId){
  let stopped = false, timer = null;
  const fill = el('div', {style: 'width:0%'});
  const line = el('div', 'sub', 'Starting…');
  const errs = el('div', 'msg');
  const mo = Pad.modal({title: 'Importing…', body: el('div', null, el('div', 'rc-progress', fill), line, errs),
    actions: [{label: 'Hide', ghost: true, onClick: close => { stopped = true; if (timer) clearTimeout(timer); close(); }}]});
  async function tick(){
    if (stopped) return;
    let j;
    try { j = await Pad.api('GET', '/api/recipes/import-jobs/' + encodeURIComponent(jobId)); }
    catch(e){ line.textContent = 'Could not read the job: ' + e.message; return; }
    fill.style.width = (j.total ? Math.round(100 * j.done / j.total) : 0) + '%';
    line.textContent = j.done + ' / ' + j.total + ' done · ' + (j.saved || []).length + ' saved';
    errs.replaceChildren(...(j.errors || []).map(e => el('div', null, (e.url || '') + ': ' + e.error)));
    if (j.state === 'running'){ timer = setTimeout(tick, 900); return; }
    if (j.state === 'error'){ line.textContent = 'The import failed.'; return; }
    const saved = j.saved || [];
    mo.close();
    Pad.toast(j.total + ' checked, ' + saved.length + ' saved');
    if (saved.length) pending.ids = saved;
    refreshCurrent();
    if (!saved.length) return;
    if (!(Pad.current && Pad.current.id === 'recipes')) Pad.open('recipes');
  }
  tick();
}

/* ------------------------------------------------------------------ edit */

function openEdit(r){
  const base = Object.assign({}, r || {});
  const isNew = !base.id;
  const title = el('input', {value: base.title || '', 'aria-label': 'Title'});
  const servings = el('input', {type: 'number', min: '0', step: 'any', value: base.servings == null ? '' : base.servings, 'aria-label': 'Servings'});
  const prep = el('input', {type: 'number', min: '0', value: base.prep_min == null ? '' : base.prep_min, 'aria-label': 'Prep minutes'});
  const cook = el('input', {type: 'number', min: '0', value: base.cook_min == null ? '' : base.cook_min, 'aria-label': 'Cook minutes'});
  const image = el('input', {type: 'url', value: base.image_url || '', 'aria-label': 'Image URL', placeholder: 'https://… or leave blank'});
  const tags = el('input', {value: (base.tags || []).join(', '), 'aria-label': 'Tags', placeholder: 'dinner, quick'});
  const notes = el('textarea', {'aria-label': 'Notes'}, base.notes || '');
  const ing = el('textarea', {'aria-label': 'Ingredients', placeholder: 'One ingredient per line, e.g. 2 cups flour'},
    (base.ingredients || []).map(i => i.raw || ingLine(i, 1)).join('\n'));
  const steps = el('textarea', {'aria-label': 'Steps', placeholder: 'One step per line'},
    (base.steps || []).join('\n'));

  let cats = (base.categories || []).slice();
  const catsBox = el('div', 'chips');
  const catInput = el('input', {'aria-label': 'Add category', placeholder: 'Add a category and press Enter'});
  const drawCats = () => catsBox.replaceChildren(...cats.map(c =>
    el('button', {class: 'chip on', type: 'button', 'aria-label': 'Remove category ' + c,
      onclick: () => { cats = cats.filter(x => x !== c); drawCats(); }}, c + ' ×')));
  drawCats();
  catInput.addEventListener('keydown', e => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    const v = catInput.value.trim();
    if (v && !cats.includes(v)){ cats.push(v); drawCats(); }
    catInput.value = '';
  });

  const warnBox = (base.warnings || []).length
    ? el('div', 'msg', 'Import warnings: ' + base.warnings.join(' · ')) : null;
  const photoBox = base.image_url
    ? el('div', null, photoEl(base.image_url, 'rc-draft-photo'), el('div', 'sub', 'Photo already saved locally')) : null;
  const ufBox = el('div');

  const mo = Pad.modal({title: isNew ? 'New recipe' : 'Edit recipe',
    body: el('div', null, photoBox, warnBox,
      field('Title', title),
      el('div', 'grid2', field('Servings', servings), field('Image URL', image)),
      el('div', 'grid2', field('Prep minutes', prep), field('Cook minutes', cook)),
      field('Tags (comma separated)', tags),
      el('h3', null, 'Categories'), catsBox, catInput,
      field('Ingredients (one per line)', ing),
      field('Steps (one per line or blank line between)', steps),
      field('Notes', notes), ufBox),
    actions: [
      {label: 'Save', primary: true, onClick: async close => {
        if (!title.value.trim()) throw new Error('Title is required');
        const out = Object.assign({}, base);
        delete out.warnings; delete out.method; delete out.photo;
        out.title = title.value.trim();
        if (servings.value !== '') out.servings = Number(servings.value);
        out.prep_min = prep.value === '' ? null : Number(prep.value);
        out.cook_min = cook.value === '' ? null : Number(cook.value);
        out.image_url = image.value.trim();
        out.tags = splitList(tags.value);
        out.categories = cats;
        out.ingredients = lines(ing.value);
        out.steps = parseSteps(steps.value);
        out.notes = notes.value;
        const saved = isNew ? await Pad.api('POST', '/api/recipes', out) : await Pad.api('PUT', '/api/recipes/' + base.id, out);
        close();
        Pad.toast('Recipe saved');
        go('recipes', saved.id);
      }},
      {label: 'Cancel', ghost: true, onClick: close => close()},
    ]});
  if (!isNew && Pad.userfields) Pad.userfields.attach('recipe', base.id, ufBox);
  return mo;
}

/* ------------------------------------------------------------------ detail */

async function detailView(box, id){
  let r;
  try { r = await Pad.api('GET', '/api/recipes/' + encodeURIComponent(id)); }
  catch(e){
    box.append(el('button', {class: 'link', type: 'button', onclick: () => go('recipes')}, '← Recipes'),
      el('p', 'msg', 'Could not open that recipe: ' + e.message));
    return;
  }
  Pad.setHeader(r.title || 'Recipe', null, '');

  const baseServings = Number(r.servings) || 4;
  let scale = 1, servings = baseServings;
  let lastCheck = null;
  let cookCleanup = null;

  const ingBox = el('div', {class: 'pad', 'data-testid': 'ingredients'});
  const makes = el('span', {class: 'sub', 'data-testid': 'makes', role: 'status'});
  const drawMakes = () => { makes.textContent = 'makes ' + Pad.fmtQty(servings) + ' serving' + (servings === 1 ? '' : 's'); };
  drawMakes();
  const scaleEl = scaleSelect(scale, 'Amount to cook', () => setScale(Number(scaleEl.value)));

  const star = starRow(r.rating, rate);
  const favBtn = el('button', {class: 'chip', type: 'button', 'data-testid': 'favorite',
    onclick: fav});
  const drawFav = () => {
    favBtn.textContent = (r.favorite ? '♥' : '♡') + ' Favorite';
    favBtn.setAttribute('aria-pressed', r.favorite ? 'true' : 'false');
    favBtn.classList.toggle('on', !!r.favorite);
  };
  drawFav();

  const chips = el('div', 'chips');
  for (const c of r.categories || [])
    chips.append(chip(c, false, () => { pending.category = c; go('recipes'); }, {'data-testid': 'detail-category'}));
  for (const t of r.tags || [])
    chips.append(chip('#' + t, false, () => { pending.tag = t; go('recipes'); }, {'data-testid': 'detail-tag'}));

  const meta = el('div', 'chips',
    r.author ? el('span', 'badge', r.author) : null,
    r.cuisine ? el('span', 'badge', r.cuisine) : null,
    ...(r.diet || []).map(d => el('span', 'badge', d)),
    r.yield_text ? el('span', 'badge', r.yield_text) : null);

  const times = el('div', 'sub', [
    r.prep_min != null ? 'Prep ' + r.prep_min + ' min' : '',
    r.cook_min != null ? 'Cook ' + r.cook_min + ' min' : '',
    r.total_min != null ? 'Total ' + r.total_min + ' min' : ''].filter(Boolean).join(' · '));

  const src = safeUrl(r.source_url);
  const source = src ? el('a', {class: 'sub', href: src, target: '_blank', rel: 'noopener noreferrer',
    style: 'display:inline-block'}, 'from ' + (r.source_name || host(src))) : null;

  const steps = el('ol', {class: 'rc-steps'}, (r.steps || []).map(s => el('li', null, el('div', null, s))));

  const nutKeys = Object.keys(r.nutrition || {});
  const nutrition = nutKeys.length ? el('div', null,
    el('h2', null, 'Nutrition'),
    el('div', 'pad', nutKeys.map(k => el('div', 'row', el('div', 'grow', k),
      el('span', 'sub', typeof r.nutrition[k] === 'object' ? JSON.stringify(r.nutrition[k]) : String(r.nutrition[k])))))) : null;

  const ufBox = el('div');

  function markFor(c){
    if (c.status === 'have') return el('span', {class: 'rc-have', title: 'In stock'}, '✓');
    if (c.status === 'partial') return el('span', {class: 'rc-part', title: 'Partially in stock'}, '◐');
    if (c.status === 'unknown_unit') return el('span', {class: 'rc-part', title: 'In stock but in another unit'}, '◐');
    return el('span', {class: 'rc-need', title: 'Not in stock'}, '✗');
  }

  function drawIngredients(){
    ingBox.replaceChildren();
    (r.ingredients || []).forEach((i, idx) => {
      const c = lastCheck && lastCheck.ingredients[idx];
      ingBox.append(el('div', {class: 'rc-ing', 'data-testid': 'ing-row'},
        c ? markFor(c) : el('span', 'rc-need', '·'),
        el('div', 'grow',
          el('div', null, ingLine(i, scale)),
          c && c.status !== 'have' && c.missing_qty != null
            ? el('div', 'sub', 'need ' + Pad.fmtQty(c.missing_qty) + ' ' + (i.unit || 'more')) : null)));
    });
    if (!(r.ingredients || []).length) ingBox.append(el('div', 'empty', 'No ingredients listed.'));
  }

  async function refreshCheck(){
    const asked = servings;
    let chk = null;
    try { chk = await Pad.api('GET', '/api/recipes/' + r.id + '/check?servings=' + asked); } catch(e){}
    if (asked !== servings) return;   // the amount changed meanwhile; that change's own check draws
    lastCheck = chk;
    drawIngredients();
  }

  function setScale(n){
    scale = n;
    servings = baseServings * n;
    drawMakes();
    lastCheck = null;   // the old marks belong to the old amount
    drawIngredients();
    refreshCheck();
  }

  async function rate(n){
    try { const u = await Pad.api('POST', '/api/recipes/' + r.id + '/rate', {rating: n}); r.rating = u.rating; star.draw(u.rating); Pad.toast('Rated ' + n + ' star' + (n === 1 ? '' : 's')); }
    catch(e){ Pad.toast(e.message, true); }
  }

  async function fav(){
    try { const u = await Pad.api('POST', '/api/recipes/' + r.id + '/favorite', {favorite: !r.favorite}); r.favorite = u.favorite; drawFav(); }
    catch(e){ Pad.toast(e.message, true); }
  }

  async function shop(){
    const res = await Pad.api('POST', '/api/recipes/' + r.id + '/shop', {servings, only_missing: true});
    const n = (res.added || []).length;
    Pad.toast(n ? n + ' item' + (n === 1 ? '' : 's') + ' added to shopping' : 'Nothing missing - all in stock or already on the list');
  }

  async function cookConfirm(){
    let chk = null;
    try { chk = await Pad.api('GET', '/api/recipes/' + r.id + '/check?servings=' + servings); } catch(e){}
    const rows = (chk ? chk.ingredients : (r.ingredients || []).map(i => ({name: i.name, status: 'missing'}))).map(c => {
      const ok = c.status === 'have' || c.status === 'partial';
      return el('div', 'row',
        el('span', {class: ok ? 'rc-have' : 'rc-need'}, ok ? '✓' : '✗'),
        el('div', 'grow', c.name),
        el('span', 'sub', ok ? 'from the pantry' : 'not in stock'));
    });
    Pad.modal({title: 'Cook ' + r.title,
      body: el('div', null, el('div', 'sub', 'These ingredients will be used from the pantry:'), el('div', 'pad', rows)),
      actions: [
        {label: 'Cook it', primary: true, onClick: async close => {
          const res = await Pad.api('POST', '/api/recipes/' + r.id + '/cook', {servings});
          close();
          const used = res.used || [], short = res.short || [];
          Pad.toast('Used ' + used.length + ' ingredient' + (used.length === 1 ? '' : 's') +
            (short.length ? ' · missing ' + short.join(', ') : ''));
          refreshCheck();
        }},
        {label: 'Cancel', ghost: true, onClick: close => close()},
      ]});
  }

  function addToMenu(){
    const date = el('input', {type: 'date', value: Pad.today(), 'aria-label': 'Menu date'});
    const slot = el('select', {'aria-label': 'Menu slot'}, SLOTS.map(s => el('option', {value: s}, s[0].toUpperCase() + s.slice(1))));
    slot.value = 'dinner';
    const amount = scaleSelect(scale, 'Menu amount');
    amount.style.width = '100%';
    Pad.modal({title: 'Add to menu', body: el('div', null, field('Date', date), el('div', 'grid2', field('Slot', slot), field('Amount', amount))),
      actions: [
        {label: 'Add', primary: true, onClick: async close => {
          await Pad.api('POST', '/api/plan', {date: date.value || Pad.today(), slot: slot.value, recipe_id: r.id, servings: baseServings * Number(amount.value)});
          close();
          Pad.toast('Added to the menu');
        }},
        {label: 'Cancel', ghost: true, onClick: close => close()},
      ]});
  }

  async function del(){
    if (!(await Pad.confirm('Delete "' + r.title + '"?', 'Delete'))) return;
    await Pad.api('DELETE', '/api/recipes/' + r.id);
    Pad.toast('Recipe deleted');
    go('recipes');
  }

  async function reimport(){
    await Pad.api('POST', '/api/recipes/' + r.id + '/reimport');
    Pad.toast('Refreshed from the source');
    refreshCurrent();
  }

  function changePhoto(){
    const file = el('input', {type: 'file', accept: 'image/*', 'aria-label': 'Photo file'});
    const url = el('input', {type: 'url', placeholder: 'https://…', 'aria-label': 'Photo URL'});
    const cands = el('div', 'cards');
    Pad.modal({title: 'Change photo',
      body: el('div', null, field('Upload or take a photo', file), field('Or an image URL', url),
        el('h3', null, 'Pick a candidate'), cands),
      actions: [
        {label: 'Save photo', primary: true, onClick: async close => {
          if (file.files && file.files[0]){
            const data = await fileBase64(file.files[0]);
            await Pad.api('POST', '/api/recipes/' + r.id + '/photo', {data_base64: data});
          } else if (url.value.trim()){
            await Pad.api('POST', '/api/recipes/' + r.id + '/photo', {url: url.value.trim()});
          } else throw new Error('Pick a file, paste a URL or tap a candidate');
          close();
          Pad.toast('Photo updated');
          refreshCurrent();
        }},
        {label: 'Cancel', ghost: true, onClick: close => close()},
      ]});
    (async () => {
      try {
        const rows = await Pad.api('GET', '/api/recipes/' + r.id + '/photo-candidates');
        cands.replaceChildren(...(rows || []).map(c => el('button', {class: 'card', type: 'button',
          title: c.credit || c.source,
          onclick: async () => {
            try { await Pad.api('POST', '/api/recipes/' + r.id + '/photo', {url: c.url}); Pad.toast('Photo updated'); document.querySelectorAll('.modal-back').forEach(m => m.remove()); refreshCurrent(); }
            catch(e){ Pad.toast(e.message, true); }
          }},
          photoEl(c.thumb || c.url, 'rc-card-img'),
          el('div', 'ct', el('div', 'sub', c.source + (c.credit ? ' · ' + c.credit : ''))))));
        if (!rows || !rows.length) cands.append(el('div', 'empty', 'No candidates found.'));
      } catch(e){ cands.replaceChildren(el('div', 'sub', 'Could not look for photos: ' + e.message)); }
    })();
  }

  const actions = el('div', 'actions',
    action('Add missing to shopping', shop, 'action-shop', 'green'),
    action('Cook this', cookConfirm, 'action-cook'),
    action('Cook mode', () => { if (cookCleanup) cookCleanup(); cookCleanup = cookMode(r, scale); }, 'action-cookmode', 'green'),
    action('Add to menu', addToMenu, 'action-menu', 'ghost'),
    action('Edit', () => openEdit(r), 'action-edit', 'ghost'),
    action('Print', () => window.print(), 'action-print', 'ghost'),
    action('Delete', del, 'action-delete', 'ghost'));

  const photoActions = el('div', 'actions',
    el('button', {class: 'btn small ghost', type: 'button', 'data-testid': 'action-photo', onclick: changePhoto}, 'Change photo'),
    src ? el('button', {class: 'btn small ghost', type: 'button', 'data-testid': 'action-reimport', onclick: reimport}, 'Refresh from source') : null);

  box.append(...[
    el('button', {class: 'link', type: 'button', onclick: () => go('recipes')}, '← Recipes'),
    photoEl(r.image_url, 'rc-detail-photo', r.title),
    r.image_credit ? el('div', 'sub', 'Photo: ' + r.image_credit) : null,
    el('h2', {style: 'margin-top:12px'}, r.title || 'Recipe'),
    meta, chips,
    el('div', {style: 'display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:8px 0'}, star.node, favBtn),
    times, source,
    el('h2', null, 'Ingredients'),
    el('div', {style: 'display:flex;align-items:center;gap:12px;margin-bottom:8px'}, el('span', 'sub', 'Amount'), scaleEl, makes),
    ingBox,
    el('h2', null, 'Steps'), (r.steps || []).length ? steps : el('div', 'sub', 'No steps yet.'),
    r.notes ? el('div', null, el('h2', null, 'Notes'), el('p', null, r.notes)) : null,
    nutrition, actions, photoActions, ufBox,
  ].filter(Boolean));

  drawIngredients();
  await refreshCheck();
  if (Pad.userfields){ try { await Pad.userfields.attach('recipe', r.id, ufBox); } catch(e){} }

  return () => { if (cookCleanup){ try { cookCleanup(); } catch(e){} cookCleanup = null; } };
}

/* ------------------------------------------------------------------ cook mode */

function cookMode(r, factor){
  const stepList = (r.steps && r.steps.length) ? r.steps : ['No steps written for this recipe yet.'];
  let idx = 0, wake = null, closed = false;
  const timers = [];

  const stepBox = el('div', {class: 'rc-step', 'data-testid': 'cook-step'});
  const timerBox = el('div', 'chips', {style: 'justify-content:center'});
  const counter = el('div', 'sub');
  const prev = el('button', {class: 'btn ghost', type: 'button', 'data-testid': 'cook-prev', onclick: () => { if (idx > 0){ idx--; draw(); } }}, '← Back');
  const next = el('button', {class: 'btn green', type: 'button', 'data-testid': 'cook-next', onclick: () => { if (idx < stepList.length - 1){ idx++; draw(); } }}, 'Next →');
  const drawer = el('div', {hidden: true, style: 'max-height:35vh;overflow:auto;border-top:1px solid var(--rule);padding-top:8px'},
    (r.ingredients || []).map(i => el('div', {class: 'row', style: 'min-height:40px;padding:6px 0'},
      el('div', 'grow', ingLine(i, factor)))));
  const drawerBtn = el('button', {class: 'btn ghost', type: 'button', 'data-testid': 'cook-ingredients',
    onclick: () => { drawer.hidden = !drawer.hidden; }}, 'Ingredients');

  function beep(){
    try { if (navigator.vibrate) navigator.vibrate([200, 100, 200]); } catch(e){}
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      const ac = new AC();
      const o = ac.createOscillator(), g = ac.createGain();
      o.frequency.value = 880;
      g.gain.value = .08;
      o.connect(g); g.connect(ac.destination);
      o.start(); o.stop(ac.currentTime + .4);
    } catch(e){}
  }

  function addTimer(label, seconds){
    let left = seconds, int = null;
    const b = el('button', {class: 'chip', type: 'button', 'data-testid': 'cook-timer'}, '⏱ ' + label);
    b.addEventListener('click', () => {
      if (int) return;
      b.classList.add('on');
      const tick = () => {
        left -= 1;
        const m = Math.floor(Math.max(0, left) / 60), s = Math.max(0, left) % 60;
        b.textContent = '⏱ ' + m + ':' + String(s).padStart(2, '0');
        if (left <= 0){ clearInterval(int); int = null; b.textContent = '⏱ done'; b.classList.remove('on'); beep(); }
      };
      int = setInterval(tick, 1000);
      timers.push(int);
    });
    timerBox.append(b);
  }

  function draw(){
    const text = stepList[idx];
    stepBox.textContent = text;
    counter.textContent = 'Step ' + (idx + 1) + ' of ' + stepList.length;
    timerBox.replaceChildren();
    const re = /(\d+(?:[.,]\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b/gi;
    const seen = new Set();
    let m;
    while ((m = re.exec(text))){
      const n = parseFloat(m[1].replace(',', '.'));
      const mins = /^h/i.test(m[2]) ? Math.round(n * 60) : Math.round(n);
      if (!mins || seen.has(mins)) continue;
      seen.add(mins);
      addTimer(mins + ' min', mins * 60);
    }
    prev.disabled = idx === 0;
    next.disabled = idx === stepList.length - 1;
  }

  const overlay = el('div', {class: 'rc-cook', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Cook mode'},
    el('div', {style: 'display:flex;align-items:center;gap:8px'},
      el('button', {class: 'link', type: 'button', 'aria-label': 'Close cook mode', 'data-testid': 'cook-close', onclick: () => cleanup()}, '✕'),
      el('div', {style: 'flex:1;font-weight:600'}, r.title || 'Cook'),
      counter),
    stepBox, timerBox,
    el('div', {class: 'rc-cook-bar'}, prev, next),
    el('div', {class: 'rc-cook-bar'}, drawerBtn),
    drawer);

  function cleanup(){
    if (closed) return;
    closed = true;
    for (const t of timers) clearInterval(t);
    overlay.remove();
    document.body.style.overflow = '';
    if (wake){ try { wake.release(); } catch(e){} wake = null; }
  }

  document.body.append(overlay);
  document.body.style.overflow = 'hidden';
  draw();
  (async () => {
    try { if ('wakeLock' in navigator && document.visibilityState === 'visible') wake = await navigator.wakeLock.request('screen'); }
    catch(e){}
  })();
  return cleanup;
}

/* ------------------------------------------------------------------ routes */

async function render(box, ctx){
  const param = ctx && ctx.param;
  if (param) return detailView(box, param);
  syncBoardsOnOpen();
  return listView(box);
}

Pad.registerTab({id: 'recipes', title: 'Recipes', icon: '📖', order: 40, render});

/* Android share sheet: sharing a pin (or any recipe link) to the installed app opens "/?url=..." (manifest share_target). */
(function(){
  const q = new URLSearchParams(location.search);
  const text = [q.get('url'), q.get('text'), q.get('title')].filter(Boolean).join(' ');
  const m = text.match(/https?:\/\/[^\s]+/);
  if (!m) return;
  history.replaceState(null, '', '/#recipes');
  Pad.gates.push(async () => { setTimeout(() => linkImport(m[0], true), 400); });
})();
})();
