/* Money tab: shared expenses, who owes whom, settle up, the four split modes, history,
   monthly summary and CSV export. Backend contract: API.md "Money" (app/expenses.py). */
(function(){
const el = Pad.el;
const SPLITS = [['equal', 'Equal'], ['percent', 'Percent'], ['exact', 'Exact'], ['shares', 'Shares']];
const money = n => '$' + (Math.round((Number(n) || 0) * 100) / 100).toFixed(2);
const centsOf = n => Math.round((Number(n) || 0) * 100);
const fmtNum = n => String(Math.round(n * 100) / 100);
const monthLabel = ym => new Date(ym + '-01T12:00:00').toLocaleDateString([], {month: 'long', year: 'numeric'});
const splitLabel = s => (SPLITS.find(x => x[0] === s) || ['', 'Equal'])[1];

/* Largest remainder, the same rule the backend uses, so the live preview matches the saved `owed`. */
function distribute(raw, total){
  const out = {}; let used = 0;
  for (const n in raw){ out[n] = Math.floor(raw[n]); used += out[n]; }
  const order = Object.keys(raw).sort((a, b) => (raw[b] - out[b]) - (raw[a] - out[a]));
  let left = total - used, i = 0;
  while (left > 0 && order.length){ out[order[i % order.length]] += 1; left -= 1; i += 1; }
  return out;
}

function equalShares(total, names){
  const base = Math.floor(total / names.length), rest = total % names.length, out = {};
  names.forEach((n, i) => { out[n] = base + (i < rest ? 1 : 0); });
  return out;
}

/* One form for adding and editing. o: {people, me, categories, expense?, onSaved, onCancel?, onDelete?} */
let formSeq = 0;
function expenseForm(o){
  const e = o.expense || {};
  const people = o.people.slice();
  // Keep the old payer and share names selectable even if the people list changed since.
  for (const n of [e.paid_by, ...Object.keys(e.shares || {})]) if (n && !people.includes(n)) people.push(n);

  const id = 'ef' + (++formSeq);
  let split = e.split || 'equal';
  const stored = Object.keys(e.shares || {});
  let checked = new Set(e.split === 'equal' && stored.length ? stored : people);
  const values = {};
  for (const [n, v] of Object.entries(e.shares || {})) values[n] = String(v);

  const desc = el('input', {id: id + '-desc', 'data-testid': 'expense-desc', value: e.description || '', placeholder: 'Dinner, rent, groceries…', autocomplete: 'off'});
  const amount = el('input', {id: id + '-amount', 'data-testid': 'expense-amount', type: 'number', inputmode: 'decimal', step: '0.01', min: '0', value: e.amount != null ? e.amount : '', placeholder: '0.00'});
  const paid = el('select', {id: id + '-paid', 'data-testid': 'expense-paid'}, people.map(n => el('option', {value: n}, n)));
  paid.value = (o.me && people.includes(o.me)) ? o.me : (e.paid_by && people.includes(e.paid_by) ? e.paid_by : (people[0] || ''));
  const date = el('input', {id: id + '-date', 'data-testid': 'expense-date', type: 'date', value: e.date || Pad.today()});
  const cat = el('input', {id: id + '-cat', 'data-testid': 'expense-category', list: id + '-cats', value: e.category || '', placeholder: 'Food, rent, travel…'});
  const cats = el('datalist', {id: id + '-cats'}, (o.categories || []).map(c => el('option', {value: c})));

  const chips = el('div', 'chips');
  for (const [key, label] of SPLITS){
    chips.append(el('button', {type: 'button', class: 'chip', 'data-testid': 'split-' + key, 'aria-pressed': String(split === key),
      onclick: () => {
        split = key;
        for (const b of chips.children) b.setAttribute('aria-pressed', String(b.dataset.testid === 'split-' + key));
        drawShares();
      }}, label));
  }

  const sharesBox = el('div', {'data-testid': 'split-inputs'});
  const preview = el('div', {class: 'sub', 'data-testid': 'split-preview', style: 'margin:8px 0'});
  const errBox = el('div', {class: 'msg', 'data-testid': 'split-error', hidden: true});

  const showError = msg => { errBox.hidden = false; errBox.textContent = msg; };

  /* Read the form: {error} or {owed, participants|shares} in cents. */
  function readShares(){
    const total = centsOf(amount.value);
    if (!people.length) return {error: 'Add people first (the People card above).'};
    if (!(total > 0)) return {error: 'Enter an amount first.'};
    if (split === 'equal'){
      const names = people.filter(n => checked.has(n));
      if (!names.length) return {error: 'Pick at least one person.'};
      return {owed: equalShares(total, names), participants: names};
    }
    const entered = {};
    for (const n of people){
      const raw = String(values[n] == null ? '' : values[n]).trim();
      if (raw === '') continue;
      const v = Number(raw);
      if (!Number.isFinite(v) || v < 0) return {error: 'Shares must be zero or more.'};
      entered[n] = v;
    }
    if (!Object.keys(entered).length) return {error: 'Enter a share for at least one person.'};
    const sum = Object.values(entered).reduce((a, b) => a + b, 0);
    if (split === 'percent'){
      if (Math.abs(sum - 100) > 0.01) return {error: 'Percentages add up to ' + fmtNum(sum) + '%, need 100%.'};
      return {owed: distribute(Object.fromEntries(Object.entries(entered).map(([n, v]) => [n, total * v / 100])), total), shares: entered};
    }
    if (split === 'exact'){
      const c = Object.fromEntries(Object.entries(entered).map(([n, v]) => [n, centsOf(v)]));
      if (Math.abs(total - Object.values(c).reduce((a, b) => a + b, 0)) > 1) return {error: 'Amounts add up to ' + money(sum) + ', need ' + money(total / 100) + '.'};
      return {owed: c, shares: entered};
    }
    if (sum <= 0) return {error: 'Weights must add up to more than zero.'};
    return {owed: distribute(Object.fromEntries(Object.entries(entered).map(([n, v]) => [n, total * v / sum])), total), shares: entered};
  }

  function updatePreview(){
    const r = readShares();
    errBox.hidden = !r.error;
    errBox.textContent = r.error || '';
    preview.textContent = r.owed ? Object.entries(r.owed).map(([n, c]) => n + ' ' + money(c / 100)).join(' · ') : '';
    for (const s of sharesBox.querySelectorAll('[data-amount]')) s.textContent = r.owed && r.owed[s.dataset.amount] != null ? money(r.owed[s.dataset.amount] / 100) : '';
  }

  function drawShares(){
    sharesBox.replaceChildren();
    if (!people.length){ sharesBox.append(el('div', 'sub', 'Add people first.')); updatePreview(); return; }
    if (split === 'equal'){
      for (const n of people){
        const cb = el('input', {type: 'checkbox', 'data-testid': 'participant', 'data-name': n});
        cb.checked = checked.has(n);
        cb.addEventListener('change', () => { if (cb.checked) checked.add(n); else checked.delete(n); updatePreview(); });
        sharesBox.append(el('label', {style: 'display:flex;align-items:center;gap:10px;min-height:44px;cursor:pointer'}, cb, el('span', null, n)));
      }
    } else {
      for (const n of people){
        const inp = el('input', {type: 'number', inputmode: 'decimal', step: '0.01', min: '0', 'data-testid': 'share', 'data-name': n,
          value: values[n] == null ? '' : values[n], style: 'width:96px;flex:none;text-align:right'});
        inp.addEventListener('input', () => { values[n] = inp.value; updatePreview(); });
        sharesBox.append(el('div', {style: 'display:flex;align-items:center;gap:10px;min-height:44px'},
          el('span', {style: 'flex:1'}, n), inp, el('span', {class: 'sub', 'data-amount': n, style: 'min-width:70px;text-align:right'})));
      }
    }
    updatePreview();
  }
  amount.addEventListener('input', updatePreview);

  const submit = el('button', {class: 'btn green', type: 'submit', 'data-testid': 'expense-submit'}, e.id ? 'Save' : 'Add expense');
  const form = el('form', {'data-testid': 'expense-form', onsubmit: async ev => {
    ev.preventDefault();
    const description = desc.value.trim();
    if (!description){ showError('Add a description.'); return; }
    const r = readShares();
    if (r.error){ showError(r.error); return; }
    const body = {description, amount: Number(amount.value), paid_by: paid.value, date: date.value, category: cat.value.trim(), split};
    if (split === 'equal') body.participants = r.participants; else body.shares = r.shares;
    submit.disabled = true;
    try {
      if (e.id) await Pad.api('PUT', '/api/expenses/' + e.id, body);
      else await Pad.api('POST', '/api/expenses', body);
      Pad.toast(e.id ? 'Expense saved' : 'Expense added');
      if (o.onSaved) o.onSaved();
    } catch(err){ showError(err.message); }
    finally { submit.disabled = false; }
  }},
    el('label', 'field', 'Description', desc),
    el('div', 'grid2',
      el('label', 'field', 'Amount', amount),
      el('label', 'field', 'Paid by', paid)),
    el('div', 'grid2',
      el('label', 'field', 'Date', date),
      el('label', 'field', 'Category', cat, cats)),
    el('h3', null, 'Split'),
    chips, sharesBox, preview, errBox,
    el('div', 'actions',
      submit,
      e.id && el('button', {type: 'button', class: 'btn ghost', 'data-testid': 'expense-delete', onclick: o.onDelete}, 'Delete'),
      o.onCancel && el('button', {type: 'button', class: 'btn ghost', onclick: o.onCancel}, 'Cancel')));

  drawShares();
  return form;
}

async function exportCsv(){
  try {
    const r = await fetch('/api/expenses/export.csv');
    if (!r.ok) throw new Error('Export failed (' + r.status + ')');
    const url = URL.createObjectURL(await r.blob());
    const a = el('a', {href: url, download: 'expenses-' + Pad.today() + '.csv'});
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch(e){ Pad.toast(e.message, true); }
}

async function render(box){
  const state = {view: 'history', q: '', category: '', month: Pad.today().slice(0, 7), people: [], me: '', categories: [], timer: null};

  const balancesBox = el('div', {class: 'pad', 'data-testid': 'balances', style: 'margin-bottom:14px'});
  const peopleBox = el('div');
  const addBox = el('div', {style: 'margin:14px 0'});
  const viewChips = el('div', 'chips');
  const filters = el('div', 'grid2');
  const listBox = el('div');
  const summaryBox = el('div', {hidden: true});
  box.append(balancesBox, peopleBox, addBox, viewChips, filters, listBox, summaryBox,
    el('div', 'actions', el('button', {class: 'btn ghost', 'data-testid': 'export-csv', onclick: exportCsv}, 'Export CSV')));

  // --------------------------------------------------------------- balances
  function drawBalances(data){
    const debts = (data && data.debts) || [];
    Pad.setHeader('Money', debts.length, debts.length === 1 ? 'open debt' : 'open debts');
    balancesBox.replaceChildren(el('h3', {style: 'margin:12px 16px 6px'}, 'Who owes whom'));
    if (!debts.length){
      balancesBox.append(el('div', 'empty', 'All square. Nobody owes anybody.'));
      return;
    }
    for (const d of debts){
      balancesBox.append(el('div', 'row',
        el('div', 'grow', d.from + ' owes ' + d.to + ' ' + money(d.amount)),
        el('button', {class: 'btn green', 'data-testid': 'settle', onclick: () => settle(d)}, 'Settle up')));
    }
  }

  async function settle(d){
    const ok = await Pad.confirm(d.from + ' pays ' + d.to + ' ' + money(d.amount) + '?', 'Settle up');
    if (!ok) return;
    try {
      await Pad.api('POST', '/api/settlements', {from_name: d.from, to_name: d.to, amount: d.amount, date: Pad.today()});
      Pad.toast('Settled up');
      await refreshData();
    } catch(e){ Pad.toast(e.message, true); }
  }

  // ----------------------------------------------------------------- people
  function drawPeople(){
    peopleBox.replaceChildren();
    const input = el('input', {value: state.people.join(', '), placeholder: 'Alex, Sam', 'data-testid': 'people-input'});
    const save = el('button', {class: 'btn small green', 'data-testid': 'people-save', onclick: async () => {
      const names = input.value.split(',').map(s => s.trim()).filter(Boolean);
      try {
        await Pad.api('PUT', '/api/expenses/people', {names});
        Pad.toast('People saved');
        Pad.refresh();
      } catch(e){ Pad.toast(e.message, true); }
    }}, 'Save');
    peopleBox.append(el('div', {class: 'pad', style: 'padding:12px 16px;margin-bottom:14px'},
      el('h3', {style: 'margin:0 0 4px'}, 'People'),
      el('div', 'sub', 'Who splits expenses? Names, comma separated.'),
      el('div', {style: 'display:flex;gap:8px;margin-top:8px'}, input, save)));
  }

  // ------------------------------------------------------------- add form
  const addFormBox = el('div');
  const addBtn = el('button', {class: 'btn green', 'data-testid': 'money-add-btn'});
  let addOpen = false;
  function setAddOpen(open){
    addOpen = open;
    addBtn.textContent = open ? 'Close' : '+ Add expense';
    addFormBox.replaceChildren();
    if (open) addFormBox.append(expenseForm({people: state.people, me: state.me, categories: state.categories,
      onSaved: () => { setAddOpen(false); refreshData(); }}));
  }
  addBtn.addEventListener('click', () => setAddOpen(!addOpen));
  addBox.append(addBtn, addFormBox);

  // ---------------------------------------------------------------- filters
  const search = el('input', {type: 'search', placeholder: 'Search expenses', 'data-testid': 'filter-q',
    oninput: () => { state.q = search.value.trim(); clearTimeout(state.timer); state.timer = setTimeout(() => loadList(), 250); }});
  const catSel = el('select', {'data-testid': 'filter-cat', onchange: () => { state.category = catSel.value; loadList(); }},
    el('option', {value: ''}, 'All categories'));
  filters.append(search, catSel);
  function drawCategories(){
    const cur = catSel.value;
    catSel.replaceChildren(el('option', {value: ''}, 'All categories'), ...state.categories.map(c => el('option', {value: c}, c)));
    catSel.value = cur;
  }

  // ------------------------------------------------------------------ views
  const historyBtn = el('button', {class: 'chip', 'data-testid': 'view-history', 'aria-pressed': 'true', onclick: () => setView('history')}, 'History');
  const summaryBtn = el('button', {class: 'chip', 'data-testid': 'view-summary', 'aria-pressed': 'false', onclick: () => setView('summary')}, 'Summary');
  viewChips.append(historyBtn, summaryBtn);
  function setView(v){
    state.view = v;
    historyBtn.setAttribute('aria-pressed', String(v === 'history'));
    summaryBtn.setAttribute('aria-pressed', String(v === 'summary'));
    filters.hidden = listBox.hidden = v !== 'history';
    summaryBox.hidden = v !== 'summary';
    if (v === 'summary') loadSummary();
  }

  // ---------------------------------------------------------------- history
  function expenseRow(e){
    const mine = state.me && e.owed && e.owed[state.me] != null ? e.owed[state.me] : null;
    const sub = e.paid_by + ' paid · ' + (mine != null ? 'your share ' + money(mine) : splitLabel(e.split)) + ' · ' + Pad.fmtDate(e.date, {month: 'short', day: 'numeric'});
    return el('button', {class: 'row', 'data-testid': 'expense-row',
      style: 'width:100%;background:none;border:0;border-bottom:1px solid var(--rule);font:inherit;color:inherit;text-align:left;cursor:pointer',
      onclick: () => editExpense(e)},
      el('div', 'grow', el('div', null, e.description), el('div', 'sub', sub)),
      el('div', {style: 'text-align:right;font-weight:600'}, money(e.amount)));
  }

  function drawList(){
    listBox.replaceChildren();
    if (!state.expenses.length){
      listBox.append(el('div', 'empty', state.q || state.category ? 'No matching expenses.' : 'No expenses yet.'));
      return;
    }
    const months = new Map();
    for (const e of state.expenses){
      const m = (e.date || '').slice(0, 7);
      if (!months.has(m)) months.set(m, []);
      months.get(m).push(e);
    }
    for (const [m, rows] of months){
      listBox.append(el('h3', null, monthLabel(m)));
      listBox.append(el('div', 'pad', rows.map(expenseRow)));
    }
    listBox.append(el('div', {class: 'sub', style: 'margin-top:10px;text-align:right'}, 'Total ' + money(state.total)));
  }

  async function loadList(){
    const qs = new URLSearchParams({limit: '200'});
    if (state.q) qs.set('q', state.q);
    if (state.category) qs.set('category', state.category);
    const data = await Pad.api('GET', '/api/expenses?' + qs.toString());
    state.expenses = data.expenses || [];
    state.total = data.total || 0;
    // Keep every category ever seen so an active filter cannot empty the dropdown.
    const found = [...new Set([...state.categories, ...state.expenses.map(x => x.category).filter(Boolean)])].sort();
    if (found.join('|') !== state.categories.join('|')){ state.categories = found; drawCategories(); }
    drawList();
  }

  // ---------------------------------------------------------------- summary
  async function loadSummary(){
    const data = await Pad.api('GET', '/api/expenses/summary?month=' + encodeURIComponent(state.month));
    summaryBox.replaceChildren();
    const monthInput = el('input', {type: 'month', value: state.month, 'data-testid': 'summary-month', style: 'flex:1;min-width:0',
      onchange: ev => { state.month = ev.target.value || state.month; loadSummary(); }});
    summaryBox.append(el('div', {style: 'display:flex;gap:10px;align-items:center;margin-bottom:10px'}, monthInput,
      el('button', {class: 'link', style: 'white-space:nowrap', onclick: () => { state.month = Pad.today().slice(0, 7); loadSummary(); }}, 'This month')));
    summaryBox.append(el('div', {class: 'pad', style: 'padding:14px 16px'},
      el('div', 'sub', 'Spent in ' + monthLabel(state.month)),
      el('div', {style: 'font:600 28px/1.2 Fraunces,Georgia,serif', 'data-testid': 'summary-total'}, money(data.total))));
    if (!data.by_category.length){
      summaryBox.append(el('div', 'empty', 'Nothing this month.'));
    } else {
      const max = Math.max(...data.by_category.map(c => c.total), 0.01);
      const bars = el('div', {class: 'pad', style: 'margin-top:10px'});
      for (const c of data.by_category){
        bars.append(el('div', {style: 'padding:10px 16px'},
          el('div', {style: 'display:flex;justify-content:space-between;gap:10px;font-size:14px'}, el('span', null, c.category || 'No category'), el('b', null, money(c.total))),
          el('div', {style: 'height:8px;border-radius:999px;background:var(--tint);overflow:hidden;margin-top:6px'},
            el('div', {'data-testid': 'cat-bar', style: 'height:100%;background:var(--green);width:' + Math.max(2, c.total / max * 100).toFixed(1) + '%'}))));
      }
      summaryBox.append(bars);
    }
    if (data.by_person.length){
      const pad = el('div', {class: 'pad', style: 'margin-top:10px'});
      for (const p of data.by_person){
        pad.append(el('div', 'row',
          el('div', 'grow', p.name, el('div', 'sub', 'paid ' + money(p.paid))),
          el('div', {style: 'text-align:right'}, el('div', null, 'owes ' + money(p.owed)))));
      }
      summaryBox.append(el('h3', null, 'By person'), pad);
    }
  }

  // ------------------------------------------------------------------- edit
  function editExpense(e){
    let mo;
    const onDelete = async () => {
      if (!(await Pad.confirm('Delete "' + e.description + '"?', 'Delete'))) return;
      try { await Pad.api('DELETE', '/api/expenses/' + e.id); mo.close(); Pad.toast('Expense deleted'); await refreshData(); }
      catch(err){ Pad.toast(err.message, true); }
    };
    mo = Pad.modal({title: 'Edit expense', body: expenseForm({people: state.people, me: state.me, categories: state.categories, expense: e,
      onSaved: () => { mo.close(); refreshData(); }, onCancel: () => mo.close(), onDelete})});
  }

  // ------------------------------------------------------------------- load
  async function refreshData(){
    const bal = await Pad.api('GET', '/api/expenses/balances');
    drawBalances(bal);
    if (state.view === 'history') await loadList(); else await loadSummary();
  }

  async function loadAll(){
    const [ppl, bal, auth] = await Promise.all([
      Pad.api('GET', '/api/expenses/people'),
      Pad.api('GET', '/api/expenses/balances'),
      Pad.api('GET', '/api/auth/state').catch(() => null)]);
    state.people = Array.isArray(ppl) ? ppl : [];
    state.me = (auth && auth.user && (auth.user.label || auth.user.name)) || '';
    drawPeople();
    drawBalances(bal);
    setAddOpen(false);
    await loadList();
  }

  await loadAll();
  return () => clearTimeout(state.timer);
}

Pad.registerTab({id: 'money', title: 'Money', icon: '💰', order: 60, render});
})();
