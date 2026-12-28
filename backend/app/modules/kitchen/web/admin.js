// Admin-Seite „Küche“: Portionen, Unverträglichkeiten, an und aus. Rezepte selbst pflegt man am Display oder in der App.
ErikaAdmin.registerPage({
  id: 'kitchen',
  title: 'Küche',
  icon: '🍳',
  render: async function show(el) {
    const esc = ErikaAdmin.escapeHtml;
    const [cfg, r] = await Promise.all([ErikaAdmin.getConfig('kitchen'), fetch('/kitchen/recipes', { cache: 'no-store' })]);
    if (!r.ok) { el.innerHTML = '<section class="module-card"><p>Die Rezepte konnten nicht geladen werden.</p></section>'; return; }
    const d = await r.json(), own = d.recipes.filter(x => x.own).length;
    const row = (a = {}) => `<div class="k-row" style="display:flex;gap:10px;margin:8px 0;flex-wrap:wrap;">
      <input class="k-who" placeholder="Wer (leer = alle)" aria-label="Wer" value="${esc(a.who)}" style="flex:1 1 140px;">
      <input class="k-what" placeholder="Pilze, Laktose, vegetarisch …" aria-label="Was" value="${esc(a.what)}" style="flex:2 1 200px;">
      <button type="button" class="secondary k-del" aria-label="Zeile entfernen">✕</button></div>`;
    el.innerHTML = `
      <section class="module-card">
        <label class="switch-card" style="padding:10px 14px;"><input id="k-on" type="checkbox" ${cfg.enabled !== false ? 'checked' : ''}><span class="switch-slider" aria-hidden="true"></span>
          <span class="switch-copy"><span class="switch-title">Rezepte und Kochen</span><span class="switch-text">Knopf „Kochen“ am Display und Fragen wie „Was können wir heute kochen?“</span></span></label>
        <p style="margin:12px 0 0;color:var(--muted);font-size:0.9rem;">${d.recipes.length} Rezepte, davon ${own} ${own === 1 ? 'eigenes' : 'eigene'}. ${d.plus ? 'Mit der Companion-App habt ihr sie auch auf dem Handy, sogar wenn Erika oder das Internet ausfällt.' : 'Essensplan, neue Ideen und Rezepte auf dem Handy gibt es mit Erika Plus.'}</p>
      </section>
      <section class="module-card">
        <div class="section-title">So kocht ihr</div>
        <label for="k-n">Portionen</label><input id="k-n" type="number" min="1" max="50" placeholder="wie im Rezept" value="${d.prefs.servings || ''}" style="width:180px;">
        <div class="section-title" style="margin-top:18px;">Mag oder verträgt nicht</div>
        <p style="margin:4px 0;color:var(--muted);font-size:0.9rem;">Eine Zutat, eine Gruppe (Laktose, Gluten, Nüsse, Ei, Fisch, Fleisch, Schwein) oder „vegetarisch“ und „vegan“. Erika lässt solche Rezepte bei Vorschlägen weg. Sie prüft nur die Namen der Zutaten: Bei einer Allergie bitte immer selbst nachsehen.</p>
        <div id="k-rows">${d.prefs.avoid.map(row).join('')}</div>
        <button type="button" class="secondary" id="k-add">Zeile hinzufügen</button>
      </section>
      <div class="stack-actions" style="align-items:center;padding:0 18px 18px;"><button type="button" class="primary" id="k-save">Speichern</button><span id="k-msg" role="status" style="color:var(--muted);"></span></div>`;
    const list = el.querySelector('#k-rows');
    list.addEventListener('click', e => e.target.closest('.k-del')?.parentElement.remove());
    el.querySelector('#k-add').onclick = () => list.insertAdjacentHTML('beforeend', row());
    el.querySelector('#k-save').onclick = async () => {
      const msg = el.querySelector('#k-msg');
      try {
        await ErikaAdmin.saveConfig('kitchen', { enabled: el.querySelector('#k-on').checked });
        const n = Number(el.querySelector('#k-n').value);
        const avoid = [...list.querySelectorAll('.k-row')].map(x => ({ who: x.querySelector('.k-who').value.trim(), what: x.querySelector('.k-what').value.trim() })).filter(a => a.what);
        const res = await fetch('/kitchen/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'prefs', avoid, ...(n ? { servings: n } : {}) }) });
        if (!res.ok) throw new Error((await res.json()).detail || 'Das ging nicht.');
        msg.textContent = 'Gespeichert.';
      } catch (e) { msg.textContent = e.message; }
    };
  },
});
