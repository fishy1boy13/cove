/* Pad core: tab registry, API helper with offline queue, DOM helpers, modal, toast. Every tab file uses these. */
(function(){
const Pad = window.Pad = { tabs: [], current: null, gates: [] };
/* Pad.gates: async fns run before the first view (login screen etc). A gate that needs the user to act returns a promise that resolves when done.
   document event 'pad:auth' fires on any 401: accounts.js listens and shows the login overlay, then Pad.refresh(). */
const QKEY = 'pad.queue';

Pad.el = function(tag, attrs, ...kids){
  const e = document.createElement(tag);
  if (typeof attrs === 'string') e.className = attrs;
  else if (attrs) for (const k in attrs){
    const v = attrs[k];
    if (k === 'class') e.className = v; else if (k === 'text') e.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, ''); else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
};
const el = Pad.el;

Pad.toast = function(msg, isErr){
  const t = el('div', 'toast' + (isErr ? ' err' : ''), msg); document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), isErr ? 5000 : 2400);
};

/* Pad.api(method, path, body, {queue:true}) -> Promise<json>. Throws Error(message) on HTTP errors.
   With queue:true a network failure stores the call and resolves {queued:true}; it replays when back online. */
Pad.api = async function(method, path, body, opt){
  opt = opt || {};
  try {
    const r = await fetch(path, { method, headers: body !== undefined ? {'Content-Type':'application/json'} : {}, body: body !== undefined ? JSON.stringify(body) : undefined });
    const text = await r.text(); let j = {}; try { j = text ? JSON.parse(text) : {}; } catch(e){ j = {raw:text}; }
    if (r.status === 401) document.dispatchEvent(new Event('pad:auth'));
    if (!r.ok) throw Object.assign(new Error(j.error || ('HTTP ' + r.status)), {status:r.status, http:true});
    return j;
  } catch(e){
    if (e.http) throw e;
    if (opt.queue){ const q = JSON.parse(localStorage.getItem(QKEY) || '[]'); q.push({method, path, body}); localStorage.setItem(QKEY, JSON.stringify(q)); Pad.updateOffline(); return {queued:true}; }
    throw new Error('Offline or server unreachable');
  }
};
Pad.queueLength = () => JSON.parse(localStorage.getItem(QKEY) || '[]').length;
Pad.flushQueue = async function(){
  let q = JSON.parse(localStorage.getItem(QKEY) || '[]'); if (!q.length) return;
  const left = [];
  for (const c of q){ try { await Pad.api(c.method, c.path, c.body); } catch(e){ if (!e.http) left.push(c); } }
  localStorage.setItem(QKEY, JSON.stringify(left)); Pad.updateOffline();
  if (left.length < q.length){ Pad.toast('Synced ' + (q.length - left.length) + ' offline change(s)'); if (Pad.current) Pad.refresh(); }
};
Pad.updateOffline = function(){
  let b = document.getElementById('offline'); const n = Pad.queueLength();
  if (!navigator.onLine || n){ if (!b){ b = el('div', {class:'offline', id:'offline'}); document.body.prepend(b); } b.textContent = (navigator.onLine ? '' : 'Offline. ') + (n ? n + ' change(s) waiting to sync' : 'Changes will sync when you are back'); }
  else if (b) b.remove();
};

/* Pad.modal({title, body:Node, actions:[{label, primary, ghost, onClick(close)}]}) -> {close} */
Pad.modal = function(o){
  const back = el('div', 'modal-back'), m = el('div', 'modal'); const close = () => back.remove();
  if (o.title) m.append(el('h2', null, o.title));
  if (o.body) m.append(o.body);
  if (o.actions) m.append(el('div', 'actions', o.actions.map(a => el('button', {class:'btn' + (a.primary ? ' green' : a.ghost ? ' ghost' : ''), type:'button', onclick: async () => { try { await a.onClick(close); } catch(e){ Pad.toast(e.message, true); } }}, a.label))));
  back.addEventListener('click', e => { if (e.target === back) close(); });
  back.append(m); document.body.append(back); return { close, el: m };
};
Pad.confirm = (msg, yes) => new Promise(res => { const mo = Pad.modal({title: msg, actions: [{label: yes || 'Yes', primary: true, onClick: c => { c(); res(true); }}, {label: 'Cancel', ghost: true, onClick: c => { c(); res(false); }}]}); });
Pad.prompt = (msg, def) => new Promise(res => { const i = el('input', {value: def == null ? '' : def}); Pad.modal({title: msg, body: i, actions: [{label:'OK', primary:true, onClick: c => { c(); res(i.value); }}, {label:'Cancel', ghost:true, onClick: c => { c(); res(null); }}]}); setTimeout(() => i.focus(), 30); });

Pad.today = (d) => { d = d || new Date(); return d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0'); };
Pad.addDays = (iso, n) => { const [y,m,d] = iso.split('-').map(Number); return Pad.today(new Date(y, m-1, d + n, 12)); };
Pad.fmtDate = (iso, opt) => { if (!iso) return ''; const [y,m,d] = iso.slice(0,10).split('-').map(Number); return new Date(y, m-1, d).toLocaleDateString([], opt || {weekday:'short', month:'short', day:'numeric'}); };
Pad.daysUntil = (iso) => { const [y,m,d] = iso.slice(0,10).split('-').map(Number); const t = new Date(); t.setHours(0,0,0,0); return Math.round((new Date(y, m-1, d) - t) / 864e5); };
Pad.debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms || 250); }; };
Pad.fmtQty = (q) => q == null ? '' : (Math.abs(q - Math.round(q)) < 1e-9 ? String(Math.round(q)) : String(+q.toFixed(2)));
Pad.setHeader = (title, n, label) => { document.getElementById('title').textContent = title; document.getElementById('n').textContent = n == null ? '' : n; document.getElementById('nl').textContent = label || ''; };
/* One icon button in the green header, for the current view only (Pad.show clears it). svg must be a trusted constant. */
Pad.headerAction = (label, svg, onclick) => { const b = el('button', {class:'headbtn', type:'button', 'aria-label':label, title:label, onclick}); b.innerHTML = svg; document.getElementById('act').replaceChildren(b); };
Pad.check = '<svg width="14" height="14" viewBox="0 0 14 14"><path d="M2.5 7.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
Pad.setting = (k, d) => { try { const v = localStorage.getItem('pad.' + k); return v == null ? d : JSON.parse(v); } catch(e){ return d; } };
Pad.setSetting = (k, v) => localStorage.setItem('pad.' + k, JSON.stringify(v));

/* Tabs: Pad.registerTab({id, title, icon, order, render(container, ctx)}). render may be async and may return a
   cleanup function. Pad.open(id, params) navigates; location.hash is "#id" or "#id/param". */
Pad.registerTab = t => { Pad.tabs.push(t); Pad.tabs.sort((a,b) => (a.order||50) - (b.order||50)); };
Pad.open = (id, param) => { location.hash = '#' + id + (param != null ? '/' + param : ''); };
Pad.refresh = () => Pad.show(true);
let cleanup = null;
Pad.show = async function(force){
  const [id, param] = (location.hash.slice(1) || Pad.setting('tab', 'shop')).split('/');
  const t = Pad.tabs.find(x => x.id === id) || Pad.tabs[0]; if (!t) return;
  Pad.current = t; Pad.setSetting('tab', t.id);
  for (const b of document.querySelectorAll('#nav button[data-id]')) b.setAttribute('aria-selected', b.dataset.id === t.id);
  const nv = document.getElementById('nav'); if (nv) nv.classList.toggle('on-sec', !!nv.querySelector('button.sec[aria-selected=true]'));
  const view = document.getElementById('view');
  if (cleanup){ try { cleanup(); } catch(e){} cleanup = null; }
  Pad.setHeader(t.title, null, ''); document.getElementById('act').replaceChildren(); view.replaceChildren(el('div', 'empty', 'Loading…'));
  try { const box = el('div'); const c = await t.render(box, {param}); view.replaceChildren(box); if (typeof c === 'function') cleanup = c; }
  catch(e){ view.replaceChildren(el('p', 'msg', 'Something went wrong: ' + e.message), el('button', {class:'link', onclick: () => Pad.show()}, 'Try again')); }
};
Pad.start = function(){
  const nav = document.getElementById('nav');
  /* Phone: four main tabs in the bar, the rest behind "More" (a sheet). Desktop: all tabs in the sidebar. */
  const primary = ['shop', 'plan', 'recipes', 'stock'];
  for (const t of Pad.tabs) nav.append(el('button', {role:'tab', 'data-id': t.id, class: primary.includes(t.id) ? '' : 'sec',
    onclick: () => { nav.classList.remove('open'); Pad.open(t.id); }}, el('span', 'ic', t.icon || '•'), t.title));
  nav.append(el('button', {class: 'morebtn', type: 'button', 'aria-label': 'More tabs',
    onclick: () => nav.classList.toggle('open')}, el('span', 'ic', '☰'), 'More'));
  document.addEventListener('click', e => { if (!nav.contains(e.target)) nav.classList.remove('open'); });
  window.addEventListener('hashchange', () => Pad.show());
  window.addEventListener('online', () => { Pad.updateOffline(); Pad.flushQueue(); });
  window.addEventListener('offline', Pad.updateOffline);
  document.addEventListener('visibilitychange', () => { if (!document.hidden){ Pad.flushQueue(); if (Pad.current && Pad.current.refreshOnFocus !== false && !document.querySelector('.modal-back')) Pad.show(); } });
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
  Pad.updateOffline();
  (async () => { for (const g of Pad.gates) { try { await g(); } catch(e){} } Pad.flushQueue(); Pad.show(); })();
};
})();
