// Admin-Seite „Etagen“: welcher Saugroboter und welches Licht auf welcher Etage ist
ErikaAdmin.registerPage({
  id: 'floors',
  title: 'Etagen',
  icon: '🏠',
  render: async function show(el) {
    const esc = ErikaAdmin.escapeHtml;
    const r = await fetch('/floors/devices', { cache: 'no-store' });
    if (!r.ok) { el.innerHTML = '<section class="module-card"><p>Die Geräte konnten nicht geladen werden.</p></section>'; return; }
    const d = await r.json();
    const name = id => (d.levels.find(l => l.id === id) || {}).name || '';
    const select = (x, kind, empty) => `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin:10px 0;flex-wrap:wrap;">
        <label for="fl-${esc(x.entity_id)}" style="flex:1 1 180px;min-width:0;margin:0;">
          <span style="display:block;overflow-wrap:anywhere;">${esc(x.name)}</span>
          ${x.rooms && x.rooms.length ? `<span style="display:block;font-size:0.8rem;color:var(--muted);">${esc(x.rooms.join(', '))}</span>` : ''}
        </label>
        <select id="fl-${esc(x.entity_id)}" data-kind="${kind}" data-id="${esc(x.entity_id)}" style="flex:0 1 240px;width:auto;">
          <option value="">${esc(empty)}</option>
          ${d.levels.map(l => `<option value="${l.id}" ${l.id === x.floor ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}
        </select>
      </div>`;
    const open = d.lights.filter(l => !l.floor && !l.auto).length;
    const any = d.robots.some(x => x.floor) || d.lights.some(x => x.floor);
    el.innerHTML = `
      <section class="module-card">
        <p style="margin:0;color:var(--muted);font-size:0.9rem;">
          Nur nötig, wenn ihr auf mehreren Etagen wohnt. Dann versteht Erika „Saug oben“, „Mach unten alle Lichter aus“
          oder „Wann wurde der Flur oben zuletzt gewischt?“. Bei einer Etage lasst ihr alles leer.
        </p>
      </section>
      <section class="module-card">
        <div class="section-title">Saugroboter</div>
        ${d.robots.map(x => select(x, 'robots', 'Keine Angabe')).join('') || '<p style="color:var(--muted);">Kein Saugroboter eingerichtet.</p>'}
      </section>
      <section class="module-card">
        <div class="section-title">Lichter</div>
        <p style="margin:4px 0 0;color:var(--muted);font-size:0.9rem;">
          Lichter, deren Name zu einem Raum der Saugroboter passt, ordnet Erika selbst zu.
          ${any && open ? `Noch ohne Etage: ${open}.` : ''}
        </p>
        ${d.lights.map(x => select(x, 'lights', x.auto ? `Automatisch: ${name(x.auto)}` : 'Keine Angabe')).join('') || '<p style="color:var(--muted);">Keine Lichter eingerichtet.</p>'}
      </section>
      <div class="stack-actions" style="align-items:center;padding:0 18px 18px;">
        <button type="button" class="primary" id="fl-save">Speichern</button>
        <span id="fl-status" role="status" style="font-size:0.8rem;color:var(--muted);margin-left:10px;"></span>
      </div>`;
    el.querySelector('#fl-save').addEventListener('click', async () => {
      const status = el.querySelector('#fl-status');
      status.textContent = 'Speichere…';
      const out = { robots: {}, lights: {} };
      el.querySelectorAll('select[data-kind]').forEach(s => { out[s.dataset.kind][s.dataset.id] = s.value; });
      try {
        await ErikaAdmin.saveConfig('floors', out);
        await show(el);                      // zeigt gleich, was Erika selbst zugeordnet hat
        el.querySelector('#fl-status').textContent = 'Gespeichert ✓';
      } catch (e) {
        status.textContent = 'Fehler: ' + e.message;
      }
    });
  },
});
