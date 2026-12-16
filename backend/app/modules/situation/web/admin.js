// Admin-Seite „Lagebild“: was das Sprachmodell in jedem Gespräch erfährt
ErikaAdmin.registerPage({
  id: 'situation',
  title: 'Lagebild & Aktionen',
  icon: '🧭',
  async render(el) {
    const esc = ErikaAdmin.escapeHtml;
    const cfg = await ErikaAdmin.getConfig('situation');
    const r = await fetch('/situation/sources', { cache: 'no-store' });
    const sources = r.ok ? (await r.json()).sources || [] : [];
    const ra = await fetch('/situation/actions', { cache: 'no-store' });
    const actions = ra.ok ? (await ra.json()).actions || [] : [];
    const row = (s, cls = 'sit-src') => `
      <label style="display:flex;align-items:center;gap:10px;margin:6px 0;">
        <input type="checkbox" class="${cls}" data-id="${esc(s.id)}" style="width:auto;" ${s.enabled ? 'checked' : ''}>
        <span>${esc(s.name)}</span>
      </label>`;
    el.innerHTML = `
      <section class="module-card">
        <p style="margin:0 0 12px;color:var(--muted);font-size:0.9rem;">
          Erika bekommt in jedem Gespräch eine Kurzlage: Datum, Uhrzeit und nur, was gerade
          auffällt (Termin gleich, Müll morgen, Akku knapp). Details wie Wettervorhersage oder
          Fahrzeugstandort schlägt sie bei Bedarf nach (Aktion „Hausdaten nachschlagen“). Ist
          diese Aktion aus, gehen alle gewählten Daten in jedes Gespräch. Läuft das Sprachmodell
          in der Cloud, gehen diese Daten dorthin.
        </p>
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:12px;">
          <input id="sit-enabled" type="checkbox" style="width:auto;" ${cfg.enabled !== false ? 'checked' : ''}>
          <span><strong>Lagebild verwenden</strong></span>
        </label>
        <div id="sit-sources" style="padding-left:6px;">${sources.map(s => row(s)).join('') || '<em>Keine Quellen gefunden.</em>'}</div>
      </section>
      <section class="module-card">
        <p style="margin:0 0 12px;color:var(--muted);font-size:0.9rem;">
          Aktionen: Erika erledigt Dinge selbst, wenn man sie im Gespräch darum bittet oder ihr Angebot
          annimmt — egal wie man es formuliert („Wir brauchen noch Milch“, „Denk dran, dass …“).
          Jede Aktion steht im Protokoll.
        </p>
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:12px;">
          <input id="sit-actions-enabled" type="checkbox" style="width:auto;" ${cfg.actions_enabled !== false ? 'checked' : ''}>
          <span><strong>Aktionen erlauben</strong></span>
        </label>
        <div style="padding-left:6px;">${actions.map(a => row(a, 'sit-act')).join('') || '<em>Keine Aktionen verfügbar.</em>'}</div>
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
      const chosen = {}, acts = {};
      el.querySelectorAll('.sit-src').forEach(cb => { chosen[cb.dataset.id] = cb.checked; });
      el.querySelectorAll('.sit-act').forEach(cb => { acts[cb.dataset.id] = cb.checked; });
      try {
        await ErikaAdmin.saveConfig('situation', {
          enabled: el.querySelector('#sit-enabled').checked,
          sources: chosen,
          actions_enabled: el.querySelector('#sit-actions-enabled').checked,
          actions: acts,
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
        el.querySelector('#sit-preview-text').textContent = !p.enabled ? 'Lagebild ist ausgeschaltet.'
          : p.brief
            ? `In jedem Gespräch (Kurzlage):\n${p.text}\n(${p.chars} Zeichen)\n\n`
              + `Nur bei Bedarf über „nachschlagen“:\n${p.details}\n(${p.details_chars} Zeichen)`
            : `${p.text}\n\n(${p.chars} Zeichen)`;
        status.textContent = 'Vorschau zeigt den gespeicherten Stand.';
      } catch (e) {
        status.textContent = 'Fehler: ' + e.message;
      }
    });
  },
});
