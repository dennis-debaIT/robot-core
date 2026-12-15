// Admin-Seite „Lagebild“: was das Sprachmodell in jedem Gespräch erfährt
ErikaAdmin.registerPage({
  id: 'situation',
  title: 'Lagebild',
  icon: '🧭',
  async render(el) {
    const esc = ErikaAdmin.escapeHtml;
    const cfg = await ErikaAdmin.getConfig('situation');
    const r = await fetch('/situation/sources', { cache: 'no-store' });
    const sources = r.ok ? (await r.json()).sources || [] : [];
    const row = s => `
      <label style="display:flex;align-items:center;gap:10px;margin:6px 0;">
        <input type="checkbox" class="sit-src" data-id="${esc(s.id)}" style="width:auto;" ${s.enabled ? 'checked' : ''}>
        <span>${esc(s.name)}</span>
      </label>`;
    el.innerHTML = `
      <section class="module-card">
        <p style="margin:0 0 12px;color:var(--muted);font-size:0.9rem;">
          Erika bekommt in jedem Gespräch ein kurzes Lagebild: Datum und Uhrzeit sowie die
          hier gewählten Daten. So kann sie Fragen wie „Brauche ich morgen einen Schirm?“
          direkt beantworten. Läuft das Sprachmodell in der Cloud, gehen diese Daten bei
          jedem Gespräch dorthin.
        </p>
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:12px;">
          <input id="sit-enabled" type="checkbox" style="width:auto;" ${cfg.enabled !== false ? 'checked' : ''}>
          <span><strong>Lagebild verwenden</strong></span>
        </label>
        <div id="sit-sources" style="padding-left:6px;">${sources.map(row).join('') || '<em>Keine Quellen gefunden.</em>'}</div>
      </section>
      <div class="stack-actions" style="align-items:center;padding:0 18px 18px;">
        <button type="button" class="primary" id="sit-save">Speichern</button>
        <button type="button" class="secondary" id="sit-preview">Vorschau</button>
        <span id="sit-status" style="font-size:0.8rem;color:var(--muted);margin-left:10px;"></span>
      </div>
      <section class="module-card" id="sit-preview-box" hidden>
        <div class="field-label">So sieht Erika die Lage gerade</div>
        <pre id="sit-preview-text" style="white-space:pre-wrap;font-size:0.85rem;margin:8px 0 0;"></pre>
      </section>`;
    const status = el.querySelector('#sit-status');
    el.querySelector('#sit-save').addEventListener('click', async () => {
      status.textContent = 'Speichere…';
      const chosen = {};
      el.querySelectorAll('.sit-src').forEach(cb => { chosen[cb.dataset.id] = cb.checked; });
      try {
        await ErikaAdmin.saveConfig('situation', {
          enabled: el.querySelector('#sit-enabled').checked,
          sources: chosen,
        });
        status.textContent = 'Gespeichert ✓';
      } catch (e) {
        status.textContent = 'Fehler: ' + e.message;
      }
    });
    el.querySelector('#sit-preview').addEventListener('click', async () => {
      status.textContent = 'Lade Vorschau…';
      try {
        const p = await (await fetch('/situation/preview', { cache: 'no-store' })).json();
        el.querySelector('#sit-preview-box').hidden = false;
        el.querySelector('#sit-preview-text').textContent =
          p.enabled ? `${p.text}\n\n(${p.chars} Zeichen)` : 'Lagebild ist ausgeschaltet.';
        status.textContent = 'Vorschau zeigt den gespeicherten Stand.';
      } catch (e) {
        status.textContent = 'Fehler: ' + e.message;
      }
    });
  },
});
