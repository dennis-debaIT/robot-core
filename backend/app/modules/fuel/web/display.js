// Tanken: Tipp auf den Kraftstoffpreis zeigt Preisverlauf, Prognose (Erika Plus) und die anderen Tankstellen
(function () {
  'use strict';
  const esc = ErikaDisplay.escapeHtml;
  const LEVEL = { now: ['var(--success)', 'jetzt günstig'], wait: ['var(--warning)', 'lieber warten'], learning: ['var(--muted)', 'lernt noch'] };
  const CARD = 'background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:16px 18px;margin-bottom:14px;';
  const BTN = 'background:none;border:1px solid var(--border);border-radius:10px;color:var(--text);font:inherit;font-size:0.9rem;font-weight:700;cursor:pointer;min-height:44px;padding:8px 16px;';
  const ON = 'background:var(--accent);border-color:var(--accent);color:#fff;';
  const RANGES = [[1, '24 Std.'], [7, '7 Tage'], [14, '14 Tage'], [30, '30 Tage']];       // wie in der App
  const W = 900, H = 250, L = 52, R = 8, T = 12, B = 30;
  const S = { data: null, type: 0, entity: '', days: 7, points: null, hist: null, run: 0 };
  let timer = null;

  const price = (x, size) => {
    if (x === null || x === undefined || !Number.isFinite(+x)) return '–';
    const s = Number(x).toFixed(3).replace('.', ',');
    return `<span style="font-size:${size || '1rem'};font-weight:800;white-space:nowrap;">${s.slice(0, -1)}<sup style="font-size:0.6em;">${s.slice(-1)}</sup> €</span>`;
  };
  const moment = t => new Date(t).toLocaleString('de-DE', { weekday: 'short', day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit' }) + ' Uhr';
  const touch = () => { clearTimeout(timer); timer = setTimeout(window.closeFuel, 5 * 60 * 1000); };
  const at = t => { let v = S.points[0][1]; for (const p of S.points) { if (p[0] > t) break; v = p[1]; } return v; };   // gilt bis zur nächsten Änderung

  function ticks(t0, t1) {
    const out = [], hours = (t1 - t0) / 36e5, d = new Date(t0);
    if (hours <= 36) {
      d.setMinutes(0, 0, 0); d.setHours(d.getHours() - d.getHours() % 6);
      for (; d <= t1; d.setHours(d.getHours() + 6)) if (d >= t0) out.push([+d, `${d.getHours()} Uhr`]);
    } else {
      const days = hours / 24, step = days <= 8 ? 1 : days <= 16 ? 2 : 5;
      d.setHours(24, 0, 0, 0);
      for (; d <= t1; d.setDate(d.getDate() + step)) out.push([+d, days <= 8 ? d.toLocaleDateString('de-DE', { weekday: 'short' }) : `${d.getDate()}.${d.getMonth() + 1}.`]);
    }
    return out;
  }

  function scale() {
    const v = S.points.map(p => p[1]), lo = Math.min(...v), hi = Math.max(...v), span = hi - lo > 0.0005 ? hi - lo : 0.01;
    const t0 = S.points[0][0], t1 = Math.max(Date.now(), S.points[S.points.length - 1][0] + 1);
    return { lo, hi, t0, t1, x: t => L + (t - t0) / (t1 - t0) * (W - L - R), y: p => T + (1 - (p - lo) / span) * (H - T - B) };
  }

  function chart() {
    const k = scale(), pts = S.points;
    let line = `M${k.x(pts[0][0]).toFixed(1)} ${k.y(pts[0][1]).toFixed(1)}`;
    pts.slice(1).forEach(p => { line += `H${k.x(p[0]).toFixed(1)}V${k.y(p[1]).toFixed(1)}`; });
    line += `H${k.x(k.t1).toFixed(1)}`;
    const grid = [...new Set([k.hi, (k.hi + k.lo) / 2, k.lo])].map(v => `<line x1="${L}" x2="${W - R}" y1="${k.y(v)}" y2="${k.y(v)}" style="stroke:var(--border)"/><text x="0" y="${k.y(v) + 5}" font-size="14" style="fill:var(--muted)">${v.toFixed(3).replace('.', ',')}</text>`).join('');
    const days = ticks(k.t0, k.t1).map(([t, name]) => `<line x1="${k.x(t)}" x2="${k.x(t)}" y1="${T}" y2="${H - B}" style="stroke:var(--border)"/>${k.x(t) > L + 18 && k.x(t) < W - 24 ? `<text x="${k.x(t)}" y="${H - 8}" font-size="14" text-anchor="middle" style="fill:var(--muted)">${esc(name)}</text>` : ''}`).join('');
    return `<svg id="fuel-chart" viewBox="0 0 ${W} ${H}" style="width:100%;display:block;touch-action:pan-y;cursor:crosshair;" role="img" aria-label="Preisverlauf">${grid}${days}
      <path d="${line}V${H - B}H${L}Z" style="fill:var(--accent);opacity:0.12"/><path d="${line}" style="fill:none;stroke:var(--accent);stroke-width:2.5"/>
      <line id="fuel-mark" y1="${T}" y2="${H - B}" style="stroke:var(--accent);opacity:0"/><circle id="fuel-dot" cx="${k.x(k.t1)}" cy="${k.y(pts[pts.length - 1][1])}" r="6" style="fill:var(--accent);stroke:var(--surface);stroke-width:2"/></svg>`;
  }

  function pick(e) {
    const svg = document.getElementById('fuel-chart');
    if (!svg || !S.points || !S.points.length) return;
    touch();
    const k = scale(), box = svg.getBoundingClientRect(), x = Math.min(W - R, Math.max(L, (e.clientX - box.left) / box.width * W));
    const t = k.t0 + (x - L) / (W - L - R) * (k.t1 - k.t0), v = at(t), mark = document.getElementById('fuel-mark'), dot = document.getElementById('fuel-dot');
    mark.setAttribute('x1', x); mark.setAttribute('x2', x); mark.style.opacity = 0.6;
    dot.setAttribute('cx', x); dot.setAttribute('cy', k.y(v));
    document.getElementById('fuel-when').textContent = moment(t);
    document.getElementById('fuel-price').innerHTML = price(v, '2rem');
  }

  function history() {
    const h = S.hist;
    if (!h) return '<div style="height:250px;display:flex;align-items:center;justify-content:center;color:var(--muted);">Lade…</div>';
    if (h.error || !S.points.length) return `<div style="padding:30px 0;color:var(--muted);">${h.error ? 'Der Preisverlauf lässt sich gerade nicht laden.' : 'Für diesen Zeitraum sind keine Preise gespeichert.'}</div>`;
    const end = (name, p, color) => `<div style="flex:1;background:var(--surface2);border-radius:12px;padding:10px 14px;"><span style="color:var(--muted);font-size:0.85rem;">${name}</span> <span style="color:${color};">${price(p.price, '1.15rem')}</span><div style="color:var(--muted);font-size:0.8rem;">${moment(Date.parse(p.t))}</div></div>`;
    return `${chart()}<div style="display:flex;gap:12px;margin-top:12px;">${end('Günstigster', h.min, 'var(--success)')}${end('Teuerster', h.max, 'var(--danger)')}</div>`;
  }

  function hours(rows) {
    const top = Math.max(1, ...rows.map(h => Math.abs(h.cent)));
    return `<svg viewBox="0 0 ${rows.length * 12} 84" style="width:100%;max-width:520px;display:block;margin-top:12px;" role="img" aria-label="Üblicher Preis je Uhrzeit">${rows.map((h, i) => {
      const len = Math.abs(h.cent) / top * 30;
      return `<rect x="${i * 12 + 1}" y="${(h.cent > 0 ? 34 - len : 34).toFixed(1)}" width="10" height="${Math.max(1, len).toFixed(1)}" rx="1.5" style="fill:${h.cent > 0 ? 'var(--danger)' : 'var(--success)'}"/>${h.h % 6 === 0 ? `<text x="${i * 12 + 6}" y="80" text-anchor="middle" font-size="10" style="fill:var(--muted)">${+h.h}</text>` : ''}`;
    }).join('')}</svg><div style="font-size:0.78rem;color:var(--muted);">Grün: um diese Uhrzeit meist günstiger als im Tagesmittel. Rot: teurer.</div>`;
  }

  function forecast(c) {
    if (!S.data.plus) return `<section style="${CARD}color:var(--muted);">Zu welcher Uhrzeit Tanken meist günstig ist, zeigt Erika Plus.</section>`;
    const a = (S.data.advice || []).find(x => x.label === c.label), l = a && LEVEL[a.level];
    return a ? `<section style="${CARD}"><div style="display:flex;gap:14px;"><b style="flex:1;font-size:1.1rem;">Prognose</b>${l ? `<b style="color:${l[0]};">${l[1]}</b>` : ''}</div>
      <div style="margin-top:8px;line-height:1.5;">${esc(a.text)}</div>${a.hours && a.hours.length ? hours(a.hours) : ''}</section>` : '';
  }

  function draw() {
    const box = document.getElementById('fuel-view-body');
    if (!box || !S.data) return;
    const c = S.data.cards[S.type], all = [c, ...c.alternatives], now = all.find(x => x.entity_id === S.entity) || c;
    box.innerHTML = `${S.data.cards.length > 1 ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px;">${S.data.cards.map((x, i) => `<button data-type="${i}" style="${BTN}${i === S.type ? ON : ''}">${esc(x.label)}</button>`).join('')}</div>` : ''}
      <section style="${CARD}"><div style="display:flex;align-items:flex-end;gap:14px;flex-wrap:wrap;margin-bottom:12px;">
        <div style="flex:1 1 260px;"><b style="font-size:1.1rem;">${esc(c.label)}</b> <span style="color:var(--muted);">${esc(now.station || '')}</span>
          <div id="fuel-price">${price(now.price, '2rem')}</div><div id="fuel-when" style="color:var(--muted);font-size:0.85rem;">Aktueller Preis</div></div>
        <div style="display:flex;gap:6px;">${RANGES.map(([d, name]) => `<button data-days="${d}" style="${BTN}${d === S.days ? ON : ''}">${name}</button>`).join('')}</div></div>${history()}</section>
      ${forecast(c)}
      ${all.length > 1 ? `<section style="${CARD}"><b>Tankstellen</b>${all.map(x => `<button data-entity="${esc(x.entity_id || '')}" style="display:flex;gap:12px;width:100%;align-items:center;min-height:48px;background:none;border:0;border-top:1px solid var(--border);color:var(--text);font:inherit;cursor:pointer;text-align:left;${x === now ? 'font-weight:800;' : ''}"><span style="flex:1;">${esc(x.station || '')}</span>${price(x.price)}</button>`).join('')}</section>` : ''}`;
    const on = (key, run) => box.querySelectorAll(`[data-${key}]`).forEach(b => b.onclick = () => { touch(); run(b.dataset[key]); load(); });
    on('type', v => { S.type = +v; S.entity = S.data.cards[S.type].entity_id; });
    on('days', v => { S.days = +v; });
    on('entity', v => { S.entity = v; });
    const svg = document.getElementById('fuel-chart');
    if (svg) { svg.onpointerdown = pick; svg.onpointermove = e => { if (e.buttons || e.pointerType === 'mouse') pick(e); }; }
  }

  async function load() {
    const run = ++S.run;
    S.hist = null;
    draw();
    let h;
    try { h = await fetchJson(`/fuel/history?entity_id=${encodeURIComponent(S.entity)}&days=${S.days}`, { cache: 'no-store' }); } catch { h = { error: true }; }
    if (run !== S.run) return;                 // inzwischen etwas anderes gewählt
    S.points = (h.points || []).map(p => [Date.parse(p.t), +p.price]);
    S.hist = h;
    draw();
  }

  window.closeFuel = () => { clearTimeout(timer); S.run++; document.getElementById('fuel-view')?.remove(); };
  window.openFuel = async () => {
    window.closeFuel();
    const el = document.createElement('div');
    el.id = 'fuel-view';
    el.style.cssText = 'position:fixed;inset:0;z-index:8000;background:var(--bg);color:var(--text);display:flex;flex-direction:column;';
    el.innerHTML = `<div style="display:flex;align-items:center;padding:14px 26px;border-bottom:1px solid var(--border);"><div style="flex:1;font-size:1.25rem;font-weight:800;">Tanken</div>
        <button onclick="closeFuel()" style="${BTN}">Schließen</button></div>
      <div id="fuel-view-body" style="flex:1;overflow-y:auto;padding:18px 26px 32px;max-width:980px;width:100%;margin:0 auto;box-sizing:border-box;">Lade…</div>`;
    document.body.appendChild(el);
    touch();
    try {
      const d = await fetchJson('/fuel/details', { cache: 'no-store' });
      if (!d.cards.length) throw new Error('leer');
      Object.assign(S, { data: d, type: 0, entity: d.cards[0].entity_id, days: 7 });
    } catch {
      const b = document.getElementById('fuel-view-body');
      if (b) b.textContent = 'Die Kraftstoffpreise lassen sich gerade nicht laden.';
      return;
    }
    if (el.isConnected) load();
  };
})();
