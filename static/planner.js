/* Menu tab: the 7-day meal plan on a Sunday-start week. Backend contract: API.md "Meal plan" (app/planner.py).
   Dinners are the main slot (the backend mirrors them to the menu list); every day can hold several meals. */
(function(){
const Pad = window.Pad;
const el = Pad.el;
const SLOTS = ['breakfast', 'lunch', 'dinner', 'snack'];
const SLOT_LABEL = {breakfast: 'Breakfast', lunch: 'Lunch', dinner: 'Dinner', snack: 'Snack'};
const slotLabel = s => SLOT_LABEL[s] || s;

const weekStartOf = iso => Pad.addDays(iso, -new Date(iso + 'T12:00:00').getDay());
const rangeLabel = start => Pad.fmtDate(start, {month: 'short', day: 'numeric'}) + ' – ' + Pad.fmtDate(Pad.addDays(start, 6), {month: 'short', day: 'numeric'});

function thumb(url, px){
  return url ? el('img', {src: url, alt: '', style: 'width:' + px + 'px;height:' + px + 'px;border-radius:8px;object-fit:cover;flex:none;background:var(--tint)'}) : null;
}

const rowStyle = 'width:100%;background:none;border:0;border-bottom:1px solid var(--rule);font:inherit;color:inherit;text-align:left;cursor:pointer';

/* Recipe search list shared by the add and swap modals. onPick(recipe) runs on tap. */
function recipeSearch(onPick){
  const search = el('input', {type: 'search', placeholder: 'Search recipes', 'aria-label': 'Search recipes', 'data-testid': 'recipe-search'});
  const list = el('div', {'data-testid': 'recipe-list'});
  const draw = rows => {
    list.replaceChildren();
    if (!rows.length){ list.append(el('div', 'empty', 'No recipes match.')); return; }
    for (const r of rows){
      const sub = [r.total_min ? r.total_min + ' min' : '', r.total ? r.have + '/' + r.total + ' ingredients' : ''].filter(Boolean).join(' · ');
      list.append(el('button', {type: 'button', class: 'row', 'data-testid': 'recipe-option', 'data-id': r.id, style: rowStyle,
        onclick: () => onPick(r)},
        thumb(r.image_url, 40),
        el('div', 'grow', el('div', null, r.title), sub ? el('div', 'sub', sub) : null)));
    }
  };
  const load = async () => {
    try { draw(await Pad.api('GET', '/api/recipes?q=' + encodeURIComponent(search.value.trim()))); }
    catch(e){ list.replaceChildren(el('div', 'empty', 'Recipes unavailable: ' + e.message)); }
  };
  search.addEventListener('input', Pad.debounce(load, 250));
  load();
  return el('div', null, search, list);
}

/* Add one meal to a day. after() refreshes the week (skipped when the edit was queued offline). */
function openAdd(date, slotDefault, after){
  let picked = null;
  const title = el('input', {type: 'text', placeholder: 'Meal name (or pick a recipe below)', 'data-testid': 'meal-title'});
  const slot = el('select', {'data-testid': 'meal-slot'}, SLOTS.map(s => el('option', {value: s}, slotLabel(s))));
  slot.value = slotDefault || 'dinner';
  const servings = el('input', {type: 'number', min: '0', step: '1', inputmode: 'decimal', placeholder: '4', 'data-testid': 'meal-servings'});
  const pickedChip = el('div', 'sub');
  const search = recipeSearch(r => { picked = r; pickedChip.textContent = 'Recipe: ' + r.title; title.value = ''; });
  title.addEventListener('input', () => { if (title.value.trim()){ picked = null; pickedChip.textContent = ''; } });
  const body = el('div', null,
    el('label', 'field', 'Meal', title),
    el('div', 'grid2', el('label', 'field', 'Slot', slot), el('label', 'field', 'Servings', servings)),
    el('h3', null, 'Or pick a recipe'), pickedChip, search);
  Pad.modal({title: 'Add meal · ' + Pad.fmtDate(date), body, actions: [
    {label: 'Save', primary: true, onClick: async close => {
      const t = title.value.trim();
      if (!t && !picked) throw new Error('Type a meal name or pick a recipe');
      const b = {date, slot: slot.value};
      if (picked) b.recipe_id = picked.id;
      if (t) b.title = t;
      const sv = servings.value.trim();
      if (sv) b.servings = Number(sv);
      const r = await Pad.api('POST', '/api/plan', b, {queue: true});
      close();
      if (r && r.queued) Pad.toast('Saved offline, will sync');
      else { Pad.toast('Planned for ' + Pad.fmtDate(date)); if (after) await after(); }
    }},
    {label: 'Cancel', ghost: true, onClick: close => close()}]});
}

function openEdit(m, after){
  const title = el('input', {type: 'text', value: m.title || '', 'data-testid': 'edit-title'});
  const slot = el('select', {'data-testid': 'edit-slot'}, SLOTS.map(s => el('option', {value: s}, slotLabel(s))));
  slot.value = m.slot;
  const servings = el('input', {type: 'number', min: '0', step: '1', inputmode: 'decimal', value: m.servings == null ? '' : m.servings, 'data-testid': 'edit-servings'});
  const note = el('textarea', {'data-testid': 'edit-note', placeholder: 'Note'}, m.note || '');
  const body = el('div', null,
    el('label', 'field', 'Title', title),
    el('div', 'grid2', el('label', 'field', 'Slot', slot), el('label', 'field', 'Servings', servings)),
    el('label', 'field', 'Note', note));
  Pad.modal({title: 'Edit meal', body, actions: [
    {label: 'Save', primary: true, onClick: async close => {
      const t = title.value.trim();
      if (!t) throw new Error('Title is required');
      const sv = servings.value.trim();
      const r = await Pad.api('PUT', '/api/plan/' + m.id, {title: t, slot: slot.value, servings: sv ? Number(sv) : null, note: note.value}, {queue: true});
      close();
      if (r && r.queued) Pad.toast('Saved offline, will sync');
      else { Pad.toast('Meal saved'); if (after) await after(); }
    }},
    {label: 'Cancel', ghost: true, onClick: close => close()}]});
}

function openSwap(m, after){
  let mo;
  const search = recipeSearch(async r => {
    try {
      const res = await Pad.api('PUT', '/api/plan/' + m.id, {recipe_id: r.id, title: ''}, {queue: true});
      mo.close();
      if (res && res.queued) Pad.toast('Saved offline, will sync');
      else { Pad.toast('Swapped to ' + r.title); if (after) await after(); }
    } catch(e){ Pad.toast(e.message, true); }
  });
  mo = Pad.modal({title: 'Swap recipe', body: search});
}

async function deleteMeal(m, after){
  if (!(await Pad.confirm('Delete "' + (m.title || 'this meal') + '"?', 'Delete'))) return;
  try {
    const r = await Pad.api('DELETE', '/api/plan/' + m.id, undefined, {queue: true});
    if (r && r.queued) Pad.toast('Saved offline, will sync');
    else { Pad.toast('Meal deleted'); if (after) await after(); }
  } catch(e){ Pad.toast(e.message, true); }
}

/* Tap-a-meal sheet: cook, edit, swap recipe or delete. */
function openSheet(m, after){
  let mo;
  const info = el('div', {style: 'margin-bottom:8px'},
    el('div', 'sub', Pad.fmtDate(m.date, {weekday: 'long', month: 'short', day: 'numeric'}) + ' · ' + slotLabel(m.slot)),
    m.recipe ? el('div', {style: 'display:flex;align-items:center;gap:10px;margin-top:6px'},
      thumb(m.recipe.image_url, 56),
      el('div', null, el('b', null, m.recipe.title), m.recipe.total_min ? el('div', 'sub', m.recipe.total_min + ' min') : null)) : null,
    m.servings != null && m.servings !== '' ? el('div', 'sub', Pad.fmtQty(m.servings) + ' servings') : null,
    m.note ? el('div', 'sub', m.note) : null);
  const btn = (label, cls, fn, tid) => el('button', {class: 'btn ' + cls, type: 'button', 'data-testid': tid, style: 'width:100%;margin:6px 0', onclick: fn}, label);
  const body = el('div', info,
    m.done ? el('button', {class: 'btn green', type: 'button', style: 'width:100%;margin:6px 0', disabled: true}, 'Cooked') :
      btn('Mark cooked', 'green', cook, 'sheet-cooked'),
    btn('Edit', 'ghost', () => { mo.close(); openEdit(m, after); }, 'sheet-edit'),
    btn('Swap recipe', 'ghost', () => { mo.close(); openSwap(m, after); }, 'sheet-swap'),
    btn('Delete', '', () => { mo.close(); deleteMeal(m, after); }, 'sheet-delete'));
  mo = Pad.modal({title: m.title || 'Meal', body});

  async function cook(){
    try {
      const res = await Pad.api('POST', '/api/plan/' + m.id + '/done', undefined, {queue: true});
      mo.close();
      if (res && res.queued) { Pad.toast('Saved offline, will sync'); return; }
      const used = res.used || [], short = res.short || [];
      let msg = used.length ? 'Used ' + used.join(', ') : 'Marked cooked';
      if (short.length) msg += ' · missing ' + short.join(', ');
      Pad.toast(msg);
      if (after) await after();
    } catch(e){ Pad.toast(e.message, true); }
  }
}

async function render(box){
  const today = Pad.today();
  let start = weekStartOf(today);
  let selected = today;
  let plan = null;
  let suggestOpen = false;

  const shopBtn = el('button', {class: 'btn', type: 'button', 'data-testid': 'plan-shop', onclick: () => shopWeek()}, 'Shop for this week');
  const copyBtn = el('button', {class: 'btn ghost', type: 'button', 'data-testid': 'plan-copy', onclick: () => copyLast()}, 'Copy last week');
  const suggestBtn = el('button', {class: 'btn ghost', type: 'button', 'data-testid': 'plan-suggest', onclick: () => showSuggest()}, 'Suggest');
  const weekBar = el('div');
  const daysBox = el('div', 'weekgrid');
  const suggestBox = el('div');
  box.append(el('div', 'actions', shopBtn, copyBtn, suggestBtn), weekBar, daysBox, suggestBox);

  function drawWeekBar(){
    const row = el('div', {style: 'display:flex;align-items:center;gap:8px;margin:4px 0 12px'},
      el('button', {class: 'btn small ghost', type: 'button', 'aria-label': 'Previous week', 'data-testid': 'plan-prev', onclick: () => move(-7)}, '‹'),
      el('div', {'data-testid': 'plan-range', style: 'flex:1;text-align:center;font-weight:600'}, rangeLabel(start)),
      el('button', {class: 'btn small ghost', type: 'button', 'aria-label': 'Next week', 'data-testid': 'plan-next', onclick: () => move(7)}, '›'));
    const kids = [row];
    if (start !== weekStartOf(today)) kids.push(el('button', {class: 'link', type: 'button', 'data-testid': 'plan-this-week',
      style: 'display:block;margin:0 auto 10px', onclick: () => { start = weekStartOf(today); selected = today; load(); }}, 'This week'));
    weekBar.replaceChildren(...kids);
  }

  function move(days){
    start = Pad.addDays(start, days);
    selected = start === weekStartOf(today) ? today : start;
    load();
  }

  function drawDays(){
    daysBox.replaceChildren();
    if (!plan){ daysBox.append(el('div', 'empty', 'Loading…')); return; }
    const dinners = plan.days.reduce((n, d) => n + d.meals.filter(m => m.slot === 'dinner').length, 0);
    Pad.setHeader('Menu', dinners, dinners === 1 ? 'dinner planned' : 'dinners planned');
    for (const day of plan.days) daysBox.append(dayBlock(day));
  }

  function mealRow(m){
    const title = m.title || (m.recipe && m.recipe.title) || 'Meal';
    const sub = [slotLabel(m.slot), m.servings != null && m.servings !== '' ? Pad.fmtQty(m.servings) + ' servings' : ''].filter(Boolean).join(' · ');
    const tick = el('span', {class: 'tick', 'aria-hidden': 'true'});
    tick.innerHTML = Pad.check;  // constant SVG from core.js, never user text
    return el('button', {class: 'row' + (m.done ? ' done' : ''), type: 'button', 'data-testid': 'plan-meal', 'data-id': m.id, 'data-date': m.date,
      style: rowStyle, onclick: () => openSheet(m, load)},
      m.recipe ? thumb(m.recipe.image_url, 40) : null,
      el('div', 'grow', el('div', 'txt', title), el('div', 'sub', sub)),
      tick);
  }

  function dayBlock(day){
    const isToday = day.date === today, isSel = day.date === selected;
    const pick = () => { selected = day.date; drawDays(); if (suggestOpen) showSuggest(); };
    const head = el('div', {class: 'row' + (isToday ? ' today' : ''), 'data-testid': 'plan-day', 'data-date': day.date,
      role: 'button', tabindex: '0',
      style: 'cursor:pointer' + (isSel ? ';box-shadow:inset 3px 0 0 var(--green)' : ''),
      onclick: pick,
      onkeydown: e => { if (e.target !== e.currentTarget) return; if (e.key === 'Enter' || e.key === ' '){ e.preventDefault(); pick(); } }},
      el('div', 'grow', el('b', null, Pad.fmtDate(day.date, {weekday: 'short'})), ' ', el('span', 'sub', Pad.fmtDate(day.date, {month: 'short', day: 'numeric'}))),
      isToday ? el('span', 'badge', 'Today') : null,
      el('button', {class: 'btn green', type: 'button', 'data-testid': 'plan-add', 'aria-label': 'Add a meal on ' + day.date,
        style: 'min-width:44px;padding:0 12px', onclick: e => { e.stopPropagation(); openAdd(day.date, 'dinner', load); }}, '+'));
    const pad = el('div', {class: 'pad', style: 'margin-bottom:12px'}, head);
    for (const m of day.meals) pad.append(mealRow(m));
    if (!day.meals.some(m => m.slot === 'dinner')){
      pad.append(el('button', {class: 'row', type: 'button', 'data-testid': 'plan-empty-dinner', 'data-date': day.date,
        style: rowStyle + ';color:var(--soft)', onclick: () => openAdd(day.date, 'dinner', load)},
        el('div', 'grow', 'Tap to add dinner'),
        el('span', {style: 'font-size:22px;line-height:1;color:var(--green)'}, '+')));
    }
    return pad;
  }

  async function load(){
    try { plan = await Pad.api('GET', '/api/plan?start=' + start + '&days=7'); }
    catch(e){ if (!plan) daysBox.replaceChildren(el('div', 'empty', 'Could not load the plan: ' + e.message)); drawWeekBar(); return; }
    drawWeekBar(); drawDays();
  }

  async function shopWeek(){
    shopBtn.disabled = true;
    try {
      const r = await Pad.api('POST', '/api/plan/shop', {start, days: 7});
      const n = (r.added || []).length, m = (r.covered || []).length;
      Pad.toast(n + ' item' + (n === 1 ? '' : 's') + ' added, ' + m + ' already covered');
    } catch(e){ Pad.toast(e.message, true); }
    finally { shopBtn.disabled = false; }
  }

  async function copyLast(){
    copyBtn.disabled = true;
    try {
      const r = await Pad.api('POST', '/api/plan/copy-week', {from: Pad.addDays(start, -7), to: start}, {queue: true});
      if (r && r.queued) Pad.toast('Saved offline, will sync');
      else { const n = r.copied || 0; Pad.toast('Copied ' + n + ' meal' + (n === 1 ? '' : 's')); await load(); }
    } catch(e){ Pad.toast(e.message, true); }
    finally { copyBtn.disabled = false; }
  }

  function suggestCard(s){
    const r = s.recipe;
    return el('button', {class: 'card', type: 'button', 'data-testid': 'suggest-card', 'data-id': r.id, onclick: () => planSuggestion(s)},
      r.image_url ? el('img', {src: r.image_url, alt: ''}) : null,
      el('div', 'ct', el('div', null, r.title),
        el('div', 'sub', s.reason),
        el('div', 'sub', [r.total_min ? r.total_min + ' min' : '', r.total ? 'have ' + r.have + '/' + r.total : ''].filter(Boolean).join(' · '))));
  }

  async function showSuggest(){
    suggestOpen = true;
    suggestBtn.disabled = true;
    try {
      const rows = await Pad.api('GET', '/api/plan/suggest?date=' + selected + '&limit=5');
      const head = el('div', {style: 'display:flex;align-items:center;gap:8px;margin:16px 0 8px'},
        el('h2', {style: 'margin:0'}, 'Suggest'),
        el('span', 'sub', 'for ' + Pad.fmtDate(selected)),
        el('button', {class: 'link', type: 'button', style: 'margin-left:auto', onclick: () => { suggestOpen = false; suggestBox.replaceChildren(); }}, 'Close'));
      const cards = el('div', 'cards');
      if (!rows.length) cards.append(el('div', 'empty', 'Nothing to suggest yet - add recipes first.'));
      for (const s of rows) cards.append(suggestCard(s));
      suggestBox.replaceChildren(head, cards);
    } catch(e){ suggestOpen = false; Pad.toast(e.message, true); }
    finally { suggestBtn.disabled = false; }
  }

  async function planSuggestion(s){
    try {
      const r = await Pad.api('POST', '/api/plan', {date: selected, recipe_id: s.recipe.id}, {queue: true});
      if (r && r.queued) Pad.toast('Saved offline, will sync');
      else Pad.toast('Planned ' + s.recipe.title + ' for ' + Pad.fmtDate(selected));
      suggestOpen = false; suggestBox.replaceChildren();
      await load();
    } catch(e){ Pad.toast(e.message, true); }
  }

  // On focus refresh the plan in place (keeps the week being viewed): the GET also syncs menu tasks.
  const onFocus = () => { if (!document.querySelector('.modal-back')) load(); };
  window.addEventListener('focus', onFocus);
  await load();
  return () => window.removeEventListener('focus', onFocus);
}

Pad.registerTab({id: 'plan', title: 'Menu', icon: '🍽️', order: 30, refreshOnFocus: false, render});
})();
