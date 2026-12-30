// Admin-Seite „Erika Plus“: Charakter, Morgensendung und Wochenrückblick
ErikaAdmin.registerPage({
  id: 'plus',
  title: 'Erika Plus',
  icon: '⭐',
  async render(el) {
    const esc = ErikaAdmin.escapeHtml;
    const cfg = await ErikaAdmin.getConfig('plus');
    const info = await (await fetch('/plus/info', { cache: 'no-store' })).json();
    const on = info.features || {};
    let mine = { month: '', items: [] };
    try { const r = await fetch('/plus/overview', { cache: 'no-store' }); if (r.ok) mine = await r.json(); } catch (e) { /* Seite geht auch ohne */ }
    const used = mine.items.filter(i => i.used).sort((a, b) => b.used - a.used);
    const open = mine.items.filter(i => i.new);
    const line = i => `<li style="margin:7px 0;"><strong>${esc(i.label)}:</strong> ${esc(i.benefit)} <span style="color:var(--muted);">„${esc(i.example)}“</span></li>`;
    const list = rows => `<ul style="margin:6px 0 0;padding-left:18px;">${rows.map(line).join('')}</ul>`;
    const lock = id => (on[id] ? '' : ' disabled');
    const listen = (id, what) => (on[id] ? `<button type="button" class="secondary plus-try" data-what="${what}">Beispiel anzeigen</button>` : '');
    el.innerHTML = `
      ${info.licensed ? '' : `<section class="module-card"><p style="margin:0;">Diese Funktionen gehören zu <strong>Erika Plus</strong>.
        Trag deinen Lizenzcode unter „Konto und Edition“ ein, dann sind sie sofort da.</p></section>`}
      ${!mine.items.length ? '' : info.licensed ? `<section class="module-card">
        <div class="section-copy"><div class="section-title">Euer Erika Plus im ${esc(mine.month)}</div>
          <p>Gezählt wird nur auf eurem Gerät und nur, wie oft etwas genutzt wurde.</p></div>
        ${used.length ? `<p style="margin:0 0 10px;">${used.map(i => `${esc(i.label)} <strong>${Number(i.used)}×</strong>`).join(' · ')}</p>` : '<p style="margin:0 0 10px;">In diesem Monat noch nichts gezählt.</p>'}
        ${open.length ? `<div class="field-label">Noch nicht ausprobiert, sag einfach:</div>${list(open)}` : ''}
      </section>` : `<section class="module-card">
        <div class="section-copy"><div class="section-title">Das könnte Erika Plus bei euch</div>
          <p>Passend zu dem, was bei euch eingerichtet ist. So würdest du danach fragen:</p></div>${list(mine.items)}
      </section>`}
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Charakter</div>
          <p>So klingt Erika in Gesprächen und bei Meldungen. Zahlen und Fakten bleiben gleich, bei ernsten Themen lässt sie die Späße.
          Ohne Sprachmodell gilt der Charakter für Begrüßung, Dank und Abschied. Per Sprache: „Sei ein bisschen frecher“, „Sei wieder normal“.</p></div>
        <div>${(info.characters || []).map(c => `
          <label style="display:flex;align-items:flex-start;gap:10px;margin:8px 0;">
            <input type="radio" name="plus-char" value="${esc(c.id)}" style="width:auto;margin-top:4px;" ${c.id === (cfg.character || 'normal') ? 'checked' : ''}${lock('character')}>
            <span><strong>${esc(c.label)}</strong>, ${esc(c.about)}<br><span style="color:var(--muted);font-size:0.82rem;">„${esc(c.sample)}“</span></span>
          </label>`).join('')}</div>
      </section>
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Morgensendung</div>
          <p>Das Morgenbriefing als kleine Radiomoderation mit Wetter, Terminen und einem Witz. Per Sprache: „Mach deine Morgensendung“.</p></div>
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:10px;">
          <input id="plus-moderation" type="checkbox" style="width:auto;" ${cfg.moderation !== false ? 'checked' : ''}${lock('moderation')}>
          <span>Morgens so begrüßen, statt mit dem sachlichen Überblick</span></label>
        ${listen('moderation', 'moderation')}
      </section>
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Wochenrückblick</div>
          <p>Was im Haus los war, aus den Daten, die es bei euch gibt. Per Sprache: „Wie war unsere Woche?“</p></div>
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:10px;">
          <input id="plus-week" type="checkbox" style="width:auto;" ${cfg.week_review !== false ? 'checked' : ''}${lock('week_review')}>
          <span>Sonntags von selbst erzählen, um</span>
          <input id="plus-week-time" type="time" style="width:auto;" aria-label="Uhrzeit für den Wochenrückblick" value="${esc(cfg.week_review_time || '18:30')}"${lock('week_review')}></label>
        ${listen('week_review', 'week_review')}
      </section>
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Prognose</div>
          <p>Wann die Sonne für Auto, Waschmaschine und Trockner reicht und wann Tanken meist günstig ist. Sie steht am Display (unter „Strom“ oder als Kachel) und in der App unter „Zuhause“.
          Per Sprache: „Wann soll ich die Waschmaschine anmachen?“, „Wann soll ich tanken?“</p></div>
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:10px;">
          <input id="plus-forecast" type="checkbox" style="width:auto;" ${cfg.forecast_morning !== false ? 'checked' : ''}${lock('forecast')}>
          <span>In der Morgensendung sagen, wenn sich heute Waschen oder Laden mit Sonne lohnt</span></label>
        ${on.forecast ? '<button type="button" class="secondary" id="plus-forecast-show">Prognose ansehen</button><div id="plus-forecast-box" style="margin-top:14px;"></div>' : ''}
      </section>
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Gewohnheiten</div>
          <p>Erika merkt sich sechs Wochen lang, welche Lichter ihr wann schaltet, nur auf diesem Gerät. Wird eines fast jeden Tag zur selben Zeit geschaltet, fragt sie, ob sie das übernehmen soll,
          höchstens einmal pro Woche. Übernommenes steht in der App unter „Aufträge“ und lässt sich dort löschen. Per Sprache: „Welche Gewohnheiten hast du bemerkt?“, „Vergiss die Gewohnheit Flur“</p></div>
        <label style="display:flex;align-items:center;gap:10px;">
          <input id="plus-habits" type="checkbox" style="width:auto;" ${cfg.habits !== false ? 'checked' : ''}${lock('habits')}>
          <span>Gewohnheiten erkennen und vorschlagen</span></label>
      </section>
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Urlaubsmodus</div>
          <p>Seid ihr weg, schaltet Erika Licht im Dunkeln so, wie es an einem normalen Tag bei euch war, und meldet sich auf dem Handy, wenn zu Hause etwas passiert: Tür oder Fenster geht auf,
          Rauch, Gas oder Wasser, Klingel und Personen an den Kameras. Es geht nur, was bei euch vorhanden ist. Eine Alarmanlage ersetzt das nicht.
          Per Sprache: „Urlaubsmodus bis Sonntag“, „Wir sind wieder da“</p></div>
        ${on.holiday ? `<p id="plus-holiday-text" role="status" style="margin:0 0 10px;font-weight:700;">Lade…</p>
        <div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-bottom:12px;">
          <label>Von <input id="plus-holiday-from" type="date" style="width:auto;"></label>
          <label>bis <input id="plus-holiday-until" type="date" style="width:auto;"></label>
          <button type="button" class="secondary" id="plus-holiday-on">Einschalten</button>
          <button type="button" class="secondary" id="plus-holiday-off" hidden>Beenden</button></div>` : ''}
        <label style="display:flex;align-items:center;gap:10px;"><input id="plus-holiday-light" type="checkbox" style="width:auto;" ${cfg.holiday_light !== false ? 'checked' : ''}${lock('holiday')}>
          <span>Licht wie sonst auch schalten</span></label>
        ${on.holiday ? `<div style="margin:8px 0 0 28px;">
          <label style="display:flex;align-items:center;gap:10px;"><input id="plus-holiday-own" type="checkbox" style="width:auto;" ${cfg.holiday_own ? 'checked' : ''}>
            <span>Lampen selbst wählen (sonst nimmt Erika, was ihr abends meist anhabt)</span></label>
          <div id="plus-holiday-lamps" hidden style="margin:8px 0 0 28px;"></div></div>` : ''}
        <label style="display:flex;align-items:center;gap:10px;margin-top:8px;"><input id="plus-holiday-watch" type="checkbox" style="width:auto;" ${cfg.holiday_watch !== false ? 'checked' : ''}${lock('holiday')}>
          <span>Aufpassen und aufs Handy melden</span></label>
        <label style="display:flex;align-items:center;gap:10px;margin-top:8px;"><input id="plus-holiday-motion" type="checkbox" style="width:auto;" ${cfg.holiday_motion ? 'checked' : ''}${lock('holiday')}>
          <span>Auch Bewegung im Haus melden (nicht, wenn Haustiere zu Hause bleiben)</span></label>
      </section>
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Monatsbericht</div>
          <p>Stromkosten, Ersparnis und was sonst im Monat war. Er steht am Display (unter „Strom“ oder als Kachel) und in der App unter „Zuhause“. Per Sprache: „Zeig mir den Monatsbericht“.</p></div>
        <label style="display:flex;align-items:center;gap:10px;margin-bottom:10px;">
          <input id="plus-month" type="checkbox" style="width:auto;" ${cfg.month_report !== false ? 'checked' : ''}${lock('month_report')}>
          <span>Am Monatsersten Bescheid geben, um</span>
          <input id="plus-month-time" type="time" style="width:auto;" aria-label="Uhrzeit für den Monatsbericht" value="${esc(cfg.month_report_time || '10:00')}"${lock('month_report')}></label>
        ${on.month_report ? '<button type="button" class="secondary" id="plus-report-show">Bericht ansehen</button><div id="plus-report" style="margin-top:14px;"></div>' : ''}
      </section>
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Belege und Garantien</div>
          <p>Kassenbon in der App fotografieren: Erika sucht die Dinge mit Garantie heraus, lässt Lebensmittel weg und erinnert vier Wochen vor Ablauf. Steht keine Dauer auf dem Bon, gilt diese hier.
          24 Monate sind die gesetzliche Gewährleistung, 0 heißt keine. Bei jedem Beleg lässt sie sich einzeln ändern, auch per Sprache: „Der Toaster hat 5 Jahre Garantie“</p></div>
        <label style="display:flex;align-items:center;gap:10px;"><span>Garantie ohne Angabe</span>
          <input id="plus-warranty" type="number" min="0" max="120" step="1" style="width:90px;" value="${Number(cfg.warranty_months ?? 24)}"${lock('receipts')}><span>Monate</span></label>
      </section>
      <section class="module-card">
        <div class="section-copy"><div class="section-title">Das geht einfach per Sprache</div>
          <p><strong>Freie Wünsche:</strong> „Mach es gemütlich“, „Wir schauen einen Film“, „Mach eine Stimmung wie am Strand“. Erika schlägt etwas vor und wartet auf dein Ja.
          Nach dem dritten Ja zur selben Stimmung macht sie es gleich. „Mach es wieder wie vorher“ stellt das Licht zurück.</p>
          <p><strong>Gutenachtgeschichten:</strong> „Erzähl eine Gutenachtgeschichte mit …“ und einem Namen aus eurem Haus, am nächsten Abend „Wie geht die Geschichte weiter?“</p></div>
        <button type="button" class="secondary" id="plus-forget"${lock('wishes')}>Gemerkte Stimmungen vergessen</button>
      </section>
      <div class="stack-actions" style="align-items:center;padding:0 18px 18px;">
        <button type="button" class="primary" id="plus-save"${info.licensed ? '' : ' disabled'}>Speichern</button>
        <span id="plus-status" role="status" style="font-size:0.8rem;color:var(--muted);margin-left:10px;"></span>
      </div>
      <section class="module-card" id="plus-box" hidden><div class="field-label">Beispiel</div><p id="plus-text" style="margin:8px 0 0;"></p></section>`;
    const status = el.querySelector('#plus-status');
    el.querySelector('#plus-save').addEventListener('click', async () => {
      status.textContent = 'Speichere…';
      try {
        const lamps = [...el.querySelectorAll('#plus-holiday-lamps input')];
        const own = el.querySelector('#plus-holiday-own');
        if (own?.checked && lamps.length && !lamps.some(x => x.checked)) throw new Error('Bitte mindestens eine Lampe für den Urlaubsmodus wählen.');
        await ErikaAdmin.saveConfig('plus', {
          ...(own ? { holiday_own: own.checked } : {}),
          ...(own?.checked && lamps.length ? { holiday_lamps: lamps.filter(x => x.checked).map(x => x.value) } : {}),
          character: el.querySelector('input[name="plus-char"]:checked')?.value || 'normal',
          moderation: el.querySelector('#plus-moderation').checked,
          week_review: el.querySelector('#plus-week').checked,
          week_review_time: el.querySelector('#plus-week-time').value || '18:30',
          forecast_morning: el.querySelector('#plus-forecast').checked,
          habits: el.querySelector('#plus-habits').checked,
          holiday_light: el.querySelector('#plus-holiday-light').checked,
          holiday_watch: el.querySelector('#plus-holiday-watch').checked,
          holiday_motion: el.querySelector('#plus-holiday-motion').checked,
          month_report: el.querySelector('#plus-month').checked,
          month_report_time: el.querySelector('#plus-month-time').value || '10:00',
          warranty_months: Math.min(120, Math.max(0, Math.round(Number(el.querySelector('#plus-warranty').value || 24)))),
        });
        status.textContent = 'Gespeichert ✓';
      } catch (e) { status.textContent = 'Fehler: ' + e.message; }
    });
    const holiday = async body => {
      const text = el.querySelector('#plus-holiday-text');
      try {
        const r = await fetch('/plus/holiday', body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : { cache: 'no-store' });
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || r.status);
        text.textContent = d.said || d.text;
        el.querySelector('#plus-holiday-from').value = d.from;
        el.querySelector('#plus-holiday-until').value = d.until;
        el.querySelector('#plus-holiday-off').hidden = !d.on;
        el.querySelector('#plus-holiday-on').textContent = d.on ? 'Ändern' : 'Einschalten';
      } catch (e) { text.textContent = 'Fehler: ' + e.message; }
    };
    if (on.holiday) {
      el.querySelector('#plus-holiday-on').addEventListener('click', () => holiday({ on: true, from: el.querySelector('#plus-holiday-from').value, until: el.querySelector('#plus-holiday-until').value }));
      el.querySelector('#plus-holiday-off').addEventListener('click', () => holiday({ on: false }));
      holiday();
      const own = el.querySelector('#plus-holiday-own'), light = el.querySelector('#plus-holiday-light'), list = el.querySelector('#plus-holiday-lamps');
      const showLamps = async () => {
        own.disabled = !light.checked;
        list.hidden = !own.checked || !light.checked;
        if (list.hidden || list.querySelector('input')) return;
        list.textContent = 'Lade…';
        try {
          const r = await fetch('/plus/holiday/lamps', { cache: 'no-store' });
          const d = await r.json();
          if (!r.ok) throw new Error(d.detail || r.status);
          list.innerHTML = d.lamps.length ? `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:8px 18px;">${d.lamps.map(x => `
            <label style="display:flex;align-items:center;gap:10px;"><input type="checkbox" style="width:auto;" value="${esc(x.id)}" ${x.on ? 'checked' : ''}>
              <span>${esc(x.name)}${x.hint ? `<br><small style="color:var(--muted);">${esc(x.hint)}</small>` : ''}</span></label>`).join('')}</div>
            <p style="color:var(--muted);margin:10px 0 0;">Jede gewählte Lampe geht im Urlaub abends an. Steckdosen stehen hier, wenn sie in Erika unter „Licht“ geführt werden.</p>` : 'Keine Lampen gefunden.';
        } catch (e) { list.textContent = 'Fehler: ' + e.message; }
      };
      own.addEventListener('change', showLamps);
      light.addEventListener('change', showLamps);
      showLamps();
    }
    const showReport = async month => {
      const box = el.querySelector('#plus-report');
      box.textContent = 'Lade…';
      try {
        const r = await fetch('/plus/report' + (month ? '?month=' + encodeURIComponent(month) : ''), { cache: 'no-store' });
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || r.status);
        box.innerHTML = `
          <label class="field-label" for="plus-report-month">Monat</label>
          <select id="plus-report-month" class="field-select" style="max-width:240px;margin:4px 0 12px;">${d.months.map(m => `<option value="${esc(m.month)}"${m.month === d.month ? ' selected' : ''}>${esc(m.title)}</option>`).join('')}</select>
          ${[d.note, d.missing].filter(Boolean).map(t => `<p style="color:var(--muted);margin:0 0 10px;">${esc(t)}</p>`).join('')}
          ${d.empty ? '<p>Für diesen Monat ist noch nichts aufgezeichnet.</p>' : ''}
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;">${d.kpis.map(k => `
            <div><div class="field-label">${esc(k.label)}</div><div style="font-size:1.4rem;font-weight:800;">${esc(k.value)}</div>
              <div style="font-size:0.78rem;color:var(--muted);">${esc([k.hint, k.change && k.change.text].filter(Boolean).join(' · '))}</div></div>`).join('')}</div>
          ${d.tips.map(t => `<p style="margin:12px 0 0;">${esc(t)}</p>`).join('')}
          ${d.sections.map(s => `<div style="margin-top:14px;"><strong>${esc(s.title)}</strong><ul style="margin:4px 0 0;padding-left:18px;">${s.lines.map(l => `<li>${esc(l)}</li>`).join('')}</ul></div>`).join('')}`;
        box.querySelector('#plus-report-month').addEventListener('change', e => showReport(e.target.value));
      } catch (e) { box.textContent = 'Der Bericht lässt sich gerade nicht laden.'; }
    };
    el.querySelector('#plus-forecast-show')?.addEventListener('click', async () => {
      const box = el.querySelector('#plus-forecast-box');
      box.textContent = 'Lade…';
      try {
        const r = await fetch('/plus/forecast', { cache: 'no-store' });
        if (!r.ok) throw new Error(r.status);
        const d = await r.json(), s = d.solar || {};
        const row = (a, b) => `<li style="margin:5px 0;"><strong>${esc(a)}:</strong> ${esc(b)}</li>`;
        box.innerHTML = `${s.missing ? `<p>${esc(s.missing)}</p>` : ''}
          ${s.days ? `<div class="field-label">Sonnenstrom</div><ul style="padding-left:18px;">${s.days.map(x => row(x.name, `${String(x.kwh).replace('.', ',')} kWh, davon übrig ${String(x.over).replace('.', ',')} kWh`)).join('')}</ul>
            <div class="field-label">Wann lohnt es sich?</div><ul style="padding-left:18px;">${s.cards.map(t => row(t.name, t.text)).join('')}</ul>${s.accuracy ? `<p style="color:var(--muted);">${esc(s.accuracy.text)}</p>` : ''}` : ''}
          ${d.fuel.length ? `<div class="field-label">Tanken</div><ul style="padding-left:18px;">${d.fuel.map(f => row(f.station || f.label, f.text)).join('')}</ul>` : ''}
          ${d.empty ? '<p>Dafür braucht es eine Solaranlage oder eine ausgewählte Tankstelle.</p>' : ''}`;
      } catch (e) { box.textContent = 'Die Prognose lässt sich gerade nicht laden.'; }
    });
    el.querySelector('#plus-report-show')?.addEventListener('click', () => showReport(''));
    el.querySelectorAll('.plus-try').forEach(btn => btn.addEventListener('click', async () => {
      status.textContent = 'Erika schreibt, das dauert bis zu einer halben Minute…';
      btn.disabled = true;
      try {
        const r = await fetch('/plus/example/' + btn.dataset.what, { method: 'POST' });
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || r.status);
        el.querySelector('#plus-box').hidden = false;
        el.querySelector('#plus-text').textContent = d.text;
        el.querySelector('#plus-box').scrollIntoView({ block: 'nearest' });
        status.textContent = '';
      } catch (e) { status.textContent = 'Fehler: ' + e.message; }
      btn.disabled = false;
    }));
    el.querySelector('#plus-forget').addEventListener('click', async () => {
      const r = await fetch('/plus/wishes', { method: 'DELETE' });
      status.textContent = r.ok ? 'Vergessen ✓' : 'Das hat nicht geklappt.';
    });
  },
});
