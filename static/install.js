/* Install helper: Android/desktop Chrome via beforeinstallprompt, iOS Safari via a "Share > Add to Home Screen" hint.
   Exposes Pad.install = {state(), prompt()}; state is 'installed' | 'available' | 'ios' | 'unsupported'. Shows a dismissible banner once. */
(function(){
  const standalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const ios = /iphone|ipad|ipod/i.test(navigator.userAgent) && !window.MSStream;
  let deferred = null;
  const Install = Pad.install = {
    state(){ if (standalone()) return 'installed'; if (deferred) return 'available'; if (ios) return 'ios'; return 'unsupported'; },
    async prompt(){
      if (deferred){ deferred.prompt(); const r = await deferred.userChoice; deferred = null; banner(); return r.outcome; }
      if (ios) Pad.modal({title: 'Add to Home Screen', body: Pad.el('p', null, 'Tap the Share button in Safari, then "Add to Home Screen". Open it from the new icon and it runs like an app.'), actions: [{label: 'OK', primary: true, onClick: c => c()}]});
      return 'ios';
    }
  };
  function banner(){
    document.getElementById('install-banner')?.remove();
    const st = Install.state(); if (st === 'installed' || st === 'unsupported' || localStorage.getItem('pad.installDismissed')) return;
    const b = Pad.el('div', {id: 'install-banner', class: 'pad', style: 'margin:0 0 12px;padding:10px 14px;display:flex;gap:10px;align-items:center'},
      Pad.el('span', {class: 'grow', style: 'flex:1'}, 'Install Cove on this device for quick access and offline lists.'),
      Pad.el('button', {class: 'btn green small', onclick: () => Install.prompt()}, st === 'ios' ? 'How' : 'Install'),
      Pad.el('button', {class: 'link', 'aria-label': 'Dismiss', onclick: () => { localStorage.setItem('pad.installDismissed', '1'); b.remove(); }}, '✕'));
    const v = document.getElementById('view'); if (v) v.before(b);
  }
  window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); deferred = e; banner(); });
  window.addEventListener('appinstalled', () => { deferred = null; document.getElementById('install-banner')?.remove(); Pad.toast('Installed'); });
  window.addEventListener('load', () => setTimeout(banner, 800));
})();
