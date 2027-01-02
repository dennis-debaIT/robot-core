// Admin-Seite „Strom je Gerät“: was an welcher Messsteckdose hängt, was es kostet, wer beobachtet wird.
ErikaAdmin.registerPage({
  id: 'plugs',
  title: 'Strom je Gerät',
  icon: '🔌',
  render: async function show(el) {
    const esc = ErikaAdmin.escapeHtml;
    const r = await fetch('/plugs', { cache: 'no-store' });
    if (!r.ok) { el.innerHTML = '<section class="module-card"><p>Die Steckdosen konnten nicht geladen werden.</p></section>'; return; }
    const d = await r.json(), num = (x, n = 0) => Number(x).toLocaleString('de-DE', { minimumFractionDigits: n, maximumFractionDigits: n });
    const kinds = { cool: 'Kühlgerät', program: 'Waschmaschine, Trockner, Spülmaschine', always: 'Läuft dauernd (Router, Aquarium …)', heat: 'Backofen, Bügeleisen, Heizlüfter', other: 'Anderes Gerät' };
    const facts = x => [x.on === false ? 'Steckdose aus' : x.lost ? 'Steckdose antwortet nicht' : x.watt === null ? 'kein Messwert' : `gerade ${num(x.watt, x.watt < 10 ? 1 : 0)} W`,
      x.kwh_day !== null ? `${num(x.kwh_day, 2)} kWh am Tag` : null, x.cost_year !== null ? `etwa ${num(x.cost_year)} € im Jahr` : x.kwh_year !== null ? `etwa ${num(x.kwh_year)} kWh im Jahr` : null,
      x.standby ? `Standby ${num(x.standby)} W` : null,
      x.last ? `letzter Lauf ${x.last.cost === null ? `${num(x.last.kwh, 1)} kWh` : `${num(x.last.cost, 2)} €`}` : null, x.learning ? 'lernt noch' : null].filter(Boolean).join(' · ');
    const check = (cls, on, label) => `<label style="display:flex;gap:8px;align-items:center;margin:0;"><input type="checkbox" class="${cls}" style="width:auto;" ${on ? 'checked' : ''}> ${label}</label>`;
    const watched = k => k !== 'program' && k !== 'other';
    const row = x => `<section class="module-card p-row" data-id="${esc(x.id)}">
      ${x.alert ? `<p style="margin:0 0 10px;color:var(--warning);font-weight:600;">${esc(x.alert)}</p>` : ''}
      <div style="display:flex;gap:10px;flex-wrap:wrap;">
        <div style="flex:1 1 200px;"><label style="display:block;">Was hängt daran?</label><input class="p-name" aria-label="Was hängt daran?" style="width:100%;" value="${esc(x.name)}" maxlength="60" placeholder="Gefrierschrank"></div>
        <div style="flex:1 1 220px;"><label style="display:block;">Art</label><select class="p-kind" aria-label="Art" style="width:100%;">${Object.entries(kinds).map(([k, v]) => `<option value="${k}" ${x.kind === k ? 'selected' : ''}>${v}</option>`).join('')}</select></div>
      </div>
      <p style="margin:8px 0;color:var(--muted);font-size:0.9rem;">${esc(facts(x))}<br>${esc(x.id)}</p>
      <div style="display:flex;gap:18px;flex-wrap:wrap;align-items:center;">
        <span class="p-watchbox" ${watched(x.kind) ? '' : 'hidden'}>${check('p-watch', x.watch, 'Auffälliges melden')}</span>
        <label class="p-hoursbox" style="margin:0;" ${x.kind === 'heat' ? '' : 'hidden'}>Nachfragen nach <input type="number" class="p-hours" min="1" max="12" value="${Number(x.limit)}" style="width:70px;display:inline-block;"> Stunden</label>
        <span class="p-donebox" ${x.kind === 'program' ? '' : 'hidden'}>${check('p-done', x.done, 'Bescheid sagen, wenn fertig')}</span>
        <button type="button" class="secondary p-save">Speichern</button><span class="p-msg" role="status" style="color:var(--muted);"></span></div></section>`;
    el.innerHTML = `
      <section class="module-card">
        ${check('p-on', d.enabled, '<strong>Messsteckdosen auswerten</strong>')}
        <div style="height:8px;"></div>${check('p-alerts', d.alerts, 'Aufs Handy melden, wenn etwas auffällt')}
        <p style="margin:12px 0 0;color:var(--muted);font-size:0.9rem;">Steckdosen mit Strommessung findet Erika von selbst, sobald sie in Home Assistant eingerichtet sind. Du sagst nur, was daran hängt.
          ${d.plus ? 'Nach etwa zehn Tagen kennt sie den üblichen Verbrauch von Kühlgeräten und Dauerläufern. Sie meldet sich, wenn er drei Tage lang deutlich höher liegt, ein Kühlgerät ohne Pause läuft oder gar nicht mehr anspringt.' : 'Kosten, Verbrauch über Tage und Meldungen bei Mehrverbrauch gibt es mit Erika Plus. Ist die Steckdose eines Kühlgeräts aus, warnt Erika immer.'} Läuft ein Backofen oder Bügeleisen ungewöhnlich lange, fragt sie nach.
          ${d.plus && !d.price ? ' Für Euro-Beträge fehlt noch der Strompreis, den trägst du unter „Energie“ ein.' : ''}</p>
        <span class="p-head" role="status" style="color:var(--muted);"></span>
      </section>
      ${d.devices.length ? d.devices.map(row).join('') : d.enabled ? '<section class="module-card"><p style="margin:0;">Noch keine Steckdose mit Strommessung gefunden.</p></section>' : ''}`;
    for (const [cls, key] of [['.p-on', 'enabled'], ['.p-alerts', 'alerts']]) {
      el.querySelector(cls).onchange = async e => {
        const msg = el.querySelector('.p-head');
        try { await ErikaAdmin.saveConfig('plugs', { [key]: e.target.checked }); if (key === 'enabled') await show(el); else msg.textContent = 'Gespeichert.'; }
        catch (x) { e.target.checked = !e.target.checked; msg.textContent = x.message; }
      };
    }
    el.querySelectorAll('.p-row').forEach(box => {
      const x = d.devices.find(y => y.id === box.dataset.id), q = s => box.querySelector(s);
      q('.p-kind').onchange = e => { q('.p-watchbox').hidden = !watched(e.target.value); q('.p-hoursbox').hidden = e.target.value !== 'heat'; q('.p-donebox').hidden = e.target.value !== 'program'; };
      q('.p-save').onclick = async () => {
        const body = { name: q('.p-name').value.trim(), watch: q('.p-watch').checked };
        if (q('.p-kind').value !== x.kind) body.kind = q('.p-kind').value;
        if (!q('.p-hoursbox').hidden && Number(q('.p-hours').value) !== x.limit) body.hours = Number(q('.p-hours').value);
        if (!q('.p-donebox').hidden || x.done) body.done = !q('.p-donebox').hidden && q('.p-done').checked;
        try {
          const res = await fetch('/plugs/' + encodeURIComponent(x.id), { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
          if (!res.ok) throw new Error((await res.json()).detail || 'Das ging nicht.');
          await show(el);
        } catch (e) { q('.p-msg').textContent = e.message; }
      };
    });
  },
});
