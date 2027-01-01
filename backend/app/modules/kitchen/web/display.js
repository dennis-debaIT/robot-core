// Küche am Display: Rezepte, Schritt für Schritt kochen, Wochenplan (openKitchen) und die Kachel „Heute gibt es“
(function () {
  'use strict';
  const esc = ErikaDisplay.escapeHtml;
  const S = { view: '', id: '', servings: 0, tag: '', q: '', list: null, recipe: null, cook: null, plan: null, shop: null, draft: '', day: '', some: [], version: -1 };
  const BTN = 'background:none;border:1px solid var(--border);border-radius:12px;color:var(--text);font-size:1rem;font-weight:700;cursor:pointer;min-width:52px;min-height:52px;padding:10px 18px;';
  const MAIN = BTN + 'background:var(--accent);border-color:var(--accent);color:#fff;';
  const FIELD = 'width:100%;box-sizing:border-box;background:var(--surface);border:1px solid var(--border);border-radius:12px;color:var(--text);font:inherit;font-size:1rem;padding:12px 14px;';
  const CARD = 'background:var(--surface);border:1px solid var(--border);border-radius:16px;padding:16px 18px;';
  const TAG = { schnell: 'Schnell', vegetarisch: 'Vegetarisch', vegan: 'Vegan', 'eiweißreich': 'Eiweißreich', kinder: 'Für Kinder', 'gäste': 'Für Gäste', ofen: 'Ofen', auflauf: 'Auflauf', suppe: 'Suppe', salat: 'Salat', 'süß': 'Süß' };
  let poll = null, idle = null, tick = null, skew = 0;

  const el = () => document.getElementById('kitchen');
  const body = () => document.getElementById('kitchen-body');
  const get = u => fetchJson(u, { cache: 'no-store' });
  const act = (name, data) => fetchJson('/kitchen/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, ...data }) });
  const btn = (label, call, style, more) => `<button style="${style || BTN}" onclick="${call}" ${more || ''}>${label}</button>`;
  const pic = (id, size, style) => id ? `<img src="/kitchen/picture/${esc(id)}/${size}" alt="" loading="lazy" onerror="this.remove()" style="object-fit:cover;${style}">` : '';
  const lust = names => names && names.length ? `<div style="font-size:0.85rem;color:var(--accent);margin-top:4px;">Lust darauf: ${esc(names.join(', '))}</div>` : '';
  const time = m => !m ? '' : m < 90 ? `${m} Min.` : `${Math.floor(m / 60)} Std.${m % 60 ? ` ${m % 60} Min.` : ''}`;
  const say = t => { const n = document.getElementById('kitchen-note'); if (n) { n.textContent = t || ''; n.style.display = t ? 'block' : 'none'; if (t) setTimeout(() => { if (n.textContent === t) n.style.display = 'none'; }, 6000); } };
  const run = fn => async (...a) => { touch(); try { return await fn(...a); } catch (e) { say(e.status === 400 || e.status === 404 ? e.message : 'Das hat gerade nicht geklappt. Bitte noch einmal versuchen.'); } };

  function touch() {
    clearTimeout(idle);
    if (S.view !== 'cook') idle = setTimeout(() => K.close(), ['edit', 'iceForm'].includes(S.view) ? 20 * 60000 : 4 * 60000);
  }

  function frame() {
    if (el()) return;
    const box = document.createElement('div');
    box.id = 'kitchen';
    box.style.cssText = 'position:fixed;inset:0;z-index:7000;background:var(--bg);color:var(--text);display:flex;flex-direction:column;';
    box.innerHTML = `<div id="kitchen-head" style="display:flex;align-items:center;gap:12px;padding:14px 22px;border-bottom:1px solid var(--border);flex-wrap:wrap;"></div>
      <div id="kitchen-note" role="status" style="display:none;margin:12px 22px 0;${CARD}font-weight:700;"></div>
      <div id="kitchen-body" style="flex:1;overflow-y:auto;padding:18px 22px 32px;"></div>`;
    box.addEventListener('pointerdown', touch);
    document.body.appendChild(box);
    poll = setInterval(refresh, 3000);
    tick = setInterval(clocks, 1000);
  }

  function head(title, back, more) {
    document.getElementById('kitchen-head').innerHTML = `${back ? btn('‹', back, BTN, 'aria-label="Zurück"') : ''}
      <div style="flex:1;min-width:160px;font-size:1.35rem;font-weight:800;overflow-wrap:anywhere;">${esc(title)}</div>${more || ''}${btn('Schließen', 'ErikaKitchen.close()')}`;
  }

  async function refresh() {
    if (!el() || document.hidden) return;
    try {
      const s = await get('/kitchen/state');
      skew = s.now - Date.now();
      const step = c => c && [c.id, c.run, c.step, c.servings, ...c.timers.map(t => t.id + (t.end > Date.now() + skew))].join();
      const changed = step(s.cook) !== step(S.cook);
      S.cook = s.cook;
      if (S.view === 'cook') { if (!s.cook) return K.close(); if (changed) draw(); }
      else if (S.version >= 0 && s.version !== S.version && ['list', 'plan', 'drafts'].includes(S.view)) { S.version = s.version; await load(); draw(true); }
      S.version = s.version;
    } catch { /* nächster Versuch in drei Sekunden */ }
  }

  function clocks() {
    document.querySelectorAll('#kitchen [data-end]').forEach(n => {
      const left = Math.round((+n.dataset.end - Date.now() - skew) / 1000);
      n.textContent = left <= 0 ? 'fertig' : `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
      n.style.color = left <= 0 ? 'var(--success)' : 'var(--text)';
    });
  }

  async function load() {
    if (S.view === 'list' || S.view === 'drafts') S.list = await get('/kitchen/recipes');
    if (S.view === 'freezer') S.ice = await get('/kitchen/freezer');
    if (S.view === 'plan') S.plan = await get('/kitchen/plan');
    if (S.view === 'recipe') { S.recipe = await get(`/kitchen/recipe/${encodeURIComponent(S.id)}${S.servings ? `?servings=${S.servings}` : ''}`); S.servings = S.recipe.servings; }
  }

  function draw(quiet) {
    const at = body().scrollTop;
    ({ list, recipe, cook, plan, edit, shop, drafts, rule, freezer, iceForm })[S.view]();
    body().scrollTop = quiet ? at : 0;
    clocks();
  }

  const go = run(async (view, set) => {
    frame();
    const old = { ...S };
    Object.assign(S, { view }, set);
    try { await load(); } catch (e) { Object.assign(S, old); if (!old.view) K.close(); throw e; }
    touch();
    draw();
  });

  // ── Ansichten ─────────────────────────────────────────────────────────────
  function rows() {
    const all = S.list.recipes.filter(r => !S.tag || (S.tag === 'own' ? r.own : r.tags.includes(S.tag)));
    return S.hits ? S.hits.map(id => all.find(r => r.id === id)).filter(Boolean) : all;
  }

  function card(r, uses) {
    return `<button onclick="ErikaKitchen.recipe('${esc(r.id)}')" style="${CARD}text-align:left;cursor:pointer;color:var(--text);font:inherit;min-height:92px;overflow:hidden;display:flex;gap:14px;align-items:center;">
        ${pic(r.photo, 'thumb', 'width:76px;height:76px;border-radius:12px;flex:none;')}<div style="min-width:0;">
        <div style="font-size:1.05rem;font-weight:800;overflow-wrap:anywhere;">${r.rating > 0 ? '❤️ ' : ''}${esc(r.title)}</div>
        <div style="font-size:0.85rem;color:var(--muted);margin-top:4px;">${[time(r.minutes), r.own ? 'eigenes Rezept' : '', ...r.tags.slice(0, 2).map(t => TAG[t] || t)].filter(Boolean).map(esc).join(', ')}</div>
        ${uses ? `<div style="font-size:0.85rem;color:var(--accent);margin-top:4px;">mit ${esc(uses.join(', '))}</div>` : lust(r.wished)}
        ${r.warn.length ? `<div style="font-size:0.85rem;color:var(--warning);margin-top:4px;">${esc(r.warn.join(', '))}</div>` : ''}</div></button>`;
  }

  function cards() {
    const some = S.hits ? S.some.map(x => [S.list.recipes.find(r => r.id === x.id && (!S.tag || (S.tag === 'own' ? r.own : r.tags.includes(S.tag)))), x.uses]).filter(x => x[0]) : [];
    const found = rows().map(r => card(r)).join('');
    return found + (some.length ? `${found ? '<b style="grid-column:1/-1;margin-top:8px;">Passt zum Teil</b>' : ''}${some.map(x => card(...x)).join('')}` : '')
      || '<p style="color:var(--muted);">Dazu habe ich kein Rezept.</p>';
  }

  function list() {
    const d = S.list, pick = S.day;
    head(pick ? 'Was soll es geben?' : 'Rezepte', pick ? "ErikaKitchen.plan()" : '', pick ? '' : `${S.cook ? btn('Weiter kochen', 'ErikaKitchen.cook()', MAIN) : ''}
      ${d.plus ? btn('Essensplan', 'ErikaKitchen.plan()') : ''}${d.plus ? btn('Neue Idee', 'ErikaKitchen.drafts()') : ''}${btn('Gefrierschrank', 'ErikaKitchen.freezer()')}${btn('Neues Rezept', 'ErikaKitchen.edit()')}`);
    const used = ['schnell', 'vegetarisch', 'vegan', 'eiweißreich', 'kinder', 'gäste', 'ofen', 'auflauf', 'suppe', 'salat', 'süß'].filter(t => d.recipes.some(r => r.tags.includes(t)));
    const chip = (id, label) => `<button onclick="ErikaKitchen.tag('${id}')" aria-pressed="${S.tag === id}" style="${BTN}min-height:44px;padding:6px 16px;font-size:0.92rem;border-radius:22px;${S.tag === id ? 'background:var(--accent);border-color:var(--accent);color:#fff;' : ''}">${label}</button>`;
    body().innerHTML = `<input id="kitchen-q" class="has-vkb" inputmode="none" type="search" style="${FIELD}" placeholder="Name, Zutat oder was weg muss: „Paprika, Hähnchen“" aria-label="Rezepte suchen" value="${esc(S.q)}">
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin:14px 0;">${chip('', 'Alle')}${d.recipes.some(r => r.own) ? chip('own', 'Eigene') : ''}${used.map(t => chip(t, TAG[t])).join('')}</div>
      <div id="kitchen-cards" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px;">${cards()}</div>`;
    let wait = null;
    document.getElementById('kitchen-q').addEventListener('input', e => {
      touch();
      S.q = e.target.value;
      clearTimeout(wait);
      wait = setTimeout(async () => {
        const q = S.q.trim();
        try { const f = q ? await get('/kitchen/search?q=' + encodeURIComponent(q)) : null; S.hits = f && f.ids; S.some = f && f.some || []; } catch { S.hits = null; }
        const box = document.getElementById('kitchen-cards');
        if (box && q === S.q.trim()) box.innerHTML = cards();
      }, 250);
    });
  }

  function recipe() {
    const r = S.recipe;
    head(r.title, S.day ? `ErikaKitchen.pick('${S.day}')` : 'ErikaKitchen.list()', S.day ? btn('Einplanen', 'ErikaKitchen.take()', MAIN) : r.steps.length ? btn('Kochen', 'ErikaKitchen.start()', MAIN) : '');
    body().innerHTML = `<div style="display:flex;gap:24px;flex-wrap:wrap;align-items:flex-start;">
      <section style="flex:1 1 300px;${CARD}">
        <div style="display:flex;align-items:center;gap:12px;margin-bottom:12px;">${btn('−', 'ErikaKitchen.portions(-1)', BTN, 'aria-label="Weniger Portionen"')}
          <div style="flex:1;text-align:center;font-weight:800;">${r.servings} ${r.servings === 1 ? 'Portion' : 'Portionen'}</div>${btn('+', 'ErikaKitchen.portions(1)', BTN, 'aria-label="Mehr Portionen"')}</div>
        ${r.ingredients.map(i => `<div style="padding:8px 0;border-top:1px solid var(--border);">${esc(i)}</div>`).join('')}
        <div style="margin-top:14px;">${btn('Auf die Einkaufsliste', 'ErikaKitchen.shop()')}</div>
      </section>
      <section style="flex:2 1 380px;">
        ${pic(r.photo, 'full', 'display:block;width:100%;max-height:300px;border-radius:16px;margin-bottom:14px;')}
        ${r.note ? `<p style="margin:0 0 12px;${CARD}"><b>Eure Notiz:</b> ${esc(r.note)}</p>` : ''}
        <p style="margin:0 0 6px;color:var(--muted);">${[time(r.minutes), ...r.tags.map(t => TAG[t] || t)].filter(Boolean).map(esc).join(', ')}</p>
        ${r.about ? `<p style="margin:0 0 12px;">${esc(r.about)}</p>` : ''}
        ${r.warn.length ? `<p style="margin:0 0 12px;color:var(--warning);font-weight:700;">Achtung: ${esc(r.warn.join(', '))}</p>` : ''}
        ${r.steps.map((s, i) => `<div style="display:flex;gap:14px;padding:12px 0;border-top:1px solid var(--border);"><b style="min-width:22px;">${i + 1}</b><span>${esc(s.text)}</span></div>`).join('')}
        <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:18px;">
          ${btn(r.rating > 0 ? '❤️ Mögen wir' : 'Mögen wir', `ErikaKitchen.rate(${r.rating > 0 ? 0 : 1})`)}${btn(r.rating < 0 ? 'Wird nicht vorgeschlagen' : 'Mögen wir nicht', `ErikaKitchen.rate(${r.rating < 0 ? 0 : -1})`)}
          ${btn(r.note ? 'Notiz ändern' : 'Notiz', 'ErikaKitchen.note()')}${btn('Ändern', 'ErikaKitchen.edit(true)')}${r.own ? btn('Löschen', 'ErikaKitchen.remove(this)') : ''}</div>
        <div id="kitchen-memo"></div>
      </section></div>`;
  }

  function cook() {
    const c = S.cook, s = c.steps[c.step], last = c.step === c.steps.length - 1;
    head(c.title, '', btn('Alle Rezepte', 'ErikaKitchen.list()') + btn('Beenden', 'ErikaKitchen.finish(false)'));
    const first = (s.times || [])[0], ran = c.timers.filter(t => t.step === c.step && t.end > Date.now() + skew).map(t => t.minutes || first), open = (s.times || []).filter(m => !ran.includes(m));
    body().innerHTML = `<div style="max-width:1000px;margin:0 auto;display:flex;flex-direction:column;gap:18px;min-height:100%;">
      <div style="color:var(--muted);font-weight:700;">Schritt ${c.step + 1} von ${c.steps.length}, ${c.servings} ${c.servings === 1 ? 'Portion' : 'Portionen'}</div>
      <div style="font-size:clamp(1.5rem,3.4vw,2.3rem);line-height:1.35;font-weight:700;">${esc(s.text)}</div>
      ${s.uses.length ? `<div style="${CARD}font-size:1.15rem;line-height:1.7;">${s.uses.map(esc).join('<br>')}</div>` : ''}
      ${c.note && !c.step ? `<div style="${CARD}"><b>Eure Notiz:</b> ${esc(c.note)}</div>` : ''}
      ${open.length ? `<div style="display:flex;flex-wrap:wrap;gap:12px;">${open.map(m => btn(`Timer ${m} Min. starten`, `ErikaKitchen.timer(${m})`, BTN + 'font-size:1.1rem;')).join('')}</div>` : ''}
      ${c.timers.map(t => `<div style="${CARD}display:flex;align-items:center;gap:16px;"><span style="flex:1;">Timer Schritt ${(t.step ?? 0) + 1}${t.minutes ? `, ${+t.minutes} Min.` : ''}</span>
        <b data-end="${+t.end}" style="font-size:1.6rem;font-variant-numeric:tabular-nums;"></b>${btn('✕', `ErikaKitchen.drop('${esc(t.id)}')`, BTN, 'aria-label="Timer löschen"')}</div>`).join('')}
      <details style="${CARD}"><summary style="cursor:pointer;font-weight:700;min-height:32px;">Alle Zutaten</summary><div style="margin-top:8px;line-height:1.8;">${c.ingredients.map(esc).join('<br>')}</div></details>
      <div style="display:flex;gap:14px;margin-top:auto;">
        ${btn('Zurück', `ErikaKitchen.step(${c.step - 1})`, BTN + 'flex:1;min-height:72px;font-size:1.2rem;' + (c.step ? '' : 'visibility:hidden;'))}
        ${last ? btn('Fertig, guten Appetit', 'ErikaKitchen.finish(true)', MAIN + 'flex:2;min-height:72px;font-size:1.2rem;') : btn('Weiter', `ErikaKitchen.step(${c.step + 1})`, MAIN + 'flex:2;min-height:72px;font-size:1.2rem;')}</div>
      <div style="color:var(--muted);text-align:center;">Hände voll? Sag „weiter“, „zurück“ oder „Timer starten“.</div></div>`;
  }

  function plan() {
    const days = S.plan.days;
    head('Essensplan', 'ErikaKitchen.list()', btn('Alles einkaufen', 'ErikaKitchen.shopWeek()') + btn('Freie Tage füllen', 'ErikaKitchen.fill()', MAIN));
    body().innerHTML = days.map(d => `<div style="${CARD}display:flex;align-items:center;gap:14px;margin-bottom:10px;flex-wrap:wrap;">
      <div style="width:120px;"><b>${esc(d.name[0].toUpperCase() + d.name.slice(1))}</b><div style="color:var(--muted);font-size:0.85rem;">${esc(d.date)}</div></div>
      <div style="flex:1 1 220px;${d.recipe ? 'cursor:pointer;' : ''}" ${d.recipe ? `onclick="ErikaKitchen.recipe('${esc(d.recipe)}', ${+d.servings || 0})"` : ''}><b style="overflow-wrap:anywhere;">${esc(d.title) || '<span style="color:var(--muted);font-weight:400;">noch nichts</span>'}</b>
        <div style="color:var(--muted);font-size:0.85rem;">${[time(d.minutes), limits(d), d.busy].filter(Boolean).map(esc).join(', ')}</div>${lust(d.wished)}</div>
      ${pic(d.photo, 'thumb', 'width:60px;height:60px;border-radius:12px;')}${btn('Vorgaben', `ErikaKitchen.rule('${d.day}')`)}${btn(d.title ? 'Tauschen' : 'Vorschlag', `ErikaKitchen.swap('${d.day}')`)}${btn('Wählen', `ErikaKitchen.pick('${d.day}')`)}${d.title ? btn('✕', `ErikaKitchen.clear('${d.day}')`, BTN, 'aria-label="Tag leeren"') : ''}</div>`).join('');
  }

  const limits = d => [d.rule.max ? `höchstens ${d.rule.max} Min.` : '', d.rule.servings ? `${d.rule.servings} ${d.rule.servings === 1 ? 'Person' : 'Personen'}` : ''].filter(Boolean).join(', ');

  // Vorgaben für einen Tag: wie lange, für wie viele, oder gar nicht kochen
  function rule() {
    const d = S.plan.days.find(x => x.day === S.ruleDay), r = S.rule, wd = new Date(d.day + 'T12:00').toLocaleDateString('de-DE', { weekday: 'long' });
    head(`Vorgaben, ${d.name} ${d.date}`, 'ErikaKitchen.plan()', btn('Speichern', 'ErikaKitchen.saveRule()', MAIN));
    const chip = (key, value, label) => `<button onclick="ErikaKitchen.setRule('${key}', ${typeof value === 'string' ? `'${value}'` : value})" aria-pressed="${r[key] === value}" style="${BTN}${r[key] === value ? 'background:var(--accent);border-color:var(--accent);color:#fff;' : ''}">${label}</button>`;
    const part = (title, chips) => `<section style="${CARD}margin-bottom:14px;"><b>${title}</b><div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:12px;">${chips}</div></section>`;
    body().innerHTML = `<div style="max-width:760px;margin:0 auto;">
      ${part('Was ist an dem Tag?', chip('title', '', 'Wir kochen') + chip('title', 'Auswärts essen', 'Auswärts essen') + chip('title', 'Reste', 'Reste'))}
      ${r.title ? '' : part('Zeit zum Kochen', chip('max', 0, 'Egal') + [15, 20, 30, 45].map(m => chip('max', m, `Bis ${m} Min.`)).join(''))
        + part('Personen', chip('servings', 0, 'Wie immer') + [1, 2, 3, 4, 5, 6, 8, 10].map(n => chip('servings', n, n)).join(''))}
      ${part('Gilt für', chip('every', false, 'Nur diesen Tag') + chip('every', true, `Jeden ${wd}`))}</div>`;
  }

  function shop() {
    head('Was fehlt?', S.back === 'plan' ? 'ErikaKitchen.plan()' : `ErikaKitchen.recipe('${esc(S.id)}')`, btn('Auf die Liste', 'ErikaKitchen.buy()', MAIN));
    const line = (r, i) => `<label style="display:flex;align-items:center;gap:14px;min-height:52px;border-bottom:1px solid var(--border);cursor:pointer;${r.there ? 'color:var(--muted);' : ''}">
      <input type="checkbox" data-i="${i}" style="width:24px;height:24px;" ${r.there ? 'disabled' : r.staple || r.ask ? '' : 'checked'}><span>${esc(r.text)}${r.there ? ', steht schon drauf' : r.hint ? `<small style="display:block;color:var(--muted);">${esc(r.hint)}</small>` : ''}</span></label>`;
    const part = (title, want) => { const x = S.shop.map((r, i) => want(r) ? line(r, i) : '').join(''); return x ? `<section style="${CARD}margin-bottom:14px;"><b>${title}</b>${x}</section>` : ''; };
    body().innerHTML = `<div style="max-width:760px;margin:0 auto;">${part('Zutaten', r => !r.staple)}${part('Meist im Haus', r => r.staple)}</div>`;
  }

  function edit() {
    const r = S.recipe, e = r ? r.edit : { ingredients: '', steps: '', servings: 4 };
    head(r ? 'Rezept ändern' : 'Neues Rezept', r && r.id ? `ErikaKitchen.recipe('${esc(r.id)}')` : 'ErikaKitchen.list()', btn('Speichern', 'ErikaKitchen.save()', MAIN));
    const label = (t, x) => `<label style="display:block;margin-bottom:14px;"><span style="display:block;font-weight:700;margin-bottom:6px;">${t}</span>${x}</label>`;
    const f = (id, v, type) => `<input id="k-${id}" class="has-vkb" inputmode="none" type="${type || 'text'}" style="${FIELD}" value="${esc(v)}">`;
    const tags = r ? r.tags : [];
    body().innerHTML = `<div style="max-width:860px;margin:0 auto;">${r && !r.own ? '<p style="color:var(--muted);margin-top:0;">Ihr bekommt eine eigene Fassung. Das Original bleibt für andere unverändert.</p>' : ''}
      ${label('Name', f('title', r ? r.title : ''))}
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;">${label('Portionen', f('servings', e.servings))}${label('Minuten', f('minutes', r && r.minutes ? r.minutes : ''))}</div>
      ${label('Zutaten, jede in eine Zeile', `<textarea id="k-ingredients" class="has-vkb" inputmode="none" rows="8" style="${FIELD}" placeholder="500 g Kartoffeln">${esc(e.ingredients)}</textarea>`)}
      ${label('Schritte, jeder in eine Zeile', `<textarea id="k-steps" class="has-vkb" inputmode="none" rows="8" style="${FIELD}" placeholder="Kartoffeln 20 Minuten kochen.">${esc(e.steps)}</textarea>`)}
      <div style="display:flex;gap:16px;flex-wrap:wrap;">${Object.keys(TAG).map(t => `<label style="display:flex;align-items:center;gap:8px;min-height:44px;"><input type="checkbox" data-tag="${t}" style="width:22px;height:22px;" ${tags.includes(t) ? 'checked' : ''}>${TAG[t]}</label>`).join('')}</div></div>`;
  }

  // ── Gefrierschrank ────────────────────────────────────────────────────────
  const shown = d => d.split('-').reverse().map(Number).join('.');
  function freezer() {
    const d = S.ice;
    head('Gefrierschrank', 'ErikaKitchen.list()', btn('Eintragen', 'ErikaKitchen.iceEdit()', MAIN));
    const color = { soon: 'var(--warning)', over: 'var(--danger)', ok: 'var(--muted)' };
    const row = i => `<div style="${CARD}display:flex;align-items:center;gap:14px;margin-bottom:10px;flex-wrap:wrap;">
      <div style="flex:1 1 240px;cursor:pointer;" onclick="ErikaKitchen.iceEdit(${+i.id})"><b style="font-size:1.1rem;overflow-wrap:anywhere;">${esc(i.label)}</b>
        <div style="color:var(--muted);font-size:0.9rem;">${esc(i.age)}</div><div style="color:${color[i.state]};font-size:0.9rem;${i.state === 'ok' ? '' : 'font-weight:700;'}">${{ ok: 'am besten bis', soon: 'bald verbrauchen, am besten bis', over: 'jetzt verbrauchen, war am besten bis' }[i.state]} ${esc(shown(i.until))}</div>
        ${i.recipe ? `<button onclick="event.stopPropagation();ErikaKitchen.recipe('${esc(i.recipe.id)}')" style="background:none;border:0;padding:10px 0;color:var(--accent);font:inherit;font-weight:700;cursor:pointer;text-align:left;">Passt dazu: ${esc(i.recipe.title)}</button>` : ''}</div>
      ${i.one ? btn('1 raus', `ErikaKitchen.iceTake(${+i.id}, true)`) : ''}${btn('Alles raus', `ErikaKitchen.iceTake(${+i.id}, false, this)`)}</div>`;
    const spots = d.places.filter(x => d.items.some(i => i.place === x));
    body().innerHTML = `<div style="max-width:860px;margin:0 auto;">${spots.map(x => `${spots.length > 1 ? `<h3 style="margin:18px 0 10px;">${esc(x)}</h3>` : ''}${d.items.filter(i => i.place === x).map(row).join('')}`).join('')
      || '<p style="text-align:center;padding:30px 0;line-height:1.7;">Hier steht noch nichts. Tippe auf „Eintragen“ oder sag einfach:<br><b>„Wir haben zwei Kilo Hack eingefroren.“</b></p>'}</div>`;
  }

  function iceForm() {
    const i = S.iceItem || {}, d = S.ice;
    head(i.id ? 'Eintrag ändern' : 'Was kommt hinein?', 'ErikaKitchen.freezer()', btn('Speichern', 'ErikaKitchen.iceSave()', MAIN));
    const label = (t, x) => `<label style="display:block;margin-bottom:14px;"><span style="display:block;font-weight:700;margin-bottom:6px;">${t}</span>${x}</label>`;
    const f = (id, v, hint) => `<input id="k-${id}" class="has-vkb" inputmode="none" type="text" style="${FIELD}" value="${esc(v)}" placeholder="${hint || ''}">`;
    body().innerHTML = `<div style="max-width:760px;margin:0 auto;">${label('Was?', f('iname', i.name || '', 'Hack'))}${label('Wie viel?', f('iamount', i.amount || '', '500 g, 3 Portionen'))}
      ${label('Wo?', f('iplace', i.place || d.places[0]))}${d.places.length > 1 ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin:-4px 0 14px;">${d.places.map((x, n) => btn(esc(x), `ErikaKitchen.icePlace(${n})`)).join('')}</div>` : ''}
      ${i.id ? `<div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;">${label('Eingefroren am', f('ifrozen', shown(i.frozen)))}${label('Am besten bis', f('iuntil', shown(i.until)))}</div>` : ''}</div>`;
  }
  const isoDay = t => { const m = /^(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4}|\d{2})$/.exec(t.trim()); return m ? `${m[3].length === 2 ? '20' + m[3] : m[3]}-${m[2].padStart(2, '0')}-${m[1].padStart(2, '0')}` : t.trim(); };

  function drafts() {
    head('Neue Idee', 'ErikaKitchen.list()');
    const state = { wait: 'Erika schreibt gerade …', ready: '', failed: '' };
    body().innerHTML = `<div style="max-width:760px;margin:0 auto;"><p style="margin-top:0;">Sag, worauf ihr Lust habt. Erika schreibt ein Rezept, und ihr entscheidet, ob es bleibt.</p>
      <div style="display:flex;gap:10px;margin-bottom:18px;"><input id="k-wish" class="has-vkb" inputmode="none" style="${FIELD}flex:1;" placeholder="etwas mit Kürbis, unter 40 Minuten" aria-label="Wunsch">${btn('Los', 'ErikaKitchen.idea()', MAIN)}</div>
      ${S.list.drafts.map(d => `<div style="${CARD}display:flex;align-items:center;gap:12px;margin-bottom:10px;flex-wrap:wrap;"><div style="flex:1 1 220px;"><b>${esc(d.title || d.wish || 'Etwas Neues')}</b>
        <div style="color:var(--muted);font-size:0.9rem;">${esc(state[d.state] || d.text || '')}</div></div>
        ${d.state === 'ready' ? btn('Ansehen', `ErikaKitchen.draft('${esc(d.id)}')`, MAIN) : ''}${btn('Verwerfen', `ErikaKitchen.dropDraft('${esc(d.id)}')`)}</div>`).join('')}</div>`;
  }

  // ── Bedienung ─────────────────────────────────────────────────────────────
  const val = id => document.getElementById('k-' + id).value.trim();
  const K = window.ErikaKitchen = {
    close() { [poll, tick].forEach(clearInterval); clearTimeout(idle); el()?.remove(); Object.assign(S, { view: '', day: '', q: '', hits: null, some: [], tag: '', version: -1 }); },
    list: () => go('list', { day: '' }),
    pick: day => go('list', { day }),
    recipe: (id, servings) => go('recipe', { id, servings: servings || (S.id === id && ['recipe', 'shop'].includes(S.view) ? S.servings : 0) }),
    plan: () => go('plan', { day: '' }),
    drafts: () => go('drafts'),
    freezer: () => go('freezer'),
    iceEdit(id) { S.iceItem = S.ice.items.find(i => i.id === id) || null; S.view = 'iceForm'; touch(); draw(); },
    icePlace(n) { document.getElementById('k-iplace').value = S.ice.places[n]; touch(); },
    iceSave: run(async () => {
      const i = S.iceItem, a = { name: val('iname'), amount: val('iamount'), place: val('iplace') };
      if (i) Object.assign(a, { id: i.id, frozen: isoDay(val('ifrozen')), until: isoDay(val('iuntil')) });
      S.ice = await act('freezer_save', a);
      S.view = 'freezer';
      draw();
    }),
    iceTake: run(async (id, one, b) => {
      if (!one && b && !b.dataset.sure) { b.dataset.sure = 1; b.textContent = 'Wirklich alles?'; b.style.color = 'var(--danger)'; return; }
      S.ice = await act('freezer_take', { id, one });
      draw(true);
    }),
    cook: run(async () => { S.cook = (await get('/kitchen/state')).cook; return S.cook ? go('cook') : go('list'); }),
    edit: old => go('edit', { recipe: old ? S.recipe : null, draft: '' }),
    tag(t) { S.tag = t; draw(); },
    portions: run(async n => { S.servings = Math.min(50, Math.max(1, S.servings + n)); await load(); draw(true); }),
    start: run(async () => { S.cook = (await act('start', { id: S.id, servings: S.servings })).cook; go('cook'); }),
    step: run(async to => { S.cook = (await act('step', { to })).cook; draw(); }),
    timer: run(async minutes => { S.cook = (await act('timer', { minutes })).cook; draw(); }),
    drop: run(async timer => { S.cook = (await act('timer_drop', { timer })).cook; draw(); }),
    finish: run(async done => { const id = S.cook.id; await act('finish', { done }); S.cook = null; if (done) { await go('recipe', { id, servings: 0 }); say('Guten Appetit! Hat es geschmeckt?'); } else K.close(); }),
    rate: run(async rating => { await act('rate', { id: S.id, rating }); await load(); draw(true); }),
    note() {
      const box = document.getElementById('kitchen-memo');
      box.innerHTML = box.innerHTML ? '' : `<div style="display:flex;gap:10px;margin-top:14px;"><input id="k-note" class="has-vkb" inputmode="none" maxlength="300" style="${FIELD}flex:1;" placeholder="doppelt Soße machen" aria-label="Notiz" value="${esc(S.recipe.note)}">${btn('Speichern', 'ErikaKitchen.saveNote()', MAIN)}</div>`;
      document.getElementById('k-note')?.focus();
    },
    saveNote: run(async () => { await act('note', { id: S.id, text: val('note') }); await load(); draw(true); }),
    rule(day) { const d = S.plan.days.find(x => x.day === day); S.ruleDay = day; S.rule = { ...d.rule, title: d.recipe ? '' : ['Auswärts essen', 'Reste'].includes(d.title) ? d.title : d.rule.title, every: d.every }; S.view = 'rule'; touch(); draw(); },
    setRule(key, value) { S.rule[key] = value; touch(); draw(true); },
    saveRule: run(async () => { await act('plan_rule', { day: S.ruleDay, ...S.rule }); K.plan(); }),
    remove: run(async b => { if (b.dataset.sure) { await act('delete', { id: S.id }); go('list'); } else { b.dataset.sure = 1; b.textContent = 'Wirklich löschen?'; b.style.color = 'var(--danger)'; } }),
    shop: run(async () => { S.shop = (await post([{ id: S.id, servings: S.servings }])).rows; go('shop', { back: 'recipe' }); }),
    shopWeek: run(async () => {
      const parts = S.plan.days.slice(0, 7).filter(d => d.recipe).map(d => ({ id: d.recipe, servings: d.servings }));
      if (!parts.length) return say('Es ist noch nichts geplant.');
      S.shop = (await post(parts)).rows;
      go('shop', { back: 'plan' });
    }),
    buy: run(async () => {
      const texts = [...document.querySelectorAll('#kitchen-body input[data-i]:checked')].map(x => S.shop[+x.dataset.i].text);
      const n = (await act('buy', { texts })).count;
      await (S.back === 'plan' ? K.plan() : go('recipe'));
      say(n ? `${n} ${n === 1 ? 'Zutat steht' : 'Zutaten stehen'} auf der Einkaufsliste.` : 'Es war nichts Neues dabei.');
    }),
    fill: run(async () => { const n = (await act('plan_fill', {})).count; await load(); draw(); if (!n) say('Alle Tage sind schon geplant.'); }),
    swap: run(async day => { await act('plan_swap', { day }); await load(); draw(true); }),
    clear: run(async day => { await act('plan_set', { day }); await load(); draw(true); }),
    take: run(async () => { await act('plan_set', { day: S.day, id: S.id, servings: S.servings }); K.plan(); }),
    idea: run(async () => { await act('idea', { wish: val('wish') }); go('drafts'); }),
    draft: run(async id => { S.recipe = await get('/kitchen/draft/' + encodeURIComponent(id)); S.draft = id; S.view = 'edit'; draw(); }),
    dropDraft: run(async id => { await act('draft_drop', { id }); go('drafts'); }),
    save: run(async () => {
      const data = { title: val('title'), servings: Number(val('servings')) || 4, minutes: Number(val('minutes')) || 0, ingredients: val('ingredients'), steps: val('steps'),
                     about: S.recipe ? S.recipe.about : '', id: S.recipe ? S.recipe.id : '', tags: [...document.querySelectorAll('#kitchen-body input[data-tag]:checked')].map(x => x.dataset.tag) };
      const { id } = await act('save', data);
      if (S.draft) await act('draft_drop', { id: S.draft });
      S.draft = '';
      go('recipe', { id, servings: 0 });
    }),
  };
  const post = parts => fetchJson('/kitchen/shopping', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ parts }) });

  window.openKitchen = () => K.cook();
  // Sprache: „Zeig mir das Rezept für Lasagne“, „weiter“
  window.kitchenIntent = s => {
    if (s.view === 'close') { if (S.view === 'cook') K.close(); }
    else if (s.view === 'recipe' && s.recipe) K.recipe(s.recipe);
    else if (s.view === 'cook') K.cook();
    else if (s.view === 'plan') K.plan();
    else if (s.view === 'freezer') K.freezer();
    else K.list();
  };

  ErikaDisplay.registerWidget('kitchen', {
    label: 'Heute gibt es',
    module: 'kitchen',
    load: () => get('/kitchen/state').catch(() => null),
    render(d) {
      const c = d && d.cook, m = d && d.meal;
      return `<div onclick="openKitchen()" style="cursor:pointer;">${pic(c ? c.photo : m && m.photo, 'thumb', 'float:right;width:52px;height:52px;border-radius:10px;margin-left:10px;')}<div style="font-weight:700;overflow-wrap:anywhere;">${esc(c ? c.title : m ? m.title : 'Rezepte ansehen')}</div>
        <div style="font-size:0.76rem;color:var(--muted);margin-top:3px;">${esc(c ? `Schritt ${c.step + 1} von ${c.steps.length}` : m ? m.name[0].toUpperCase() + m.name.slice(1) : 'Was kochen wir heute?')}</div></div>`;
    },
  });
})();
