/**
 * display-liga.js — Fußball-Liga-Modul
 *
 * Auto-Overlay (wie Turnier) + Vollansicht über das Panel-System:
 *   Links  = Liga-Auswahl + Team-Fokus  (left-content)
 *   Mitte  = Spieltag-Karten            (cal-overlay)
 *   Rechts = Tabelle mit Logos          (setPanel)
 */
(function () {
  'use strict';

  // ── State ──────────────────────────────────────────────────────
  let _interval        = null;
  let _fullViewOpen    = false;
  let _kaderOpen       = false;   // Kader-Overlay aktiv → Poll überspringt Left+Center
  let _kaderPlayers    = [];      // geladener + sortierter Kader für Back-Navigation
  let _selectedCode    = null;
  let _ligaData        = null;
  let _standingsCache  = {};
  let _standingsAt     = {};      // Ladezeitpunkt je Liga (für periodisches Neuladen)
  let _tmProfile       = null;   // gecachtes TM-Vereinsprofil (Lieblingsverein links)
  let _tmLoadedFor     = null;   // team_name für den _tmProfile geladen wurde
  let _tmLoadFailed    = false;  // letzter Ladeversuch fehlgeschlagen (z.B. externer Dienst down)
  let _teamViewOpen    = false;  // Team-Detail-Overlay aktiv → Poll überspringt Center
  let _teamDetailId    = null;   // team_id der aktuell angezeigten Vereinsdetails
  let _teamDetailName  = null;   // Vereinsname für Team-Detail
  const _tdHtmlCache   = {};     // `${teamId}:focus|profile` → { html, ts } — repeat visits instant
  const _TD_CACHE_TTL  = 5 * 60_000; // 5 Minuten
  let _kaderTeamName   = null;   // null = Lieblingsverein, sonst überschriebener Name
  let _kaderTeamId     = null;   // football-data.org team_id für squad-Endpoint (Turnierteams)
  let _kaderTeamCrest  = null;   // Wappen des aktuellen Kader-Teams (fdo-Quelle)
  let _kaderFdoNames   = [];    // Alternative Teamnamen aus fd.o für TM-Fallback-Suche
  let _kaderBackAction = 'matchday'; // 'matchday' | 'team' | 'tournament' | 'kader-back' — wohin zurück aus Kader
  let _kaderStack      = [];         // Stapel vorheriger Kader-Zustände für Club-Navigation
  let _kaderSearch     = '';         // aktueller Suchbegriff in der Kaderliste
  let _kaderLoadFailed = false;      // letzter Kader-Ladeversuch ist am Netzwerk gescheitert (nicht nur leer)

  // Fingerprints der zuletzt gerenderten Eingabedaten je Panel — bei jedem
  // 10s-Poll unverändert → kein innerHTML-Rebuild (verhindert Aufflackern von
  // Live-Banner/Tabelle/Spieltag-Karten, wenn sich seit dem letzten Tick
  // nichts geändert hat).
  let _lastOverlayFp  = null;
  let _lastLeftFp     = null;
  let _lastCenterFp   = null;
  let _lastRightFp    = null;

  // Kader-Profil-Cache: Team-Key → {players, crest, fdoNames, ts}
  // Überleben Navigation weg + zurück ohne erneuten Prefetch (1h TTL)

  const POLL_MS = 10_000;

  // ── Hilfsfunktionen ────────────────────────────────────────────

  function _esc(s) {
    return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  }

  function _fmtTime(utcDate) {
    if (!utcDate) return '';
    try { return new Date(utcDate).toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Berlin' }); }
    catch { return ''; }
  }

  function _fmtDate(utcDate) {
    if (!utcDate) return '';
    try { return new Date(utcDate).toLocaleDateString('de-DE', { weekday: 'short', day: '2-digit', month: '2-digit', timeZone: 'Europe/Berlin' }); }
    catch { return ''; }
  }

  function _isToday(utcDate) {
    if (!utcDate) return false;
    return new Date(utcDate).toDateString() === new Date().toDateString();
  }

  function _countdown(utcDate) {
    if (!utcDate) return '';
    const diff = new Date(utcDate) - Date.now();
    if (diff <= 0) return '';
    const totalMin = Math.floor(diff / 60_000);
    // Ab einem Tag Vorlauf nur noch in Tagen anzeigen (z.B. "in 11 Tagen"
    // statt "in 285h 32min") — Stunden-/Minuten-Genauigkeit ist bei mehr als
    // einem Tag Vorlauf keine nützliche Information mehr.
    if (totalMin >= 1440) {
      const d = Math.floor(totalMin / 1440);
      return `in ${d} Tag${d === 1 ? '' : 'en'}`;
    }
    const h = Math.floor(totalMin / 60);
    const m = totalMin % 60;
    return h > 0 ? `in ${h}h ${m}min` : `in ${m}min`;
  }

  function _liveMinute(utcDate) {
    if (!utcDate) return '';
    const elapsed = Math.floor((Date.now() - new Date(utcDate)) / 60_000);
    if (elapsed < 0) return '';
    // Erste Halbzeit: 0–52 min elapsed → Spielminute 1–45(+)
    if (elapsed <= 52) return `${Math.max(1, Math.min(elapsed, 45))}'`;
    // Halbzeitpause: 53–62 min elapsed → HZ
    if (elapsed <= 62) return 'HZ';
    // Zweite Halbzeit: ab 63 min elapsed, abzgl. ~17 min Pause → Spielminute 46–90(+)
    const minH2 = elapsed - 17;
    return `${Math.min(minH2, 90)}'`;
  }

  function _suffix(score) {
    if (score?.penalties?.home != null) return ' n.E.';
    if (score?.extraTime?.home  != null) return ' n.V.';
    return '';
  }

  function _favId() {
    return _ligaData?.favorite_team_id ? Number(_ligaData.favorite_team_id) : null;
  }

  function _isFav(match) {
    const fav = _favId();
    return fav ? (match?.homeTeam?.id === fav || match?.awayTeam?.id === fav) : false;
  }

  // ── Transfermarkt ──────────────────────────────────────────────

  // TM API liefert englische Positionsnamen — einheitliche Map für Short, Gruppe und deutschen Label
  const _TM_POS = {
    'Goalkeeper':         { short: 'TW',  group: 0, de: 'Torwart' },
    'Sweeper':            { short: 'LIB', group: 1, de: 'Libero' },
    'Centre-Back':        { short: 'IV',  group: 1, de: 'Innenverteidiger' },
    'Left-Back':          { short: 'LV',  group: 1, de: 'Linker Verteidiger' },
    'Right-Back':         { short: 'RV',  group: 1, de: 'Rechter Verteidiger' },
    'Left Wing-Back':     { short: 'LWB', group: 1, de: 'Linker Wingback' },
    'Right Wing-Back':    { short: 'RWB', group: 1, de: 'Rechter Wingback' },
    'Defensive Midfield': { short: 'DM',  group: 2, de: 'Defensives Mittelfeld' },
    'Central Midfield':   { short: 'ZM',  group: 2, de: 'Zentrales Mittelfeld' },
    'Attacking Midfield': { short: 'OM',  group: 2, de: 'Offensives Mittelfeld' },
    'Left Midfield':      { short: 'LM',  group: 2, de: 'Linkes Mittelfeld' },
    'Right Midfield':     { short: 'RM',  group: 2, de: 'Rechtes Mittelfeld' },
    'Left Winger':        { short: 'LA',  group: 3, de: 'Linksaußen' },
    'Right Winger':       { short: 'RA',  group: 3, de: 'Rechtsaußen' },
    'Second Striker':     { short: 'HS',  group: 3, de: 'Hängende Spitze' },
    'Centre-Forward':     { short: 'ST',  group: 3, de: 'Mittelstürmer' },
    // football-data.org Positionen (Turnierteams / Nationalmannschaften)
    'Defence':            { short: 'DEF', group: 1, de: 'Verteidiger' },
    'Midfield':           { short: 'MF',  group: 2, de: 'Mittelfeld' },
    'Offence':            { short: 'ANG', group: 3, de: 'Angreifer' },
  };
  const _POS_GROUP_LABEL = ['Tor', 'Abwehr', 'Mittelfeld', 'Sturm'];

  function _posEntry(pos) {
    // Achtung: typeof null === 'object' — ohne den truthy-Check würde pos.main
    // bei null (z.B. Abgänge haben immer position:null) mit TypeError abstürzen.
    const key = (pos && typeof pos === 'object' ? (pos.main || '') : (pos || ''));
    return _TM_POS[key] || null;
  }
  function _posShort(pos)  { const e = _posEntry(pos); return e ? e.short : (pos ? String(typeof pos === 'object' ? pos.main || '' : pos).slice(0, 3) : '–') || '–'; }
  function _posGroup(pos)  { const e = _posEntry(pos); return e ? e.group : 99; }
  function _posLabel(pos)  { const e = _posEntry(pos); return e ? e.de   : (pos ? String(typeof pos === 'object' ? pos.main || '' : pos) : '–') || '–'; }

  function _fmtDateISO(s) {
    if (!s) return '–';
    const m = String(s).match(/^(\d{4})-(\d{2})-(\d{2})/);
    return m ? `${m[3]}.${m[2]}.${m[1]}` : String(s);
  }

  function _fmtHeight(h) {
    if (!h) return '–';
    if (typeof h === 'number') {
      const wh = Math.floor(h / 100);
      const cm = h % 100;
      return `${wh},${String(cm).padStart(2, '0')} m`;
    }
    return String(h);
  }

  function _contractYear(contract) {
    if (!contract) return '–';
    const src = typeof contract === 'object' ? (contract.until || '') : String(contract);
    const m = src.match(/\d{4}/);
    return m ? `'${m[0].slice(2)}` : '–';
  }

  function _contractOptionDe(opt) {
    if (!opt) return '';
    return ({ 'Club option': 'Vereinsoption', 'Player option': 'Spieleroption', 'Mutual option': 'Beiderseitige Option', 'Buy option': 'Kaufoption' })[opt] || opt;
  }

  function _mvParse(v) {
    if (typeof v === 'number') return v;
    if (!v) return 0;
    const s = String(v).replace(/[€\s]/g, '');
    // Deutsch: "5,00 Mio." / "500 Tsd."
    const de = s.match(/([\d,.]+)(Mio\.|Tsd\.)/);
    if (de) { const n = parseFloat(de[1].replace(',', '.')); return de[2].includes('Mio') ? n * 1_000_000 : n * 1_000; }
    // Englisch: "5.00m" / "500k" / "1.5M" / "300K"
    const en = s.match(/([\d,.]+)([mkMK])/);
    if (en) { const n = parseFloat(en[1].replace(',', '.')); return en[2].toLowerCase() === 'm' ? n * 1_000_000 : n * 1_000; }
    // Reiner Zahlenwert (in Euro)
    const num = parseFloat(s.replace(',', '.'));
    return isNaN(num) ? 0 : num;
  }

  function _fmtMv(v) {
    const n = typeof v === 'number' ? v : _mvParse(v);
    if (!n) return '–';
    if (n >= 1_000_000) {
      const s = (n / 1_000_000).toFixed(1).replace('.', ',');
      return `${s.endsWith(',0') ? s.slice(0, -2) : s} Mio. €`;
    }
    if (n >= 1_000) return `${Math.round(n / 1_000)} Tsd. €`;
    return `${n} €`;
  }

  // ── TM-Vereinsprofil (Lieblingsverein, linkes Panel) ───────────

  async function _loadTmProfile(teamName) {
    if (_tmLoadedFor === teamName && _tmProfile) {
      _renderTmCard(); // Profil bereits gecacht — in frisch gerenderten DOM-Container eintragen
      return;
    }
    _tmLoadedFor = teamName;
    _tmProfile = null;
    _tmLoadFailed = false;
    const el = document.getElementById('liga-tm-card');
    if (el) el.innerHTML = '<div style="font-size:0.72rem;color:var(--muted);">Lade Vereinsinfos…</div>';
    try {
      _tmProfile = await fetchJson(`/liga/tm/profile?team_name=${encodeURIComponent(teamName)}`, { cache: 'no-store', timeout: 30000 });
    } catch {
      _tmLoadFailed = true;
    }
    _renderTmCard();
  }

  function _renderTmCard() {
    const el = document.getElementById('liga-tm-card');
    if (!el) return;
    if (!_tmProfile) {
      el.innerHTML = _tmLoadFailed
        ? _widgetPlaceholder(true, 'Vereinsdaten momentan nicht verfügbar.')
        : '';
      return;
    }
    const p = _tmProfile;

    // Vereinswappen: TM-Bild (via Proxy) bevorzugt, Fallback aus Tabellen-Cache
    const rawCrest = p.image || '';
    const crest = rawCrest && (rawCrest.includes('transfermarkt') || rawCrest.includes('akamaized.net'))
      ? `/liga/tm/img?url=${encodeURIComponent(rawCrest)}`
      : (rawCrest || _favCrest());
    const favName = _ligaData?.favorite_team_name || '';
    const favId   = _favId();

    const mv    = _fmtMv(p.currentMarketValue);
    const stad  = [p.stadiumName, p.stadiumSeats ? `${Number(p.stadiumSeats).toLocaleString('de-DE')} Plätze` : ''].filter(Boolean).join(' · ');
    const found = p.foundedOn ? `📅 ${_fmtDateISO(p.foundedOn)}` : '';
    const web   = p.website   ? `🌐 ${_esc(p.website).replace(/^https?:\/\//,'').replace(/\/$/,'')}` : '';
    const tel   = p.tel       ? `📞 ${_esc(p.tel)}` : '';
    const rows  = [stad ? `🏟 ${_esc(stad)}` : '', found, web, tel].filter(Boolean);

    el.innerHTML = `
      <div class="liga-tm-club-header">
        ${crest ? `<img src="${_esc(crest)}" class="liga-tm-club-crest" onerror="this.style.display='none'">` : ''}
        ${favName ? `<div class="liga-tm-club-name">${_esc(favName)}</div>` : ''}
      </div>
      <div class="liga-tm-label">Vereinsinfo · Transfermarkt</div>
      ${mv && mv !== '–' ? `<div class="liga-tm-mv">💶 Kaderwert: ${_esc(mv)}</div>` : ''}
      ${rows.map(r => `<div class="liga-tm-row">${r}</div>`).join('')}
      ${favId ? `<button class="liga-kader-btn" style="margin-bottom:5px;" onclick="window._liga._showTeamById(${favId})">🏟 Vereinsseite</button>` : ''}
      <button class="liga-kader-btn" onclick="window._liga._showKader()">👥 Kader anzeigen</button>`;
  }

  // ── Kader-Ansicht ──────────────────────────────────────────────

  function _renderKaderContent() {
    const overlay = document.getElementById('cal-overlay');
    if (!overlay) return;
    const displayName = _kaderTeamName || _ligaData?.favorite_team_name || '';
    const backLabel   = _kaderBackAction === 'team' ? '← Verein' : _kaderBackAction === 'tournament' ? '← Turnier' : _kaderBackAction === 'kader-back' ? '← Kader' : '← Spieltag';
    const players = _kaderPlayers;

    const _hasPlus = typeof _hasFeature === 'function' && _hasFeature('liga_plus');
    // Gesamtmarktwert aus allen Spielern (nicht gefiltert)
    const totalMv    = _hasPlus ? players.reduce((s, p) => s + _mvParse(p.marketValue ?? 0), 0) : 0;
    const totalMvStr = _hasPlus && totalMv > 0 ? _fmtMv(totalMv) : '';

    // Suchfilter anwenden
    const filtered = _kaderSearch
      ? players.filter(p => _normName(p.name || '').includes(_normName(_kaderSearch)))
      : players;

    let rows = '';
    let lastGroup = -1;
    filtered.forEach(p => {
      const playerIdx = players.indexOf(p);
      const grp = _posGroup(p.position);
      if (grp !== lastGroup) {
        lastGroup = grp;
        rows += `<div class="liga-kader-section">${_POS_GROUP_LABEL[grp] ?? 'Sonstige'}</div>`;
      }
      const nat = Array.isArray(p.nationality) ? (p.nationality[0] || '–') : (p.nationality || '–');
      const pos = _posShort(p.position);
      const mv  = _hasPlus ? _fmtMv(p.marketValue) : '';
      const bis = _contractYear(p.contract);
      const age = p.age ?? _calcAge(p.dateOfBirth) ?? '–';
      const num = p.shirtNumber != null ? String(p.shirtNumber).replace(/^#/, '') : '–';
      const avatarUrl  = p.imageURL ? `/liga/tm/img?url=${encodeURIComponent(p.imageURL)}` : '';
      const initials   = (p.name || '?').split(' ').slice(0, 2).map(w => w[0] || '').join('').toUpperCase();
      const avatar = avatarUrl
        ? `<img src="${_esc(avatarUrl)}" class="liga-kader-img" onerror="if(!this.dataset.r){this.dataset.r='1';var el=this;setTimeout(function(){el.src=el.src.split('&_r=')[0]+'&_r='+Date.now()},4000)}else{this.style.display='none';this.nextElementSibling.style.display='inline-flex'}"><span class="liga-kader-img-ph" style="display:none">${_esc(initials)}</span>`
        : `<span class="liga-kader-img-ph">${_esc(initials)}</span>`;
      const pendingCls = !p._profileLoaded ? ' liga-kader-row-pending' : '';
      rows += `<div class="liga-kader-row${pendingCls}" onclick="window._liga._showPlayerProfile(${playerIdx})">
        <span class="liga-kader-pos">${_esc(pos)}</span>
        <span class="liga-kader-num">${num}</span>
        <span class="liga-kader-namecell">${avatar}<span class="liga-kader-name" title="${_esc(p.name || '')}">${_esc(p.name || '–')}</span></span>
        <span style="color:var(--muted);">${age}</span>
        <span style="color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${_esc(nat)}</span>
        <span style="color:var(--muted);">${_esc(bis)}</span>
        <span class="liga-kader-mv">${_esc(mv)}</span>
      </div>`;
    });

    overlay.classList.add('active');
    overlay.innerHTML = `
      <div class="liga-kader-wrap">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
          <div>
            <div style="font-size:0.6rem;font-weight:800;letter-spacing:0.12em;color:var(--accent);text-transform:uppercase;margin-bottom:2px;">Kader · ${players.length} Spieler${totalMvStr ? ` · <span style="color:var(--success);font-weight:700;">${_esc(totalMvStr)}</span>` : ''}${players.some(p => !p._profileLoaded) ? ' · <span style="color:var(--muted);font-weight:500;">⌛ lädt Profile…</span>' : ''}</div>
            <div style="font-size:1.05rem;font-weight:800;">${_esc(displayName)}</div>
          </div>
          <button class="liga-kader-back" onclick="window._liga._backFromKader()">${backLabel}</button>
        </div>
        ${players.length ? `
        <input class="liga-kader-search has-vkb" type="search" inputmode="none" placeholder="Spieler suchen…" value="${_esc(_kaderSearch)}" oninput="window._liga._kaderSearchUpdate(this.value)" autocomplete="off">
        <div class="liga-kader-hdr">
          <span>Pos</span><span>#</span><span>Name</span><span>Alt</span><span>Nation</span><span>bis</span><span>${_hasPlus ? 'Marktwert' : ''}</span>
        </div>
        <div class="liga-kader-grid">${rows || '<div class="cal-placeholder" style="padding:20px 0;">Kein Spieler gefunden.</div>'}</div>` : _kaderLoadFailed
          ? `<div style="padding:24px 0;">${_widgetPlaceholder(true, 'Kader gerade nicht abrufbar.')}</div>`
          : `<div class="cal-placeholder" style="padding:24px 0;display:flex;flex-direction:column;align-items:center;gap:8px;">
          <div>Keine Spieler gefunden.</div>
          <div style="font-size:0.68rem;opacity:0.6;max-width:240px;text-align:center;">Veralteter TM-Cache kann dazu führen. Bitte den Liga-Cache leeren und dann erneut versuchen:</div>
          <button onclick="window._liga._clearLigaCache()" style="padding:5px 14px;background:rgba(255,255,255,0.12);color:inherit;border:1px solid rgba(255,255,255,0.25);border-radius:6px;font-size:0.72rem;cursor:pointer;">🗑 Liga-Cache leeren</button>
        </div>`}
      </div>`;

    // Suchfeld-Fokus nach Re-Render wiederherstellen
    if (_kaderSearch) {
      const si = overlay.querySelector('.liga-kader-search');
      if (si) requestAnimationFrame(() => { si.focus(); si.setSelectionRange(si.value.length, si.value.length); });
    }
  }

  // Erzeugt Suchvarianten für TM: "Congo DR" → "DR Congo", "Korea Republic" → "Korea" usw.
  function _buildTmCandidates(primary, extras) {
    const seen = new Set(), out = [];
    const push = n => { if (n && !seen.has(n)) { seen.add(n); out.push(n); } };
    const variants = n => {
      push(n);
      // "Congo DR" / "Korea DPR" → "DR Congo" / "DPR Korea"
      const rev = n.replace(/^(.+?)\s+(DR|DPR|Republic|FC|SC|CF|BK)$/i, '$2 $1').trim();
      if (rev !== n) push(rev);
      // "DR Congo" / "Republic of Ireland" → "Congo" / "Ireland"
      const stripped = n.replace(/^(DR|DPR|Republic of|Democratic Republic of|North |South |FK |FC |SC )/i, '').trim();
      if (stripped !== n) push(stripped);
    };
    [primary, ...extras].forEach(n => n && variants(n));
    return out;
  }

  // Normalisiert Namen für Spieler-Matching: Umlaute, Akzente, Sonderzeichen entfernen
  function _normName(n) {
    return (n || '').toLowerCase()
      .replace(/[àáâãäå]/g, 'a').replace(/[èéêë]/g, 'e').replace(/[ìíîï]/g, 'i')
      .replace(/[òóôõöø]/g, 'o').replace(/[ùúûü]/g, 'u').replace(/[ýÿ]/g, 'y')
      .replace(/ñ/g, 'n').replace(/ç/g, 'c').replace(/ß/g, 'ss').replace(/đ/g, 'd')
      .replace(/[^a-z]/g, '');
  }

  function _sortKaderPlayers(players) {
    players.sort((a, b) => {
      const ga = _posGroup(a.position), gb = _posGroup(b.position);
      if (ga !== gb) return ga - gb;
      const aFdo = a._source?.startsWith('fdo');
      const bFdo = b._source?.startsWith('fdo');
      if (aFdo && bFdo) return (a.shirtNumber ?? 99) - (b.shirtNumber ?? 99);
      return _mvParse(b.marketValue) - _mvParse(a.marketValue);
    });
    return players;
  }

  async function _pollKaderEnrichment(teamName, teamId) {
    // Pollt /liga/kader-full solange der Kader offen und nicht vollständig angereichert ist.
    // Backend schreibt angereicherte Daten asynchron auf Disk — wir holen sie sobald fertig.
    // Delays reichen bis ~2 Min um auch große Kader (z.B. 26 Nationalspieler) abzudecken.
    const delays = [500, 1000, 2000, 3000, 5000, 8000, 12000, 20000, 30000, 60000, 120000];
    for (const delay of delays) {
      if (!_kaderOpen || _kaderTeamName !== teamName) return;
      if (_kaderPlayers.length > 0 && _kaderPlayers.every(p => p._profileLoaded)) return;
      await new Promise(r => setTimeout(r, delay));
      if (!_kaderOpen || _kaderTeamName !== teamName) return;

      const params = new URLSearchParams({ team_name: teamName });
      if (teamId) params.set('team_id', String(teamId));
      try {
        const fresh = await fetchJson(`/liga/kader-full?${params}`, { cache: 'no-store', timeout: 30000 });
        if (!_kaderOpen || _kaderTeamName !== teamName) return;

        const freshSquad = fresh.squad || [];
        const prevEnriched = _kaderPlayers.filter(p => p._profileLoaded).length;
        const newEnriched  = freshSquad.filter(p => p._profileLoaded).length;
        // Neu rendern wenn mehr Spieler angereichert ODER Kadergröße sich geändert hat
        if (newEnriched > prevEnriched || freshSquad.length !== _kaderPlayers.length) {
          _kaderPlayers   = _sortKaderPlayers(freshSquad.slice());
          _kaderTeamCrest = fresh.crest || _kaderTeamCrest;
          _renderKaderContent();
        }
      } catch {}
    }
  }

  async function _showKader(teamNameOverride, backAction, teamId) {
    const teamName = teamNameOverride || _ligaData?.favorite_team_name;
    if (!teamName) return;
    // Für Lieblingsverein team_id aus _ligaData nutzen wenn nicht explizit übergeben
    const resolvedTeamId = teamId || (!teamNameOverride ? (_ligaData?.favorite_team_id || null) : null);

    _kaderOpen       = true;
    _kaderTeamName   = teamName;
    _kaderTeamId     = resolvedTeamId || null;
    _kaderTeamCrest  = null;
    _kaderFdoNames   = [];
    _kaderSearch     = '';
    _kaderBackAction = backAction || (teamNameOverride ? 'team' : 'matchday');
    const overlay = document.getElementById('cal-overlay');
    if (!overlay) return;
    overlay.innerHTML = '<div class="cal-placeholder">Lade Kader…</div>';
    overlay.classList.add('active');

    // Backend-assemblierten Kader laden (fd.o + TM-Profile, Disk-Cache)
    const params = new URLSearchParams({ team_name: teamName });
    if (resolvedTeamId) params.set('team_id', String(resolvedTeamId));
    let fullData = null;
    _kaderLoadFailed = false;
    try {
      fullData = await fetchJson(`/liga/kader-full?${params}`, { cache: 'no-store', timeout: 30000 });
    } catch { _kaderLoadFailed = true; }

    // Ansicht verlassen oder inzwischen anderen Kader geöffnet → verwerfen
    if (!_kaderOpen || _kaderTeamName !== teamName) return;

    if (fullData) {
      _kaderTeamCrest = fullData.crest || null;
      _kaderFdoNames  = [fullData.name, fullData.shortName].filter(n => n && n !== teamName);
    }

    _kaderPlayers = _sortKaderPlayers((fullData?.squad || []).slice());
    _renderKaderContent();

    // Nachladen: solange nicht alle Spieler angereichert, periodisch aktualisieren
    _pollKaderEnrichment(teamName, resolvedTeamId);
  }

  // ── Crest-Helfer ───────────────────────────────────────────────

  function _favCrest() {
    const favId = _favId();
    if (!favId) return '';
    for (const s of Object.values(_standingsCache)) {
      const row = (s?.table || []).find(r => r.team?.id === favId);
      if (row?.team?.crest) return row.team.crest;
    }
    return '';
  }

  function _getTeamCrest(teamId) {
    if (!teamId) return '';
    for (const s of Object.values(_standingsCache)) {
      const row = (s?.table || []).find(r => r.team?.id === teamId);
      if (row?.team?.crest) return row.team.crest;
    }
    return '';
  }

  // ── Spieler-Profil ─────────────────────────────────────────────

  function _drawPlayerCard(p, overlay) {
    const initials    = (p.name || '?').split(' ').slice(0, 2).map(w => w[0] || '').join('').toUpperCase();
    const rawPortrait = p.imageURL || p.image || '';
    const portraitSrc = rawPortrait ? `/liga/tm/img?url=${encodeURIComponent(rawPortrait)}` : '';
    const portrait    = portraitSrc
      ? `<img src="${_esc(portraitSrc)}" class="liga-player-portrait"
           onerror="if(!this.dataset.r){this.dataset.r='1';var el=this;setTimeout(function(){el.src=el.src.split('&_r=')[0]+'&_r='+Date.now()},4000)}else{this.style.display='none';this.nextElementSibling.style.display='flex'}" loading="lazy">
         <div class="liga-player-portrait liga-player-portrait-ph" style="display:none">${_esc(initials)}</div>`
      : `<div class="liga-player-portrait liga-player-portrait-ph">${_esc(initials)}</div>`;

    const shirtRaw = p.shirtNumber != null ? String(p.shirtNumber).replace(/^#/, '') : '';
    const shirt    = shirtRaw ? `#${shirtRaw}` : '';

    // Vereinslogo: TM-URLs (img.transfermarkt.com) müssen durch /liga/tm/img-Proxy,
    // fd.o-Crest-URLs (crests.football-data.org) sind direkt abrufbar.
    // _favCrest() NICHT als Fallback — SVD98-Logo darf nie für andere Vereins-Spieler erscheinen.
    const rawCrest = p.club?.imageURL || p.club?.image
      || _kaderTeamCrest || _getTeamCrest(_teamDetailId) || '';
    const crest = rawCrest && (rawCrest.includes('transfermarkt') || rawCrest.includes('akamaized.net'))
      ? `/liga/tm/img?url=${encodeURIComponent(rawCrest)}`
      : rawCrest;
    // fdo-Spieler spielen für einen anderen Verein als das Kader-Team → kein Fallback auf _kaderTeamName
    const clubName = p.club?.name
      || (p._source?.startsWith('fdo') ? '' : (_kaderStack.length ? '' : _kaderTeamName))
      || '';
    // Vereinsklick: Closure auf window._liga._cardClubClick verhindert jegliche String-Quoting-Probleme im onclick
    const clubFdoId  = p.currentTeamId || null;
    window._liga._cardClubClick = clubName
      ? () => window._liga._showClubKader(clubName, clubFdoId)
      : null;
    const clubOnClick = clubName
      ? `onclick="window._liga._cardClubClick&&window._liga._cardClubClick()" style="cursor:pointer;" title="Zum Vereinskader"`
      : '';
    const clubLeague = p.currentTeamLeague || '';
    const clubHtml = clubName ? `<div class="liga-player-club" ${clubOnClick}>
      ${crest ? `<img src="${_esc(crest)}" onerror="this.style.display='none'">` : ''}
      <div style="display:flex;flex-direction:column;gap:1px;">
        <span style="${clubName ? 'text-decoration:underline;opacity:0.85;' : ''}">${_esc(clubName)}</span>
        ${clubLeague ? `<span style="font-size:0.62rem;color:var(--muted);font-weight:500;">${_esc(clubLeague)}</span>` : ''}
      </div></div>` : '';

    const nats   = Array.isArray(p.nationality) ? p.nationality.join(', ') : (p.nationality || '');
    const pob    = p.placeOfBirth;
    const pobStr = pob ? [pob.city, pob.country].filter(Boolean).join(', ') : '';
    const dob    = _fmtDateISO(p.dateOfBirth);
    const dobStr = (dob !== '–' && p.age) ? `${dob} · ${p.age} J.` : (dob !== '–' ? dob : (p.age ? `${p.age} J.` : ''));
    const ht     = _fmtHeight(p.height);
    const wt     = p.weight ? `${p.weight} kg` : '';
    const joined = _fmtDateISO(p.joinedOn);
    const upd    = _fmtDateISO(p.lastUpdate);
    const mv     = _fmtMv(p.marketValue);

    // Vertragsdaten: nach Profil-Load stehen contractUntil/contractOption/signedFrom direkt am Player
    const rawContract     = typeof p.contract === 'object' ? p.contract : null;
    const contractUntilRaw = p.contractUntil || rawContract?.until || (typeof p.contract === 'string' ? p.contract : null);
    const contractUntilStr = contractUntilRaw ? _fmtDateISO(contractUntilRaw) : '';
    const contractOptDe   = _contractOptionDe(p.contractOption || rawContract?.option || '');
    const signedFrom      = _fmtSignedFrom(p.signedFrom);

    const footDe = p.foot === 'left' ? 'Links' : p.foot === 'right' ? 'Rechts' : p.foot === 'both' ? 'Beidfüßig' : '';
    const detailRows = [
      ['Nationalität',    nats],
      ['Marktwert',       mv !== '–' ? `<span style="color:var(--success);font-weight:700;">${_esc(mv)}</span>` : ''],
      ['Geboren',         dobStr],
      ['Geburtsort',      pobStr],
      ['Größe',           ht !== '–' ? ht : ''],
      ['Fuß',             footDe],
      ['Im Verein seit',  joined !== '–' ? joined : ''],
      ['Kommt von',       signedFrom],
      ['Vertrag bis',     contractUntilStr && contractUntilStr !== '–' ? contractUntilStr : ''],
      ['Vertragsoption',  contractOptDe],
      ['Datenstand',      upd !== '–' ? upd : ''],
    ].filter(([, v]) => v)
     .map(([l, v]) => `<span class="liga-player-detail-label">${l}</span><span class="liga-player-detail-value">${v.includes('<') ? v : _esc(v)}</span>`)
     .join('');

    const backLabel    = _kaderBackAction === 'team' ? '← Verein' : _kaderBackAction === 'tournament' ? '← Turnier' : '← Spieltag';
    const loadingHint  = !p._profileLoaded
      ? '<div style="font-size:0.65rem;color:var(--muted);margin-top:8px;opacity:.7;">Lade Profil…</div>'
      : '';

    overlay.innerHTML = `
      <div class="liga-kader-wrap">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px;">
          <button class="liga-kader-back" onclick="window._liga._backToKaderList()">← Kader</button>
          <button class="liga-kader-back" onclick="window._liga._backFromKader()">${backLabel}</button>
        </div>
        <div class="liga-player-card">
          <div class="liga-player-portrait-wrap">
            ${portrait}
            ${shirt ? `<div class="liga-player-shirt">${_esc(shirt)}</div>` : ''}
          </div>
          <div class="liga-player-info">
            <div class="liga-player-name">${_esc(p.name || '–')}</div>
            <div class="liga-player-pos-badge">${_esc(_posLabel(p.position))}</div>
            ${clubHtml}
            <div class="liga-player-detail-grid">${detailRows}</div>
            ${loadingHint}
          </div>
        </div>
      </div>`;
  }

  function _calcAge(dob) {
    if (!dob) return null;
    try {
      const d = new Date(dob), now = new Date();
      let a = now.getFullYear() - d.getFullYear();
      if (now.getMonth() < d.getMonth() || (now.getMonth() === d.getMonth() && now.getDate() < d.getDate())) a--;
      return a > 0 && a < 100 ? a : null;
    } catch { return null; }
  }

  // Bereinigt TM "signedFrom"-Werte: ": Ablöse free transfer" → "Ablösefrei"
  function _fmtSignedFrom(s) {
    if (!s) return '';
    s = String(s).trim();
    if (s.startsWith(':')) s = s.slice(1).trim();
    s = s.replace(/^Ablöse\s+/i, '').trim();
    s = s.replace(/\bfree\s+transfer\b/gi, 'Ablösefrei').replace(/\bloan\b/gi, 'Leihe');
    return s.trim();
  }

  // TM liefert Datum manchmal als "Jan 5, 1990" — für _fmtDateISO in ISO wandeln
  function _normDate(s) {
    if (!s) return null;
    const iso = String(s).match(/^\d{4}-\d{2}-\d{2}/);
    if (iso) return iso[0];
    // "Jan 5, 1990" → "1990-01-05"
    try { const d = new Date(s); if (!isNaN(d)) return d.toISOString().slice(0, 10); } catch {}
    return s;
  }

  function _mergePlayerProfile(p, prof) {
    Object.assign(p, {
      _profileLoaded: true,
      imageURL:       prof.imageUrl || prof.imageURL || prof.image || prof.profileImage || p.imageURL || null,
      dateOfBirth:    _normDate(prof.dateOfBirth)  || p.dateOfBirth,
      age:            prof.age            ?? p.age,
      nationality:    prof.citizenship    || prof.nationality || p.nationality,
      height:         prof.height         || p.height,
      weight:         prof.weight         || p.weight,
      foot:           prof.foot           || p.foot           || null,
      placeOfBirth:   prof.placeOfBirth   || p.placeOfBirth,
      joinedOn:       _normDate(prof.joinedOn  || prof.club?.joined)   || p.joinedOn,
      signedFrom:     prof.signedFrom     || prof.club?.lastClubName    || p.signedFrom     || null,
      contractUntil:  prof.contractUntil  || prof.club?.contractExpires || p.contractUntil  || null,
      contractOption: prof.contractOption || prof.club?.contractOption  || p.contractOption || null,
      lastUpdate:     _normDate(prof.lastUpdate) || p.lastUpdate,
      marketValue:    prof.marketValue    || p.marketValue,
      shirtNumber:    prof.shirtNumber    ?? p.shirtNumber   ?? null,
      position:       prof.position       || p.position,
      // fd.o-Crest hat Vorrang wenn fd.o bereits geladen hat (verhindert Überschreiben durch veraltete TM-Vereinsdaten)
      club:           prof.club ? (() => {
        const _prev = p.club || {};
        const _m    = { ..._prev, ...prof.club,
          imageURL: p._fdoPersonLoaded ? (_prev.imageURL || prof.club.image || null) : (prof.club.image || _prev.imageURL || null) };
        // TM liefert oft Kurznamen (z.B. "Augsburg" statt "FC Augsburg") — längeren Namen behalten
        if ((_prev.name || '').length > (_m.name || '').length) _m.name = _prev.name;
        return _m;
      })() : p.club,
      currentTeamId:     p.currentTeamId     || null,
      currentTeamLeague: p.currentTeamLeague || null,
    });
  }

  async function _showPlayerProfile(idx) {
    if (typeof _hasFeature === 'function' && !_hasFeature('liga_plus')) {
      _showUpgradePrompt({ title: 'Spielerprofile', text: 'Detaillierte Spielerprofile und Marktwerte sind in Erika Plus verfügbar. Kader-Übersicht und Liga-Spielplan bleiben kostenlos.', cta: 'Erika Plus' });
      return;
    }
    const p = _kaderPlayers[idx];
    if (!p) return;
    const overlay = document.getElementById('cal-overlay');
    if (!overlay) return;

    _drawPlayerCard(p, overlay);

    // Nach Profil-Load: Karte neu rendern wenn noch offen, sonst Liste aktualisieren
    const _rerender = () => {
      if (_kaderPlayers[idx] !== p) return;
      if (document.querySelector('.liga-player-card')) {
        _drawPlayerCard(p, overlay);
      } else if (_kaderOpen) {
        _renderKaderContent();
      }
    };

    // TM-Profil + fd.o-Personenprofil parallel laden (schnellstes Ergebnis zuerst sichtbar)
    const fetchTm = async () => {
      if (p._profileLoaded) return;
      let tmId = p._tmId || (!p._source?.startsWith('fdo') && p.id ? String(p.id) : null);
      if (!tmId && p._source?.startsWith('fdo') && p.name) {
        try {
          const sd = await fetchJson(`/liga/tm/player-search?name=${encodeURIComponent(p.name)}`, { cache: 'no-store', timeout: 30000 })
            .catch(e => { if (e.status) return null; throw e; });
          if (sd) {
            if (sd.tm_id) {
              tmId = sd.tm_id; p._tmId = tmId;
              p.marketValue = sd.marketValue ?? p.marketValue;
              // sd.club kann String oder Objekt sein — beides abfangen
              const sdClubName = sd.club ? (typeof sd.club === 'string' ? sd.club : sd.club.name) : null;
              if (sdClubName) p.club = { ...(p.club || {}), name: sdClubName };
              if (sd.age)           p.age         = sd.age;
              if (sd.nationalities) p.nationality  = sd.nationalities;
              _rerender();
            }
          }
        } catch {}
      }
      if (tmId) {
        try {
          _mergePlayerProfile(p, await fetchJson(`/liga/tm/player/${encodeURIComponent(tmId)}`, { cache: 'no-store', timeout: 30000 }));
          _rerender();
        } catch {}
      } else {
        p._profileLoaded = true;
      }
    };

    const fetchFdo = async () => {
      if (!p._source?.startsWith('fdo') || p._fdoPersonLoaded || !p.id) return;
      p._fdoPersonLoaded = true;
      try {
        const person = await fetchJson(`/liga/person/${encodeURIComponent(String(p.id))}`, { cache: 'no-store', timeout: 15000 })
          .catch(e => { if (e.status) return null; throw e; });
        if (person) {
          const ct = person.currentTeam;
          // fd.o liefert bei Nationalspielern manchmal die Nationalmannschaft als currentTeam.
          // Erkennungsmerkmal: kein LEAGUE-Wettbewerb in runningCompetitions.
          const ctIsClub = (ct?.runningCompetitions || []).some(c => c.type === 'LEAGUE');
          Object.assign(p, {
            dateOfBirth:   person.dateOfBirth  || p.dateOfBirth,
            nationality:   person.nationality  || p.nationality,
            position:      person.position     || p.position,
            shirtNumber:   person.shirtNumber  ?? p.shirtNumber,
            lastUpdate:    person.lastUpdated  || p.lastUpdate,
            contractUntil: ct?.contractUntil   || p.contractUntil || null,
            currentTeamId:     ctIsClub ? (ct?.id || p.currentTeamId || null) : (p.currentTeamId || null),
            currentTeamLeague: ((ct?.runningCompetitions || []).find(c => c.type === 'LEAGUE')?.name) || p.currentTeamLeague || null,
            // Nur echte Vereinsdaten übernehmen — Nationalteam-Crest nicht als Club-Logo verwenden
            club: ctIsClub ? { ...(p.club || {}), name: ct.name, imageURL: ct.crest, tla: ct.tla } : p.club,
          });
          _rerender();
        }
      } catch {}
    };

    await Promise.allSettled([fetchTm(), fetchFdo()]);
  }

  function _backToKaderList() {
    _renderKaderContent();
  }

  // ── Team-Detail-Ansicht ────────────────────────────────────────

  function _showTeamById(teamId) {
    let teamName = '', crest = '';
    for (const s of Object.values(_standingsCache)) {
      const row = (s?.table || []).find(r => r.team?.id === teamId);
      if (row) { teamName = row.team?.name || ''; crest = row.team?.crest || ''; break; }
    }
    if (!teamName) return;
    _showTeamDetail(teamId, teamName, crest);
  }

  // Progressives Laden: Sektion-Platzhalter sofort, jede Anfrage füllt ihren Bereich individuell
  async function _showTeamDetail(teamId, teamName, crest) {
    _teamViewOpen   = true;
    _teamDetailId   = teamId;
    _teamDetailName = teamName;
    const overlay = document.getElementById('cal-overlay');
    if (!overlay) return;
    overlay.classList.add('active');

    const _hasPlus = typeof _hasFeature === 'function' && _hasFeature('liga_plus');

    // Standings-Zeile sofort aus Cache
    let standRow = null;
    for (const s of Object.values(_standingsCache)) {
      const row = (s?.table || []).find(r => r.team?.id === teamId);
      if (row) { standRow = row; break; }
    }

    const crestHtml = crest
      ? `<img src="${_esc(crest)}" class="liga-td-crest" onerror="this.style.display='none'">`
      : '';

    const statsHtml = standRow ? `<div class="liga-td-stats">
      <span>Pl. <strong>${standRow.position}</strong></span>
      <span>${standRow.playedGames} Sp</span>
      <span>${standRow.points} Pkt</span>
      <span>${standRow.goalsFor}:${standRow.goalsAgainst} Tore</span>
      <span>${standRow.goalDifference >= 0 ? '+' : ''}${standRow.goalDifference} TD</span>
    </div>` : '';

    // Mini-Tabelle: direkt aus Cache (kein Netzwerk nötig)
    let miniTableHtml = '';
    if (_hasPlus) {
      let tableEntries = [];
      for (const s of Object.values(_standingsCache)) {
        const t = (s?.table || []);
        if (t.some(r => r.team?.id === teamId)) { tableEntries = t; break; }
      }
      if (tableEntries.length > 1) {
        const pos   = tableEntries.findIndex(r => r.team?.id === teamId);
        const start = Math.max(0, pos - 2);
        const end   = Math.min(tableEntries.length, start + 5);
        const miniRows = tableEntries.slice(start, end).map(r => {
          const isCurrent = r.team?.id === teamId;
          const isFavRow  = r.team?.id === Number(_ligaData?.favorite_team_id);
          const cls = isCurrent ? ' liga-mini-table-current' : (isFavRow ? ' liga-table-fav' : '');
          const crestImg = r.team?.crest
            ? `<img src="${_esc(r.team.crest)}" class="lt-crest-img" onerror="this.style.display='none'">`
            : '<span class="lt-crest"></span>';
          return `<div class="liga-table-row${cls}">
            <span class="lt-pos">${r.position}</span>
            ${crestImg}
            <span class="lt-team">${_esc(r.team?.shortName || r.team?.name || '')}</span>
            <span class="lt-num">${r.playedGames ?? ''}</span>
            <span class="lt-num">${r.goalDifference ?? ''}</span>
            <span class="lt-pts">${r.points ?? ''}</span>
          </div>`;
        }).join('');
        miniTableHtml = `<div class="liga-td-divider"></div>
          <div class="liga-td-section-label" style="margin-bottom:3px;">Tabelle</div>
          <div class="liga-table">${miniRows}</div>`;
      }
    }

    const _loadRow = label =>
      `<div style="color:var(--muted);font-size:0.7rem;padding:5px 0;opacity:0.65;">⌛ ${label}</div>`;

    // Sofortiger Render: Header + Tabelle + Lade-Platzhalter pro Sektion
    overlay.innerHTML = `
      <div class="liga-kader-wrap">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">
          <button class="liga-kader-back" onclick="window._liga._backFromTeamDetail()">← Spieltag</button>
          <button class="liga-kader-btn" style="margin:0;" onclick="window._liga._showKaderForTeam()">👥 Kader</button>
        </div>
        <div class="liga-td-header">
          ${crestHtml}
          <div style="flex:1;min-width:0;">
            <div class="liga-td-name">${_esc(teamName)}</div>
            ${statsHtml}
          </div>
        </div>
        <div id="td-focus-sect">${_hasPlus ? _loadRow('Letzte Spiele…') : ''}</div>
        ${miniTableHtml}
        <div id="td-transfers-sect">${_hasPlus ? _loadRow('Zugänge…') : ''}</div>
        <div id="td-tm-sect">${_hasPlus ? _loadRow('Vereinsprofil (TM)…') : ''}</div>
      </div>`;

    if (!_hasPlus) return;

    // Hilfsfunktion: Sektion im DOM aktualisieren, aber nur wenn die Ansicht noch offen ist
    const _setSect = (id, html) => {
      if (!_teamViewOpen || _teamDetailId !== teamId) return;
      const el = document.getElementById(id);
      if (el) el.innerHTML = html;
    };

    // Stale-while-revalidate: gecachten HTML sofort zeigen — auch wenn abgelaufen.
    // Fetch läuft immer, überschreibt nur wenn sich Inhalt ändert.
    const _now = Date.now();
    const _cFocus     = _tdHtmlCache[`${teamId}:focus`];
    const _cProfile   = _tdHtmlCache[`${teamId}:profile`];
    const _cTransfers = _tdHtmlCache[`${teamId}:transfers`];
    if (_cFocus)     _setSect('td-focus-sect', _cFocus.html);
    if (_cProfile)   _setSect('td-tm-sect', _cProfile.html);
    if (_cTransfers) _setSect('td-transfers-sect', _cTransfers.html);

    // ── 1. Letzte Spiele + Nächstes Spiel ─────────────────────────────────────
    fetchJson(`/liga/team-detail?team_id=${teamId}`, { cache: 'no-store', timeout: 15000 })
      .then(focus => {
        if (!focus) { _setSect('td-focus-sect', ''); return; }
        const last5Html = (focus.last5 || []).map(r => {
          const cls = r.result === 'S' ? 'form-w' : r.result === 'N' ? 'form-l' : 'form-d';
          return `<div class="liga-td-past-match">
            <span class="liga-td-pm-md">${r.matchday_nr ? `${r.matchday_nr}. ST` : ''}</span>
            <span class="liga-td-pm-date">${r.utcDate ? _fmtDate(r.utcDate) : ''}</span>
            <span class="liga-form ${cls}">${r.result}</span>
            <span class="liga-td-pm-teams">${_esc(r.home)} – ${_esc(r.away)}</span>
            <span class="liga-td-pm-score">${_esc(r.score || '')}</span>
          </div>`;
        }).join('');
        const next = focus.next_match;
        const nextHtml = next ? `<div class="liga-td-next">
          <div class="liga-td-section-label">Nächstes Spiel</div>
          <div style="font-weight:600;">${_esc(next.home)} – ${_esc(next.away)}</div>
          <div style="color:var(--muted);font-size:0.72rem;">${_fmtDate(next.utcDate)} · ${_fmtTime(next.utcDate)}${next.competition ? ' · ' + _esc(next.competition) : ''}</div>
        </div>` : '';
        const focusHtml = (last5Html ? `<div class="liga-td-section-label" style="margin:6px 0 3px;">Letzte Spiele</div><div>${last5Html}</div>` : '') + nextHtml;
        _tdHtmlCache[`${teamId}:focus`] = { html: focusHtml, ts: Date.now() };
        _setSect('td-focus-sect', focusHtml);
      })
      .catch(() => {
        // Bei Fehler: gecachten Stand behalten (stale-while-revalidate) — nur
        // wenn es noch keinen gibt, explizit auf den Fehlschlag hinweisen.
        if (!_tdHtmlCache[`${teamId}:focus`]) _setSect('td-focus-sect', _widgetPlaceholder(true, 'Spieldaten gerade nicht abrufbar.'));
      });

    // ── 2. TM-Vereinsprofil ────────────────────────────────────────────────────
    fetchJson(`/liga/tm/profile?team_name=${encodeURIComponent(teamName)}`, { cache: 'no-store', timeout: 30000 })
      .then(tmProfile => {
        if (!tmProfile) { _setSect('td-tm-sect', ''); return; }
        const mv   = _fmtMv(tmProfile.currentMarketValue);
        const stad = [tmProfile.stadiumName, tmProfile.stadiumSeats ? `${Number(tmProfile.stadiumSeats).toLocaleString('de-DE')} Plätze` : ''].filter(Boolean).join(' · ');
        const rows = [
          mv && mv !== '–' ? `💶 Kaderwert: ${_esc(mv)}` : '',
          stad ? `🏟 ${_esc(stad)}` : '',
          tmProfile.foundedOn ? `📅 ${_fmtDateISO(tmProfile.foundedOn)}` : '',
          tmProfile.website   ? `🌐 ${_esc(tmProfile.website).replace(/^https?:\/\//, '').replace(/\/$/, '')}` : '',
          tmProfile.tel       ? `📞 ${_esc(tmProfile.tel)}` : '',
        ].filter(Boolean);
        const profileHtml = rows.length
          ? `<div class="liga-td-divider"></div>${rows.map(r => `<div class="liga-tm-row">${r}</div>`).join('')}`
          : '';
        _tdHtmlCache[`${teamId}:profile`] = { html: profileHtml, ts: Date.now() };
        _setSect('td-tm-sect', profileHtml);
      })
      .catch(() => {
        if (!_tdHtmlCache[`${teamId}:profile`]) _setSect('td-tm-sect', _widgetPlaceholder(true, 'Vereinsprofil gerade nicht abrufbar.'));
      });

    // ── 3. Zugänge ────────────────────────────────────────────────
    const _transfersCtrl = new AbortController();
    const _transfersTid  = setTimeout(() => _transfersCtrl.abort(), 45_000);
    // eigener 45-s-Abbruch über _transfersCtrl → kein zusätzlicher Helfer-Timeout
    fetchJson(`/liga/tm/club-transfers?team_name=${encodeURIComponent(teamName)}`, { cache: 'no-store', signal: _transfersCtrl.signal, timeout: 0 })
      .then(d => { clearTimeout(_transfersTid); return d; })
      .then(tmTransfers => {
        const season = (tmTransfers || {}).season || '';
        const _fmtFee = (fee, feeText) => {
          if (feeText && (feeText.toLowerCase().includes('leihe') || feeText.toLowerCase().includes('loan'))) return 'Leihe';
          if (fee === null || fee === undefined) return null;
          if (fee === -1) return 'Leihe';
          if (fee === 0) return 'Ablösefrei';
          return _fmtMv(fee);
        };
        // direction: 'in' = Zugang (from_club, ←) | 'out' = Abgang (to_club, →)
        const _renderTransferRows = (list, direction) => list.map(p => {
          const mv    = _fmtMv(p.market_value);
          const fee   = _fmtFee(p.fee, p.fee_text);
          const posDe = _posLabel(p.position);
          const club  = direction === 'out' ? (p.to_club || '') : (p.from_club || '');
          const arrow = direction === 'out' ? '→' : '←';
          const meta  = [posDe, club ? `${arrow} ${_esc(club)}` : ''].filter(Boolean).join(' · ');
          // Orange = tatsächliche Ablösesumme (bekannt). Grün = Marktwert-Schätzung,
          // nur gezeigt wenn die echte Ablöse unbekannt ist — Text-Präfix "MW" macht
          // den Unterschied auch ohne Farbwahrnehmung eindeutig.
          const right = fee
            ? `<span style="color:var(--warning,#f5a623);font-weight:700;font-size:0.65rem;flex-shrink:0;" title="Ablösesumme">${_esc(fee)}</span>`
            : mv && mv !== '–'
              ? `<span style="color:var(--success);font-weight:700;font-size:0.65rem;flex-shrink:0;" title="Marktwert — echte Ablöse unbekannt">MW ${_esc(mv)}</span>`
              : '';
          return `<div style="display:flex;align-items:center;gap:6px;padding:3px 0;border-bottom:1px solid rgba(255,255,255,0.05);font-size:0.72rem;">
            <span style="color:var(--muted);min-width:50px;flex-shrink:0;">${_fmtDateISO(p.date)}</span>
            <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">
              <span style="font-weight:600;">${_esc(p.name)}</span>${meta ? `<span style="color:var(--muted);"> · ${meta}</span>` : ''}
            </span>
            ${right}
          </div>`;
        }).join('');
        const arrivals   = (tmTransfers || {}).arrivals   || [];
        const departures = (tmTransfers || {}).departures || [];
        const transfersHtml = `<div class="liga-td-divider"></div>
             <div class="liga-td-section-label" style="margin-bottom:3px;">🔁 Zugänge ${_esc(season)}</div>
             ${arrivals.length
               ? `<div>${_renderTransferRows(arrivals, 'in')}</div>`
               : `<div style="color:var(--muted);font-size:0.72rem;padding:4px 0;">Keine Zugänge in dieser Saison.</div>`}
             <div class="liga-td-section-label" style="margin:8px 0 3px;">🔁 Abgänge ${_esc(season)}</div>
             ${departures.length
               ? `<div>${_renderTransferRows(departures, 'out')}</div>`
               : `<div style="color:var(--muted);font-size:0.72rem;padding:4px 0;">Keine Abgänge in dieser Saison.</div>`}`;
        _tdHtmlCache[`${teamId}:transfers`] = { html: transfersHtml, ts: Date.now() };
        _setSect('td-transfers-sect', transfersHtml);
      })
      .catch(() => {
        clearTimeout(_transfersTid);
        // Bei Fehler: gecachten Stand behalten — nicht löschen
        if (!_tdHtmlCache[`${teamId}:transfers`]) _setSect('td-transfers-sect', _widgetPlaceholder(true, 'Transferdaten gerade nicht abrufbar.'));
      });
  }

  function _backFromTeamDetail() {
    _teamViewOpen   = false;
    _teamDetailId   = null;
    _teamDetailName = null;
    // cal-overlay zeigte gerade Team-Detail-Inhalt, nicht die Spieltag-Karten
    // — Fingerprint-Gate darf den Rebuild hier nie überspringen.
    _lastCenterFp = null;
    _renderCenter();
  }

  function _showKaderForTeam() {
    if (!_teamDetailName) return;
    _showKader(_teamDetailName, 'team', _teamDetailId || null);
  }

  // ── Kader-Rücknavigation ───────────────────────────────────────

  // Öffnet den Stammverein eines Spielers als neuen Kader (mit Rücknavigation)
  function _showClubKader(clubName, fdoTeamId) {
    _kaderStack.push({
      players:    _kaderPlayers,
      teamName:   _kaderTeamName,
      teamId:     _kaderTeamId,
      backAction: _kaderBackAction,
      teamCrest:  _kaderTeamCrest,
      fdoNames:   _kaderFdoNames,
    });
    _showKader(clubName, 'kader-back', fdoTeamId || null);
  }

  function _backFromKader() {
    // Vorherigen Kader aus dem Stapel wiederherstellen (bei Club-Navigation)
    if (_kaderBackAction === 'kader-back' && _kaderStack.length) {
      const prev = _kaderStack.pop();
      _kaderPlayers    = prev.players;
      _kaderTeamName   = prev.teamName;
      _kaderTeamId     = prev.teamId;
      _kaderBackAction = prev.backAction;
      _kaderTeamCrest  = prev.teamCrest;
      _kaderFdoNames   = prev.fdoNames;
      _kaderSearch     = '';
      _renderKaderContent();
      return;
    }
    _kaderOpen  = false;
    _kaderStack = [];
    if (_kaderBackAction === 'team' && _teamViewOpen && _teamDetailId) {
      const crest = _getTeamCrest(_teamDetailId);
      _showTeamDetail(_teamDetailId, _teamDetailName, crest);
    } else if (_kaderBackAction === 'tournament') {
      _teamViewOpen = false;
      const calOverlay = document.getElementById('cal-overlay');
      if (calOverlay) { calOverlay.classList.remove('active'); calOverlay.innerHTML = ''; }
      window._tournament?._refresh();
    } else {
      _teamViewOpen = false;
      // cal-overlay zeigte gerade den Kader, nicht die Spieltag-Karten —
      // Fingerprint-Gate darf den Rebuild hier nie überspringen.
      _lastCenterFp = null;
      _renderCenter();
    }
  }

  // ── Event-Ticker ───────────────────────────────────────────────

  function _renderMatchEvents(goals, bookings) {
    const evs = [];
    const _evMin = (m, inj) => m != null ? (inj ? `${m}+${inj}'` : `${m}'`) : '';
    for (const g of goals || []) {
      const min  = _evMin(g.minute, g.injuryTime);
      const name = _esc(g.scorer?.name || '');
      const team = _esc(g.team?.shortName || g.team?.name || '');
      const extra = g.type === 'OWN_GOAL' ? ' (ET)' : g.type === 'PENALTY' ? ' (FE)' : '';
      evs.push({ sort: g.minute ?? 0, html: `<span class="liga-ev liga-ev-goal">⚽ ${min} ${name}${extra} <span class="liga-ev-team">${team}</span></span>` });
    }
    for (const b of bookings || []) {
      const min  = _evMin(b.minute, b.injuryTime);
      const name = _esc(b.player?.name || '');
      const team = _esc(b.team?.shortName || b.team?.name || '');
      const icon = b.card === 'RED_CARD' ? '🟥' : b.card === 'YELLOW_RED_CARD' ? '🟨🟥' : '🟨';
      evs.push({ sort: b.minute ?? 0, html: `<span class="liga-ev liga-ev-card">${icon} ${min} ${name} <span class="liga-ev-team">${team}</span></span>` });
    }
    evs.sort((a, b) => b.sort - a.sort);
    return evs.length ? `<div class="liga-events">${evs.map(e => e.html).join('')}</div>` : '';
  }
  window._renderMatchEvents = _renderMatchEvents;

  // ── Einzel-Spielkarte ──────────────────────────────────────────

  function _crestImg(team, cls) {
    if (!team?.crest) return '';
    return `<img src="${_esc(team.crest)}" class="${cls}" onerror="this.style.display='none'" loading="lazy">`;
  }

  function _scoreHtml(hg, ag, suffix, isDone, isLive, compact) {
    if (isLive || isDone) {
      if (isDone && hg != null && ag != null && hg !== ag) {
        const hCol = hg > ag ? ' style="color:var(--success)"' : '';
        const aCol = ag > hg ? ' style="color:var(--success)"' : '';
        return `<span${hCol}>${hg}</span>${suffix}:<span${aCol}>${ag}</span>`;
      }
      return hg != null ? `${hg}${suffix}:${ag}` : '–:–';
    }
    return compact ? '–' : 'vs';
  }

  function _matchCard(m, compact) {
    const status   = m.status || '';
    const score    = m.score  || {};
    const ft       = score.fullTime || {};
    const ht       = score.halfTime || {};
    const isLive   = ['IN_PLAY','PAUSED'].includes(status);
    const isDone   = status === 'FINISHED';
    const isFav    = _isFav(m);
    const home     = _esc(m.homeTeam?.shortName || m.homeTeam?.name || '?');
    const away     = _esc(m.awayTeam?.shortName || m.awayTeam?.name || '?');
    const hCrest   = _crestImg(m.homeTeam, compact ? 'lcc-crest' : 'liga-match-crest');
    const aCrest   = _crestImg(m.awayTeam, compact ? 'lcc-crest' : 'liga-match-crest');
    const hg       = ft.home ?? (isDone ? 0 : null);
    const ag       = ft.away ?? (isDone ? 0 : null);
    const suffix   = _suffix(score);
    const sc       = _scoreHtml(hg, ag, suffix, isDone, isLive, compact);
    const min      = isLive ? (status === 'PAUSED' ? 'HZ' : _liveMinute(m.utcDate)) : '';
    const time     = _fmtTime(m.utcDate);
    const cd       = _isToday(m.utcDate) && !isLive && !isDone ? _countdown(m.utcDate) : '';
    const favCls   = isFav ? ' liga-card-fav' : '';

    if (compact) {
      return `<div class="liga-card liga-card-compact${favCls}${isLive ? ' liga-card-live' : ''}">
        <span class="lcc-time">${isLive ? (min || 'LIVE') : (isDone ? 'FT' : time)}</span>
        <span class="lcc-home">${hCrest}${home}</span>
        <span class="lcc-score${isLive ? ' lcc-live' : ''}">${sc}</span>
        <span class="lcc-away">${aCrest}${away}</span>
        ${isFav ? '<span class="lcc-fav">★</span>' : ''}
      </div>`;
    }

    // Nur in der Vollansicht: Klick auf Vereinsname öffnet Team-Detail
    const homeId    = m.homeTeam?.id;
    const awayId    = m.awayTeam?.id;
    const homeClick = homeId ? ` onclick="window._liga._showTeamById(${homeId})" style="cursor:pointer"` : '';
    const awayClick = awayId ? ` onclick="window._liga._showTeamById(${awayId})" style="cursor:pointer"` : '';
    const htStr     = ht.home != null && isLive ? `<span class="liga-ht">(${ht.home}:${ht.away} HZ)</span>` : '';
    return `<div class="liga-card${favCls}${isLive ? ' liga-card-live' : ''}${isDone ? ' liga-card-done' : ''}">
      <div class="liga-card-header">
        ${isLive
          ? `<span class="liga-badge-live">LIVE ${min}</span>`
          : isDone
            ? '<span class="liga-badge-done">Abpfiff</span>'
            : `<span class="liga-badge-time">${cd ? `${cd} · ` : ''}${time}</span>`}
      </div>
      <div class="liga-card-teams">
        <span class="liga-team${hg != null && ag != null && hg > ag ? ' liga-team-winner' : ''}"${homeClick}>${hCrest}${home}</span>
        <span class="liga-score${isLive ? ' liga-score-live' : ''}">${sc}</span>
        <span class="liga-team${hg != null && ag != null && ag > hg ? ' liga-team-winner' : ''}"${awayClick}>${aCrest}${away}</span>
      </div>
      ${htStr}
      ${isLive ? _renderMatchEvents(m.goals, m.bookings) : ''}
    </div>`;
  }

  // ── Auto-Overlay (wie Turnier) ─────────────────────────────────

  function _renderOverlay(data) {
    const overlay = document.getElementById('liga-overlay');
    if (!overlay) return;
    const tournamentActive = !!document.getElementById('tournament-overlay')?.children.length;
    // Minuten-Bucket statt reinem Daten-Vergleich: Live-Minuten-Anzeige und
    // Countdown bis zum nächsten Spiel runden ohnehin auf ganze Minuten, sind
    // also bei unverändertem Bucket optisch identisch — Rebuild trotzdem nie
    // länger als 1 Minute unterdrückt, damit beide nie "einfrieren".
    const fp = JSON.stringify(data?.leagues || null) + '|' + (tournamentActive ? 'T' : '') + '|' + Math.floor(Date.now() / 60000);
    if (fp === _lastOverlayFp) return;
    _lastOverlayFp = fp;
    _watchYield();
    overlay.classList.remove('live');
    if (!data?.leagues?.length) { overlay.innerHTML = ''; return; }

    const allLive = data.leagues.flatMap(l => (l.live || []).map(m => ({ ...m, _league: l })));

    if (tournamentActive) {
      overlay.innerHTML = '';
      return;
    }

    if (!allLive.length) {
      const _MAX_AHEAD_MS = 14 * 24 * 3_600_000;
      // Nur das nächste Spiel des Lieblingsvereins zeigen — vorher gewann
      // hier einfach das chronologisch nächste Spiel über ALLE aktivierten
      // Ligen, unabhängig davon ob es den Nutzer überhaupt interessiert
      // (z.B. 3. Liga statt der eigentlichen Liga des Lieblingsvereins, nur
      // weil es zufällig früher terminiert ist). Kein Fallback auf andere
      // Ligen mehr: ohne anstehendes Spiel des Lieblingsvereins bleibt das
      // Overlay bewusst leer, statt ein beliebiges fremdes Spiel zu zeigen.
      const nextMatch = data.leagues
        .flatMap(l => (l.matches || []).filter(m => ['SCHEDULED','TIMED'].includes(m.status)).map(m => ({ ...m, _league: l })))
        .filter(m => _isFav(m))
        .sort((a, b) => (a.utcDate || '') < (b.utcDate || '') ? -1 : 1)[0];
      if (!nextMatch || (new Date(nextMatch.utcDate) - Date.now()) > _MAX_AHEAD_MS) { overlay.innerHTML = ''; return; }
      const cd = _countdown(nextMatch.utcDate);
      overlay.innerHTML = `<div class="liga-overlay-next">
        <span class="liga-overlay-league">${_esc(nextMatch._league?.name || '')}</span>
        <span class="liga-overlay-teams">${_esc(nextMatch.homeTeam?.shortName || '?')} vs ${_esc(nextMatch.awayTeam?.shortName || '?')}${_isFav(nextMatch) ? ' ★' : ''}</span>
        <span class="liga-overlay-time">${cd ? `${cd} · ` : ''}${_fmtTime(nextMatch.utcDate)}</span>
      </div>`;
      return;
    }

    // Live: Die Anzeige ersetzt das Gesicht (wie das Turnier-Overlay) statt
    // frei darüber zu schweben — vorher lagen Karten halbtransparent über dem
    // Gesicht und die dritte Spalte lief rechts aus dem Bild.
    overlay.classList.add('live');
    _syncYield();
    allLive.sort((a, b) => (_isFav(b) ? 1 : 0) - (_isFav(a) ? 1 : 0));
    const favLive = allLive.find(m => _isFav(m));
    const featured = allLive.length === 1 ? allLive[0] : favLive;

    let html = `<div class="lgo-live">
      <div class="lgo-head"><span class="lgo-dot"></span>LIVE${allLive.length > 1 ? ` · ${allLive.length} Spiele` : ''}</div>`;
    if (featured) html += _featuredCard(featured);

    const rest = allLive.filter(m => m !== featured);
    if (rest.length) {
      const byLeague = {};
      for (const m of rest) {
        const key = m._league?.code || '';
        (byLeague[key] = byLeague[key] || { league: m._league, matches: [] }).matches.push(m);
      }
      for (const { league, matches } of Object.values(byLeague)) {
        html += `<div class="lgo-section">
          <div class="lgo-section-title">${_esc(league?.name || '')}</div>
          <div class="lgo-grid">${matches.map(m => _matchCard(m, true)).join('')}</div>
        </div>`;
      }
    }
    overlay.innerHTML = html + '</div>';
  }

  function _featuredCard(m) {
    const ft = (m.score || {}).fullTime || {};
    const min = m.status === 'PAUSED' ? 'Halbzeit' : _liveMinute(m.utcDate);
    return `<div class="lgo-featured${_isFav(m) ? ' lgo-fav' : ''}">
      <div class="lgo-featured-meta">${_esc(m._league?.name || '')}${min ? ` · <span class="lgo-min">${min}</span>` : ''}</div>
      <div class="lgo-featured-match">
        <span class="lgo-team lgo-home">${_crestImg(m.homeTeam, 'lgo-crest')}<span>${_esc(m.homeTeam?.shortName || '?')}</span></span>
        <span class="lgo-score">${ft.home ?? '–'}${_suffix(m.score)}<span class="lgo-colon">:</span>${ft.away ?? '–'}</span>
        <span class="lgo-team lgo-away"><span>${_esc(m.awayTeam?.shortName || '?')}</span>${_crestImg(m.awayTeam, 'lgo-crest')}</span>
      </div>
      ${_renderMatchEvents(m.goals, m.bookings)}
    </div>`;
  }

  // Spricht Erika oder hört zu, hat das Gesicht Vorrang vor der Live-Anzeige
  // (CSS: body.liga-yield). Reagiert sofort auf die Zustandsklassen.
  function _syncYield() {
    const busy = document.body.classList.contains('erika-speaking') || !!document.querySelector('.listening');
    document.body.classList.toggle('liga-yield', busy);
  }
  let _yieldObserver = null;
  function _watchYield() {
    if (_yieldObserver) return;
    _yieldObserver = new MutationObserver(_syncYield);
    _yieldObserver.observe(document.body, { attributes: true, attributeFilter: ['class'], subtree: true });
    _syncYield();
  }

  // ── Panel-Rendering (Links / Mitte / Rechts) ───────────────────

  function _curLeague() {
    const leagues = _ligaData?.leagues || [];
    return leagues.find(l => l.code === _selectedCode) || leagues[0] || null;
  }

  function _renderLeft() {
    const leagues = _ligaData?.leagues || [];
    const fp = JSON.stringify([leagues, _ligaData?.team_focus, _ligaData?.favorite_team_name,
      _ligaData?.favorite_team_id, _selectedCode, _standingsCache[_selectedCode]?.table]);
    if (fp === _lastLeftFp) return;
    _lastLeftFp = fp;
    const lc = document.getElementById('left-content');
    const ll = document.getElementById('left-label');
    if (!lc) return;
    if (ll) ll.textContent = 'Fußball-Liga';
    lc.style.overflowY = 'auto';

    const leagueBtns = leagues.length
      ? leagues.map(l =>
          `<button class="liga-sel-btn${l.code === _selectedCode ? ' active' : ''}" onclick="window._liga._selectLeague('${l.code}')">${_esc(l.name)}</button>`
        ).join('')
      : '<div style="color:var(--muted);font-size:0.8rem;padding:8px 0;">Keine Ligen konfiguriert</div>';

    const focus   = _ligaData?.team_focus;
    const favName = _ligaData?.favorite_team_name;
    let focusHtml = '';
    if (focus && favName) {
      const form = (focus.last5 || []).map(r => {
        const cls = r.result === 'S' ? 'form-w' : r.result === 'N' ? 'form-l' : 'form-d';
        return `<span class="liga-form ${cls}">${r.result}</span>`;
      }).join('');
      const next    = focus.next_match;
      const nextStr = next
        ? `${_esc(next.home)} – ${_esc(next.away)}<br><small>${_fmtDate(next.utcDate)} ${_fmtTime(next.utcDate)}</small>`
        : 'Kein Spiel geplant';
      const table   = (_standingsCache[_selectedCode]?.table || []);
      const teamRow = table.find(r => r.team?.id === Number(_ligaData.favorite_team_id));
      const posStr  = teamRow ? `Pl. ${teamRow.position} · ${teamRow.points} Pkt` : '';
      focusHtml = `<div class="liga-focus" style="margin-top:12px;">
        <div class="liga-focus-name">${_esc(favName)}</div>
        ${posStr ? `<div class="liga-focus-pos">${posStr}</div>` : ''}
        ${form   ? `<div class="liga-focus-form">${form}</div>` : ''}
        <div class="liga-focus-next-label">Nächstes Spiel</div>
        <div class="liga-focus-next">${nextStr}</div>
      </div>`;
    }

    const _hasPlus = typeof _hasFeature === 'function' && _hasFeature('liga_plus');
    const tmHtml = (focus && favName && _hasPlus)
      ? `<div id="liga-tm-card" class="liga-tm-card"></div>`
      : '';
    lc.innerHTML = `<div class="liga-sel">${leagueBtns}</div>${focusHtml}${tmHtml}`;
    if (focus && favName && _hasPlus) _loadTmProfile(favName);
  }

  function _renderCenter() {
    const overlay = document.getElementById('cal-overlay');
    if (!overlay) return;
    const cur = _curLeague();
    // Minuten-Bucket mit im Fingerprint: Spielkarten zeigen bei laufenden
    // Spielen eine Live-Minute (_matchCard → _liveMinute), die trotz
    // unveränderter Rohdaten jede Minute weiterzählen muss.
    const fp = JSON.stringify(cur) + '|' + Math.floor(Date.now() / 60000);
    if (fp === _lastCenterFp) return;
    _lastCenterFp = fp;
    if (!cur) {
      overlay.innerHTML = '<div style="color:var(--muted);text-align:center;padding:60px 0;">Keine Liga-Daten verfügbar</div>';
      overlay.classList.add('active');
      return;
    }

    const matches  = cur.matches || [];
    const matchday = cur.matchday_nr ? `${cur.matchday_nr}. Spieltag` : 'Spieltag';
    let html = `<div class="liga-matchday-title">${_esc(cur.name)} · ${matchday}</div>`;

    const groups = {};
    for (const m of matches) {
      const key = m.utcDate ? m.utcDate.slice(0, 16) : 'x';
      (groups[key] = groups[key] || []).push(m);
    }
    for (const key of Object.keys(groups).sort()) {
      const ms = groups[key];
      const isLiveGroup = ms.some(m => ['IN_PLAY','PAUSED'].includes(m.status));
      const timeLabel   = key !== 'x' ? `${_fmtDate(key + ':00Z')} · ${_fmtTime(key + ':00Z')}` : '';
      html += `<div class="liga-group${isLiveGroup ? ' liga-group-live' : ''}">
        <div class="liga-group-time">${timeLabel}</div>
        ${ms.map(m => _matchCard(m, false)).join('')}
      </div>`;
    }

    overlay.innerHTML = html;
    overlay.classList.add('active');
  }

  function _renderRight() {
    if (typeof setPanel !== 'function') return;
    const cur       = _curLeague();
    const standings = _standingsCache[cur?.code];
    const fp = JSON.stringify([cur?.code, standings]);
    if (fp === _lastRightFp) return;
    _lastRightFp = fp;
    const title     = cur ? `Tabelle ${cur.name}` : 'Tabelle';

    let html = '';
    if (standings?.table?.length) {
      html += `<div class="liga-table">
        <div class="liga-table-header">
          <span class="lt-pos">#</span>
          <span class="lt-crest"></span>
          <span class="lt-team">Verein</span>
          <span class="lt-num">Sp</span>
          <span class="lt-num">+/-</span>
          <span class="lt-pts">Pkt</span>
        </div>`;
      for (const row of standings.table) {
        const isFavRow    = row.team?.id === Number(_ligaData?.favorite_team_id);
        const teamClick   = row.team?.id ? ` onclick="window._liga._showTeamById(${row.team.id})" style="cursor:pointer"` : '';
        const crest       = row.team?.crest
          ? `<img src="${_esc(row.team.crest)}" class="lt-crest-img" onerror="this.style.display='none'">`
          : '<span class="lt-crest"></span>';
        html += `<div class="liga-table-row${isFavRow ? ' liga-table-fav' : ''}"${teamClick}>
          <span class="lt-pos">${row.position}</span>
          ${crest}
          <span class="lt-team">${_esc(row.team?.shortName || row.team?.name || '')}</span>
          <span class="lt-num">${row.playedGames ?? ''}</span>
          <span class="lt-num">${row.goalDifference ?? ''}</span>
          <span class="lt-pts">${row.points ?? ''}</span>
        </div>`;
      }
      html += '</div>';
    } else if (standings?._error) {
      html = _widgetPlaceholder(true, 'Tabelle gerade nicht abrufbar.');
    } else {
      html = '<div style="color:var(--muted);font-size:0.8rem;padding:12px 0;">Tabelle wird geladen…</div>';
    }
    setPanel('right', title, html);
  }

  // ── Standings nachladen ────────────────────────────────────────

  const _STANDINGS_MAX_AGE      = 15 * 60 * 1000;
  const _STANDINGS_MAX_AGE_LIVE  = 2 * 60 * 1000;
  const _standingsLoading = new Map(); // code -> laufender Abruf (Promise)

  async function _fetchStandings(code) {
    // Fehler-Sentinel zählt bewusst nicht als "schon geladen" — beim nächsten
    // Poll-Zyklus wird ein zuvor fehlgeschlagener Abruf automatisch neu versucht.
    // Gültige Tabelle wird nach 15 Min (bei Live-Spielen der Liga nach 2 Min) neu geladen.
    const cached = _standingsCache[code];
    if (cached && !cached._error) {
      const lg   = (_ligaData?.leagues || []).find(l => l.code === code);
      const live = (lg?.live || []).length > 0;
      const age  = Date.now() - (_standingsAt[code] || 0);
      if (age < (live ? _STANDINGS_MAX_AGE_LIVE : _STANDINGS_MAX_AGE)) return;
    }
    // Läuft schon ein Abruf, auf genau diesen warten — sonst rendert der
    // Aufrufer (z.B. Liga-Auswahl) sofort weiter und die fertige Tabelle
    // erscheint erst beim nächsten Poll.
    if (_standingsLoading.has(code)) return _standingsLoading.get(code);
    const p = (async () => {
      try {
        _standingsCache[code] = await fetchJson(`/liga/standings?code=${encodeURIComponent(code)}`, { cache: 'no-store', timeout: 15000 });
        _standingsAt[code] = Date.now();
      } catch {
        // Beim Auffrischen alte Tabelle behalten, nur ohne Daten Fehler zeigen
        const cur = _standingsCache[code];
        if (!cur || cur._error) _standingsCache[code] = _widgetLoadError();
      } finally {
        _standingsLoading.delete(code);
      }
    })();
    _standingsLoading.set(code, p);
    return p;
  }

  // ── Polling ────────────────────────────────────────────────────

  let _pollError = false;

  function _renderCenterError() {
    const overlay = document.getElementById('cal-overlay');
    if (!overlay) return;
    overlay.innerHTML = _widgetPlaceholder(true, 'Liga-Daten gerade nicht abrufbar.');
    overlay.classList.add('active');
    _lastCenterFp = null; // erzwingt vollen Re-Render sobald wieder Daten ankommen
  }

  async function _poll() {
    try {
      _ligaData = await fetchJson('/liga/state', { cache: 'no-store' });
      _pollError = false;
      if (!_ligaData.enabled) { _clearOverlay(); return; }

      if (!_selectedCode && _ligaData.leagues?.length) {
        _selectedCode = _ligaData.leagues[0].code;
      }

      for (const l of _ligaData.leagues || []) _fetchStandings(l.code);

      _renderOverlay(_ligaData);
      // Sicherheitsnetz: Liga-Ansicht ist nicht mehr aktiv → nichts mehr hineinschreiben
      if (typeof _navMode !== 'undefined' && _navMode !== 'liga') _fullViewOpen = false;
      if (_fullViewOpen) {
        if (!_kaderOpen && !_teamViewOpen) {
          _renderLeft();
          _renderCenter();
        }
        _renderRight();
      }
    } catch {
      // Nur beim Übergang in den Fehlerzustand rendern — nicht bei jedem
      // 10s-Poll neu, sonst flackert die Anzeige während eines Ausfalls.
      const wasAlreadyFailing = _pollError;
      _pollError = true;
      if (!wasAlreadyFailing && _fullViewOpen && !_kaderOpen && !_teamViewOpen) {
        _renderCenterError();
      }
    }
  }

  function _clearOverlay() {
    const el = document.getElementById('liga-overlay');
    if (el) { el.innerHTML = ''; el.classList.remove('live'); }
    _lastOverlayFp = null;
  }

  // ── Öffentliche API ────────────────────────────────────────────

  function start() {
    if (_interval) return;
    _poll();
    _interval = setInterval(_poll, POLL_MS);
  }

  function stop() {
    clearInterval(_interval);
    _interval = null;
    _clearOverlay();
    _lastOverlayFp = null;
  }

  function openFullView() {
    _fullViewOpen = true;
    // Erneutes Öffnen startet immer beim Spieltag (offener Kader/Team-Detail
    // blockierte sonst die Poll-Updates links/Mitte dauerhaft)
    _kaderOpen = false;
    _teamViewOpen = false;
    _kaderStack = [];
    if (!_selectedCode && _ligaData?.leagues?.length) {
      _selectedCode = _ligaData.leagues[0].code;
    }
    // Links/Mitte/Rechts zeigten zuletzt eine andere Ansicht (Home-Screen o.ä.)
    // — Fingerprint-Gates dürfen den ersten Rebuild beim Öffnen nie überspringen.
    _lastLeftFp = _lastCenterFp = _lastRightFp = null;
    _renderLeft();
    _renderCenter();
    _renderRight();
    if (_selectedCode) {
      _fetchStandings(_selectedCode).then(() => { if (_fullViewOpen) _renderRight(); });
    }
    // Frische Daten sofort holen (nicht auf nächsten Polling-Tick warten)
    _poll();
  }

  function closeFullView() {
    _fullViewOpen    = false;
    _kaderOpen       = false;
    _kaderStack      = [];
    _kaderSearch     = '';
    _teamViewOpen    = false;
    _teamDetailId    = null;
    _teamDetailName  = null;
    _kaderTeamName   = null;
    _kaderTeamId     = null;
    _kaderTeamCrest  = null;
    _kaderFdoNames   = [];
    _kaderBackAction = 'matchday';
    _tmProfile       = null;
    _tmLoadedFor     = null;
    const overlay = document.getElementById('cal-overlay');
    if (overlay) { overlay.classList.remove('active'); overlay.innerHTML = ''; }
    const lc = document.getElementById('left-content');
    if (lc) { lc.style.overflowY = ''; lc.innerHTML = ''; }
    const ll = document.getElementById('left-label');
    if (ll) ll.textContent = '';
    // Sofort leeren statt setPanel() mit 300-ms-Fade: der verzögerte Leer-Schreiber
    // landete sonst nach dem Wechsel in der neuen Ansicht (z.B. Start-Widgets weg).
    const rl = document.getElementById('right-label');
    const rc = document.getElementById('right-content');
    if (rl) rl.textContent = '';
    if (rc) { rc.classList.remove('fade-out'); rc.innerHTML = ''; }
  }

  function _selectLeague(code) {
    _selectedCode = code;
    // Tabelle nicht verwerfen (sonst bleibt bei schnellem Durchklicken
    // "wird geladen…" stehen, wenn ein Abruf schon läuft) — nur als veraltet
    // markieren; die vorhandene Tabelle bleibt sichtbar bis die neue da ist.
    _standingsAt[code] = 0;
    _renderLeft();
    _renderCenter();
    _fetchStandings(code).then(() => { if (_fullViewOpen) _renderRight(); });
  }

  // ── Liga-Overlay-Container ─────────────────────────────────────
  document.addEventListener('DOMContentLoaded', () => {
    if (!document.getElementById('liga-overlay')) {
      const el = document.createElement('div');
      el.id = 'liga-overlay';
      el.className = 'liga-overlay';
      const tov = document.getElementById('tournament-overlay');
      if (tov) tov.after(el);
      else document.body.prepend(el);
    }
  });

  async function _clearLigaCache() {
    try {
      const r = await fetchWithTimeout('/liga/cache', { method: 'DELETE' });
      if (r.ok) {
        const overlay = document.getElementById('cal-overlay');
        if (overlay) overlay.innerHTML = '<div class="cal-placeholder" style="padding:24px 0;">✅ Cache geleert. Bitte Seite neu laden.</div>';
      }
    } catch {}
  }

  window._liga = {
    start, stop, openFullView, closeFullView,
    _selectLeague,
    _showKader, _showClubKader,
    _backFromKader,
    _backToMatchday: _backFromKader, // Alias für alte onclick-Referenzen
    _showPlayerProfile, _backToKaderList,
    _showTeamById, _backFromTeamDetail, _showKaderForTeam,
    _clearLigaCache,
    _cardClubClick: null, // wird von _drawPlayerCard bei jedem Karten-Render überschrieben
    _kaderSearchUpdate: v => { _kaderSearch = v; _renderKaderContent(); },
  };
})();
