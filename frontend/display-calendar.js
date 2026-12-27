/* Kalender bearbeiten (display.html): anlegen, ändern, löschen, Tagesansicht.
 *
 * Nutzt GET /calendar/writable und POST /calendar/event[/update|/delete].
 * Datum und Uhrzeit laufen über große Tasten statt über die Auswahlfenster des
 * Browsers, die im Kiosk klein und je nach Gerät verschieden sind.
 */
(function () {
  'use strict';

  const DAYS = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
  const MONTHS = ['Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember'];
  const REPEAT = [['', 'Nie'], ['daily', 'Täglich'], ['weekly', 'Wöchentlich'], ['biweekly', 'Alle 2 Wochen'], ['monthly', 'Monatlich'], ['yearly', 'Jährlich']];

  const REMIND = [['', 'Keine'], ['0', 'Zum Beginn'], ['10', '10 Min vorher'], ['30', '30 Min vorher'], ['60', '1 Stunde vorher'], ['120', '2 Stunden vorher'], ['1440', '1 Tag vorher'], ['10080', '1 Woche vorher']];
  const REMIND_DAY = [['', 'Keine'], ['0', 'Am Tag, 8 Uhr'], ['1440', 'Am Vortag, 18 Uhr'], ['2880', '2 Tage vorher, 18 Uhr'], ['10080', '1 Woche vorher, 18 Uhr']];

  let _cals = { list: [], people: [], standard: null, at: 0 };
  let _f = null;          // offenes Formular
  let _busy = false;
  let _open = null;       // Termin im offenen Detail-Fenster (die Listen dahinter werden alle paar Minuten neu gefüllt)

  const pad = n => String(n).padStart(2, '0');
  const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const at = (d, min) => `${iso(d)}T${pad(Math.floor(min / 60))}:${pad(min % 60)}:00`;
  const day = s => { const [y, m, d] = s.slice(0, 10).split('-').map(Number); return new Date(y, m - 1, d); };
  const plus = (d, n) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + n);
  const long = d => d.toLocaleDateString('de-DE', { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric' });

  const css = document.createElement('style');
  css.textContent = `
    .cf-back { position:fixed; inset:0; z-index:9100; display:none; overflow-y:auto; padding:24px 20px 340px;
      background:rgba(0,0,0,0.5); backdrop-filter:blur(3px); }
    .cf-card { width:min(620px,100%); margin:0 auto; background:var(--surface); color:var(--text);
      border:1px solid var(--border); border-radius:16px; padding:20px 22px; box-shadow:0 20px 60px rgba(0,0,0,0.35); }
    .cf-head { display:flex; align-items:center; gap:12px; margin-bottom:14px; font-size:1.1rem; font-weight:800; }
    .cf-head span { flex:1; overflow-wrap:anywhere; }
    .cf-line { display:flex; flex-wrap:wrap; align-items:center; gap:8px; padding:8px 0; }
    .cf-label { flex:0 0 84px; color:var(--muted); font-size:0.82rem; }
    .cf-set { flex:1 1 0; min-width:0; display:flex; flex-wrap:wrap; gap:8px; }
    .cf-in { flex:1 1 240px; min-width:0; box-sizing:border-box; padding:12px 14px; border-radius:10px; font:inherit;
      font-size:1rem; background:var(--surface2); color:var(--text); border:1px solid var(--border); }
    textarea.cf-in { min-height:66px; resize:none; }
    .cf-btn { min-height:44px; padding:0 14px; border-radius:10px; font:inherit; font-size:0.88rem; font-weight:600;
      cursor:pointer; background:var(--surface2); color:var(--text); border:1px solid var(--border); }
    .cf-btn:active { filter:brightness(0.92); }
    .cf-btn.on { border-color:var(--accent); color:var(--accent); }
    .cf-btn.go { background:var(--accent); border-color:var(--accent); color:var(--bg); font-weight:800; }
    .cf-btn.bad { color:var(--danger); border-color:var(--danger); }
    .cf-btn:disabled { opacity:0.5; }
    .cf-time { min-width:74px; text-align:center; font-size:1.15rem; font-weight:800; font-variant-numeric:tabular-nums; }
    .cf-foot { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:10px; margin-top:14px; }
    .cf-msg { color:var(--danger); font-size:0.86rem; padding-top:8px; }
    .cf-hint { color:var(--muted); font-size:0.8rem; line-height:1.4; padding-top:6px; }
    .cf-grid { display:grid; grid-template-columns:repeat(7,1fr); gap:4px; width:100%; }
    .cf-grid .cf-btn { padding:0; }
    .cf-grid div { text-align:center; color:var(--muted); font-size:0.74rem; }
    .cf-ev { display:flex; gap:12px; align-items:center; padding:12px; margin-bottom:6px; border-radius:10px;
      background:var(--surface2); cursor:pointer; }
    .cf-dot { width:10px; height:10px; border-radius:50%; flex-shrink:0; }`;
  document.head.appendChild(css);

  function box() {
    let b = document.getElementById('cal-form');
    if (!b) {
      b = document.createElement('div');
      b.id = 'cal-form';
      b.className = 'cf-back';
      b.addEventListener('focusin', e => { if (e.target.matches('.cf-in')) setTimeout(() => e.target.scrollIntoView({ block: 'center' }), 50); });
      document.body.appendChild(b);
    }
    return b;
  }

  function close() { box().style.display = 'none'; _f = null; if (typeof _hideVkb === 'function') _hideVkb(); }

  function show(html) { const b = box(); const top = b.scrollTop; b.innerHTML = `<div class="cf-card" role="dialog" aria-modal="true">${html}</div>`; b.style.display = 'block'; b.scrollTop = top; }

  async function calendars(fresh) {
    if (!fresh && _cals.at && Date.now() - _cals.at < 600000) return _cals;
    try {
      const d = await fetchJson('/calendar/writable', { cache: 'no-store' });
      _cals = { list: d.calendars || [], people: d.people || [], standard: d.default, at: Date.now() };
    } catch { /* alter Stand bleibt */ }
    return _cals;
  }

  // ── Formular ──────────────────────────────────────────────
  async function create(dateKey) {
    const c = await calendars(false);
    if (!c.list.length) { info('Es gibt keinen Kalender, in den ich schreiben darf. Eingerichtet wird er in Home Assistant.'); return; }
    const now = new Date();
    const d = dateKey ? day(dateKey) : now;
    let from = iso(d) === iso(now) ? (now.getHours() + 1) * 60 : 600;
    if (from > 1380) from = 1380;
    _f = { title: '', allDay: false, d1: d, d2: d, from, to: Math.min(from + 60, 1439), cal: c.standard || c.list[0].entity_id,
      location: '', description: '', repeat: '', remind: '', people: [], more: false, pick: null, ev: null };
    draw();
  }

  async function edit(ev) {
    const c = await calendars(false);
    closeCalEventDetail();
    const allDay = !!ev.is_allday;
    const s = allDay ? day(ev.start) : new Date(ev.start);
    let e = ev.end ? (allDay ? plus(day(ev.end), -1) : new Date(ev.end)) : s;
    if (e < s) e = s;
    _f = { title: ev.title || '', allDay, d1: day(iso(s)), d2: day(iso(e)),
      from: allDay ? 600 : s.getHours() * 60 + s.getMinutes(), to: allDay ? 660 : e.getHours() * 60 + e.getMinutes(),
      cal: ev.entity_id, location: ev.location || '', description: ev.description || '', repeat: '',
      remind: ev.remind == null ? '' : String(ev.remind), people: [...(ev.people || [])],
      more: !!(ev.location || ev.description), pick: null, ev };
    if (!c.list.some(x => x.entity_id === ev.entity_id)) _f.fixedCal = ev.calendar || ev.entity_id;
    draw();
  }

  function keep() {
    for (const [id, key] of [['cf-title', 'title'], ['cf-loc', 'location'], ['cf-desc', 'description']]) {
      const el = document.getElementById(id);
      if (el && _f) _f[key] = el.value;
    }
  }

  function grid() {
    const cur = _f.pick === 'd1' ? _f.d1 : _f.d2;
    const m = _f.view;
    const lead = (new Date(m.getFullYear(), m.getMonth(), 1).getDay() + 6) % 7;
    const count = new Date(m.getFullYear(), m.getMonth() + 1, 0).getDate();
    let cells = DAYS.map(x => `<div>${x}</div>`).join('') + '<span></span>'.repeat(lead);
    for (let i = 1; i <= count; i++) {
      const d = new Date(m.getFullYear(), m.getMonth(), i);
      cells += `<button class="cf-btn${iso(d) === iso(cur) ? ' on' : ''}" onclick="_cal._day('${iso(d)}')">${i}</button>`;
    }
    return `<div class="cf-line"><button class="cf-btn" onclick="_cal._view(-1)" aria-label="Monat zurück">‹</button>
      <div style="flex:1;text-align:center;font-weight:700;">${MONTHS[m.getMonth()]} ${m.getFullYear()}</div>
      <button class="cf-btn" onclick="_cal._view(1)" aria-label="Monat vor">›</button></div><div class="cf-grid">${cells}</div>`;
  }

  function timeRow(label, key) {
    const b = (n, t) => `<button class="cf-btn" onclick="_cal._time('${key}',${n})">${t}</button>`;
    return `<div class="cf-line"><div class="cf-label">${label}</div>${b(-60, '−1 h')}${b(-5, '−5')}
      <div class="cf-time">${pad(Math.floor(_f[key] / 60))}:${pad(_f[key] % 60)}</div>${b(5, '+5')}${b(60, '+1 h')}</div>`;
  }

  function dateRow(label, key) {
    return `<div class="cf-line"><div class="cf-label">${label}</div>
      <button class="cf-btn" onclick="_cal._shift('${key}',-1)" aria-label="Tag zurück">‹</button>
      <button class="cf-btn${_f.pick === key ? ' on' : ''}" style="flex:1;" onclick="_cal._pick('${key}')">${long(_f[key])}</button>
      <button class="cf-btn" onclick="_cal._shift('${key}',1)" aria-label="Tag vor">›</button></div>${_f.pick === key ? grid() : ''}`;
  }

  function remindText(value, allDay) {
    if (value == null || value === '') return '';
    const known = (allDay ? REMIND_DAY : REMIND).find(x => x[0] === String(value));
    if (known) return known[1];
    const n = Number(value), many = (k, one, more) => `${k} ${k === 1 ? one : more} vorher`;
    return n % 1440 === 0 ? many(n / 1440, 'Tag', 'Tage') : n % 60 === 0 ? many(n / 60, 'Stunde', 'Stunden') : `${n} Min vorher`;
  }

  function remindRow(f) {
    const items = f.allDay ? REMIND_DAY : REMIND;
    const own = f.remind && !items.some(x => x[0] === f.remind) ? [[f.remind, remindText(f.remind, f.allDay)]] : [];
    return `<div class="cf-line"><div class="cf-label">Erinnern</div><div class="cf-set">${chips([...items, ...own], f.remind, '_remind')}</div></div>`;
  }

  function peopleRow(f) {
    return `<div class="cf-line"><div class="cf-label">Für wen</div><div class="cf-set">
      <button class="cf-btn${f.people.length ? '' : ' on'}" onclick="_cal._person(-1)">Alle</button>
      ${_cals.people.map((n, i) => `<button class="cf-btn${f.people.includes(n) ? ' on' : ''}" onclick="_cal._person(${i})">${escapeHTML(n)}</button>`).join('')}</div></div>
      <div class="cf-hint">Sind Personen gewählt, erinnert Erika nur diese auf dem Handy. Wer kein Handy angemeldet hat, bekommt den Hinweis hier am Display.</div>`;
  }

  function chips(items, value, fn) {
    return items.map(([v, t]) => `<button class="cf-btn${v === value ? ' on' : ''}" onclick="_cal.${fn}('${escapeAttr(v)}')">${escapeHTML(t)}</button>`).join('');
  }

  function draw(message) {
    const f = _f;
    if (!f) return;
    const several = f.allDay || iso(f.d1) !== iso(f.d2) || f.span;
    const input = (id, label, value, max) => `<div class="cf-line"><div class="cf-label">${label}</div>
      <input id="${id}" class="cf-in has-vkb" type="text" inputmode="none" maxlength="${max}" value="${escapeAttr(value)}" aria-label="${label}"></div>`;
    show(`
      <div class="cf-head"><span>${f.ev ? 'Termin ändern' : 'Neuer Termin'}</span>
        <button class="cf-btn" onclick="_cal.close()" aria-label="Schließen">✕</button></div>
      ${input('cf-title', 'Was?', f.title, 120)}
      ${dateRow(several ? 'Von' : 'Tag', 'd1')}
      ${several ? dateRow('Bis', 'd2') : ''}
      ${f.allDay ? '' : timeRow('Beginn', 'from') + timeRow('Ende', 'to')}
      <div class="cf-line"><div class="cf-label"></div><div class="cf-set">
        <button class="cf-btn${f.allDay ? ' on' : ''}" onclick="_cal._set('allDay')">Ganztägig</button>
        ${f.allDay ? '' : `<button class="cf-btn${several ? ' on' : ''}" onclick="_cal._set('span')">Mehrere Tage</button>`}
        <button class="cf-btn${f.more ? ' on' : ''}" onclick="_cal._set('more')">Ort, Notiz${f.ev ? '' : ', Wiederholung'}</button>
        <button class="cf-btn${f.bell ? ' on' : ''}" onclick="_cal._set('bell')">⏰ ${escapeHTML(remindText(f.remind, f.allDay) || 'Erinnern')}</button>
        ${_cals.people.length ? `<button class="cf-btn${f.who ? ' on' : ''}" onclick="_cal._set('who')">👤 ${escapeHTML(f.people.join(', ') || 'Für alle')}</button>` : ''}</div></div>
      ${f.bell ? remindRow(f) : ''}
      ${f.who && _cals.people.length ? peopleRow(f) : ''}
      <div class="cf-line"><div class="cf-label">Kalender</div><div class="cf-set">
        ${f.fixedCal ? escapeHTML(f.fixedCal) : chips(_cals.list.map(c => [c.entity_id, c.name]), f.cal, '_calendar')}</div></div>
      ${f.more ? `${input('cf-loc', 'Ort', f.location, 200)}
        <div class="cf-line"><div class="cf-label">Notiz</div><textarea id="cf-desc" class="cf-in has-vkb" inputmode="none" maxlength="4000" aria-label="Notiz">${escapeHTML(f.description)}</textarea></div>
        ${f.ev ? '' : `<div class="cf-line"><div class="cf-label">Wiederholen</div><div class="cf-set">${chips(REPEAT, f.repeat, '_repeat')}</div></div>`}` : ''}
      ${f.ev ? '<div class="cf-hint">Einladungen an andere und eigene Erinnerungen des Termins können beim Ändern verloren gehen.</div>' : ''}
      ${message ? `<div class="cf-msg" role="alert">${escapeHTML(message)}</div>` : ''}
      <div class="cf-foot">${f.clash
        ? `<button class="cf-btn" onclick="_cal._clash()">Zurück</button>
           <button class="cf-btn go" onclick="_cal._save('${f.clash}', true)">Trotzdem ${f.ev ? 'speichern' : 'eintragen'}</button>`
        : f.ask
        ? `<button class="cf-btn" onclick="_cal._ask(false)">Zurück</button>
           <button class="cf-btn go" onclick="_cal._save('one')">Nur diesen</button>
           <button class="cf-btn go" onclick="_cal._save('future')">Diesen und alle folgenden</button>`
        : `<button class="cf-btn" onclick="_cal.close()">Abbrechen</button>
           <button class="cf-btn go" onclick="_cal._save()">${f.ev ? 'Speichern' : 'Eintragen'}</button>`}</div>`);
  }

  function change(fn) { if (_f && !_busy) { keep(); _f.clash = null; fn(_f); draw(); } }

  function shiftDate(f, key, d) {
    if (key === 'd1') { const len = Math.round((f.d2 - f.d1) / 86400000); f.d1 = d; f.d2 = plus(d, len); }
    else f.d2 = d < f.d1 ? f.d1 : d;
  }

  async function save(scope, sure) {
    if (!_f || _busy) return;
    keep();
    const f = _f;
    if (!f.title.trim()) { draw('Was steht an? Der Titel fehlt noch.'); document.getElementById('cf-title')?.focus(); return; }
    if (!f.allDay && at(f.d2, f.to) <= at(f.d1, f.from)) { draw('Das Ende liegt vor dem Beginn.'); return; }
    if (f.ev?.recurrence_id && !scope) { f.ask = true; draw('Das ist ein Termin aus einer Serie. Was soll ich ändern?'); return; }
    const body = { title: f.title.trim(), all_day: f.allDay, start: f.allDay ? iso(f.d1) : at(f.d1, f.from), end: f.allDay ? iso(f.d2) : at(f.d2, f.to),
      location: f.location, description: f.description, remind: f.remind, people: f.people, check: !sure };
    if (f.ev) Object.assign(body, target(f.ev), { new_entity_id: f.cal, scope: scope || 'one' });
    else Object.assign(body, { entity_id: f.cal, repeat: f.repeat });
    const res = await send(f.ev ? '/calendar/event/update' : '/calendar/event', body, m => { f.ask = false; f.clash = null; draw(m); });
    if (res && res.saved === false) { f.clash = scope || 'one'; draw(res.message); document.querySelector('.cf-msg')?.scrollIntoView({ block: 'center' }); }
    else if (res) close();
  }

  const target = ev => ({ entity_id: ev.entity_id, uid: ev.uid, recurrence_id: ev.recurrence_id, old_start: ev.start });

  async function send(url, body, failed) {
    _busy = true;
    document.querySelectorAll('.cf-btn').forEach(b => { b.disabled = true; });
    let ok = null;
    try {
      ok = await fetchJson(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), timeout: 60000 }) || {};
    } catch (e) {
      failed(e.status === 400 ? e.message : 'Das hat nicht geklappt. Schau bitte im Kalender nach, ob die Änderung angekommen ist.');
    } finally {
      _busy = false;
      document.querySelectorAll('.cf-btn').forEach(b => { b.disabled = false; });
    }
    reload();
    return ok;
  }

  function reload() {
    localStorage.removeItem('calendar_v2');
    const o = document.getElementById('month-cal-overlay');
    if (o && o.style.display !== 'none') _renderMonthCal(o);
    if (currentMode === 'idle' && _isHome()) showCalendarRight();
  }

  // ── Löschen ───────────────────────────────────────────────
  function askDelete() {
    const ev = _open;
    const foot = document.getElementById('cal-detail-foot');
    if (!ev || !foot) return;
    const b = (scope, t) => `<button class="cf-btn bad" onclick="_cal._delete('${scope}')">${t}</button>`;
    foot.innerHTML = `<div style="flex:1 1 100%;font-weight:700;">Wirklich löschen?</div>
      <button class="cf-btn" onclick="_cal._noDelete()">Abbrechen</button>`
      + (ev.recurrence_id ? b('one', 'Nur diesen') + b('future', 'Diesen und folgende') + b('all', 'Ganze Serie') : b('one', 'Löschen'));
    foot.scrollIntoView({ block: 'nearest' });
  }

  async function del(scope) {
    const ev = _open;
    if (!ev || _busy) return;
    const ok = await send('/calendar/event/delete', { ...target(ev), scope }, m => {
      const foot = document.getElementById('cal-detail-foot');
      if (foot) foot.innerHTML = `<div class="cf-msg" role="alert" style="flex:1 1 100%;">${escapeHTML(m)}</div>`;
    });
    if (ok) closeCalEventDetail();
  }

  const BUTTONS = `<button class="cf-btn bad" onclick="_cal._askDelete()">Löschen</button>
      <button class="cf-btn" onclick="_cal._edit()">Ändern</button>`;

  function footer(ev) {
    _open = ev;
    return ev.editable ? `<div class="cf-foot" id="cal-detail-foot">${BUTTONS}</div>` : '';
  }

  // ── Tagesansicht (Tipp auf einen Tag im Monat) ────────────
  function openDay(dateKey, entries) {
    if (!entries.length) { create(dateKey); return; }
    _f = null;
    show(`<div class="cf-head"><span>${long(day(dateKey))}</span><button class="cf-btn" onclick="_cal.close()" aria-label="Schließen">✕</button></div>
      ${entries.map(([key, ev]) => `<div class="cf-ev" onclick="_cal.close();showCalEventDetail('${key}')">
        <span class="cf-dot" style="background:${escapeAttr(ev.color || '#4285f4')}"></span>
        <span style="flex:0 0 74px;color:var(--muted);font-size:0.86rem;">${ev.is_allday ? 'Ganztägig' : escapeHTML(ev.time)}</span>
        <span style="overflow-wrap:anywhere;">${escapeHTML(ev.title)}</span></div>`).join('')}
      <div class="cf-foot"><button class="cf-btn go" onclick="_cal.create('${dateKey}')">＋ Termin</button></div>`);
  }

  function info(text) {
    _f = null;
    show(`<div class="cf-head"><span>Kalender</span></div><div>${escapeHTML(text)}</div><div class="cf-foot"><button class="cf-btn" onclick="_cal.close()">Schließen</button></div>`);
  }

  window._cal = {
    create, close, openDay, footer, remindText,
    _remind: v => change(f => { f.remind = v; f.bell = false; }),
    _person: i => change(f => { const n = _cals.people[i]; f.people = i < 0 ? [] : f.people.includes(n) ? f.people.filter(x => x !== n) : [...f.people, n]; }),
    _clash: () => change(() => {}),
    _edit: () => { if (_open) edit(_open); },
    _noDelete: () => { const f = document.getElementById('cal-detail-foot'); if (f) f.innerHTML = BUTTONS; },
    _askDelete: askDelete, _delete: del, _save: save,
    _ask: v => change(f => { f.ask = v; }),
    _set: k => change(f => {
      if (k === 'span') { const on = f.span || iso(f.d1) !== iso(f.d2); f.span = !on; if (on) f.d2 = f.d1; else f.d2 = plus(f.d1, 1); }
      else f[k] = !f[k];
      if (k === 'allDay') { f.pick = null; if (!(f.allDay ? REMIND_DAY : REMIND).some(x => x[0] === f.remind)) f.remind = ''; }
    }),
    _pick: k => change(f => { f.pick = f.pick === k ? null : k; f.view = new Date(f[k].getFullYear(), f[k].getMonth(), 1); }),
    _view: n => change(f => { f.view = new Date(f.view.getFullYear(), f.view.getMonth() + n, 1); }),
    _day: s => change(f => { shiftDate(f, f.pick, day(s)); f.pick = null; }),
    _shift: (k, n) => change(f => shiftDate(f, k, plus(f[k], n))),
    _time: (k, n) => change(f => {
      const len = f.to - f.from;
      f[k] = (f[k] + n + 1440) % 1440;
      if (k === 'from' && iso(f.d1) === iso(f.d2)) f.to = Math.min(1439, f.from + Math.max(5, len));
    }),
    _calendar: v => change(f => { f.cal = v; }),
    _repeat: v => change(f => { f.repeat = v; }),
  };
})();
