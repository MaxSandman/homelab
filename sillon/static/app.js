/* Sillon : interface mobile (vanilla JS, sans étape de build). */
(() => {
  'use strict';

  const view = document.getElementById('view');
  const nav = document.getElementById('nav');
  const offlineBar = document.getElementById('offline');

  const GRADES = ['M', 'NM', 'VG+', 'VG', 'G+', 'G', 'F', 'P'];
  const GRADE_NAMES = { M: 'Mint', NM: 'Near Mint', 'VG+': 'Very Good +', VG: 'Very Good', 'G+': 'Good +', G: 'Good', F: 'Fair', P: 'Poor' };
  const CACHE_KEY = 'sillon.records.v1';

  const state = { me: null, records: null, scan: null, lastAdded: null, stopCamera: null, importTimer: null };

  // --- utilitaires --------------------------------------------------------
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const store = {
    get(k) { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* stockage indisponible */ } },
  };
  const currency = () => (state.me && state.me.currency) || 'EUR';
  const money = (v, digits) => (v === null || v === undefined || v === '' ? '—'
    : new Intl.NumberFormat('fr-FR', { style: 'currency', currency: currency(), maximumFractionDigits: digits ?? (Number(v) % 1 ? 2 : 0) }).format(Number(v)));
  const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`;
  const fmtDate = (iso) => (iso ? new Date(iso).toLocaleDateString('fr-FR', { day: 'numeric', month: 'short', year: 'numeric' }) : '');
  const today = () => new Date().toISOString().slice(0, 10);
  const parseNum = (v) => (v === '' || v === null || v === undefined ? null : Number(String(v).replace(',', '.')));

  class ApiError extends Error { constructor(msg, status) { super(msg); this.status = status; } }

  async function api(path, opts = {}) {
    const o = { credentials: 'same-origin', headers: {}, ...opts };
    if (o.body && typeof o.body !== 'string') {
      o.body = JSON.stringify(o.body);
      o.headers['Content-Type'] = 'application/json';
    }
    const res = await fetch(path, o);
    let data = null;
    try { data = await res.json(); } catch { /* corps vide */ }
    if (res.status === 401 && !path.startsWith('/api/auth/')) {
      if (state.me) state.me.authenticated = false;
      renderLogin();
      throw new ApiError('Connexion requise', 401);
    }
    if (!res.ok) {
      const detail = data && (typeof data.detail === 'string' ? data.detail : null);
      throw new ApiError(detail || `Erreur ${res.status}`, res.status);
    }
    return data;
  }

  function toast(msg) {
    const t = document.createElement('div');
    t.className = 'toast';
    t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 2600);
  }

  function hue(s) { let h = 0; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) % 360; return h; }

  function coverHtml(item, cls = '') {
    const src = item.cover_src || item.cover_image || item.thumb;
    if (src) return `<div class="cover ${cls}"><img src="${esc(src)}" alt="" loading="lazy" decoding="async"></div>`;
    const h = hue((item.artist || '') + (item.title || ''));
    return `<div class="cover ph ${cls}" style="background:linear-gradient(135deg,hsl(${h} 45% 32%),hsl(${(h + 40) % 360} 50% 16%))">${esc(item.title || '')}</div>`;
  }

  const pressing = (r) => [r.country, r.year, r.label, r.catno].filter(Boolean).join(' · ');
  const icon = {
    gear: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/></svg>',
    search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/></svg>',
    edit: '<svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16v4z"/></svg>',
  };
  const back = (href, label = 'Retour') => `<a class="back" href="${href}">‹ ${esc(label)}</a>`;

  // --- collection (avec cache hors-ligne) ----------------------------------
  async function loadRecords(force = false) {
    if (state.records && !force) return state.records;
    try {
      state.records = await api('/api/records');
      store.set(CACHE_KEY, state.records);
      offlineBar.hidden = true;
    } catch (err) {
      if (err instanceof ApiError) throw err;
      state.records = store.get(CACHE_KEY) || [];
      offlineBar.hidden = false;
    }
    return state.records;
  }

  function localMatches(q) {
    const words = q.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    return (state.records || []).filter((r) => {
      const hay = `${r.artist} ${r.title} ${r.label || ''} ${r.catno || ''}`.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
      return words.every((w) => hay.includes(w));
    });
  }

  // --- routeur -------------------------------------------------------------
  const routes = [
    [/^#?\/?$/, viewCollection, 'collection'],
    [/^#\/envies$/, viewWish, 'envies'],
    [/^#\/scan$/, viewScan, 'scan'],
    [/^#\/resultat$/, viewResult, 'scan'],
    [/^#\/ajouter\/(\d+)(?:\/(envie))?$/, viewAdd, 'scan'],
    [/^#\/ajoute\/(\d+)$/, viewDone, 'scan'],
    [/^#\/manuel$/, viewManual, 'scan'],
    [/^#\/bilan$/, viewBilan, 'bilan'],
    [/^#\/reglages$/, viewSettings, 'reglages'],
    [/^#\/disque\/(\d+)$/, viewRecord, null],
    [/^#\/disque\/(\d+)\/(modifier|achat)$/, viewEdit, null],
  ];

  async function router() {
    if (state.stopCamera) { state.stopCamera(); state.stopCamera = null; }
    if (state.importTimer) { clearInterval(state.importTimer); state.importTimer = null; }
    if (!state.me || !state.me.authenticated) return renderLogin();
    const hash = location.hash || '#/';
    for (const [re, fn, tab] of routes) {
      const m = hash.match(re);
      if (!m) continue;
      nav.hidden = false;
      view.classList.remove('bare');
      nav.querySelectorAll('a').forEach((a) => a.classList.toggle('on', a.dataset.tab === tab));
      view.innerHTML = '<div class="spinner" aria-label="Chargement"></div>';
      try {
        await fn(...m.slice(1));
      } catch (err) {
        if (err.status === 401) return;
        view.innerHTML = `<div class="empty"><p>${esc(err.message || 'Erreur inattendue')}</p><a class="btn ghost" href="#/">Retour à la collection</a></div>`;
      }
      window.scrollTo(0, 0);
      return;
    }
    location.hash = '#/';
  }

  // --- vues : collection & envies -------------------------------------------
  const isDesktop = () => window.matchMedia('(min-width: 900px)').matches;
  const gainOf = (r) => (r.cote_value != null && r.purchase_price != null ? r.cote_value - r.purchase_price : null);
  const byNum = (k) => (a, b) => (a[k] ?? -Infinity) - (b[k] ?? -Infinity);
  const SORTS = {
    artist: ['Artiste', (a, b) => a.artist.localeCompare(b.artist, 'fr', { sensitivity: 'base' }) || (a.year || 0) - (b.year || 0)],
    title: ['Titre', (a, b) => a.title.localeCompare(b.title, 'fr', { sensitivity: 'base' })],
    recent: ['Ajout récent', (a, b) => (a.created_at || '').localeCompare(b.created_at || '')],
    year: ['Année', byNum('year')],
    paid: ['Prix payé', byNum('purchase_price')],
    cote: ['Cote', byNum('cote_value')],
    gain: ['Plus-value', (a, b) => (gainOf(a) ?? -Infinity) - (gainOf(b) ?? -Infinity)],
  };
  // Sens par défaut : croissant pour le texte, décroissant pour les nombres et les dates
  const DESC_FIRST = new Set(['recent', 'paid', 'cote', 'gain']);

  async function viewCollection() {
    const all = (await loadRecords()).filter((r) => r.status === 'owned');
    const prefs = { sort: 'artist', desc: false, mode: 'grid', ...(store.get('sillon.collectionPrefs') || {}) };
    if (!SORTS[prefs.sort]) prefs.sort = 'artist';
    const showPasskeyHint = state.me.passkeys === 0 && window.PublicKeyCredential && !store.get('sillon.hidePasskeyHint');
    const gridIcon = '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="6" height="6"/><rect x="14" y="4" width="6" height="6"/><rect x="4" y="14" width="6" height="6"/><rect x="14" y="14" width="6" height="6"/></svg>';
    const listIcon = '<svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h16"/></svg>';
    view.innerHTML = `
      <div class="head"><h1>Collection</h1><span class="count">${plural(all.length, 'disque', 'disques')}</span></div>
      ${showPasskeyHint ? `<div class="verdict wish" style="margin-top:0;margin-bottom:14px;max-width:820px"><b>Connexion par Face ID ou empreinte</b>
        <div class="small" style="color:#e6ecff">Active une passkey pour ne plus taper ton mot de passe.</div>
        <div class="btns"><a class="btn" href="#/reglages">Activer</a><button class="btn ghost" id="hideHint">Plus tard</button></div></div>` : ''}
      <div class="toolbar">
        <label class="search">${icon.search}<input id="q" type="search" placeholder="Je l'ai ? Artiste, titre, label…" autocomplete="off" enterkeyhint="search"></label>
        <select id="sort" aria-label="Trier par">${Object.entries(SORTS).map(([k, [label]]) => `<option value="${k}"${k === prefs.sort ? ' selected' : ''}>${label}</option>`).join('')}</select>
        <div class="views desk-only" role="group" aria-label="Affichage">
          <button data-mode="grid" class="${prefs.mode === 'grid' ? 'on' : ''}" aria-label="Grille">${gridIcon}</button>
          <button data-mode="table" class="${prefs.mode === 'table' ? 'on' : ''}" aria-label="Liste">${listIcon}</button>
        </div>
      </div>
      <div id="grid"></div>`;
    const grid = view.querySelector('#grid');
    const q = view.querySelector('#q');
    const save = () => store.set('sillon.collectionPrefs', prefs);

    const table = (items) => {
      const th = (key, label, cls = '') => `<th class="${cls}">${key ? `<button data-sort="${key}" class="${prefs.sort === key ? 'on' : ''}">${label}${prefs.sort === key ? (prefs.desc ? ' ↓' : ' ↑') : ''}</button>` : label}</th>`;
      return `<div class="table-wrap"><table class="records"><thead><tr>
        ${th('', '')}${th('title', 'Titre')}${th('artist', 'Artiste')}${th('year', 'Année', 'n')}${th('', 'Label · n°')}${th('', 'État')}
        ${th('paid', 'Payé', 'n')}${th('cote', 'Cote', 'n')}${th('gain', '+/−', 'n')}${th('recent', 'Ajouté', 'n')}
      </tr></thead><tbody>${items.map((r) => {
        const g = gainOf(r);
        return `<tr data-id="${r.id}"><td>${coverHtml(r)}</td><td class="t">${esc(r.title)}</td><td>${esc(r.artist)}</td><td class="n">${esc(r.year || '')}</td>
          <td class="mute">${esc([r.label, r.catno].filter(Boolean).join(' · '))}</td><td>${esc([r.media_condition, r.sleeve_condition].filter(Boolean).join(' / '))}</td>
          <td class="n">${money(r.purchase_price)}</td><td class="n">${money(r.cote_value)}</td>
          <td class="n ${g == null ? '' : g >= 0 ? 'up' : 'down'}">${g == null ? '—' : `${g >= 0 ? '+' : '−'}${money(Math.abs(g))}`}</td>
          <td class="n mute">${esc(fmtDate(r.created_at))}</td></tr>`;
      }).join('')}</tbody></table></div>`;
    };

    const draw = () => {
      if (!all.length) {
        grid.innerHTML = `<div class="empty"><p>Aucun disque pour l'instant.</p>
          <a class="btn green" href="#/scan">Scanner mon premier vinyle</a>
          <a class="btn ghost" href="#/reglages">Importer depuis Discogs</a></div>`;
        return;
      }
      const text = q.value.trim();
      const items = (text ? localMatches(text).filter((r) => r.status === 'owned') : all.slice()).sort(SORTS[prefs.sort][1]);
      if (prefs.desc) items.reverse();
      if (!items.length) {
        grid.innerHTML = `<div class="empty"><p><b>Pas dans ta collection.</b></p><p class="small">Aucun disque ne correspond à « ${esc(text)} ».</p>
          <a class="btn ghost" href="#/scan" id="searchDiscogs">Chercher sur Discogs</a></div>`;
        grid.querySelector('#searchDiscogs').onclick = () => { state.pendingQuery = text; state.scanMode = 'text'; };
        return;
      }
      if (prefs.mode === 'table' && isDesktop()) {
        grid.innerHTML = table(items);
        grid.querySelectorAll('tbody tr').forEach((tr) => { tr.onclick = () => { location.hash = `#/disque/${tr.dataset.id}`; }; });
        grid.querySelectorAll('th button').forEach((b) => {
          b.onclick = () => {
            if (prefs.sort === b.dataset.sort) prefs.desc = !prefs.desc;
            else { prefs.sort = b.dataset.sort; prefs.desc = DESC_FIRST.has(prefs.sort); }
            view.querySelector('#sort').value = prefs.sort;
            save(); draw();
          };
        });
        return;
      }
      grid.innerHTML = `<div class="grid">${items.map((r) => `
        <a class="tile" href="#/disque/${r.id}">${coverHtml(r)}<div class="t">${esc(r.title)}</div><div class="a">${esc(r.artist)}</div></a>`).join('')}</div>`;
    };
    draw();
    q.addEventListener('input', draw);
    view.querySelector('#sort').onchange = (e) => { prefs.sort = e.target.value; prefs.desc = DESC_FIRST.has(prefs.sort); save(); draw(); };
    view.querySelectorAll('.views button').forEach((b) => {
      b.onclick = () => {
        prefs.mode = b.dataset.mode; save();
        view.querySelectorAll('.views button').forEach((x) => x.classList.toggle('on', x === b));
        draw();
      };
    });
    const hide = view.querySelector('#hideHint');
    if (hide) hide.onclick = () => { store.set('sillon.hidePasskeyHint', true); router(); };
  }

  async function viewWish() {
    const wish = (await loadRecords()).filter((r) => r.status === 'wish')
      .sort((a, b) => (b.wish_priority || 0) - (a.wish_priority || 0));
    view.innerHTML = `
      <div class="head"><h1>Envies</h1><span class="count">${wish.length}</span></div>
      ${wish.length ? `<div class="list">${wish.map((r) => `
        <a class="item" href="#/disque/${r.id}">${coverHtml(r)}
          <div><div class="t">${esc(r.title)}</div><div class="a">${esc(r.artist)}</div></div>
          <div class="r"><div class="prio" aria-label="Priorité ${r.wish_priority || 1} sur 3">${'●'.repeat(r.wish_priority || 1)}${'○'.repeat(3 - (r.wish_priority || 1))}</div>
          <div class="mute">${r.wish_max_price ? `max ${money(r.wish_max_price)}` : r.cote_lowest ? `dès ${money(r.cote_lowest)}` : ''}</div></div>
        </a>`).join('')}</div>`
        : `<div class="empty"><p>Ta wishlist est vide.</p><p class="small">Scanne un disque en magasin puis « Ajouter à mes envies », ou importe ta wantlist Discogs.</p>
           <a class="btn green" href="#/scan">Scanner</a></div>`}`;
  }

  // --- vue : scan ---------------------------------------------------------
  function eanValid(code) {
    if (!/^\d{8}$|^\d{12,13}$/.test(code)) return false;
    const digits = code.split('').map(Number);
    const check = digits.pop();
    const sum = digits.reverse().reduce((s, d, i) => s + d * (i % 2 === 0 ? 3 : 1), 0);
    return (10 - (sum % 10)) % 10 === check;
  }

  async function startScanner(video, onCode) {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: 'environment' }, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false,
    });
    let stopped = false;
    let reader = null;
    const stop = () => {
      stopped = true;
      if (reader) { try { reader.reset(); } catch { /* déjà arrêté */ } }
      stream.getTracks().forEach((t) => t.stop());
    };
    const found = (code) => { if (!stopped && eanValid(code)) { stop(); onCode(code); } };
    let native = false;
    if ('BarcodeDetector' in window) {
      try { native = (await window.BarcodeDetector.getSupportedFormats()).includes('ean_13'); } catch { native = false; }
    }
    if (native) {
      video.srcObject = stream;
      await video.play();
      const detector = new window.BarcodeDetector({ formats: ['ean_13', 'ean_8', 'upc_a', 'upc_e'] });
      const tick = async () => {
        if (stopped) return;
        try {
          const codes = await detector.detect(video);
          if (codes.length) found(codes[0].rawValue);
        } catch { /* image pas prête */ }
        if (!stopped) setTimeout(tick, 120);
      };
      tick();
    } else if (window.ZXing) {
      const Z = window.ZXing;
      const hints = new Map([[Z.DecodeHintType.POSSIBLE_FORMATS, [Z.BarcodeFormat.EAN_13, Z.BarcodeFormat.EAN_8, Z.BarcodeFormat.UPC_A, Z.BarcodeFormat.UPC_E]]]);
      reader = new Z.BrowserMultiFormatReader(hints, 200);
      reader.decodeFromStream(stream, video, (result) => { if (result) found(result.getText()); });
    } else {
      stop();
      throw new Error('Lecture de code-barres indisponible sur ce navigateur.');
    }
    return stop;
  }

  async function runSearch(params, label) {
    view.innerHTML = `<div class="spinner"></div><p class="small" style="text-align:center">Recherche de ${esc(label)} sur Discogs…</p>`;
    try {
      const data = await api(`/api/search?${new URLSearchParams(params)}`);
      state.scan = { ...data, label, params };
      location.hash = '#/resultat';
    } catch (err) {
      if (err.status === 401) return;
      toast(err instanceof ApiError ? err.message : 'Pas de réseau : utilise la recherche dans ta collection.');
      router();
    }
  }

  async function viewScan() {
    await loadRecords();
    const mode = state.scanMode || (isDesktop() && !window.matchMedia('(pointer: coarse)').matches ? 'text' : 'barcode');
    view.innerHTML = `
      <div class="head"><h1>Scan</h1></div>
      <div class="seg" role="tablist">
        <button data-mode="barcode" class="${mode === 'barcode' ? 'on' : ''}">Code-barres</button>
        <button data-mode="text" class="${mode === 'text' ? 'on' : ''}">Recherche</button>
      </div>
      <div id="pane"></div>`;
    view.querySelectorAll('.seg button').forEach((b) => {
      b.onclick = () => { state.scanMode = b.dataset.mode; router(); };
    });
    const pane = view.querySelector('#pane');

    if (mode === 'barcode') {
      pane.innerHTML = `
        <div class="camera" id="cam"><video playsinline muted></video><div class="frame"></div><div class="msg" id="camMsg">Vise le code-barres au dos de la pochette</div></div>
        <form class="manual" id="manual"><input id="ean" inputmode="numeric" pattern="[0-9 ]*" placeholder="Ou tape le code (EAN)" autocomplete="off"><button>Chercher</button></form>
        <p class="small">Pas de code-barres ? Passe en mode <b>Recherche</b> avec l'artiste, le titre ou le numéro de catalogue gravé près du rond central.</p>
        <p class="small desk-only">Une douchette USB marche aussi : clique dans le champ et scanne le disque.</p>`;
      pane.querySelector('#manual').onsubmit = (e) => {
        e.preventDefault();
        const code = pane.querySelector('#ean').value.replace(/\D/g, '');
        if (code.length < 8) return toast('Code-barres incomplet');
        runSearch({ barcode: code }, code);
      };
      const cam = pane.querySelector('#cam');
      const msg = pane.querySelector('#camMsg');
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        msg.textContent = window.isSecureContext ? 'Caméra indisponible sur cet appareil.' : 'La caméra exige une connexion HTTPS.';
        return;
      }
      try {
        state.stopCamera = await startScanner(cam.querySelector('video'), (code) => {
          cam.classList.add('flash');
          if (navigator.vibrate) navigator.vibrate(60);
          state.stopCamera = null;
          runSearch({ barcode: code }, code);
        });
      } catch (err) {
        msg.textContent = err.name === 'NotAllowedError' ? "Accès à la caméra refusé : autorise-le dans les réglages du navigateur." : (err.message || 'Caméra indisponible.');
      }
      return;
    }

    pane.innerHTML = `
      <form id="tform"><label class="search">${icon.search}<input id="tq" type="search" placeholder="Artiste, titre, n° de catalogue ou code-barres" autocomplete="off" enterkeyhint="search"></label></form>
      <div id="local"></div>
      <a class="link" href="#/manuel">Ajouter un disque à la main</a>`;
    const input = pane.querySelector('#tq');
    const local = pane.querySelector('#local');
    const drawLocal = () => {
      const hits = localMatches(input.value).slice(0, 6);
      local.innerHTML = hits.length ? `<h2>Déjà chez toi</h2><div class="list">${hits.map((r) => `
        <a class="item" href="#/disque/${r.id}">${coverHtml(r)}<div><div class="t">${esc(r.title)}</div><div class="a">${esc(r.artist)}</div></div>
        <span class="badge ${r.status === 'owned' ? 'exact' : 'wish'}">${r.status === 'owned' ? 'À moi' : 'Envie'}</span></a>`).join('')}</div>
        <p class="small">Appuie sur Entrée pour chercher les pressages sur Discogs.</p>` : (input.value.trim() ? '<p class="small">Rien dans ta collection. Appuie sur Entrée pour chercher sur Discogs.</p>' : '');
    };
    input.addEventListener('input', drawLocal);
    if (state.pendingQuery) { input.value = state.pendingQuery; state.pendingQuery = null; drawLocal(); }
    pane.querySelector('#tform').onsubmit = (e) => {
      e.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      // Que des chiffres : c'est un code-barres (tapé ou envoyé par une douchette USB)
      if (/^\d{8,14}$/.test(q.replace(/\s/g, ''))) return runSearch({ barcode: q.replace(/\s/g, '') }, q);
      runSearch({ q }, `« ${q} »`);
    };
    input.focus();
  }

  function verdictBlock(v, count) {
    const rec = v.record;
    switch (v.mine) {
      case 'exact':
        return `<div class="verdict exact"><strong>Tu l'as déjà</strong>Même pressage${rec.media_condition ? ` · ${esc(rec.media_condition)}` : ''}${rec.purchase_price != null ? ` · payé ${money(rec.purchase_price)}` : ''}</div>`;
      case 'album':
        return `<div class="verdict album"><strong>Tu as cet album</strong>Dans un autre pressage : ${esc(pressing(rec) || rec.format || '')}</div>`;
      case 'wish':
        return `<div class="verdict wish"><strong>Dans ta wishlist</strong>${rec.wish_max_price ? `Tu voulais y mettre ${money(rec.wish_max_price)} maximum` : 'Tu le cherches !'}</div>`;
      default:
        return `<div class="verdict none"><strong>Tu ne l'as pas</strong>${count ? plural(count, 'pressage trouvé', 'pressages trouvés') : 'Aucun résultat sur Discogs'}</div>`;
    }
  }

  async function viewResult() {
    const s = state.scan;
    if (!s) { location.hash = '#/scan'; return; }
    const results = s.results || [];
    const v = s.verdict || { mine: null };
    let selected = results[0] ? results[0].release_id : null;
    const top = results[0];
    view.innerHTML = `
      ${back('#/scan', 'Nouveau scan')}
      <div class="detail"><div class="detail-side">
      ${top ? `<div class="hero-cover">${coverHtml(v.record || top)}</div>` : ''}
      ${verdictBlock(v, results.length)}
      ${top ? `<div class="title-block"><h1>${esc((v.record || top).title)}</h1><div class="a">${esc((v.record || top).artist)}</div></div>` : `<p class="small">Recherche : ${esc(s.label)}. Essaie avec l'artiste et le titre, ou ajoute-le à la main.</p><a class="btn ghost" href="#/manuel">Ajouter à la main</a>`}
      </div><div class="detail-main">
      ${results.length ? `<h2>Choisis le bon pressage</h2><div class="list" id="cands">${results.map((r) => `
        <button class="item${r.release_id === selected ? ' sel' : ''}" data-id="${r.release_id}">${coverHtml(r)}
          <div><div class="t">${esc(r.title)}</div><div class="a">${esc(pressing(r) || r.format)}</div></div>
          ${r.mine ? `<span class="badge ${r.mine}">${r.mine === 'exact' ? 'À moi' : r.mine === 'album' ? 'Album à moi' : 'Envie'}</span>` : '<span></span>'}
        </button>`).join('')}</div>` : ''}
      <div id="actions"></div></div></div>`;
    const actions = view.querySelector('#actions');
    const drawActions = () => {
      if (!selected) { actions.innerHTML = ''; return; }
      if (v.mine === 'exact' || v.mine === 'album') {
        actions.innerHTML = `<a class="btn" href="#/disque/${v.record_id}">Voir ma fiche</a>
          <a class="btn ghost" href="#/ajouter/${selected}">Ajouter ce pressage quand même</a>`;
      } else if (v.mine === 'wish') {
        actions.innerHTML = `<a class="btn green" href="#/ajouter/${selected}">Je l'achète</a><a class="btn ghost" href="#/disque/${v.record_id}">Voir mon envie</a>`;
      } else {
        actions.innerHTML = `<a class="btn green" href="#/ajouter/${selected}">Je l'achète</a><a class="btn ghost" href="#/ajouter/${selected}/envie">Ajouter à mes envies</a>`;
      }
    };
    drawActions();
    view.querySelectorAll('#cands .item').forEach((b) => {
      b.onclick = () => {
        selected = Number(b.dataset.id);
        view.querySelectorAll('#cands .item').forEach((x) => x.classList.toggle('sel', x === b));
        drawActions();
      };
    });
  }

  // --- vue : validation d'un ajout ---------------------------------------
  function gradeOptions(selected) {
    return `<option value="">—</option>${GRADES.map((g) => `<option value="${g}"${g === selected ? ' selected' : ''}>${g} · ${GRADE_NAMES[g]}</option>`).join('')}`;
  }

  function ownedFields(rec = {}) {
    return `
      <div class="two">
        <div class="field"><label for="f-price">Prix payé (${esc(currency())})</label><input id="f-price" inputmode="decimal" value="${rec.purchase_price ?? ''}" placeholder="0"></div>
        <div class="field"><label for="f-date">Date</label><input id="f-date" type="date" value="${esc(rec.purchase_date || today())}"></div>
      </div>
      <div class="two">
        <div class="field"><label for="f-media">État du disque</label><select id="f-media">${gradeOptions(rec.media_condition || 'VG+')}</select></div>
        <div class="field"><label for="f-sleeve">État de la pochette</label><select id="f-sleeve">${gradeOptions(rec.sleeve_condition || 'VG+')}</select></div>
      </div>
      <div class="field"><label for="f-place">Lieu d'achat</label><input id="f-place" value="${esc(rec.purchase_place || store.get('sillon.lastPlace') || '')}" placeholder="Disquaire, brocante, en ligne…" autocomplete="off"></div>`;
  }

  function wishFields(rec = {}) {
    const p = rec.wish_priority || 2;
    return `
      <div class="field"><label>Priorité</label><div class="seg" id="f-prio">${[1, 2, 3].map((n) => `<button type="button" data-p="${n}" class="${n === p ? 'on' : ''}">${['Un jour', 'Envie', 'Indispensable'][n - 1]}</button>`).join('')}</div></div>
      <div class="field"><label for="f-max">Prix maximum (${esc(currency())})</label><input id="f-max" inputmode="decimal" value="${rec.wish_max_price ?? ''}" placeholder="Optionnel"></div>`;
  }

  function readFields(root, status) {
    const val = (id) => { const el = root.querySelector(id); return el ? el.value.trim() : undefined; };
    if (status === 'owned') {
      const place = val('#f-place');
      if (place) store.set('sillon.lastPlace', place);
      return {
        status, purchase_price: parseNum(val('#f-price')), purchase_date: val('#f-date') || null,
        media_condition: val('#f-media') || null, sleeve_condition: val('#f-sleeve') || null, purchase_place: place || null,
        notes: val('#f-notes') || null,
      };
    }
    const prio = root.querySelector('#f-prio .on');
    return { status, wish_priority: prio ? Number(prio.dataset.p) : 2, wish_max_price: parseNum(val('#f-max')), notes: val('#f-notes') || null };
  }

  function bindPrio(root) {
    root.querySelectorAll('#f-prio button').forEach((b) => {
      b.onclick = () => root.querySelectorAll('#f-prio button').forEach((x) => x.classList.toggle('on', x === b));
    });
  }

  function coteLive(root, prices) {
    const box = root.querySelector('#cote');
    if (!box) return;
    const update = () => {
      const cond = (root.querySelector('#f-media') || {}).value || 'VG+';
      const cote = prices && prices.suggestions ? (prices.suggestions[cond] ?? null) : null;
      const paid = parseNum((root.querySelector('#f-price') || {}).value);
      let deal = '';
      if (cote != null && paid != null && !Number.isNaN(paid)) {
        const diff = paid - cote;
        deal = Math.abs(diff) < 1 ? '<div class="small">Au prix de la cote</div>'
          : diff < 0 ? `<div class="small up">Bonne affaire : ${money(-diff)} sous la cote</div>`
            : `<div class="small down">${money(diff)} au-dessus de la cote</div>`;
      }
      if (cote != null) {
        box.innerHTML = `<div><div class="small">Cote ${esc(cond)}</div>${deal}</div><b>${money(cote)}</b>`;
      } else if (prices && prices.lowest != null) {
        box.innerHTML = `<div><div class="small">Plus bas en vente</div><div class="small">${plural(prices.for_sale || 0, 'exemplaire', 'exemplaires')} sur Discogs</div></div><b>${money(prices.lowest)}</b>`;
      } else {
        box.innerHTML = '<div class="small">Cote indisponible pour ce pressage.</div>';
      }
    };
    root.addEventListener('input', update);
    root.addEventListener('change', update);
    update();
  }

  async function viewAdd(releaseId, wishFlag) {
    let status = wishFlag ? 'wish' : 'owned';
    const rel = await api(`/api/release/${releaseId}`);
    const draw = () => {
      view.innerHTML = `
        ${back(state.scan ? '#/resultat' : '#/scan')}
        <div class="detail"><div class="detail-side">
        <div class="hero-cover desk-only">${coverHtml(rel)}</div>
        <div class="mob-only" style="display:grid;grid-template-columns:96px minmax(0,1fr);gap:14px;align-items:center;margin-top:4px">
          ${coverHtml(rel)}
          <div class="title-block"><h1 style="margin-top:0;font-size:22px">${esc(rel.title)}</h1><div class="a" style="font-size:16px">${esc(rel.artist)}</div></div>
        </div>
        <div class="title-block desk-only"><h1>${esc(rel.title)}</h1><div class="a">${esc(rel.artist)}</div></div>
        <div class="chips">${[rel.country, rel.year, rel.label, rel.catno, rel.format].filter(Boolean).map((c) => `<span class="chip">${esc(c)}</span>`).join('')}</div>
        ${rel.mine === 'exact' ? '<div class="verdict exact"><strong>Déjà dans ta collection</strong>Ce sera un doublon.</div>' : rel.mine === 'album' ? '<div class="verdict album"><strong>Tu as cet album</strong>Dans un autre pressage.</div>' : ''}
        </div><div class="detail-main">
        <div class="seg" id="statusSeg" style="margin-top:16px"><button data-s="owned" class="${status === 'owned' ? 'on' : ''}">Je l'ai acheté</button><button data-s="wish" class="${status === 'wish' ? 'on' : ''}">Envie</button></div>
        <form class="form" id="addForm">
          ${status === 'owned' ? `<div class="cote-live" id="cote"></div>${ownedFields()}` : wishFields()}
          <div class="field"><label for="f-notes">Notes</label><textarea id="f-notes" placeholder="Vinyle couleur, signé, à nettoyer…"></textarea></div>
          <button class="btn green" id="save">${status === 'owned' ? 'Ajouter à ma collection' : 'Ajouter à mes envies'}</button>
          <div class="error" id="err"></div>
        </form></div></div>`;
      view.querySelectorAll('#statusSeg button').forEach((b) => { b.onclick = () => { status = b.dataset.s; draw(); }; });
      const form = view.querySelector('#addForm');
      bindPrio(form);
      coteLive(form, rel.prices);
      form.onsubmit = async (e) => {
        e.preventDefault();
        const btn = form.querySelector('#save');
        btn.disabled = true;
        try {
          const rec = await api('/api/records', { method: 'POST', body: { release_id: Number(releaseId), ...readFields(form, status) } });
          state.lastAdded = rec;
          await loadRecords(true);
          location.hash = `#/ajoute/${rec.id}`;
        } catch (err) {
          form.querySelector('#err').textContent = err.message || 'Échec de l\'ajout';
          btn.disabled = false;
        }
      };
    };
    draw();
  }

  async function viewDone(id) {
    const rec = state.lastAdded && String(state.lastAdded.id) === String(id) ? state.lastAdded : await api(`/api/records/${id}`);
    const owned = (state.records || []).filter((r) => r.status === 'owned').length;
    let deal = '';
    if (rec.status === 'owned' && rec.cote_value != null && rec.purchase_price != null) {
      const d = rec.purchase_price - rec.cote_value;
      deal = d < -0.5 ? `Bonne affaire : ${money(-d)} sous la cote` : d > 0.5 ? `${money(d)} au-dessus de la cote` : 'Payé au prix de la cote';
    }
    view.innerHTML = `
      <div class="done">${coverHtml(rec)}
        <strong>${rec.status === 'owned' ? 'Ajouté à ta collection' : 'Ajouté à tes envies'}</strong>
        <div class="mute">${rec.status === 'owned' ? plural(owned, 'disque', 'disques') : esc(rec.title)}${deal ? ` · ${esc(deal)}` : ''}</div>
        <div style="width:100%"><a class="btn green" href="#/scan">Scanner un autre disque</a><a class="btn ghost" href="#/disque/${rec.id}">Voir la fiche</a></div>
      </div>`;
  }

  async function viewManual() {
    let status = 'owned';
    const draw = () => {
      view.innerHTML = `
        ${back('#/scan')}
        <div class="head"><h1>Ajout manuel</h1></div>
        <p class="small">Pour un disque introuvable sur Discogs. Il n'aura pas de cote automatique.</p>
        <div class="seg"><button data-s="owned" class="${status === 'owned' ? 'on' : ''}">Je l'ai</button><button data-s="wish" class="${status === 'wish' ? 'on' : ''}">Envie</button></div>
        <form class="form" id="mForm">
          <div class="field"><label for="m-artist">Artiste</label><input id="m-artist" required autocomplete="off"></div>
          <div class="field"><label for="m-title">Titre</label><input id="m-title" required autocomplete="off"></div>
          <div class="two"><div class="field"><label for="m-year">Année</label><input id="m-year" inputmode="numeric"></div>
          <div class="field"><label for="m-label">Label</label><input id="m-label" autocomplete="off"></div></div>
          ${status === 'owned' ? ownedFields() : wishFields()}
          <div class="field"><label for="f-notes">Notes</label><textarea id="f-notes"></textarea></div>
          <button class="btn green">Ajouter</button><div class="error" id="err"></div>
        </form>`;
      view.querySelectorAll('.seg button[data-s]').forEach((b) => { b.onclick = () => { status = b.dataset.s; draw(); }; });
      const form = view.querySelector('#mForm');
      bindPrio(form);
      form.onsubmit = async (e) => {
        e.preventDefault();
        try {
          const year = parseInt(form.querySelector('#m-year').value, 10);
          const rec = await api('/api/records/manual', {
            method: 'POST',
            body: { artist: form.querySelector('#m-artist').value, title: form.querySelector('#m-title').value, year: Number.isNaN(year) ? null : year, label: form.querySelector('#m-label').value || null, ...readFields(form, status) },
          });
          state.lastAdded = rec;
          await loadRecords(true);
          location.hash = `#/ajoute/${rec.id}`;
        } catch (err) { form.querySelector('#err').textContent = err.message; }
      };
    };
    draw();
  }

  // --- vue : fiche d'un disque ---------------------------------------------
  function sparkline(points) {
    const vals = points.map((p) => p.value).filter((v) => v != null);
    if (vals.length < 2) return '';
    const min = Math.min(...vals), max = Math.max(...vals), span = max - min || 1;
    const pts = vals.map((v, i) => `${(i / (vals.length - 1)) * 300},${56 - ((v - min) / span) * 48}`).join(' ');
    return `<svg viewBox="0 0 300 60" preserveAspectRatio="none" style="width:100%;height:60px;margin-top:10px" aria-label="Évolution de la cote"><polyline fill="none" stroke="#1fae5c" stroke-width="2.5" vector-effect="non-scaling-stroke" points="${pts}"/></svg>`;
  }

  async function viewRecord(id) {
    const r = await api(`/api/records/${id}`);
    const owned = r.status === 'owned';
    const sugg = r.price_suggestions || {};
    const gain = owned && r.cote_value != null && r.purchase_price != null ? r.cote_value - r.purchase_price : null;
    view.innerHTML = `
      <div class="head" style="margin-bottom:4px">${back(owned ? '#/' : '#/envies', owned ? 'Collection' : 'Envies')}
        <a class="icon-btn" href="#/disque/${r.id}/modifier" aria-label="Modifier">${icon.edit}</a></div>
      <div class="detail"><div class="detail-side">
      <div class="hero-cover">${coverHtml(r)}</div>
      </div><div class="detail-main">
      <div class="title-block"><h1>${esc(r.title)}</h1><div class="a">${esc(r.artist)}</div></div>
      <div class="chips">${[r.country, r.year, r.label, r.catno, r.format].filter(Boolean).map((c) => `<span class="chip">${esc(c)}</span>`).join('')}</div>
      ${owned ? `
        <h2>Mon exemplaire</h2>
        <div class="rows">
          <div class="row"><span>Payé</span><b>${money(r.purchase_price)}</b></div>
          <div class="row"><span>Disque / pochette</span><b>${esc(r.media_condition || '—')} / ${esc(r.sleeve_condition || '—')}</b></div>
          ${r.purchase_place || r.purchase_date ? `<div class="row"><span>Acheté</span><b>${esc([r.purchase_place, fmtDate(r.purchase_date)].filter(Boolean).join(', '))}</b></div>` : ''}
          ${gain != null ? `<div class="row"><span>Plus-value</span><b class="${gain >= 0 ? 'up' : 'down'}">${gain >= 0 ? '+' : '−'}${money(Math.abs(gain))}</b></div>` : ''}
        </div>`
        : `
        <h2>Mon envie</h2>
        <div class="rows">
          <div class="row"><span>Priorité</span><b class="prio">${'●'.repeat(r.wish_priority || 1)}${'○'.repeat(3 - (r.wish_priority || 1))}</b></div>
          <div class="row"><span>Prix maximum</span><b>${money(r.wish_max_price)}</b></div>
        </div>
        <a class="btn green" href="#/disque/${r.id}/achat">Je l'ai acheté</a>`}
      ${r.notes ? `<p class="small" style="margin-top:12px;white-space:pre-wrap">${esc(r.notes)}</p>` : ''}
      ${r.discogs_release_id ? `
        <h2>Cote</h2>
        <div class="rows">
          <div class="row"><span>${owned ? `Cote pour l'état ${esc(r.media_condition || 'VG+')}` : 'Cote VG+'}</span><b>${money(owned ? r.cote_value : (sugg['VG+'] ?? r.cote_value))}</b></div>
          <div class="row"><span>Plus bas en vente</span><b>${money(r.cote_lowest)}${r.cote_for_sale != null ? ` <span class="mute">(${r.cote_for_sale})</span>` : ''}</b></div>
        </div>
        ${Object.keys(sugg).length ? `<div class="grades">${GRADES.filter((g) => sugg[g] != null).slice(0, 8).map((g) => `<div class="grade${g === r.media_condition ? ' on' : ''}"><span>${g}</span><b>${money(sugg[g])}</b></div>`).join('')}</div>`
          : '<p class="small">Pas de prix par état : remplis tes paramètres vendeur sur Discogs pour les obtenir.</p>'}
        ${sparkline(r.price_history || [])}
        <div class="small" style="margin-top:8px">${r.cote_updated_at ? `Mise à jour le ${fmtDate(r.cote_updated_at)}` : 'Jamais mise à jour'}</div>
        <div class="btns"><button class="btn ghost" id="refresh">Actualiser la cote</button><a class="btn ghost" href="https://www.discogs.com/release/${Number(r.discogs_release_id)}" rel="noopener" target="_blank">Voir sur Discogs</a></div>` : ''}
      <button class="btn danger" id="del" style="margin-top:28px">Supprimer</button>
      <div id="confirm"></div></div></div>`;
    const refresh = view.querySelector('#refresh');
    if (refresh) refresh.onclick = async () => {
      refresh.disabled = true; refresh.textContent = 'Actualisation…';
      try { await api(`/api/records/${r.id}/refresh`, { method: 'POST' }); await loadRecords(true); router(); } catch (err) { toast(err.message); refresh.disabled = false; refresh.textContent = 'Actualiser la cote'; }
    };
    view.querySelector('#del').onclick = () => {
      view.querySelector('#confirm').innerHTML = `<div class="confirm"><b>Supprimer « ${esc(r.title)} » ?</b><div class="small">Cette action est définitive.</div>
        <div class="btns"><button class="btn ghost" id="no">Annuler</button><button class="btn" style="background:var(--red);color:#fff" id="yes">Supprimer</button></div></div>`;
      view.querySelector('#no').onclick = () => { view.querySelector('#confirm').innerHTML = ''; };
      view.querySelector('#yes').onclick = async () => {
        await api(`/api/records/${r.id}`, { method: 'DELETE' });
        await loadRecords(true);
        toast('Disque supprimé');
        location.hash = owned ? '#/' : '#/envies';
      };
    };
  }

  async function viewEdit(id, mode) {
    const r = await api(`/api/records/${id}`);
    const status = mode === 'achat' ? 'owned' : r.status;
    view.innerHTML = `
      ${back(`#/disque/${r.id}`, r.title)}
      <div class="head"><h1>${mode === 'achat' ? 'Je l\'ai acheté' : 'Modifier'}</h1></div>
      <form class="form" id="eForm">
        ${mode === 'achat' ? '' : `
        <div class="field"><label for="e-artist">Artiste</label><input id="e-artist" value="${esc(r.artist)}"></div>
        <div class="field"><label for="e-title">Titre</label><input id="e-title" value="${esc(r.title)}"></div>`}
        ${status === 'owned' ? `<div class="cote-live" id="cote"></div>${ownedFields(r)}` : wishFields(r)}
        <div class="field"><label for="f-notes">Notes</label><textarea id="f-notes">${esc(r.notes || '')}</textarea></div>
        <button class="btn green">${mode === 'achat' ? 'Ranger dans ma collection' : 'Enregistrer'}</button>
        <div class="error" id="err"></div>
      </form>`;
    const form = view.querySelector('#eForm');
    bindPrio(form);
    coteLive(form, { suggestions: r.price_suggestions || {}, lowest: r.cote_lowest, for_sale: r.cote_for_sale });
    form.onsubmit = async (e) => {
      e.preventDefault();
      const body = readFields(form, status);
      if (mode !== 'achat') { body.artist = form.querySelector('#e-artist').value.trim() || r.artist; body.title = form.querySelector('#e-title').value.trim() || r.title; }
      try {
        const rec = await api(`/api/records/${r.id}`, { method: 'PATCH', body });
        await loadRecords(true);
        if (mode === 'achat') { state.lastAdded = rec; location.hash = `#/ajoute/${rec.id}`; } else { location.hash = `#/disque/${rec.id}`; }
      } catch (err) { form.querySelector('#err').textContent = err.message; }
    };
  }

  // --- vue : bilan -------------------------------------------------------
  async function viewBilan() {
    let s;
    try { s = await api('/api/stats'); } catch (err) {
      if (err instanceof ApiError) throw err;
      const recs = await loadRecords();
      const owned = recs.filter((r) => r.status === 'owned');
      const sum = (k) => owned.reduce((a, r) => a + (r[k] || 0), 0);
      s = { owned: owned.length, wish: recs.length - owned.length, paid: sum('purchase_price'), value: sum('cote_value'), gain: null, priced: 0, top: [] };
    }
    view.innerHTML = `
      <div class="head"><h1>Bilan</h1><a class="icon-btn" href="#/reglages" aria-label="Réglages">${icon.gear}</a></div>
      <div class="kpis">
        <div class="kpi"><span>Disques</span><b>${s.owned}</b></div>
        <div class="kpi"><span>Envies</span><b>${s.wish}</b></div>
        <div class="kpi wide"><span>Valeur selon la cote</span><b>${money(s.value)}</b></div>
        <div class="kpi"><span>Payé${s.priced && s.priced < s.owned ? ` (${s.priced} prix)` : ''}</span><b>${money(s.paid)}</b></div>
        <div class="kpi"><span>Plus-value</span><b class="${(s.gain || 0) >= 0 ? 'up' : 'down'}">${s.gain == null ? '—' : `${s.gain >= 0 ? '+' : '−'}${money(Math.abs(s.gain))}`}</b></div>
      </div>
      ${s.top && s.top.length ? `<h2>Les plus cotés</h2><div class="list">${s.top.map((r) => `
        <a class="item" href="#/disque/${r.id}">${coverHtml(r)}<div><div class="t">${esc(r.title)}</div><div class="a">${esc(r.artist)}</div></div><div class="r"><b>${money(r.cote_value)}</b></div></a>`).join('')}</div>` : ''}
      <p class="small" style="margin-top:16px">${s.last_refresh ? `Cotes mises à jour le ${fmtDate(s.last_refresh)}. ` : ''}Mise à jour automatique chaque nuit.</p>
      <button class="btn ghost" id="refreshAll">Mettre à jour toutes les cotes</button>`;
    view.querySelector('#refreshAll').onclick = async (e) => {
      e.target.disabled = true;
      try { await api('/api/refresh-all', { method: 'POST' }); toast('Mise à jour lancée (environ 2 s par disque)'); } catch (err) { toast(err.message); e.target.disabled = false; }
    };
  }

  // --- vue : réglages ----------------------------------------------------
  async function viewSettings() {
    const [keys, imp] = await Promise.all([api('/api/auth/passkeys'), api('/api/import')]);
    const canPasskey = !!window.PublicKeyCredential && window.isSecureContext;
    view.innerHTML = `
      ${back('#/bilan', 'Bilan')}
      <div class="head"><h1>Réglages</h1></div>
      <h2>Connexion</h2>
      <div class="list">${keys.map((k) => `
        <div class="item" style="grid-template-columns:minmax(0,1fr) auto;cursor:default"><div><div class="t">${esc(k.name)}</div>
        <div class="a">Ajoutée le ${fmtDate(k.created_at)}${k.last_used ? ` · utilisée le ${fmtDate(k.last_used)}` : ''}</div></div>
        <button class="link" data-del="${esc(k.credential_id)}">Retirer</button></div>`).join('') || '<p class="small">Aucune passkey : tu te connectes avec le mot de passe.</p>'}</div>
      ${canPasskey ? '<button class="btn green" id="addKey">Ajouter une passkey sur cet appareil</button>' : '<p class="small">Les passkeys demandent une connexion HTTPS.</p>'}
      <h2>Importer depuis Discogs</h2>
      ${state.me.discogs ? `<p class="small">Récupère ta collection et ta wantlist Discogs. Les disques déjà présents sont ignorés.</p>
        <div class="btns"><button class="btn ghost" data-imp="collection">Collection</button><button class="btn ghost" data-imp="wantlist">Wantlist</button></div>
        <div id="impState" class="small" style="margin-top:10px"></div>` : '<p class="small">Ajoute ton token Discogs (DISCOGS_TOKEN) dans le fichier .env du NAS pour activer la recherche et l\'import.</p>'}
      <h2>Sauvegarde</h2>
      <p class="small">Toute ta collection et tes envies dans un fichier CSV (ouvrable dans Excel ou Numbers).</p>
      <a class="btn ghost" href="/api/export.csv" download style="max-width:520px">Exporter en CSV</a>
      <h2>Session</h2>
      <button class="btn danger" id="logout">Se déconnecter</button>
      <p class="small" style="margin-top:20px">Sillon · données stockées sur ton NAS</p>`;

    view.querySelectorAll('[data-del]').forEach((b) => {
      b.onclick = async () => { await api(`/api/auth/passkeys/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' }); state.me.passkeys -= 1; router(); };
    });
    const add = view.querySelector('#addKey');
    if (add) add.onclick = async () => {
      try {
        await registerPasskey();
        state.me.passkeys += 1;
        toast('Passkey ajoutée');
        router();
      } catch (err) { toast(err.name === 'NotAllowedError' ? 'Ajout annulé' : (err.message || 'Échec')); }
    };
    const showImport = (st) => {
      const box = view.querySelector('#impState');
      if (!box) return;
      if (st.running) box.textContent = `Import ${st.kind === 'collection' ? 'de la collection' : 'de la wantlist'} : ${st.done}${st.total ? ` / ${st.total}` : ''}…`;
      else if (st.error) box.textContent = `Import interrompu : ${st.error}`;
      else if (st.kind) box.textContent = `Import terminé : ${plural(st.added, 'disque ajouté', 'disques ajoutés')}, ${st.skipped} déjà présents.`;
    };
    const poll = () => {
      if (state.importTimer) return;
      state.importTimer = setInterval(async () => {
        const st = await api('/api/import');
        showImport(st);
        if (!st.running) { clearInterval(state.importTimer); state.importTimer = null; await loadRecords(true); }
      }, 1500);
    };
    showImport(imp);
    if (imp.running) poll();
    view.querySelectorAll('[data-imp]').forEach((b) => {
      b.onclick = async () => {
        try { showImport(await api('/api/import', { method: 'POST', body: { kind: b.dataset.imp } })); poll(); } catch (err) { toast(err.message); }
      };
    });
    view.querySelector('#logout').onclick = async () => {
      await api('/api/auth/logout', { method: 'POST' });
      state.me.authenticated = false;
      state.records = null;
      try { localStorage.removeItem(CACHE_KEY); } catch { /* rien */ }
      renderLogin();
    };
  }

  // --- passkeys (WebAuthn) ------------------------------------------------
  const b64uToBuf = (s) => {
    const pad = '='.repeat((4 - (s.length % 4)) % 4);
    const bin = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'));
    return Uint8Array.from(bin, (c) => c.charCodeAt(0)).buffer;
  };
  const bufToB64u = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

  async function registerPasskey() {
    const { challenge_id, options: o } = await api('/api/auth/passkey/register/options', { method: 'POST' });
    const publicKey = {
      ...o,
      challenge: b64uToBuf(o.challenge),
      user: { ...o.user, id: b64uToBuf(o.user.id) },
      excludeCredentials: (o.excludeCredentials || []).map((c) => ({ ...c, id: b64uToBuf(c.id) })),
    };
    const cred = await navigator.credentials.create({ publicKey });
    const r = cred.response;
    const credential = {
      id: cred.id, rawId: bufToB64u(cred.rawId), type: cred.type,
      response: {
        clientDataJSON: bufToB64u(r.clientDataJSON), attestationObject: bufToB64u(r.attestationObject),
        transports: r.getTransports ? r.getTransports() : [],
      },
      clientExtensionResults: cred.getClientExtensionResults ? cred.getClientExtensionResults() : {},
      authenticatorAttachment: cred.authenticatorAttachment || undefined,
    };
    const ua = navigator.userAgent;
    const name = /iPhone/.test(ua) ? 'iPhone' : /iPad/.test(ua) ? 'iPad' : /Android/.test(ua) ? 'Android' : /Mac/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'PC Windows' : 'Appareil';
    await api('/api/auth/passkey/register/verify', { method: 'POST', body: { challenge_id, credential, name } });
  }

  async function loginPasskey() {
    const { challenge_id, options: o } = await api('/api/auth/passkey/login/options', { method: 'POST' });
    const publicKey = { ...o, challenge: b64uToBuf(o.challenge), allowCredentials: (o.allowCredentials || []).map((c) => ({ ...c, id: b64uToBuf(c.id) })) };
    const cred = await navigator.credentials.get({ publicKey });
    const r = cred.response;
    const credential = {
      id: cred.id, rawId: bufToB64u(cred.rawId), type: cred.type,
      response: {
        clientDataJSON: bufToB64u(r.clientDataJSON), authenticatorData: bufToB64u(r.authenticatorData),
        signature: bufToB64u(r.signature), userHandle: r.userHandle ? bufToB64u(r.userHandle) : null,
      },
      clientExtensionResults: cred.getClientExtensionResults ? cred.getClientExtensionResults() : {},
    };
    await api('/api/auth/passkey/login/verify', { method: 'POST', body: { challenge_id, credential } });
  }

  // --- connexion -----------------------------------------------------------
  function renderLogin() {
    if (state.stopCamera) { state.stopCamera(); state.stopCamera = null; }
    nav.hidden = true;
    view.classList.add('bare');
    const me = state.me || {};
    const canPasskey = !!window.PublicKeyCredential && window.isSecureContext && me.passkeys > 0;
    view.innerHTML = `
      <div class="login">
        <div class="logo" aria-hidden="true"></div>
        <h1>Sillon</h1>
        <p class="mute" style="margin:0 0 18px">Ta collection de vinyles</p>
        ${canPasskey ? '<button class="btn green" id="pk">Se connecter avec Face ID / empreinte</button>' : ''}
        ${me.password_enabled ? `
          ${canPasskey ? '<p class="small" style="text-align:center;margin:14px 0 0">ou</p>' : ''}
          <form id="pw" class="form" style="margin-top:6px">
            <div class="field"><label for="password">Mot de passe</label><input id="password" type="password" autocomplete="current-password" required></div>
            <button class="btn${canPasskey ? ' ghost' : ' green'}">Se connecter</button>
          </form>` : (canPasskey ? '' : '<p class="error">Aucune méthode de connexion : définis SILLON_PASSWORD dans le fichier .env du NAS.</p>')}
        <div class="error" id="err"></div>
      </div>`;
    const err = view.querySelector('#err');
    const done = async () => {
      state.me = await api('/api/auth/me');
      if (!location.hash || location.hash === '#/login') location.hash = '#/';
      router();
    };
    const pk = view.querySelector('#pk');
    if (pk) pk.onclick = async () => {
      err.textContent = '';
      try { await loginPasskey(); await done(); } catch (e) { err.textContent = e.name === 'NotAllowedError' ? 'Connexion annulée.' : (e.message || 'Échec de la connexion'); }
    };
    const pw = view.querySelector('#pw');
    if (pw) pw.onsubmit = async (e) => {
      e.preventDefault();
      err.textContent = '';
      try {
        await api('/api/auth/login', { method: 'POST', body: { password: pw.querySelector('#password').value } });
        await done();
      } catch (e2) { err.textContent = e2.message; }
    };
  }

  // --- démarrage ---------------------------------------------------------
  async function boot() {
    try {
      state.me = await api('/api/auth/me');
    } catch {
      // Hors-ligne : on affiche la collection en cache si on en a une
      const cached = store.get(CACHE_KEY);
      if (cached) {
        state.me = { authenticated: true, passkeys: 1, currency: 'EUR', offline: true };
        state.records = cached;
        offlineBar.hidden = false;
      } else {
        view.innerHTML = '<div class="empty"><p>Serveur injoignable.</p><p class="small">Vérifie ta connexion puis recharge la page.</p></div>';
        return;
      }
    }
    window.addEventListener('hashchange', router);
    document.addEventListener('keydown', (e) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement && document.activeElement.tagName);
      if (e.key === '/' && !typing) {
        const field = document.querySelector('#q, #tq');
        if (field) { e.preventDefault(); field.focus(); }
      }
    });
    router();
  }

  if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* facultatif */ });
  }
  boot();
})();
