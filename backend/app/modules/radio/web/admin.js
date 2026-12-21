// Admin-Seite „Radio“: Lautsprecher und Lieblingssender
ErikaAdmin.registerPage({
  id: 'radio',
  title: 'Radio',
  icon: '📻',
  async render(el) {
    const esc = ErikaAdmin.escapeHtml;
    let cfg = await ErikaAdmin.getConfig('radio');
    let favs = Array.isArray(cfg.favorites) ? cfg.favorites.slice() : [];
    let players = [];
    try {
      const r = await fetch('/radio/players', { cache: 'no-store' });
      players = r.ok ? (await r.json()).items || [] : [];
    } catch {}
    el.innerHTML = `
      <section class="module-card">
        <p style="margin:0 0 12px;color:var(--muted);font-size:0.9rem;">
          Erika spielt Radiosender über einen Lautsprecher aus Home Assistant (Google Cast, Sonos, …).
          Sprich z.&nbsp;B. „Spiel Radio Bob“, „Mach das Radio in der Küche an“, „Was läuft gerade?“ oder „Radio aus“.
          Solange Radio läuft, zeigt das Display Senderlogo bzw. Albumcover mit Sender, Interpret und Titel.
          Für die Sendersuche geht nur der Sendername an das freie Verzeichnis radio-browser.info.
        </p>
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:12px;">
          <input id="radio-enabled" type="checkbox" style="width:auto;" ${cfg.enabled !== false ? 'checked' : ''}>
          <span><strong>Radio verwenden</strong></span>
        </label>
        <div class="field-label">Standard-Lautsprecher</div>
        <select id="radio-player" class="field-input">
          <option value="">Erika selbst (Display bzw. Browser, in dem gefragt wurde)</option>
          ${players.map(p => `<option value="${esc(p.entity_id)}" ${p.entity_id === cfg.player ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}
        </select>
        <p style="color:var(--muted);font-size:0.85rem;margin:6px 0 0;">
          Mit „… in der Küche“ o.&nbsp;ä. spielt Erika auf dem passenden Home-Assistant-Lautsprecher.
          ${players.length ? '' : 'In Home Assistant wurden keine Lautsprecher gefunden.'}
        </p>
      </section>
      <section class="module-card">
        <div class="field-label">Lieblingssender</div>
        <div id="radio-favs"></div>
        <div class="field-label" style="margin-top:14px;">Sender suchen</div>
        <div style="display:flex;gap:8px;">
          <input id="radio-q" class="field-input" type="text" placeholder="z. B. Radio Bob, SWR3, hr3 …">
          <button type="button" class="secondary" id="radio-search">Suchen</button>
        </div>
        <div id="radio-results" style="margin-top:8px;"></div>
      </section>
      <div class="stack-actions" style="align-items:center;padding:0 18px 18px;">
        <button type="button" class="primary" id="radio-save">Speichern</button>
        <button type="button" class="secondary" id="radio-stop">Radio aus</button>
        <span id="radio-status" style="font-size:0.8rem;color:var(--muted);margin-left:10px;"></span>
      </div>`;
    const status = el.querySelector('#radio-status');
    const row = (s, i, isFav) => `
      <div style="display:flex;align-items:center;gap:10px;padding:6px 0;border-bottom:1px solid var(--line, #2a2f55);">
        ${s.logo ? `<img src="${esc(s.logo)}" alt="" referrerpolicy="no-referrer" style="width:32px;height:32px;object-fit:contain;border-radius:6px;background:#fff1;" onerror="this.style.visibility='hidden'">`
                 : '<span style="width:32px;text-align:center;">📻</span>'}
        <span style="flex:1;">${esc(s.name)}${s.country ? ` <span style="color:var(--muted);font-size:0.8rem;">${esc(s.country)}</span>` : ''}</span>
        <button type="button" class="secondary" data-play="${isFav ? 'f' : 'r'}${i}">▶ Probe</button>
        ${isFav ? `<button type="button" class="secondary" data-up="${i}" ${i === 0 ? 'disabled' : ''}>↑</button>
                   <button type="button" class="secondary" data-del="${i}">Entfernen</button>`
                : `<button type="button" class="secondary" data-add="${i}">+ Lieblingssender</button>`}
      </div>`;
    let results = [];
    let probe = null;     // Probe im Admin-Browser (Lautsprecher „Erika selbst“)
    const drawFavs = () => {
      el.querySelector('#radio-favs').innerHTML = favs.length
        ? favs.map((f, i) => row(f, i, true)).join('')
        : '<em style="color:var(--muted);">Noch keine — unten suchen und hinzufügen. Der erste ist der Standard für „Mach das Radio an“.</em>';
    };
    const drawResults = () => {
      el.querySelector('#radio-results').innerHTML = results.map((s, i) => row(s, i, false)).join('');
    };
    drawFavs();
    const search = async () => {
      const q = el.querySelector('#radio-q').value.trim();
      if (q.length < 2) return;
      el.querySelector('#radio-results').textContent = 'Suche …';
      try {
        const r = await fetch('/radio/search?q=' + encodeURIComponent(q), { cache: 'no-store' });
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || r.status);
        results = d.items || [];
        if (!results.length) { el.querySelector('#radio-results').textContent = 'Nichts gefunden.'; return; }
        drawResults();
      } catch (e) {
        el.querySelector('#radio-results').textContent = 'Fehler: ' + e.message;
      }
    };
    el.querySelector('#radio-search').addEventListener('click', search);
    el.querySelector('#radio-q').addEventListener('keydown', e => { if (e.key === 'Enter') search(); });
    el.addEventListener('click', async e => {
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.add !== undefined) {
        const s = results[+b.dataset.add];
        if (s && !favs.some(f => f.url === s.url)) favs.push({ name: s.name, url: s.url, logo: s.logo });
        drawFavs(); status.textContent = 'Noch nicht gespeichert';
      } else if (b.dataset.del !== undefined) {
        favs.splice(+b.dataset.del, 1); drawFavs(); status.textContent = 'Noch nicht gespeichert';
      } else if (b.dataset.up !== undefined) {
        const i = +b.dataset.up; [favs[i - 1], favs[i]] = [favs[i], favs[i - 1]]; drawFavs();
        status.textContent = 'Noch nicht gespeichert';
      } else if (b.dataset.play !== undefined) {
        const src = b.dataset.play[0] === 'f' ? favs : results;
        const s = src[+b.dataset.play.slice(1)];
        const player = el.querySelector('#radio-player').value;
        status.textContent = 'Starte …';
        try {
          const r = await fetch('/radio/play', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                body: JSON.stringify({ station: s, player: player || 'erika', client_id: 'admin' }) });
          const d = await r.json();
          if (!r.ok) { status.textContent = 'Fehler: ' + (d.detail || r.status); return; }
          if (probe) { probe.pause(); probe = null; }
          if (!player) {
            probe = new Audio('/radio/stream?t=' + Date.now());
            await probe.play();
          }
          status.textContent = `▶ ${s.name}`;
        } catch (err) { status.textContent = 'Fehler: ' + err.message; }
      }
    });
    el.querySelector('#radio-stop').addEventListener('click', async () => {
      if (probe) { probe.pause(); probe.removeAttribute('src'); probe = null; }
      await fetch('/radio/stop', { method: 'POST' });
      status.textContent = 'Radio aus';
    });
    el.querySelector('#radio-save').addEventListener('click', async () => {
      status.textContent = 'Speichere…';
      try {
        cfg = await ErikaAdmin.saveConfig('radio', {
          enabled: el.querySelector('#radio-enabled').checked,
          player: el.querySelector('#radio-player').value,
          favorites: favs,
        });
        favs = (cfg.favorites || []).slice(); drawFavs();
        status.textContent = 'Gespeichert ✓';
      } catch (e) { status.textContent = 'Fehler: ' + e.message; }
    });
  },
});
