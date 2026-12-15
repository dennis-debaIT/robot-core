// HA-Wächter: Schalter und Protokoll der Eingriffe
ErikaAdmin.registerPage({
  id: 'ha_watchdog',
  title: 'HA-Wächter',
  icon: '🩺',
  async render(el) {
    const esc = ErikaAdmin.escapeHtml;
    const cfg = await ErikaAdmin.getConfig('ha_watchdog');
    let st = { log: [] };
    try { st = await (await fetch('/ha-watchdog/status', { cache: 'no-store' })).json(); } catch (_) {}
    const rows = (st.log || []).map(e => {
      const when = new Date(e.at).toLocaleString('de-DE', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
      return `<li style="margin-bottom:6px;"><b>${esc(when)}</b> · ${esc(e.target)} — ${esc(e.result)}<br>
              <span style="color:var(--muted);font-size:0.85em;">${esc(e.reason)}</span></li>`;
    }).join('');
    el.innerHTML = `
      <section class="module-card">
        <p style="margin:0;color:var(--muted);font-size:0.9rem;">Erika prüft alle 5 Minuten, ob eine Integration in Home Assistant hängt, und lädt sie dann neu.
        Sie greift nur bei sicheren Anzeichen ein: Home Assistant meldet die Integration seit 30 Minuten als
        fehlgeschlagen, bei einem Roboter meldet eine Integration „reinigt“, während die andere seitdem
        schweigt, oder ein Saugroboter putzt, aber seine Integration meldet seit 15 Minuten nichts mehr. Je Integration höchstens einmal in 6 Stunden; jeder Eingriff kommt als Meldung.</p>
        <label style="display:flex;align-items:center;gap:10px;margin:12px 0 0;">
          <input type="checkbox" id="hw-enabled" style="width:auto;" ${cfg.enabled !== false ? 'checked' : ''}>
          <span><strong>Hängende Integrationen automatisch neu laden</strong></span>
        </label>
      </section>
      <div class="stack-actions" style="align-items:center;padding:0 18px 18px;">
        <button type="button" class="primary" id="hw-save">Speichern</button>
        <span id="hw-status" style="font-size:0.8rem;color:var(--muted);margin-left:10px;"></span>
      </div>
      <section class="module-card">
        <h3>Letzte Eingriffe</h3>
        ${rows ? `<ul style="padding-left:18px;">${rows}</ul>` : '<p style="color:var(--muted);">Bisher keine.</p>'}
        ${st.checked_at ? `<p style="color:var(--muted);font-size:0.85em;">Zuletzt geprüft: ${esc(new Date(st.checked_at).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }))} Uhr</p>` : ''}
      </section>`;
    el.querySelector('#hw-save').onclick = async () => {
      const s = el.querySelector('#hw-status');
      try {
        await ErikaAdmin.saveConfig('ha_watchdog', { enabled: el.querySelector('#hw-enabled').checked });
        s.textContent = 'Gespeichert ✓';
      } catch (_) { s.textContent = 'Speichern fehlgeschlagen'; }
    };
  },
});
