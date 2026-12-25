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
