// Monatsbericht am Display: Kachel „Monatsbericht“ und die ganze Ansicht (openMonthReport)
(function () {
  'use strict';
  const esc = ErikaDisplay.escapeHtml;
  let month = '';
  let closeTimer = null;

  async function load(which) {
    const r = await fetch('/plus/report' + (which ? '?month=' + encodeURIComponent(which) : ''), { cache: 'no-store' });
    if (!r.ok) throw new Error(r.status === 403 ? 'plus' : 'HTTP ' + r.status);
    return r.json();
  }

  function change(c) {
    if (!c) return '';
    const color = c.good === true ? 'var(--success)' : c.good === false ? 'var(--danger)' : 'var(--muted)';
    return `<div style="font-size:0.72rem;color:${color};margin-top:3px;">${esc(c.text)}</div>`;
  }

  // Balken je Tag: Netz und Sonne nebeneinander, Zahlen nur an jedem fünften Tag
  function chart(c) {
    if (!c) return '';
    const w = 680, h = 170, left = 34, bottom = 22, top = 8;
    const series = [['grid', 'Netz', 'var(--warning)'], ['solar', 'Solaranlage', 'var(--success)']].filter(s => (c[s[0]] || []).length);
    const max = Math.max(1, ...series.flatMap(s => c[s[0]]));
    const slot = (w - left) / c.days.length;
    const bar = Math.max(2, slot * 0.76 / series.length);
    const y = v => top + (h - top - bottom) * (1 - v / max);
    const bars = c.days.map((d, i) => series.map((s, k) => {
      const v = c[s[0]][i] || 0;
      return `<rect x="${(left + i * slot + slot * 0.12 + k * bar).toFixed(1)}" y="${y(v).toFixed(1)}" width="${(bar - 0.6).toFixed(1)}" height="${Math.max(0, h - bottom - y(v)).toFixed(1)}" rx="1.5" style="fill:${s[2]}"/>`;
    }).join('') + (d === 1 || d % 5 === 0 ? `<text x="${(left + (i + 0.5) * slot).toFixed(1)}" y="${h - 6}" text-anchor="middle" font-size="10" style="fill:var(--muted)">${d}.</text>` : '')).join('');
    const lines = [0, 0.5, 1].map(f => `<line x1="${left}" x2="${w}" y1="${y(max * f).toFixed(1)}" y2="${y(max * f).toFixed(1)}" style="stroke:var(--border)" stroke-width="1"/>
      <text x="${left - 5}" y="${(y(max * f) + 3.5).toFixed(1)}" text-anchor="end" font-size="10" style="fill:var(--muted)">${Math.round(max * f)}</text>`).join('');
    const legend = series.map(s => `<span style="display:inline-flex;align-items:center;gap:6px;margin-right:16px;"><span style="width:10px;height:10px;border-radius:3px;background:${s[2]};"></span>${s[1]}</span>`).join('');
    return `<div style="margin:18px 0 6px;font-size:0.76rem;color:var(--muted);">${legend}${esc(c.unit)} pro Tag</div>
      <svg viewBox="0 0 ${w} ${h}" style="width:100%;display:block;" role="img" aria-label="Strom je Tag">${lines}${bars}</svg>`;
  }

  function body(d) {
    if (d.empty) return `<p style="color:var(--muted);text-align:center;padding:40px 0;">Für ${esc(d.title)} ist noch nichts aufgezeichnet.</p>`;
    const note = [d.note, d.missing].filter(Boolean).map(t => `<div style="font-size:0.78rem;color:var(--muted);margin-bottom:12px;">${esc(t)}</div>`).join('');
    const kpis = `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;">${d.kpis.map(k => `
      <div style="background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:14px 16px;">
        <div style="font-size:0.76rem;color:var(--muted);">${esc(k.label)}</div>
        <div style="font-size:1.6rem;font-weight:800;color:var(--text);margin-top:2px;">${esc(k.value)}</div>
        ${k.hint ? `<div style="font-size:0.72rem;color:var(--muted);">${esc(k.hint)}</div>` : ''}${change(k.change)}
      </div>`).join('')}</div>`;
    const tips = d.tips.length ? `<div style="background:var(--surface2);border-radius:14px;padding:14px 16px;margin-top:16px;">
      <div style="font-size:0.82rem;font-weight:800;color:var(--accent);margin-bottom:6px;">Aufgefallen</div>${d.tips.map(t => `<div style="font-size:0.86rem;color:var(--text);line-height:1.5;margin-top:4px;">${esc(t)}</div>`).join('')}</div>` : '';
    const parts = `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:18px;margin-top:18px;">${d.sections.map(s => `
      <div><div style="font-size:0.82rem;font-weight:800;color:var(--text);margin-bottom:6px;">${esc(s.title)}</div>
        ${s.lines.map(l => `<div style="font-size:0.84rem;color:var(--text);opacity:0.86;line-height:1.55;">${esc(l)}</div>`).join('')}</div>`).join('')}</div>`;
    return note + kpis + tips + chart(d.chart) + parts;
  }

  async function show(which) {
    const box = document.getElementById('month-report-body');
    const title = document.getElementById('month-report-title');
    if (!box) return;
    box.innerHTML = '<div style="color:var(--muted);text-align:center;padding:40px 0;">Lade…</div>';
    try {
      const d = await load(which);
      month = d.month;
      if (!document.getElementById('month-report-body')) return;
      title.textContent = d.title;
      const i = (d.months || []).findIndex(m => m.month === d.month);
      const step = (id, target) => {
        const b = document.getElementById(id);
        b.disabled = !target; b.style.opacity = target ? 1 : 0.3;
        b.onclick = () => target && show(target.month);
      };
      step('month-report-prev', d.months?.[i + 1]);
      step('month-report-next', i > 0 ? d.months[i - 1] : null);
      box.innerHTML = body(d);
      box.scrollTop = 0;
    } catch (e) {
      box.innerHTML = `<div style="color:var(--muted);text-align:center;padding:40px 0;">${e.message === 'plus' ? 'Der Monatsbericht gehört zu Erika Plus.' : 'Der Bericht lässt sich gerade nicht laden.'}</div>`;
    }
    clearTimeout(closeTimer);
    closeTimer = setTimeout(window.closeMonthReport, 5 * 60 * 1000);      // das Display kehrt von selbst zurück
  }

  window.closeMonthReport = () => { clearTimeout(closeTimer); document.getElementById('month-report')?.remove(); };

  window.openMonthReport = which => {
    window.closeMonthReport();
    const el = document.createElement('div');
    el.id = 'month-report';
    el.style.cssText = 'position:fixed;inset:0;z-index:8000;background:var(--bg);display:flex;flex-direction:column;';
    const button = 'background:none;border:1px solid var(--border);border-radius:10px;color:var(--text);font-size:0.9rem;font-weight:700;cursor:pointer;min-width:46px;min-height:44px;padding:8px 14px;';
    el.innerHTML = `
      <div style="display:flex;align-items:center;gap:12px;padding:18px 26px;border-bottom:1px solid var(--border);">
        <button id="month-report-prev" style="${button}" aria-label="Monat davor">‹</button>
        <button id="month-report-next" style="${button}" aria-label="Monat danach">›</button>
        <div style="flex:1;"><div style="font-size:0.74rem;color:var(--muted);">Monatsbericht</div>
          <div id="month-report-title" style="font-size:1.25rem;font-weight:800;color:var(--text);">&nbsp;</div></div>
        <button style="${button}" onclick="closeMonthReport()">Schließen</button>
      </div>
      <div id="month-report-body" style="flex:1;overflow-y:auto;padding:20px 26px 32px;max-width:980px;width:100%;margin:0 auto;box-sizing:border-box;"></div>`;
    document.body.appendChild(el);
    show(which || '');
  };

  // ── Prognose: Sonne für Auto und Geräte, günstige Zeiten zum Tanken ──
  const LEVEL = { good: ['var(--success)', 'reicht'], some: ['var(--warning)', 'teilweise'], none: ['var(--muted)', 'reicht nicht'], full: ['var(--muted)', 'nicht nötig'],
                  now: ['var(--success)', 'jetzt'], wait: ['var(--warning)', 'warten'], learning: ['var(--muted)', 'lernt noch'] };
  const badge = l => `<span style="font-size:0.72rem;font-weight:700;color:${(LEVEL[l] || LEVEL.none)[0]};white-space:nowrap;">${(LEVEL[l] || LEVEL.none)[1]}</span>`;

  async function loadForecast() {
    const r = await fetch('/plus/forecast', { cache: 'no-store' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }

  function sunDays(s) {
    const max = Math.max(1, ...s.days.flatMap(d => d.hours.map(h => h.pv)));
    return `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;">${s.days.map(d => {
      const byHour = Object.fromEntries(d.hours.map(h => [h.h, h]));
      const bars = Array.from({ length: 16 }, (_, i) => i + 6).map((h, i) => {
        const v = byHour[h] || { pv: 0, over: 0 }, y = x => 60 * (1 - x / max);
        return `<rect x="${i * 12 + 1}" y="${y(v.pv).toFixed(1)}" width="10" height="${(60 - y(v.pv)).toFixed(1)}" rx="1.5" style="fill:var(--warning);opacity:0.35"/>
          <rect x="${i * 12 + 1}" y="${y(v.over).toFixed(1)}" width="10" height="${(60 - y(v.over)).toFixed(1)}" rx="1.5" style="fill:var(--success)"/>`;
      }).join('');
      return `<div style="background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:14px 16px;">
        <div style="font-size:0.84rem;font-weight:700;color:var(--text);">${esc(d.name)}${d.rest ? ' noch' : ''}</div>
        <div style="font-size:1.3rem;font-weight:800;color:var(--text);">${esc(String(d.kwh).replace('.', ','))} kWh</div>
        <svg viewBox="0 0 192 76" style="width:100%;display:block;margin-top:8px;" role="img" aria-label="Sonnenstrom je Stunde">${bars}
          ${[6, 12, 18].map(h => `<text x="${(h - 6) * 12 + 6}" y="74" text-anchor="middle" font-size="10" style="fill:var(--muted)">${h}</text>`).join('')}</svg>
        <div style="font-size:0.76rem;color:var(--muted);margin-top:4px;">davon übrig: ${esc(String(d.over).replace('.', ','))} kWh</div></div>`;
    }).join('')}</div>`;
  }

  function forecastBody(d) {
    const card = (title, level, text, extra = '') => `<div style="background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:14px 16px;">
      <div style="display:flex;justify-content:space-between;gap:10px;"><strong style="color:var(--text);">${esc(title)}</strong>${badge(level)}</div>
      <div style="font-size:0.86rem;color:var(--text);opacity:0.86;line-height:1.5;margin-top:4px;">${esc(text)}</div>${extra}</div>`;
    const head = t => `<div style="font-size:0.95rem;font-weight:800;color:var(--text);margin:20px 0 10px;">${t}</div>`;
    const grid = inner => `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:12px;">${inner}</div>`;
    let html = '';
    if (d.solar && d.solar.missing) html += `<p style="color:var(--muted);">${esc(d.solar.missing)}</p>`;
    if (d.solar && d.solar.days) {
      html += sunDays(d.solar) + `<div style="font-size:0.76rem;color:var(--muted);margin-top:8px;">Hell: erwarteter Sonnenstrom je Stunde. Grün: was davon voraussichtlich übrig bleibt.${d.solar.accuracy ? ' ' + esc(d.solar.accuracy.text) : ''}</div>`;
      html += head('Wann lohnt es sich?') + grid(d.solar.cards.map(t => card(t.name, t.level, t.text, t.saved >= 0.15 ? `<div style="font-size:0.78rem;color:var(--success);margin-top:4px;">spart etwa ${esc(t.saved.toFixed(2).replace('.', ','))} €</div>` : '')).join(''));
    }
    if (d.fuel.length) html += head('Tanken') + grid(d.fuel.map(f => {
      const top = Math.max(1, ...f.hours.map(h => Math.abs(h.cent)));
      const bars = f.hours.map((h, i) => { const len = Math.abs(h.cent) / top * 30; return `<rect x="${i * 12 + 1}" y="${(h.cent > 0 ? 34 - len : 34).toFixed(1)}" width="10" height="${Math.max(1, len).toFixed(1)}" rx="1.5" style="fill:${h.cent > 0 ? 'var(--danger)' : 'var(--success)'}"/>${h.h % 6 === 0 ? `<text x="${i * 12 + 6}" y="80" text-anchor="middle" font-size="10" style="fill:var(--muted)">${h.h}</text>` : ''}`; }).join('');
      return card(`${f.label}${f.station ? ' · ' + f.station : ''}`, f.level, f.text, f.hours.length ? `<svg viewBox="0 0 192 84" style="width:100%;max-width:420px;display:block;margin-top:10px;" role="img" aria-label="Üblicher Preis je Uhrzeit">${bars}</svg>
        <div style="font-size:0.74rem;color:var(--muted);">Grün: um diese Uhrzeit meist günstiger als im Tagesmittel. Rot: teurer.</div>` : '');
    }).join(''));
    return html || '<p style="color:var(--muted);text-align:center;padding:40px 0;">Für eine Prognose braucht es eine Solaranlage oder eine ausgewählte Tankstelle.</p>';
  }

  window.closeForecast = () => { clearTimeout(closeTimer); document.getElementById('plus-forecast')?.remove(); };
  window.openForecast = async () => {
    window.closeForecast();
    const el = document.createElement('div');
    el.id = 'plus-forecast';
    el.style.cssText = 'position:fixed;inset:0;z-index:8000;background:var(--bg);display:flex;flex-direction:column;';
    el.innerHTML = `<div style="display:flex;align-items:center;padding:18px 26px;border-bottom:1px solid var(--border);">
        <div style="flex:1;font-size:1.25rem;font-weight:800;color:var(--text);">Prognose</div>
        <button onclick="closeForecast()" style="background:none;border:1px solid var(--border);border-radius:10px;color:var(--text);font-size:0.9rem;font-weight:700;cursor:pointer;min-height:44px;padding:8px 14px;">Schließen</button></div>
      <div id="plus-forecast-body" style="flex:1;overflow-y:auto;padding:20px 26px 32px;max-width:980px;width:100%;margin:0 auto;box-sizing:border-box;color:var(--muted);">Lade…</div>`;
    document.body.appendChild(el);
    closeTimer = setTimeout(window.closeForecast, 5 * 60 * 1000);
    try { const d = await loadForecast(); const b = document.getElementById('plus-forecast-body'); if (b) b.innerHTML = forecastBody(d); }
    catch (e) { const b = document.getElementById('plus-forecast-body'); if (b) b.textContent = 'Die Prognose lässt sich gerade nicht laden.'; }
  };

  // ── Stromcheck: Abschlag, Monat, Dauerverbrauch, Tagesverlauf ──
  const num = (x, d = 0) => Number(x || 0).toLocaleString('de-DE', { minimumFractionDigits: d, maximumFractionDigits: d });
  async function loadPower() {
    const r = await fetch('/plus/power', { cache: 'no-store' });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }

  function powerBody(d) {
    const tile = (label, value, hint, color = 'var(--text)') => `<div style="background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:14px 16px;">
      <div style="font-size:0.78rem;color:var(--muted);">${esc(label)}</div><div style="font-size:1.5rem;font-weight:800;color:${color};margin:2px 0;">${esc(value)}</div>
      <div style="font-size:0.78rem;color:var(--muted);line-height:1.45;">${esc(hint)}</div></div>`;
    const card = (title, inner) => `<div style="background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:16px 18px;margin-top:14px;">
      <div style="font-size:0.95rem;font-weight:800;color:var(--text);margin-bottom:8px;">${title}</div>${inner}</div>`;
    const para = (t, color = 'var(--text)') => `<div style="font-size:0.88rem;line-height:1.55;color:${color};margin:4px 0;">${esc(t)}</div>`;
    const devs = d.devices || [];
    const device = x => `<div style="display:flex;justify-content:space-between;gap:12px;padding:8px 0;border-top:1px solid var(--border);">
      <div style="min-width:0;"><div style="font-size:0.9rem;font-weight:700;color:var(--text);">${esc(x.name)}</div>
        <div style="font-size:0.78rem;color:var(--muted);">${x.on === false ? 'Steckdose aus' : x.lost ? 'Steckdose antwortet nicht' : x.watt === null ? 'kein Messwert' : `gerade ${num(x.watt)} W`}${x.standby ? ` · Standby ${num(x.standby)} W` : ''}${x.learning ? ' · lernt noch' : ''}</div></div>
      <div style="text-align:right;white-space:nowrap;"><div style="font-size:0.9rem;font-weight:700;color:var(--text);">${x.cost_year !== null ? `${num(x.cost_year)} € im Jahr` : x.kwh_year !== null ? `${num(x.kwh_year)} kWh im Jahr` : ''}</div>
        <div style="font-size:0.78rem;color:var(--muted);">${x.kwh_day !== null ? `${num(x.kwh_day, 1)} kWh am Tag` : ''}</div></div></div>`;
    const alerts = devs.filter(x => x.alert).map(x => `<div style="background:var(--surface);border:2px solid var(--warning);border-radius:14px;padding:16px 18px;margin-top:14px;">
      <div style="font-size:0.95rem;font-weight:800;color:var(--warning);margin-bottom:6px;">🔌 ${esc(x.name)}</div>${para(x.alert)}</div>`).join('');
    const devices = alerts + (devs.length ? card('Einzeln gemessene Geräte', devs.map(device).join('')) : '');
    if (d.missing) return `<p style="color:var(--muted);text-align:center;padding:${devs.length ? 12 : 40}px 0;">${esc(d.missing)}</p>${devices}`;
    const m = d.month, y = d.year, b = d.base, p = d.profile, eur = d.has_price;
    const tiles = [];
    if (y && y.balance !== null) tiles.push(tile(y.balance >= 0 ? 'Voraussichtlich zurück' : 'Voraussichtlich nachzahlen', `${num(Math.abs(y.balance))} €`, `bei ${num(y.advance)} € Abschlag im Monat`, y.level === 'bad' ? 'var(--danger)' : 'var(--success)'));
    else if (y && eur) tiles.push(tile('Kosten im Abrechnungsjahr', `${num(y.cost)} €`, `etwa ${num(y.fair)} € im Monat`));
    if (m) tiles.push(eur ? tile(`${m.name} am Monatsende`, `${num(m.cost)} €`, `bisher ${num(m.cost_so_far)} €${m.before ? ` · ${m.before_name} ${num(m.before)} €` : ''}`) : tile(`${m.name} am Monatsende`, `${num(m.kwh)} kWh`, `bisher ${num(m.so_far)} kWh aus dem Netz`));
    if (b) tiles.push(tile('Läuft dauernd', `${num(b.watt)} W`, eur ? `${d.solar ? 'bis zu' : 'rund'} ${num(b.cost_year)} € im Jahr` : `${num(b.kwh_year)} kWh im Jahr`, b.level === 'high' ? 'var(--warning)' : 'var(--text)'));
    let html = tiles.length ? `<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;">${tiles.join('')}</div>` : '';
    if (d.fault) html += `<div style="background:var(--surface);border:2px solid var(--danger);border-radius:14px;padding:16px 18px;margin-top:14px;">
      <div style="font-size:0.95rem;font-weight:800;color:var(--danger);margin-bottom:6px;">☀️ Solaranlage prüfen</div>${para(d.fault.text)}</div>`;
    html += devices;
    if (d.learning) html += card('Noch am Lernen', para(d.learning));
    if (y) {
      const range = eur ? para(`Wahrscheinlich zwischen ${num(y.low)} und ${num(y.high)} €. Gemessen sind ${y.measured} % des Jahres, der Rest ist aus eurem Verlauf und der Jahreszeit geschätzt.`, 'var(--muted)') : '';
      html += card('Dein Stromjahr', para(y.text) + range);
    }
    if (b) html += card('Dauerverbrauch', para(`In der ruhigsten Stunde der Nacht braucht das Haus etwa ${num(b.watt)} Watt. ${b.text}`) + (b.change ? para(b.change.text, b.change.watt > 0 ? 'var(--warning)' : 'var(--success)') : ''));
    if (p) {
      const top = Math.max(...p.hours, 0.1);
      const bars = p.hours.map((v, i) => `<rect x="${i * 20 + 3}" y="${(90 * (1 - v / top)).toFixed(1)}" width="14" height="${(90 * v / top).toFixed(1)}" rx="2" style="fill:var(--accent);opacity:${i === p.top ? 1 : 0.5}"/>`).join('');
      html += card('Ein üblicher Tag', `<svg viewBox="0 0 480 108" style="width:100%;display:block;" role="img" aria-label="Verbrauch je Stunde">${bars}
        ${[0, 6, 12, 18, 23].map(h => `<text x="${h === 0 ? 3 : h === 23 ? 477 : h * 20 + 10}" y="104" text-anchor="${h === 0 ? 'start' : h === 23 ? 'end' : 'middle'}" font-size="9" style="fill:var(--muted)">${h} Uhr</text>`).join('')}</svg>
        <div style="display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:8px;">${p.blocks.map(x => `<span style="font-size:0.82rem;color:var(--muted);">${esc(x.name)} <strong style="color:var(--text);">${x.share} %</strong></span>`).join('')}
        <span style="font-size:0.82rem;color:var(--muted);">zusammen <strong style="color:var(--text);">${num(p.day, 1)} kWh</strong></span></div>`);
    }
    if (d.unusual.length) html += card('Auffällige Tage', d.unusual.map(u => para(u.text)).join(''));
    if (d.tips.length) html += card('Was du tun kannst', d.tips.map(t => para(t)).join(''));
    return html;
  }

  window.closePowerCheck = () => { clearTimeout(closeTimer); document.getElementById('plus-power')?.remove(); };
  window.openPowerCheck = async () => {
    window.closePowerCheck();
    const el = document.createElement('div');
    el.id = 'plus-power';
    el.style.cssText = 'position:fixed;inset:0;z-index:8000;background:var(--bg);display:flex;flex-direction:column;';
    el.innerHTML = `<div style="display:flex;align-items:center;padding:18px 26px;border-bottom:1px solid var(--border);">
        <div style="flex:1;font-size:1.25rem;font-weight:800;color:var(--text);">Stromcheck</div>
        <button onclick="closePowerCheck()" style="background:none;border:1px solid var(--border);border-radius:10px;color:var(--text);font-size:0.9rem;font-weight:700;cursor:pointer;min-height:44px;padding:8px 14px;">Schließen</button></div>
      <div id="plus-power-body" style="flex:1;overflow-y:auto;padding:20px 26px 32px;max-width:980px;width:100%;margin:0 auto;box-sizing:border-box;color:var(--muted);">Rechne…</div>`;
    document.body.appendChild(el);
    closeTimer = setTimeout(window.closePowerCheck, 5 * 60 * 1000);
    const put = h => { const x = document.getElementById('plus-power-body'); if (x) x.innerHTML = h; };
    try { put(powerBody(await loadPower())); } catch (e) { put('Der Stromcheck lässt sich gerade nicht laden.'); }
  };

  ErikaDisplay.registerWidget('plus_power', {
    label: 'Stromcheck',
    module: 'plus',
    load: () => loadPower().catch(() => null),
    render(d) {
      if (!d || d.missing || !(d.month || d.base)) return '<div style="color:var(--muted);font-size:0.8rem;">Noch keine Auswertung</div>';
      const rows = [d.year && d.year.balance !== null ? [d.year.balance >= 0 ? 'Jahr: zurück' : 'Jahr: nachzahlen', `${num(Math.abs(d.year.balance))} €`] : null,
                    d.month ? [`${d.month.name} am Ende`, d.has_price ? `${num(d.month.cost)} €` : `${num(d.month.kwh)} kWh`] : null, d.base ? ['Läuft dauernd', `${num(d.base.watt)} W`] : null].filter(Boolean);
      return `<div onclick="openPowerCheck()" style="cursor:pointer;">${rows.map(([a, b]) => `<div style="display:flex;justify-content:space-between;gap:10px;margin:4px 0;">
        <span style="font-size:0.8rem;color:var(--muted);">${esc(a)}</span><strong style="font-size:0.84rem;color:var(--text);">${esc(b)}</strong></div>`).join('')}</div>`;
    },
  });

  ErikaDisplay.registerWidget('plus_forecast', {
    label: 'Prognose',
    module: 'plus',
    load: () => loadForecast().catch(() => null),
    render(d) {
      const rows = d ? [...(d.solar?.days || []).filter(x => !x.rest).slice(0, 2).map(x => [x.name, String(x.kwh).replace('.', ',') + ' kWh Sonne']),
                        ...d.fuel.filter(f => f.when).slice(0, 1).map(f => [f.label, f.when]), ...d.fuel.filter(f => f.level === 'now').slice(0, 1).map(f => [f.label, 'jetzt günstig'])] : [];
      if (!rows.length) return '<div style="color:var(--muted);font-size:0.8rem;">Noch keine Prognose</div>';
      return `<div onclick="openForecast()" style="cursor:pointer;">${rows.map(([a, b]) => `<div style="display:flex;justify-content:space-between;gap:10px;margin:4px 0;">
        <span style="font-size:0.8rem;color:var(--muted);">${esc(a)}</span><strong style="font-size:0.84rem;color:var(--text);text-align:right;">${esc(b)}</strong></div>`).join('')}</div>`;
    },
  });

  ErikaDisplay.registerWidget('plus_month', {
    label: 'Monatsbericht',
    module: 'plus',
    load: () => load('').catch(() => null),
    render(d) {
      if (!d || d.empty) return '<div style="color:var(--muted);font-size:0.8rem;">Noch kein Bericht</div>';
      return `<div onclick="openMonthReport('${esc(d.month)}')" style="cursor:pointer;">
        <div style="font-size:0.76rem;color:var(--muted);margin-bottom:6px;">${esc(d.title)}</div>
        ${d.kpis.slice(0, 2).map(k => `<div style="display:flex;justify-content:space-between;gap:10px;margin:4px 0;">
          <span style="font-size:0.8rem;color:var(--muted);">${esc(k.label)}</span><strong style="color:var(--text);">${esc(k.value)}</strong></div>`).join('')
          || `<div style="font-size:0.8rem;color:var(--text);">${esc(d.sections[0]?.lines[0] || '')}</div>`}</div>`;
    },
  });
})();
