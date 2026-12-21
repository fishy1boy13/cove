/* Households: the switcher in the header and the Households tab. There are no logins; who you
   are comes from Tailscale (see app/auth.py). */
(function(){
  const el = Pad.el;
  let state = null;   // last GET /api/auth/state answer

  const getState = async () => (state = await Pad.api('GET', '/api/auth/state'));

  async function refreshAll(){
    try { await getState(); renderHeader(); } catch(e){}
    Pad.refresh();
  }

  function chipRow(st){
    return el('div', 'chips', st.households.map(h => el('button', {
      class: 'chip', type: 'button', 'aria-pressed': String(h.id === st.current),
      onclick: () => selectHousehold(h.id)
    }, h.name)));
  }

  function renderHeader(){
    const slot = document.getElementById('hhslot');
    if (!slot) return;
    slot.replaceChildren();
    if (!state) return;
    if (state.households.length > 1) slot.append(chipRow(state));
    if (state.user && state.user.name !== 'local')
      slot.append(el('div', {class: 'sub', style: 'color:#fff;opacity:.9;margin-top:4px'}, state.user.label || state.user.name));
  }

  async function selectHousehold(id){
    if (state && id === state.current) return;
    try { state = await Pad.api('POST', '/api/households/select', {id}); renderHeader(); Pad.refresh(); }
    catch(e){ Pad.toast(e.message, true); }
  }

  Pad.gates.push(async () => {
    try { await getState(); } catch(e){ return; }
    renderHeader();
  });

  async function households(box){
    const st = await getState();
    renderHeader();
    const houses = await Pad.api('GET', '/api/households');
    box.append(el('div', {style: 'display:flex;align-items:center;justify-content:space-between;gap:8px'},
      el('h2', null, 'Households'),
      el('button', {class: 'btn green small', type: 'button', onclick: () => householdModal(null)}, 'Add household')));
    const hl = el('div', 'pad');
    for (const h of houses) hl.append(el('button', {class: 'row', type: 'button',
      style: 'width:100%;text-align:left;background:none;color:inherit;font:inherit;cursor:pointer',
      onclick: () => householdModal(h)},
      el('div', {class: 'grow'}, el('div', null, h.name, ' ', el('span', {class: 'badge'}, h.id),
        h.id === st.current ? el('span', {class: 'badge'}, 'current') : ''),
        el('div', 'sub', h.id === 'home' ? 'Main household' : 'Separate pantry, lists and recipes')),
      el('span', 'sub', '›')));
    box.append(hl);
    box.append(el('p', 'hint', 'Each household has its own pantry, lists, recipes, menu and chores. Anyone on the tailnet who opens the app can use all of them.'));
    if (st.user) box.append(el('p', 'hint', 'You are ' + (st.user.label || st.user.name) + ' (from Tailscale).'));
  }

  function householdModal(h){
    const isNew = !h;
    const id = el('input', {value: isNew ? '' : h.id, placeholder: 'id: a-z, 0-9, _ or -', disabled: !isNew});
    const name = el('input', {value: isNew ? '' : h.name, placeholder: 'Name'});
    const body = el('div', null,
      el('label', 'field', 'Id', id),
      el('label', 'field', 'Name', name));
    if (!isNew && h.id !== 'home') body.append(el('div', 'actions', el('button', {class: 'btn', type: 'button', onclick: async () => {
      if (!await Pad.confirm('Delete household ' + h.name + '? Its data file is archived.')) return;
      try { await Pad.api('DELETE', '/api/households/' + h.id); mo.close(); await refreshAll(); }
      catch(e){ Pad.toast(e.message, true); }
    }}, 'Delete household')));
    const mo = Pad.modal({title: isNew ? 'Add household' : 'Household: ' + h.name, body, actions: [
      {label: 'Save', primary: true, onClick: async close => {
        const nm = name.value.trim();
        if (!nm){ Pad.toast('Name is required', true); return; }
        const payload = {name: nm};
        if (isNew){
          const hid = id.value.trim();
          if (!/^[a-z0-9_-]{1,40}$/.test(hid)){ Pad.toast('Id: a-z, 0-9, _ or -', true); return; }
          payload.id = hid;
          await Pad.api('POST', '/api/households', payload);
        } else {
          await Pad.api('PUT', '/api/households/' + h.id, payload);
        }
        close(); await refreshAll();
      }},
      {label: 'Cancel', ghost: true, onClick: close => close()}
    ]});
  }

  Pad.registerTab({id: 'people', title: 'Households', icon: '🏘️', order: 85, render: households});
})();
