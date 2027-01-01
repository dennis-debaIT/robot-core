// Störungsübersicht: oben in der Leiste nur zu sehen, wenn etwas nicht läuft
(function () {
  'use strict';
  const esc = ErikaDisplay.escapeHtml;
  const BTN = 'background:none;border:1px solid var(--border);border-radius:12px;color:var(--text);font-size:0.95rem;font-weight:700;cursor:pointer;min-height:48px;padding:8px 16px;';
  const AREA = { robots: ['Zu den Robotern', "navTo('robots')"], cameras: ['Zu den Kameras', "navTo('cameras')"] };
  let data = { items: [], hidden: [] }, timer = null;

  function pill() {
    let b = document.getElementById('sb-faults');
    const n = data.items.length;
    if (!b) {
      const bar = document.querySelector('.status-bar');
      if (!bar || !n) return;
      b = document.createElement('button');
      b.id = 'sb-faults';
      b.onclick = () => window.openFaults();
      b.style.cssText = 'align-self:center;background:none;border:1.5px solid var(--warning);border-radius:999px;color:var(--text);font:inherit;font-size:0.85rem;font-weight:700;cursor:pointer;min-height:44px;padding:4px 16px;white-space:nowrap;';
      bar.insertBefore(b, document.getElementById('sb-notif-btn'));
    }
    b.style.display = n ? '' : 'none';
    b.style.borderColor = data.items.some(x => x.state === 'bad') ? 'var(--danger)' : 'var(--warning)';
    b.textContent = n === 1 ? '⚠️ 1 Störung' : `⚠️ ${n} Störungen`;
  }

  async function load() {
    if (document.hidden) return;
    try { data = await fetchJson('/faults', { cache: 'no-store' }); } catch { return; }
    pill();
    draw();
  }

  function draw() {
    const box = document.getElementById('faults-body');
    if (!box) return;
    const row = (x, off) => `<section style="background:var(--surface);border:1px solid var(--border);border-left:5px solid ${off ? 'var(--border)' : x.state === 'bad' ? 'var(--danger)' : 'var(--warning)'};border-radius:14px;padding:16px 18px;margin-bottom:12px;">
      <div style="font-size:1.1rem;font-weight:800;">${esc(x.title)}</div><div style="margin-top:4px;line-height:1.5;">${esc(x.text)}</div>
      ${off ? '' : `<div style="margin-top:8px;line-height:1.5;"><b>Was tun?</b> ${esc(x.todo)}</div>`}
      <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:12px;">${AREA[x.area] && !off ? `<button style="${BTN}" onclick="closeFaults();${AREA[x.area][1]}">${AREA[x.area][0]}</button>` : ''}
        <button style="${BTN}" data-id="${esc(x.id)}">${off ? 'Wieder anzeigen' : 'Weiß ich, ausblenden'}</button></div></section>`;
    box.innerHTML = (data.items.map(x => row(x)).join('') || '<p style="text-align:center;padding:40px 0;font-size:1.1rem;">✅ Es läuft alles.</p>')
      + (data.hidden.length ? `<div style="font-weight:800;margin:22px 0 10px;color:var(--muted);">Ausgeblendet, bis es wieder gut ist</div>${data.hidden.map(x => row(x, true)).join('')}` : '');
    box.querySelectorAll('[data-id]').forEach(b => b.onclick = async () => {
      b.disabled = true;
      try {
        data = await fetchJson('/faults/hide', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: b.dataset.id }) });
        pill();
        draw();
      } catch { b.disabled = false; }
    });
  }

  window.closeFaults = () => { clearTimeout(timer); document.getElementById('faults')?.remove(); };
  window.openFaults = () => {
    window.closeFaults();
    const el = document.createElement('div');
    el.id = 'faults';
    el.style.cssText = 'position:fixed;inset:0;z-index:8000;background:var(--bg);color:var(--text);display:flex;flex-direction:column;';
    el.innerHTML = `<div style="display:flex;align-items:center;gap:12px;padding:14px 22px;border-bottom:1px solid var(--border);"><div style="flex:1;font-size:1.35rem;font-weight:800;">Störungsübersicht</div>
      <button style="${BTN}" onclick="closeFaults()">Schließen</button></div><div id="faults-body" style="flex:1;overflow-y:auto;padding:18px 22px 32px;max-width:900px;width:100%;margin:0 auto;box-sizing:border-box;"></div>`;
    document.body.appendChild(el);
    timer = setTimeout(window.closeFaults, 5 * 60 * 1000);
    draw();
    load();
  };

  setTimeout(load, 4000);
  setInterval(load, 60 * 1000);
})();
