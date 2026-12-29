// EVE Capital Contract Tool — Frontend SPA

const SHIP_CLASS_ORDER = ['Dread', 'Carrier', 'FAX', 'JF'];
const SHIP_CLASS_LABELS = {
  Dread: 'Dreadnoughts',
  Carrier: 'Carriers',
  FAX: 'Force Auxiliaries (FAX)',
  JF: 'Jump Freighters (JF)',
};
const CATEGORY_ORDER = ['T1', 'Navy', 'Lancer', 'Pirate'];
const CATEGORY_RANK = { T1: 1, Navy: 2, Lancer: 3, Pirate: 4 };

const state = {
  route: 'contracts',
  hullDetailId: null,
  status: null,
  settings: null,
  dreads: [],
  contracts: [],
  hulls: [],
  ignoredSystems: [],
  avoidSelectedSystem: null,
  hullFilter: { classes: new Set(), categories: new Set(), factions: new Set(), search: '' },
  expandedContractIds: new Set(),
  expandedSampleIds: new Set(),
  sort: { key: 'jumps', dir: 'asc' },
  hullSort: { key: 'name', dir: 'asc' },
  acTimer: null,
  avoidAcTimer: null,
  statusPollTimer: null,
};

// ---------------- Formatters ----------------
function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function fmtIskCompact(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  const sign = val < 0 ? '-' : '';
  const abs = Math.abs(val);
  if (abs >= 1e9) return `${sign}${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}${(abs / 1e6).toFixed(1)}M`;
  if (abs >= 1e3) return `${sign}${(abs / 1e3).toFixed(0)}k`;
  return `${sign}${abs.toFixed(0)}`;
}

function fmtIskSigned(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  const sign = val > 0 ? '+' : val < 0 ? '-' : '';
  const abs = Math.abs(val);
  if (abs >= 1e9) return `${sign}${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}${(abs / 1e6).toFixed(1)}M`;
  if (abs >= 1e3) return `${sign}${(abs / 1e3).toFixed(0)}k`;
  return `${sign}${abs.toFixed(0)}`;
}

function fmtIskExact(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return `${Math.round(val).toLocaleString('en-US')} ISK`;
}

function fmtInt(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return Math.round(val).toLocaleString('en-US');
}

function fmtFuelRoundUpK(units) {
  if (units === null || units === undefined || Number.isNaN(units)) return '—';
  if (units <= 0) return '0';
  return `${Math.ceil(units / 1000)}k`;
}

function fmtPrice(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  if (val >= 1e9) return `${(Math.ceil(val / 1e8) / 10).toFixed(1)}B`;
  if (val >= 1e6) return `${Math.ceil(val / 1e6)}M`;
  return fmtIskCompact(val);
}

function fmtLy(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return Number(val.toFixed(1)).toString();
}

function fmtDelta50MUnsigned(val) {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  const floored = Math.floor(Math.abs(val) / 50e6) * 50e6;
  if (floored === 0) return '0M';
  if (floored >= 1e9) {
    const b = floored / 1e9;
    const str = (Math.round(b * 100) % 10 === 0) ? b.toFixed(1) : b.toFixed(2);
    return `${str}B`;
  }
  return `${Math.round(floored / 1e6)}M`;
}

function fmtPctFloorUnsigned(pct) {
  if (pct === null || pct === undefined || Number.isNaN(pct)) return '—';
  return `${Math.floor(Math.abs(pct))}%`;
}

function isoIconHtml(typeId, name, large = false) {
  if (!typeId || typeId <= 0) return '';
  const cls = large ? 'iso-icon-lg' : 'iso-icon';
  return `<img class="${cls}" src="/api/eve-icon/${typeId}" alt="${esc(name || 'Isotopes')}" title="${esc(name || 'Isotopes')}" />`;
}

function dotlanSystemUrl(name) {
  if (!name || name === 'Unknown') return null;
  return `https://evemaps.dotlan.net/system/${encodeURIComponent(name.replace(/ /g, '_'))}`;
}

const COPY_SVG_SM = '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>';
const CHECK_SVG_SM = '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>';
const COPY_SVG_BTN = '<svg class="btn-svg-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg>';

function copyIconBtnHtml(text, label) {
  if (!text || text === 'Unknown') return '';
  return `<button type="button" class="inline-copy-btn" data-copy-text="${esc(text)}" title="Copy ${esc(label)}: ${esc(text)}" aria-label="Copy ${esc(label)}" onclick="event.stopPropagation()">${COPY_SVG_SM}</button>`;
}

function dotlanSysIconHtml(name, fallbackUrl = null) {
  if (!name || name === 'Unknown') return '';
  const url = fallbackUrl || dotlanSystemUrl(name);
  return url
    ? `<a class="sys-dotlan-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="Open ${esc(name)} on DOTLAN" onclick="event.stopPropagation()"><img src="/static/dotlan-icon.png" alt="DOTLAN" /></a>`
    : '';
}

function systemSecDotlanHtml(name, sec, fallbackUrl = null) {
  if (!name || name === 'Unknown') return `<span>Unknown</span>${secBadge(sec)}`;
  return `<span class="cell-main">${esc(name)}</span>${secBadge(sec)}${dotlanSysIconHtml(name, fallbackUrl)}`;
}

function houseIconHtml(hasStation) {
  if (!hasStation) return '';
  return `<span class="house-icon" title="NPC Station System" aria-label="NPC Station System"><svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor"><path d="M12 3 2 12h3v9h6v-6h2v6h6v-9h3L12 3Z"/></svg></span>`;
}

function trendIconHtml(dir, pct, histAvg) {
  if (!dir || dir === 'flat' || pct === null || pct === undefined) return '';
  const absPct = Math.abs(Math.round(pct));
  const tip = dir === 'up'
    ? `Up ${absPct}% vs 30d avg (${fmtPrice(histAvg)})`
    : `Down ${absPct}% vs 30d avg (${fmtPrice(histAvg)})`;
  if (dir === 'up') {
    return `<span class="trend-icon trend-up" title="${esc(tip)}"><svg width="11" height="11" viewBox="0 0 12 12" fill="currentColor"><path d="M6 1.5 11 9.5H1L6 1.5Z"/></svg></span>`;
  }
  return `<span class="trend-icon trend-down" title="${esc(tip)}"><svg width="11" height="11" viewBox="0 0 12 12" fill="currentColor"><path d="M6 10.5 1 2.5h10L6 10.5Z"/></svg></span>`;
}

function matchesHullDimensions(hull, classesSet, catsSet, factionsSet) {
  if (classesSet.size > 0 && !classesSet.has(hull.ship_class || 'Dread')) return false;
  if (catsSet.size > 0 && !catsSet.has(hull.category)) return false;
  if (factionsSet.size > 0 && !factionsSet.has(hull.faction)) return false;
  return true;
}

function calcMaxRangeLy(baseRange, jdc) {
  return baseRange * (1.0 + 0.2 * jdc);
}

function hasTextSelection() {
  const sel = window.getSelection ? window.getSelection() : null;
  return !!(sel && sel.toString().length > 0);
}

function fmtAge(seconds) {
  if (seconds === null || seconds === undefined) return 'No snapshot';
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  return `${h}h ${m}m ago`;
}

function fmtExpires(isoStr) {
  if (!isoStr) return '—';
  const diff = Math.floor((new Date(isoStr).getTime() - Date.now()) / 1000);
  if (diff <= 0) return 'Expired';
  const d = Math.floor(diff / 86400);
  const h = Math.floor((diff % 86400) / 3600);
  if (d > 0) return `${d}d ${h}h`;
  const m = Math.floor((diff % 3600) / 60);
  return `${h}h ${m}m`;
}

function secClass(sec) {
  if (sec === null || sec === undefined) return 'sec-null';
  if (sec >= 0.5) return 'sec-high';
  if (sec >= 0.4) return 'sec-low-4';
  if (sec >= 0.3) return 'sec-low-3';
  if (sec >= 0.2) return 'sec-low-2';
  if (sec >= 0.1) return 'sec-low-1';
  return 'sec-null';
}

function secBadge(sec) {
  if (sec === null || sec === undefined) return '';
  return `<span class="sec ${secClass(sec)}">${sec.toFixed(1)}</span>`;
}

function deltaClass(pct) {
  if (pct === null || pct === undefined || Number.isNaN(pct)) return 'delta-neutral';
  if (pct <= -1) return 'delta-good';
  if (pct >= 1) return 'delta-bad';
  return 'delta-neutral';
}

// ---------------- Banners ----------------
function showError(msg) {
  const el = document.getElementById('banner-error');
  el.textContent = msg;
  el.classList.remove('hidden');
}
function clearError() {
  document.getElementById('banner-error').classList.add('hidden');
}
function showInfo(msg) {
  const el = document.getElementById('banner-info');
  el.textContent = msg;
  el.classList.remove('hidden');
}
function clearInfo() {
  document.getElementById('banner-info').classList.add('hidden');
}

// ---------------- API Helpers ----------------
async function apiGet(path) {
  const res = await fetch(path);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try { const j = await res.json(); if (j.detail) detail = j.detail; } catch {}
    throw new Error(detail);
  }
  return res.json();
}

async function apiJson(path, method, body) {
  const res = await fetch(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try { const j = await res.json(); if (j.detail) detail = j.detail; } catch {}
    throw new Error(detail);
  }
  return res.json();
}

// ---------------- Status & Updates ----------------
function renderStatus() {
  const s = state.status;
  if (!s) return;
  const pillSnap = document.getElementById('pill-snapshot');
  if (s.snapshot_scrape_end) {
    pillSnap.textContent = `Snapshot: ${fmtAge(s.snapshot_age_seconds)} (${s.snapshot_dread_contracts} capitals)`;
    pillSnap.title = `Click to check for a newer EVE Ref snapshot\nEVE Ref scrape end: ${s.snapshot_scrape_end}\nTotal public contracts: ${fmtInt(s.snapshot_total_public)}`;
    pillSnap.style.cursor = 'pointer';
    const isStale = !!s.is_stale || !!s.update_available || (s.snapshot_age_seconds !== null && s.snapshot_age_seconds > 2400);
    pillSnap.className = isStale ? 'pill pill-stale' : 'pill pill-muted';
  } else {
    pillSnap.textContent = 'No snapshot yet — click Sync';
    pillSnap.className = 'pill pill-stale';
  }

  const pillInc = document.getElementById('pill-incursions');
  pillInc.textContent = `Incursions: ${s.incursion_systems} sys`;

  const avoidBadge = document.getElementById('nav-avoid-count');
  if (avoidBadge) {
    const cnt = s.avoid_total_count !== undefined ? s.avoid_total_count : (s.ignored_systems_count || 0);
    avoidBadge.textContent = String(cnt);
    avoidBadge.classList.toggle('hidden', cnt === 0);
  }

  const pillUpd = document.getElementById('pill-update');
  if (s.update_available) {
    pillUpd.textContent = 'Update available';
    pillUpd.className = 'pill pill-update';
    pillUpd.title = 'A newer EVE Ref public contracts snapshot is available — click to sync';
    pillUpd.style.cursor = 'pointer';
  } else if (s.remote_empty) {
    pillUpd.textContent = 'EVE Ref outage (empty)';
    pillUpd.className = 'pill pill-warn';
    pillUpd.title = 'Latest EVE Ref contracts archive is empty (< 10 KB), likely due to EVE/ESI downtime. Keeping cached snapshot — click to re-check.';
    pillUpd.style.cursor = 'pointer';
  } else {
    pillUpd.className = 'pill pill-update hidden';
  }

  const btn = document.getElementById('btn-refresh');
  const spinner = document.getElementById('refresh-spinner');
  const syncIcon = document.getElementById('sync-icon');
  const label = document.getElementById('refresh-label');
  if (s.refresh_state && s.refresh_state.running) {
    btn.disabled = true;
    spinner.classList.remove('hidden');
    if (syncIcon) syncIcon.classList.add('hidden');
    const stageMap = {
      starting: 'Starting...',
      downloading_sde: 'Downloading SDE...',
      building_graph: 'Building graph...',
      fetching_contracts: 'Fetching contracts...',
      fetching_structures: 'Resolving structures...',
      fetching_incursions: 'Fetching incursions...',
      fetching_sov: 'Fetching sov...',
      pricing_janice: 'Pricing Janice...',
      calculating_valuations: 'Calculating...',
    };
    label.textContent = stageMap[s.refresh_state.stage] || 'Syncing...';
  } else {
    btn.disabled = false;
    spinner.classList.add('hidden');
    if (syncIcon) syncIcon.classList.remove('hidden');
    label.textContent = 'Sync';
  }
}

async function loadStatus() {
  state.status = await apiGet('/api/status');
  renderStatus();
}

async function checkForUpdate() {
  try {
    const res = await apiGet('/api/check-update');
    if (state.status) {
      state.status.update_available = !!res.update_available;
      state.status.remote_empty = !!res.remote_empty;
      renderStatus();
    }
  } catch {}
}

async function triggerRefresh(force = false) {
  clearError();
  clearInfo();
  const btn = document.getElementById('btn-refresh');
  const adminSyncBtn = document.getElementById('btn-admin-sync');
  const adminForceBtn = document.getElementById('btn-admin-force-sync');
  const spinner = document.getElementById('refresh-spinner');
  const syncIcon = document.getElementById('sync-icon');
  const label = document.getElementById('refresh-label');
  btn.disabled = true;
  if (adminSyncBtn) adminSyncBtn.disabled = true;
  if (adminForceBtn) adminForceBtn.disabled = true;
  spinner.classList.remove('hidden');
  if (syncIcon) syncIcon.classList.add('hidden');
  label.textContent = force ? 'Force syncing...' : 'Syncing...';

  // Poll status while sync executes
  state.statusPollTimer = setInterval(async () => {
    try { await loadStatus(); } catch {}
  }, 1200);

  try {
    const res = await apiJson(`/api/refresh${force ? '?force=true' : ''}`, 'POST', {});
    const cSummary = res.contracts_skipped
      ? `${res.dread_contracts} contracts (unchanged)`
      : `${res.dread_contracts} contracts (+${res.contracts_added || 0} / ~${res.contracts_updated || 0} / -${res.contracts_removed || 0})`;
    const skippedFeeds = [];
    if (res.structures_skipped) skippedFeeds.push('structures');
    if (res.incursions_skipped) skippedFeeds.push('incursions');
    if (res.sov_skipped) skippedFeeds.push('sov');
    const skipNote = skippedFeeds.length > 0 ? ` · Skipped unchanged: ${skippedFeeds.join(', ')}` : '';
    const jFetched = res.janice_fetched ?? res.janice_items_priced ?? 0;
    const jCached = res.janice_cached ?? 0;
    const warnNote = (res.warnings && res.warnings.length > 0) ? ` · Warnings: ${res.warnings.join('; ')}` : '';
    showInfo(`${force ? 'Force synced' : 'Synced'}: ${cSummary} · Janice: ${jFetched} fetched, ${jCached} cached${skipNote}${warnNote}`);
    await Promise.all([loadStatus(), loadDreads(), loadContracts()]);
    if (state.route === 'hulls') await loadHulls();
    if (state.route === 'hull-detail' && state.hullDetailId) await loadHullDetail(state.hullDetailId);
    if (state.route === 'admin') await loadAdmin();
  } catch (err) {
    showError(`Sync failed: ${err.message}`);
  } finally {
    if (state.statusPollTimer) { clearInterval(state.statusPollTimer); state.statusPollTimer = null; }
    if (adminSyncBtn) adminSyncBtn.disabled = false;
    if (adminForceBtn) adminForceBtn.disabled = false;
    await loadStatus();
    if (state.route === 'admin') await loadAdminLogs();
  }
}

// ---------------- Settings Persistence ----------------
async function loadSettings() {
  state.settings = await apiGet('/api/settings');
  applySettingsToControls();
}

function applySettingsToControls() {
  const s = state.settings;
  if (!s) return;
  document.getElementById('sel-jdc').value = String(s.jdc ?? 5);
  document.getElementById('sel-jfc').value = String(s.jfc ?? 5);
  document.getElementById('sel-jf').value = String(s.jf ?? 4);
  document.getElementById('chk-prefer-stations').checked = !!s.prefer_stations;
  document.getElementById('chk-avoid-incursions').checked = !!s.avoid_incursions;
  document.getElementById('chk-npc-only').checked = !!s.npc_only;
  const maxJumpsEl = document.getElementById('input-max-jumps');
  maxJumpsEl.value = s.max_jumps ?? '';
  const clearMaxJumpsBtn = document.getElementById('btn-clear-max-jumps');
  if (clearMaxJumpsBtn) clearMaxJumpsBtn.classList.toggle('hidden', maxJumpsEl.value === '');
  document.getElementById('input-max-price').value = s.max_price_b ?? '';
  document.getElementById('input-search').value = s.search ?? '';

  const targetInput = document.getElementById('target-input');
  const targetMeta = document.getElementById('target-selected-meta');
  if (s.target_system) {
    targetInput.value = s.target_system.name;
    const incWarn = s.target_system.incursion ? ' <span class="badge badge-danger">INCURSION</span>' : '';
    const ignWarn = s.target_system.ignored ? ' <span class="badge badge-danger">IGNORED</span>' : '';
    const warnBadge = s.target_system.warned ? ` <span class="badge badge-warn" title="${esc(s.target_system.warn_note || 'Warned system')}">WARN</span>` : '';
    const staIcon = houseIconHtml(s.target_system.has_npc_station);
    targetMeta.innerHTML = `${secBadge(s.target_system.sec_display)}${staIcon} ${esc(s.target_system.region_name)}${incWarn}${ignWarn}${warnBadge}`;
  } else {
    targetInput.value = '';
    targetMeta.innerHTML = '';
  }
  updateDreadFilterCount();
}

async function updateSettings(patch, refetchContracts = false) {
  try {
    state.settings = await apiJson('/api/settings', 'PUT', patch);
    applySettingsToControls();
    if (refetchContracts) {
      await loadContracts();
    } else {
      renderContractsTable();
    }
  } catch (err) {
    showError(`Failed to save settings: ${err.message}`);
  }
}

// ---------------- Dread Filter ----------------
async function loadDreads() {
  state.dreads = await apiGet('/api/dreads');
  renderDreadChips();
}

function updateDreadFilterCount() {
  const sel = (state.settings && state.settings.selected_dreads) || [];
  const el = document.getElementById('dread-filter-count');
  el.textContent = sel.length === 0 ? 'All' : `${sel.length} selected`;
}

function renderDreadChips() {
  const wrap = document.getElementById('dread-chips');
  const sel = new Set((state.settings && state.settings.selected_dreads) || []);
  const npcOnly = state.settings ? state.settings.npc_only : true;

  const chipHtml = (d) => {
    const cnt = npcOnly ? d.npc_contract_count : d.contract_count;
    const active = sel.has(d.type_id) ? 'active' : '';
    return `<button type="button" class="chip-btn ${active}" data-tid="${d.type_id}" title="${esc(d.ship_class)} · ${esc(d.faction || '')} · ${esc(d.category)} — ${cnt} contracts">${esc(d.name)} <span class="muted">(${cnt})</span></button>`;
  };

  const sections = [];
  // Dread sub-grouped T1 -> Navy -> Lancer -> Pirate (A-Z within each)
  for (const cat of CATEGORY_ORDER) {
    const list = state.dreads
      .filter(d => d.ship_class === 'Dread' && d.category === cat)
      .sort((a, b) => a.name.localeCompare(b.name));
    if (list.length === 0) continue;
    sections.push(`<div class="dread-chip-group"><span class="dread-chip-group-label">Dread · ${cat}</span><div class="dread-chips">${list.map(chipHtml).join('')}</div></div>`);
  }
  // Carrier, FAX, JF (A-Z within each)
  for (const cls of ['Carrier', 'FAX', 'JF']) {
    const list = state.dreads
      .filter(d => d.ship_class === cls)
      .sort((a, b) => a.name.localeCompare(b.name));
    if (list.length === 0) continue;
    sections.push(`<div class="dread-chip-group"><span class="dread-chip-group-label">${cls}</span><div class="dread-chips">${list.map(chipHtml).join('')}</div></div>`);
  }
  wrap.innerHTML = sections.join('');

  // Highlight active composable multi-select filter dimensions
  const classesSet = new Set((state.settings && state.settings.ship_filter_classes) || []);
  const catsSet = new Set((state.settings && state.settings.ship_filter_categories) || []);
  const factionsSet = new Set((state.settings && state.settings.ship_filter_factions) || []);
  const noDimSelected = classesSet.size === 0 && catsSet.size === 0 && factionsSet.size === 0;

  document.querySelectorAll('.dread-cat-bar .chip-btn[data-class]').forEach(btn => {
    btn.classList.toggle('active', classesSet.has(btn.dataset.class));
  });
  document.querySelectorAll('.dread-cat-bar .chip-btn[data-cat]').forEach(btn => {
    const cat = btn.dataset.cat;
    if (cat === 'ALL') {
      btn.classList.toggle('active', noDimSelected && sel.size === 0);
    } else if (cat !== 'CLEAR') {
      btn.classList.toggle('active', catsSet.has(cat));
    }
  });
  document.querySelectorAll('.dread-cat-bar .chip-btn[data-faction]').forEach(btn => {
    btn.classList.toggle('active', factionsSet.has(btn.dataset.faction));
  });

  updateDreadFilterCount();
}

// ---------------- Contracts ----------------
async function loadContracts() {
  const data = await apiGet('/api/contracts');
  state.contracts = data.contracts || [];
  if (data.target_system && state.settings) {
    state.settings.target_system = data.target_system;
    applySettingsToControls();
  }
  renderContractsTable();
}

function getFilteredAndSortedContracts() {
  const s = state.settings || {};
  const selectedDreads = Array.isArray(s.selected_dreads) ? new Set(s.selected_dreads) : new Set();
  const maxJumps = s.max_jumps !== null && s.max_jumps !== undefined && s.max_jumps !== '' ? Number(s.max_jumps) : null;
  const maxPrice = s.max_price_b !== null && s.max_price_b !== undefined && s.max_price_b !== '' ? Number(s.max_price_b) * 1e9 : null;
  const search = (s.search || '').trim().toLowerCase();

  let rows = state.contracts.filter(c => {
    if (selectedDreads.size > 0 && !selectedDreads.has(c.primary_dread_type_id)) return false;
    if (maxJumps !== null && !Number.isNaN(maxJumps)) {
      if (c.jumps === null || c.jumps === undefined || c.jumps > maxJumps) return false;
    }
    if (maxPrice !== null && !Number.isNaN(maxPrice) && c.price > maxPrice) return false;
    if (search) {
      const hay = `${c.dread_name} ${c.system_name} ${c.region_name} ${c.station_name} ${c.title}`.toLowerCase();
      if (!hay.includes(search)) return false;
    }
    return true;
  });

  const { key, dir } = state.sort;
  const mult = dir === 'asc' ? 1 : -1;
  rows.sort((a, b) => {
    let va = a[key];
    let vb = b[key];
    const aNull = va === null || va === undefined;
    const bNull = vb === null || vb === undefined;
    if (aNull && bNull) return 0;
    if (aNull) return 1;
    if (bNull) return -1;
    if (typeof va === 'string') return va.localeCompare(vb) * mult;
    return (va - vb) * mult;
  });
  return rows;
}

function renderRouteTooltip(c) {
  if (!c.route || !c.route.hops) return c.dotlan_url || '';
  return c.route.hops.map((h, i) => {
    const sta = h.has_npc_station ? ' [S]' : '';
    return `${h.name} (${h.sec_display.toFixed(1)})${sta}${i > 0 ? ` — ${fmtLy(h.leg_ly)} LY` : ''}`;
  }).join('\n');
}

function renderContractsTable() {
  const tbody = document.getElementById('contracts-tbody');
  const rows = getFilteredAndSortedContracts();
  document.getElementById('contracts-count').textContent = `${rows.length} of ${state.contracts.length} contracts`;

  // Sort indicator
  document.querySelectorAll('#contracts-table thead th[data-sort]').forEach(th => {
    th.classList.remove('sorted-asc', 'sorted-desc');
    if (th.dataset.sort === state.sort.key) {
      th.classList.add(state.sort.dir === 'asc' ? 'sorted-asc' : 'sorted-desc');
    }
  });

  if (!state.status || !state.status.snapshot_scrape_end) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">No contract snapshot loaded yet. Click <strong>Sync</strong> in the top right to download the SDE, EVE Ref contracts, structures, sov, incursions, and Janice prices.</td></tr>`;
    return;
  }

  if (rows.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">No capital contracts match your current filters.</td></tr>`;
    return;
  }

  const hasTarget = !!(state.settings && state.settings.target_system_id);
  const html = [];
  for (const c of rows) {
    const isExp = state.expandedContractIds.has(c.contract_id);
    const badges = [];
    if (c.dread_count > 1) badges.push(`<span class="badge badge-calc">×${c.dread_count}</span>`);
    if (c.has_requested_items) badges.push(`<span class="badge badge-danger" title="Contract requests items in return (potential swap/scam)">SWAP</span>`);
    if (c.has_bpc) badges.push(`<span class="badge badge-warn" title="Contains Blueprint Copy (excluded from Janice pricing)">BPC</span>`);
    if (c.has_abyssal) badges.push(`<span class="badge badge-warn" title="Contains mutated Abyssal module">ABYSSAL</span>`);
    if (c.origin_incursion) badges.push(`<span class="badge badge-danger" title="Origin system is currently under an active Incursion">INCURSION</span>`);
    if (c.origin_ignored) badges.push(`<span class="badge badge-danger" title="Origin system is on your Ignore list">IGNORED</span>`);
    if (c.origin_warned) badges.push(`<span class="badge badge-warn" title="${esc(c.origin_warn_note || 'Origin system is on your Warn list')}">WARN</span>`);

    const dotlanRouteIcon = c.dotlan_url
      ? `<a class="dotlan-link" href="${esc(c.dotlan_url)}" target="_blank" rel="noopener noreferrer" title="${esc(renderRouteTooltip(c))}" onclick="event.stopPropagation()"><img src="/static/dotlan-icon.png" alt="DOTLAN" /></a>`
      : '';

    const routeWarnTip = (c.route_warned_hops && c.route_warned_hops.length > 0)
      ? 'Route passes through warned system(s):\n' + c.route_warned_hops.map(w => `${w.name}${w.note ? `: ${w.note}` : ''}`).join('\n')
      : 'Route passes through a warned system';
    const routeWarnBadge = (c.route_warned && !c.origin_warned)
      ? ` <span class="badge badge-warn" title="${esc(routeWarnTip)}">WARN</span>`
      : '';
    const hasWarn = !!(c.origin_warned || c.route_warned);

    const jumpsCell = !hasTarget
      ? `<span class="muted">—</span>`
      : c.jumps === null
        ? `<div class="jumps-sub"><span class="muted" title="No cyno route found">Unreach.</span>${dotlanRouteIcon}</div>`
        : c.jumps === 0
          ? `<div class="jumps-num">0</div><div class="cell-sub jumps-sub"><span>Same sys</span>${dotlanRouteIcon}${routeWarnBadge}</div>`
          : `<div class="jumps-num">${c.jumps}</div><div class="cell-sub jumps-sub"><span>${fmtLy(c.total_ly)} LY</span>${dotlanRouteIcon}${routeWarnBadge}</div>`;

    let fuelCell = `<span class="muted">—</span>`;
    if (c.fuel_units !== null && c.fuel_units !== undefined) {
      const roundedFuel = fmtFuelRoundUpK(c.fuel_units);
      const ico = isoIconHtml(c.isotope_type_id, c.isotope_name);
      if (c.fuel_status === 'none') {
        const fuelTip = `No fuel in contract — needs ${roundedFuel} (${fmtInt(c.fuel_units)}) ${c.isotope_name}`;
        fuelCell = `<span class="fuel-cell-inner" title="${esc(fuelTip)}">${ico}<span class="fuel-none">${roundedFuel}</span></span>`;
      } else if (c.fuel_status === 'low') {
        const fuelTip = `Low fuel — contract has ${fmtInt(c.contract_fuel_units)} of ${fmtInt(c.fuel_units)} ${c.isotope_name} (short ${fmtInt(c.fuel_shortfall)})`;
        fuelCell = `<span class="fuel-cell-inner" title="${esc(fuelTip)}">${ico}<span class="fuel-low">${roundedFuel}</span></span>`;
      } else if (c.fuel_units > 0) {
        const fuelTip = `Needs ${roundedFuel} (${fmtInt(c.fuel_units)}) ${c.isotope_name} — Contract includes ${fmtInt(c.contract_fuel_units)} (covered)`;
        fuelCell = `<span class="fuel-cell-inner" title="${esc(fuelTip)}">${ico}<span class="fuel-ok">${roundedFuel}</span></span>`;
      } else {
        fuelCell = `<span class="muted" title="No jump fuel required">0</span>`;
      }
    }

    const mergedDelta = (c.delta_isk !== null && c.delta_pct !== null)
      ? `${fmtPctFloorUnsigned(c.delta_pct)} (${fmtDelta50MUnsigned(c.delta_isk)})`
      : '—';

    const staBadge = c.is_npc_station
      ? `<span class="badge badge-cat">NPC</span>`
      : `<span class="badge badge-struct">Struct</span>`;

    const contractTooltip = [
      `Contract: ${fmtIskExact(c.price)}`,
      c.estimated_value > 0 ? `EST (${c.hull_price_source}): ${fmtIskExact(c.estimated_value)} (Hull ${fmtIskExact(c.hull_value)} + Extras ${fmtIskExact(c.extras_value)})` : 'EST: No hull valuation',
      c.delta_isk !== null ? `Delta: ${fmtIskExact(c.delta_isk)}` : null,
    ].filter(Boolean).join('\n');

    html.push(`
      <tr class="data-row ${isExp ? 'expanded' : ''} ${hasWarn ? 'warn-row-accent' : ''}" data-cid="${c.contract_id}">
        <td>
          <div class="cell-main">${esc(c.dread_name)}${badges.join('')}</div>
          <div class="cell-sub">${c.extras_count > 0 ? `+${fmtInt(c.extras_count)} ${c.extras_count === 1 ? 'item' : 'items'}` : 'Hull only'}</div>
        </td>
        <td>
          <div><span class="cell-main">${esc(c.system_name)}</span>${secBadge(c.sec_display)}</div>
          <div class="cell-sub origin-sub"><span>${esc(c.region_name)}</span>${dotlanSysIconHtml(c.system_name, c.dotlan_system_url)}${copyIconBtnHtml(c.system_name, 'system')}${c.sov_owner ? ` · <span class="sov-tag">${esc(c.sov_owner)}</span>` : ''}</div>
        </td>
        <td class="cell-station" title="${esc(c.station_name)}">
          <div class="cell-station-name">${esc(c.station_name)}</div>
          <div class="cell-sub station-badge-row">${copyIconBtnHtml(c.station_name, 'station')}${staBadge}</div>
        </td>
        <td class="center">${jumpsCell}</td>
        <td class="center">${fuelCell}</td>
        <td class="num" title="${esc(contractTooltip)}">
          <div class="cell-main">${fmtPrice(c.price)}</div>
          ${mergedDelta !== '—' ? `<div class="cell-sub ${deltaClass(c.delta_pct)}">${mergedDelta}</div>` : ''}
        </td>
      </tr>
    `);

    if (isExp) {
      html.push(renderContractDrawer(c));
    }
  }
  tbody.innerHTML = html.join('');
}

function renderContractDrawer(c) {
  let routeHtml = `<div class="muted">Select a target system above to calculate cyno midpoints.</div>`;
  if (c.route && c.route.hops && c.route.hops.length > 0) {
    routeHtml = `<div class="route-chain">` + c.route.hops.map((h, idx) => {
      const sta = houseIconHtml(h.has_npc_station);
      const inc = h.incursion ? `<span class="badge badge-danger">Incursion</span>` : '';
      const ign = h.ignored ? `<span class="badge badge-danger">Ignored</span>` : '';
      const wrn = h.warned ? `<span class="badge badge-warn" title="${esc(h.warn_note || 'Warned system')}">Warn</span>` : '';
      const sov = h.sov_owner ? `<span class="sov-tag">${esc(h.sov_owner)}</span>` : '';
      const hopUrl = dotlanSystemUrl(h.name);
      const hopDotlan = hopUrl
        ? `<a class="sys-dotlan-link" href="${esc(hopUrl)}" target="_blank" rel="noopener noreferrer" title="Open ${esc(h.name)} on DOTLAN" onclick="event.stopPropagation()"><img src="/static/dotlan-icon.png" alt="DOTLAN" /></a>`
        : '';
      const role = idx === 0 ? 'Origin' : idx === c.route.hops.length - 1 ? 'Target' : `Mid ${idx}`;
      const right = idx === 0 ? `<span class="muted">${esc(h.region_name)}</span>` : `${fmtLy(h.leg_ly)} LY · ${fmtInt(h.leg_fuel)} iso`;
      return `
        <div class="route-hop ${h.warned ? 'route-hop-warn' : ''}">
          <span class="hop-role">${role}</span>
          <span class="hop-sys" title="${esc(h.name)}">${esc(h.name)}</span>
          <span class="hop-dotlan">${hopDotlan}</span>
          <span class="hop-copy">${copyIconBtnHtml(h.name, 'system')}</span>
          <span class="hop-sec">${secBadge(h.sec_display)}</span>
          <span class="hop-stn">${sta}</span>
          <span class="hop-extra">${sov}${inc}${ign}${wrn}</span>
          <span class="route-hop-right">${right}</span>
        </div>
      `;
    }).join('') + `</div>`;
  } else if (state.settings && state.settings.target_system_id) {
    routeHtml = `<div class="muted">Unreachable with current range (${fmtLy(c.max_range_ly)} LY) and routing settings.</div>`;
  }

  const itemRows = c.items.map(it => {
    const reqTag = it.is_included ? '' : ` <span class="badge badge-danger">REQUESTED</span>`;
    const bpcTag = it.is_blueprint_copy ? ` <span class="badge badge-warn">BPC ${it.runs ?? ''}r</span>` : '';
    const nameHtml = it.is_dread
      ? `<a href="#/hulls/${it.type_id}" onclick="event.stopPropagation()"><strong>${esc(it.item_name)}</strong></a>`
      : esc(it.item_name);
    const valCell = it.is_dread && it.unit_sell_price <= 0 && c.hull_price_source === 'calculated'
      ? `<span class="muted" title="See Hull Prices page for calculation">Calc avg</span>`
      : fmtIskCompact(it.total_sell_price);
    return `
      <tr>
        <td>${nameHtml}${reqTag}${bpcTag}</td>
        <td class="num">${fmtInt(it.quantity)}</td>
        <td class="num muted">${it.is_blueprint_copy ? '—' : fmtIskCompact(it.unit_sell_price)}</td>
        <td class="num">${valCell}</td>
      </tr>
    `;
  }).join('');

  const eveLink = `<url=contract:${c.system_id}//${c.contract_id}>${c.dread_name}, ${c.system_name}</url>`;

  const cloakItem = c.has_cloak
    ? `<span class="check-item check-ok">✓ Cloak</span>`
    : `<span class="check-item check-missing">✗ Missing Cloak</span>`;
  const wcsItem = c.has_wcs
    ? `<span class="check-item check-ok">✓ Warp Core Stab</span>`
    : `<span class="check-item check-missing">✗ Missing Warp Core Stab</span>`;

  const isoIco = isoIconHtml(c.isotope_type_id, c.isotope_name);
  let fuelCheckItem = '';
  if (c.fuel_status === 'none') {
    fuelCheckItem = `<span class="check-item check-missing">${isoIco}✗ Missing Fuel (0 / ${fmtFuelRoundUpK(c.fuel_units)})</span>`;
  } else if (c.fuel_status === 'low') {
    fuelCheckItem = `<span class="check-item check-missing">${isoIco}✗ Low Fuel (${fmtFuelRoundUpK(c.contract_fuel_units)} / ${fmtFuelRoundUpK(c.fuel_units)})</span>`;
  } else if (c.fuel_status === 'ok' && c.fuel_units > 0) {
    fuelCheckItem = `<span class="check-item check-ok">${isoIco}✓ Fuel OK (${fmtFuelRoundUpK(c.contract_fuel_units)} / ${fmtFuelRoundUpK(c.fuel_units)})</span>`;
  } else if (c.fuel_status === 'ok' && c.fuel_units === 0) {
    fuelCheckItem = `<span class="check-item check-ok">${isoIco}✓ Fuel (0 needed)</span>`;
  } else if (c.contract_fuel_units === 0) {
    fuelCheckItem = `<span class="check-item check-missing">${isoIco}✗ Missing Fuel (0 isotopes)</span>`;
  } else {
    fuelCheckItem = `<span class="check-item check-ok">${isoIco}✓ Has Fuel (${fmtFuelRoundUpK(c.contract_fuel_units)} isotopes)</span>`;
  }

  const descRow = (c.title && c.title.trim())
    ? `<div class="drawer-desc"><span class="muted">Description:</span> ${esc(c.title.trim())}</div>`
    : '';

  return `
    <tr class="drawer-row">
      <td colspan="6">
        <div class="drawer-actions">
          <button class="btn btn-sm" type="button" data-copy-btn="${esc(eveLink)}" data-copy-label="Copy Contract Link" title="${esc(eveLink)}">${COPY_SVG_BTN}<span>Copy Contract Link</span></button>
          <button class="btn btn-sm" type="button" data-open-janice="${c.contract_id}"><img class="btn-icon-img" src="/api/janice-favicon" alt="" /><span>Janice</span></button>
          ${c.dotlan_url ? `<a class="btn btn-sm" href="${esc(c.dotlan_url)}" target="_blank" rel="noopener noreferrer"><img class="btn-icon-img" src="/static/dotlan-icon.png" alt="" /><span>Route</span></a>` : ''}
          <button class="btn btn-sm" type="button" data-copy-btn="${esc(c.system_name)}" data-copy-label="Copy System" title="Copy system name: ${esc(c.system_name)}">${COPY_SVG_BTN}<span>Copy System</span></button>
          <button class="btn btn-sm" type="button" data-copy-btn="${esc(c.station_name)}" data-copy-label="Copy Station" title="Copy station name: ${esc(c.station_name)}">${COPY_SVG_BTN}<span>Copy Station</span></button>
          <a class="btn btn-sm btn-ghost" href="#/hulls/${c.primary_dread_type_id}">Hull Price Breakdown →</a>
          <span class="muted" style="margin-left:auto" title="Non-hull items volume (excludes capital hull)">Expires in ${fmtExpires(c.date_expired)} · ${fmtInt(c.extras_volume)} m³</span>
        </div>
        ${descRow}
        <div class="drawer-checklist">
          ${cloakItem}
          ${wcsItem}
          ${fuelCheckItem}
        </div>
        <div class="drawer-grid">
          <div class="drawer-section">
            <h3>Jump Route</h3>
            <div class="route-meta-list">
              <div class="route-meta-row"><span>Max Range:</span> <strong>${fmtLy(c.max_range_ly)} LY</strong></div>
              <div class="route-meta-row"><span>Contract Fuel:</span> ${isoIco}<strong>${fmtInt(c.contract_fuel_units)}</strong> / ${c.fuel_units !== null && c.fuel_units !== undefined ? fmtInt(c.fuel_units) : '—'} ${esc(c.isotope_name)}</div>
            </div>
            ${routeHtml}
          </div>
          <div class="drawer-section">
            <h3>Contract Contents</h3>
            <table class="items-subtable">
              <thead><tr><th>Item</th><th class="num">Qty</th><th class="num">Unit</th><th class="num">Total</th></tr></thead>
              <tbody>${itemRows}</tbody>
            </table>
          </div>
        </div>
      </td>
    </tr>
  `;
}

// ---------------- Hull Prices Overview ----------------
async function loadHulls() {
  state.hulls = await apiGet('/api/hulls');
  renderHullsTable();
}

function renderHullsTable() {
  const tbody = document.getElementById('hulls-tbody');
  const jdc = (state.settings && state.settings.jdc) ? Number(state.settings.jdc) : 5;
  const collapsedSet = new Set((state.settings && state.settings.collapsed_hull_groups) || []);
  const thRange = document.getElementById('th-hull-range');
  if (thRange) thRange.textContent = `Range (JDC ${jdc})`;

  const hf = state.hullFilter || { classes: new Set(), categories: new Set(), factions: new Set(), search: '' };
  const q = (hf.search || '').trim().toLowerCase();
  const isFiltered = hf.classes.size > 0 || hf.categories.size > 0 || hf.factions.size > 0 || !!q;

  // Highlight active multi-select hull filter buttons
  document.querySelectorAll('.hull-filter-bar .chip-btn[data-hall]').forEach(b => b.classList.toggle('active', hf.classes.size === 0 && hf.categories.size === 0 && hf.factions.size === 0));
  document.querySelectorAll('.hull-filter-bar .chip-btn[data-hclass]').forEach(b => b.classList.toggle('active', hf.classes.has(b.dataset.hclass)));
  document.querySelectorAll('.hull-filter-bar .chip-btn[data-hcat]').forEach(b => b.classList.toggle('active', hf.categories.has(b.dataset.hcat)));
  document.querySelectorAll('.hull-filter-bar .chip-btn[data-hfaction]').forEach(b => b.classList.toggle('active', hf.factions.has(b.dataset.hfaction)));

  const filteredHulls = state.hulls.filter(h => {
    if (!matchesHullDimensions(h, hf.classes, hf.categories, hf.factions)) return false;
    if (q && !`${h.name} ${h.ship_class} ${h.category} ${h.faction || ''} ${h.isotope_name}`.toLowerCase().includes(q)) return false;
    return true;
  });

  const { key, dir } = state.hullSort;
  const mult = dir === 'asc' ? 1 : -1;

  document.querySelectorAll('#hulls-table thead th[data-hsort]').forEach(th => {
    th.classList.remove('sorted-asc', 'sorted-desc');
    if (th.dataset.hsort === key) th.classList.add(dir === 'asc' ? 'sorted-asc' : 'sorted-desc');
  });

  const sortFn = (a, b) => {
    const va = a[key], vb = b[key];
    const an = va === null || va === undefined, bn = vb === null || vb === undefined;
    if (an && bn) return a.name.localeCompare(b.name);
    if (an) return 1;
    if (bn) return -1;
    if (typeof va === 'string') return va.localeCompare(vb) * mult;
    const diff = (va - vb) * mult;
    return diff !== 0 ? diff : a.name.localeCompare(b.name);
  };

  const renderHullRow = (h) => {
    const maxR = calcMaxRangeLy(h.base_range_ly, jdc);
    const trend = trendIconHtml(h.trend_direction, h.trend_pct, h.hist_30d_avg);
    const avgTip = h.hist_30d_avg !== null && h.hist_30d_avg !== undefined
      ? `${fmtIskExact(h.avg_hull_price)}\n30d avg: ${fmtIskExact(h.hist_30d_avg)} (${h.hist_30d_count || 0} unique)`
      : fmtIskExact(h.avg_hull_price);
    return `
      <tr class="data-row" data-hull-id="${h.type_id}">
        <td><div class="hull-name-row">${isoIconHtml(h.isotope_type_id, h.isotope_name, true)}<span class="cell-main">${esc(h.name)}</span></div></td>
        <td class="num">${fmtLy(maxR)} LY</td>
        <td class="num">${h.sample_count || 0}</td>
        <td class="num ${h.outlier_count > 0 ? 'delta-bad' : 'muted'}">${h.outlier_count || 0}</td>
        <td class="num price-italic muted" title="${fmtIskExact(h.min_hull_price)}">${h.min_hull_price !== null ? fmtPrice(h.min_hull_price) : '—'}</td>
        <td class="num price-italic muted" title="${fmtIskExact(h.median_hull_price)}">${h.median_hull_price !== null ? fmtPrice(h.median_hull_price) : '—'}</td>
        <td class="num price-italic muted" title="${fmtIskExact(h.max_hull_price)}">${h.max_hull_price !== null ? fmtPrice(h.max_hull_price) : '—'}</td>
        <td class="num" title="${esc(avgTip)}"><strong>${h.avg_hull_price !== null ? fmtPrice(h.avg_hull_price) : '—'}</strong>${trend}</td>
      </tr>
    `;
  };

  if (filteredHulls.length === 0) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-state">No capital hulls match your current filters.</td></tr>`;
    return;
  }

  const out = [];
  for (const cls of SHIP_CLASS_ORDER) {
    const classRows = filteredHulls.filter(h => (h.ship_class || 'Dread') === cls);
    if (classRows.length === 0) continue;
    const isCollapsed = !isFiltered && collapsedSet.has(cls);
    const chevron = isCollapsed ? '▸' : '▾';
    out.push(
      `<tr class="group-header-row collapsible" data-toggle-group="${cls}"><td colspan="8"><span class="group-chevron">${chevron}</span>${SHIP_CLASS_LABELS[cls] || cls}<span class="group-count">(${classRows.length})</span></td></tr>`
    );
    if (isCollapsed) continue;

    if (cls === 'Dread') {
      for (const cat of CATEGORY_ORDER) {
        const subRows = classRows.filter(h => h.category === cat).sort(sortFn);
        if (subRows.length === 0) continue;
        out.push(`<tr class="subgroup-header-row"><td colspan="8">${cat}</td></tr>`);
        for (const h of subRows) out.push(renderHullRow(h));
      }
    } else {
      for (const h of classRows.sort(sortFn)) out.push(renderHullRow(h));
    }
  }
  tbody.innerHTML = out.join('');
}

function renderHistoryChart(series, hullName) {
  const container = document.getElementById('hull-history-chart');
  if (!series || series.length === 0) {
    container.classList.add('hidden');
    container.innerHTML = '';
    return;
  }
  container.classList.remove('hidden');

  const W = 900, H = 220;
  const padL = 62, padR = 20, padT = 18, padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const vals = [];
  for (const pt of series) {
    if (pt.min_hull_price !== null) vals.push(pt.min_hull_price);
    if (pt.max_hull_price !== null) vals.push(pt.max_hull_price);
    if (pt.avg_hull_price !== null) vals.push(pt.avg_hull_price);
  }
  if (vals.length === 0) {
    container.classList.add('hidden');
    return;
  }

  let minV = Math.min(...vals);
  let maxV = Math.max(...vals);
  if (minV === maxV) {
    minV = minV * 0.9;
    maxV = maxV * 1.1;
  } else {
    const pad = (maxV - minV) * 0.1;
    minV = Math.max(0, minV - pad);
    maxV = maxV + pad;
  }

  const xOf = (i) => series.length === 1 ? padL + plotW / 2 : padL + (i / (series.length - 1)) * plotW;
  const yOf = (v) => padT + (1 - (v - minV) / (maxV - minV)) * plotH;

  // Horizontal grid lines (4 ticks)
  const gridLines = [];
  for (let i = 0; i <= 3; i++) {
    const v = minV + (i / 3) * (maxV - minV);
    const y = yOf(v);
    gridLines.push(`<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="rgba(255,255,255,0.07)" stroke-width="1" />`);
    gridLines.push(`<text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="#8b9ab0" font-size="11" font-family="ui-monospace, monospace">${fmtPrice(v)}</text>`);
  }

  // Min-max shaded band
  let bandHtml = '';
  if (series.length >= 2) {
    const upper = series.map((pt, i) => `${xOf(i).toFixed(1)},${yOf(pt.max_hull_price ?? pt.avg_hull_price).toFixed(1)}`);
    const lower = [...series].reverse().map((pt, ri) => {
      const i = series.length - 1 - ri;
      return `${xOf(i).toFixed(1)},${yOf(pt.min_hull_price ?? pt.avg_hull_price).toFixed(1)}`;
    });
    bandHtml = `<polygon points="${upper.concat(lower).join(' ')}" fill="rgba(63,169,245,0.14)" />`;
  }

  // Average polyline
  let lineHtml = '';
  if (series.length >= 2) {
    const pts = series.map((pt, i) => `${xOf(i).toFixed(1)},${yOf(pt.avg_hull_price).toFixed(1)}`).join(' ');
    lineHtml = `<polyline points="${pts}" fill="none" stroke="#3fa9f5" stroke-width="2.2" />`;
  }

  // Points + hover tooltips
  const dotsHtml = series.map((pt, i) => {
    const x = xOf(i);
    const y = yOf(pt.avg_hull_price);
    const dtStr = pt.snapshot_at ? pt.snapshot_at.slice(0, 16).replace('T', ' ') + 'Z' : '';
    const tip = `${dtStr}\nAvg: ${fmtPrice(pt.avg_hull_price)}\nMin: ${fmtPrice(pt.min_hull_price)} · Max: ${fmtPrice(pt.max_hull_price)}\nSamples: ${pt.sample_count}`;
    return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${series.length === 1 ? 5 : 3.5}" fill="#3fa9f5" stroke="#0b0e14" stroke-width="1.5"><title>${esc(tip)}</title></circle>`;
  }).join('');

  // X-axis first/last labels
  const fmtDate = (s) => (s || '').slice(5, 10);
  const xLabels = series.length === 1
    ? `<text x="${xOf(0).toFixed(1)}" y="${H - 10}" text-anchor="middle" fill="#8b9ab0" font-size="11">${fmtDate(series[0].snapshot_at)}</text>`
    : `<text x="${padL}" y="${H - 10}" text-anchor="start" fill="#8b9ab0" font-size="11">${fmtDate(series[0].snapshot_at)}</text>` +
      `<text x="${W - padR}" y="${H - 10}" text-anchor="end" fill="#8b9ab0" font-size="11">${fmtDate(series[series.length - 1].snapshot_at)}</text>`;

  const note = series.length === 1
    ? `Baseline snapshot recorded — chart expands as more pulls are imported.`
    : `${series.length} snapshots in last 30 days`;

  container.innerHTML = `
    <div class="chart-header">
      <h2>30-Day Hull Price History — ${esc(hullName)}</h2>
      <div class="chart-legend">
        <span><span class="legend-swatch" style="background:#3fa9f5"></span>Average</span>
        <span><span class="legend-swatch" style="background:rgba(63,169,245,0.28)"></span>Min–Max</span>
        <span class="muted">${esc(note)}</span>
      </div>
    </div>
    <svg class="history-chart-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">
      ${gridLines.join('')}
      ${bandHtml}
      ${lineHtml}
      ${dotsHtml}
      ${xLabels}
    </svg>
  `;
}

// ---------------- Per-Dread Hull Detail ----------------
async function loadHullDetail(typeId) {
  const data = await apiGet(`/api/hulls/${typeId}`);
  const h = data.hull;
  const samples = data.samples || [];
  const jdc = (state.settings && state.settings.jdc) ? Number(state.settings.jdc) : 5;
  const maxR = calcMaxRangeLy(h.base_range_ly, jdc);
  const trend = trendIconHtml(h.trend_direction, h.trend_pct, h.hist_30d_avg);

  document.getElementById('btn-filter-hull-contracts').onclick = async () => {
    await updateSettings({ selected_dreads: [h.type_id] }, false);
    location.hash = '#/contracts';
  };

  const filledSub = h.hist_30d_filled_count > 0
    ? `${fmtPrice(h.hist_30d_filled_avg)} likely filled (${h.hist_30d_filled_count})`
    : `${h.hist_30d_count || 0} unique contracts`;

  document.getElementById('hull-detail-header').innerHTML = `
    <div class="hull-detail-title">
      <h1>${esc(h.name)}</h1>
      <span class="badge badge-cat">${esc(h.category)}</span>
      ${h.faction ? `<span class="badge badge-cat">${esc(h.faction)}</span>` : ''}
    </div>
    <div class="stat-grid">
      <div class="stat-box">
        <div class="stat-label">Min / Median / Max</div>
        <div class="stat-value price-italic" style="font-size:13px">${h.min_hull_price !== null ? `${fmtPrice(h.min_hull_price)} / ${fmtPrice(h.median_hull_price)} / ${fmtPrice(h.max_hull_price)}` : '—'}</div>
        <div class="stat-sub">${h.sample_count || 0} included · ${h.outlier_count || 0} outliers</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">Average Hull Price</div>
        <div class="stat-value" style="color:var(--accent)">${h.avg_hull_price !== null ? fmtPrice(h.avg_hull_price) : '—'}${trend}</div>
        <div class="stat-sub">${fmtIskExact(h.avg_hull_price)}</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">30d Historical Avg</div>
        <div class="stat-value">${h.hist_30d_avg !== null ? fmtPrice(h.hist_30d_avg) : '—'}</div>
        <div class="stat-sub">${esc(filledSub)}</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">Jump Range (JDC ${jdc})</div>
        <div class="stat-value">${fmtLy(maxR)} LY</div>
        <div class="stat-sub">${isoIconHtml(h.isotope_type_id, h.isotope_name)}${esc(h.isotope_name)}</div>
      </div>
    </div>
  `;

  renderHistoryChart(data.history_series || [], h.name);

  const tbody = document.getElementById('hull-samples-tbody');
  if (samples.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No single-hull public item exchange contracts found for ${esc(h.name)} in the current snapshot.</td></tr>`;
    return;
  }

  const out = [];
  for (const s of samples) {
    const exp = state.expandedSampleIds.has(s.contract_id);
    const statusBadge = s.is_outlier
      ? `<span class="badge badge-danger" title="${esc(s.outlier_reason || '')}">Outlier</span> <span class="cell-sub">${esc(s.outlier_reason || '')}</span>`
      : `<span class="badge badge-npc">Included</span>`;
    const staBadge = s.is_npc_station ? `<span class="badge badge-cat">NPC</span>` : `<span class="badge badge-struct">Struct</span>`;

    const sysFlags = (s.ignored ? ` <span class="badge badge-danger">IGNORED</span>` : '')
      + (s.warned ? ` <span class="badge badge-warn" title="${esc(s.warn_note || 'Warned system')}">WARN</span>` : '');
    out.push(`
      <tr class="data-row ${exp ? 'expanded' : ''} ${s.warned ? 'warn-row-accent' : ''}" data-sample-cid="${s.contract_id}">
        <td style="font-family:var(--mono)">${s.contract_id}</td>
        <td><div><span class="cell-main">${esc(s.system_name || 'Unknown')}</span>${secBadge(s.sec_display)}${sysFlags}</div><div class="cell-sub origin-sub"><span>${esc(s.region_name || '')}</span>${dotlanSysIconHtml(s.system_name)}${copyIconBtnHtml(s.system_name, 'system')}</div></td>
        <td class="cell-station" title="${esc(s.station_name)}">
          <div class="cell-station-name">${esc(s.station_name)}</div>
          <div class="cell-sub station-badge-row">${copyIconBtnHtml(s.station_name, 'station')}${staBadge}</div>
        </td>
        <td class="num" title="${fmtIskExact(s.contract_price)}">${fmtPrice(s.contract_price)}</td>
        <td class="num muted" title="${fmtIskExact(s.extras_value)}">${fmtPrice(s.extras_value)}</td>
        <td class="num" title="${fmtIskExact(s.implied_hull_price)}"><strong class="${s.is_outlier ? 'delta-bad' : ''}">${fmtPrice(s.implied_hull_price)}</strong></td>
        <td>${statusBadge}</td>
      </tr>
    `);
    if (exp) {
      const irows = s.items.map(it => `
        <tr>
          <td>${it.is_dread ? `<strong>${esc(it.item_name)}</strong>` : esc(it.item_name)}${it.is_blueprint_copy ? ' <span class="badge badge-warn">BPC</span>' : ''}</td>
          <td class="num">${fmtInt(it.quantity)}</td>
          <td class="num">${it.is_dread ? '<span class="muted">—</span>' : fmtIskCompact(it.total_sell_price)}</td>
        </tr>
      `).join('');
      out.push(`
        <tr class="drawer-row"><td colspan="7">
          <table class="items-subtable">
            <thead><tr><th>Included Item</th><th class="num">Qty</th><th class="num">Janice Jita Sell</th></tr></thead>
            <tbody>${irows}</tbody>
          </table>
        </td></tr>
      `);
    }
  }
  tbody.innerHTML = out.join('');
}

// ---------------- Ignore & Warn Systems ----------------
async function loadIgnoredSystems() {
  state.ignoredSystems = await apiGet('/api/ignored-systems');
  if (state.status) {
    state.status.ignored_systems_count = state.ignoredSystems.filter(x => x.mode !== 'warn').length;
    state.status.warned_systems_count = state.ignoredSystems.filter(x => x.mode === 'warn').length;
    state.status.avoid_total_count = state.ignoredSystems.length;
    renderStatus();
  }
  renderIgnoredTable();
}

function renderIgnoredTable() {
  const tbody = document.getElementById('avoid-tbody');
  if (!tbody) return;
  if (state.ignoredSystems.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No ignored or warned systems yet. Add systems above to avoid them in routing or highlight them across all pages.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.ignoredSystems.map(s => {
    const added = (s.added_at || '').slice(0, 16).replace('T', ' ');
    const isWarn = s.mode === 'warn';
    const modeBtn = `<button type="button" class="mode-toggle-btn ${isWarn ? 'mode-warn' : 'mode-ignore'}" data-toggle-avoid-mode="${s.system_id}" data-cur-mode="${esc(s.mode)}" data-cur-note="${esc(s.note || '')}" title="Click to toggle Ignore / Warn">${isWarn ? 'Warn' : 'Ignore'}</button>`;
    return `
      <tr class="${isWarn ? 'warn-row-accent' : ''}">
        <td>${systemSecDotlanHtml(s.name, s.sec_display)}${houseIconHtml(s.has_npc_station)}</td>
        <td class="center">${modeBtn}</td>
        <td class="muted">${esc(s.region_name)}</td>
        <td>${s.sov_owner ? `<span class="sov-tag">${esc(s.sov_owner)}</span>` : '<span class="muted">—</span>'}</td>
        <td>${esc(s.note || '') || '<span class="muted">—</span>'}</td>
        <td class="muted" style="font-family:var(--mono); font-size:11px">${esc(added)}</td>
        <td class="center"><button class="btn btn-sm btn-ghost" type="button" data-remove-avoid="${s.system_id}">Remove</button></td>
      </tr>
    `;
  }).join('');
}

// ---------------- Admin ----------------
async function loadAdmin() {
  await Promise.all([loadStatus(), loadAdminLogs(), loadAdminChangelog()]);
  renderAdminStats();
}

function renderAdminStats() {
  const el = document.getElementById('admin-stats-grid');
  const s = state.status;
  if (!el || !s) return;
  const sdeStr = s.sde_updated_at ? s.sde_updated_at.slice(0, 16).replace('T', ' ') + 'Z' : 'Not loaded';
  el.innerHTML = `
    <div class="stat-box">
      <div class="stat-label">Contracts Snapshot</div>
      <div class="stat-value">${fmtInt(s.snapshot_dread_contracts)}</div>
      <div class="stat-sub">${fmtAge(s.snapshot_age_seconds)} · ${fmtInt(s.snapshot_total_public)} total</div>
    </div>
    <div class="stat-box">
      <div class="stat-label">Sov Map (EVE Ref)</div>
      <div class="stat-value">${fmtInt(s.sov_systems_count)} sys</div>
      <div class="stat-sub">${fmtInt(s.alliances_cached_count)} / ${fmtInt(s.alliances_total_count)} alliances labeled</div>
    </div>
    <div class="stat-box">
      <div class="stat-label">Active Incursions</div>
      <div class="stat-value">${fmtInt(s.incursion_systems)} sys</div>
      <div class="stat-sub">${fmtInt(s.ignored_systems_count)} ignored · ${fmtInt(s.warned_systems_count || 0)} warned</div>
    </div>
    <div class="stat-box">
      <div class="stat-label">Static Data (SDE)</div>
      <div class="stat-value">${s.sde_loaded ? 'Loaded' : 'Missing'}</div>
      <div class="stat-sub">${esc(sdeStr)}</div>
    </div>
  `;
}

async function loadAdminLogs() {
  const tbody = document.getElementById('admin-logs-tbody');
  if (!tbody) return;
  const logs = await apiGet('/api/admin/logs?limit=100');
  if (!logs || logs.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-state">No sync attempts logged yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = logs.map(l => {
    const ts = (l.started_at || '').slice(0, 19).replace('T', ' ');
    const stCls = l.status === 'ok' ? 'status-ok' : l.status === 'partial' ? 'status-partial' : 'status-error';
    const dur = l.duration_ms >= 1000 ? `${(l.duration_ms / 1000).toFixed(1)}s` : `${l.duration_ms}ms`;
    const summary = l.error_message
      ? esc(l.error_message)
      : `${fmtInt(l.contracts_count)} cap · ${fmtInt(l.structures_count)} struct · ${fmtInt(l.sov_systems_count)} sov · ${fmtInt(l.janice_priced_count)} Janice`;
    return `
      <tr>
        <td style="font-family:var(--mono); font-size:11px; white-space:nowrap">${esc(ts)}</td>
        <td><code>${esc(l.trigger_type)}</code></td>
        <td><span class="${stCls}">${esc(l.status)}</span></td>
        <td class="center" style="font-family:var(--mono)">${l.http_status || '—'}</td>
        <td class="muted">${esc(l.stage || '—')}</td>
        <td class="num muted">${dur}</td>
        <td style="font-size:11px">${summary}</td>
      </tr>
    `;
  }).join('');
}

async function loadAdminChangelog() {
  const el = document.getElementById('admin-changelog');
  if (!el) return;
  const data = await apiGet('/api/admin/changelog');
  const sections = data.sections || [];
  if (sections.length === 0) {
    el.innerHTML = `<div class="muted">No changelog entries found.</div>`;
    return;
  }
  el.innerHTML = sections.map(sec => {
    const items = sec.items.map(it => `<li>${esc(it).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/`([^`]+)`/g, '<code>$1</code>')}</li>`).join('');
    return `<div class="changelog-section"><h3>${esc(sec.title)}</h3><ul class="changelog-list">${items}</ul></div>`;
  }).join('');
}

// ---------------- Router ----------------
async function handleRoute() {
  const hash = location.hash || '#/contracts';
  document.getElementById('view-contracts').classList.add('hidden');
  document.getElementById('view-hulls').classList.add('hidden');
  document.getElementById('view-hull-detail').classList.add('hidden');
  document.getElementById('view-avoid').classList.add('hidden');
  document.getElementById('view-admin').classList.add('hidden');
  document.getElementById('nav-contracts').classList.remove('active');
  document.getElementById('nav-hulls').classList.remove('active');
  document.getElementById('nav-avoid').classList.remove('active');
  document.getElementById('nav-admin').classList.remove('active');

  const mHull = hash.match(/^#\/hulls\/(\d+)/);
  if (mHull) {
    state.route = 'hull-detail';
    state.hullDetailId = Number(mHull[1]);
    document.getElementById('view-hull-detail').classList.remove('hidden');
    document.getElementById('nav-hulls').classList.add('active');
    try { await loadHullDetail(state.hullDetailId); } catch (e) { showError(e.message); }
  } else if (hash.startsWith('#/hulls')) {
    state.route = 'hulls';
    document.getElementById('view-hulls').classList.remove('hidden');
    document.getElementById('nav-hulls').classList.add('active');
    try { await loadHulls(); } catch (e) { showError(e.message); }
  } else if (hash.startsWith('#/avoid')) {
    state.route = 'avoid';
    document.getElementById('view-avoid').classList.remove('hidden');
    document.getElementById('nav-avoid').classList.add('active');
    try { await loadIgnoredSystems(); } catch (e) { showError(e.message); }
  } else if (hash.startsWith('#/admin')) {
    state.route = 'admin';
    document.getElementById('view-admin').classList.remove('hidden');
    document.getElementById('nav-admin').classList.add('active');
    try { await loadAdmin(); } catch (e) { showError(e.message); }
  } else {
    state.route = 'contracts';
    document.getElementById('view-contracts').classList.remove('hidden');
    document.getElementById('nav-contracts').classList.add('active');
    renderContractsTable();
  }
}

// ---------------- Event Wiring ----------------
function wireEvents() {
  window.addEventListener('hashchange', handleRoute);

  document.getElementById('btn-refresh').addEventListener('click', () => triggerRefresh(false));
  document.getElementById('pill-update').addEventListener('click', () => {
    if (state.status && state.status.update_available) triggerRefresh(false);
    else checkForUpdate();
  });
  document.getElementById('pill-snapshot').addEventListener('click', () => checkForUpdate());

  // Skills & toggles
  document.getElementById('sel-jdc').addEventListener('change', e => updateSettings({ jdc: Number(e.target.value) }, true));
  document.getElementById('sel-jfc').addEventListener('change', e => updateSettings({ jfc: Number(e.target.value) }, true));
  document.getElementById('sel-jf').addEventListener('change', e => updateSettings({ jf: Number(e.target.value) }, true));
  document.getElementById('chk-prefer-stations').addEventListener('change', e => updateSettings({ prefer_stations: e.target.checked }, true));
  document.getElementById('chk-avoid-incursions').addEventListener('change', e => updateSettings({ avoid_incursions: e.target.checked }, true));
  document.getElementById('chk-npc-only').addEventListener('change', async e => {
    await updateSettings({ npc_only: e.target.checked }, true);
    renderDreadChips();
  });

  // Client-side filters (still persisted to SQLite!)
  let filterTimer = null;
  const saveFilterDebounced = (patch) => {
    Object.assign(state.settings, patch);
    renderContractsTable();
    clearTimeout(filterTimer);
    filterTimer = setTimeout(() => apiJson('/api/settings', 'PUT', patch).catch(() => {}), 300);
  };
  const maxJumpsInput = document.getElementById('input-max-jumps');
  const clearMaxJumpsBtn = document.getElementById('btn-clear-max-jumps');
  maxJumpsInput.addEventListener('input', e => {
    if (clearMaxJumpsBtn) clearMaxJumpsBtn.classList.toggle('hidden', e.target.value === '');
    saveFilterDebounced({ max_jumps: e.target.value === '' ? null : Number(e.target.value) });
  });
  if (clearMaxJumpsBtn) {
    clearMaxJumpsBtn.addEventListener('click', () => {
      maxJumpsInput.value = '';
      clearMaxJumpsBtn.classList.add('hidden');
      clearTimeout(filterTimer);
      if (state.settings) state.settings.max_jumps = null;
      renderContractsTable();
      apiJson('/api/settings', 'PUT', { max_jumps: null }).catch(() => {});
    });
  }
  document.getElementById('input-max-price').addEventListener('input', e => {
    saveFilterDebounced({ max_price_b: e.target.value === '' ? null : Number(e.target.value) });
  });
  document.getElementById('input-search').addEventListener('input', e => {
    saveFilterDebounced({ search: e.target.value });
  });

  // Target system autocomplete
  const targetInput = document.getElementById('target-input');
  const dropdown = document.getElementById('target-dropdown');
  targetInput.addEventListener('input', () => {
    clearTimeout(state.acTimer);
    const q = targetInput.value.trim();
    if (!q) {
      dropdown.classList.add('hidden');
      return;
    }
    state.acTimer = setTimeout(async () => {
      try {
        const items = await apiGet(`/api/systems?q=${encodeURIComponent(q)}&limit=20`);
        if (items.length === 0) {
          dropdown.innerHTML = `<div class="ac-item"><span class="muted">No matching cyno-eligible system</span></div>`;
        } else {
          dropdown.innerHTML = items.map(it => {
            const inc = it.incursion ? ' <span class="badge badge-danger">Incursion</span>' : '';
            const ign = it.ignored ? ' <span class="badge badge-danger">Ignored</span>' : '';
            const wrn = it.warned ? ` <span class="badge badge-warn" title="${esc(it.warn_note || 'Warned system')}">Warn</span>` : '';
            const sta = houseIconHtml(it.has_npc_station);
            const sov = it.sov_owner ? ` · <span class="sov-tag">${esc(it.sov_owner)}</span>` : '';
            return `<div class="ac-item" data-sys-id="${it.system_id}" data-sys-name="${esc(it.name)}">
              <div><span class="ac-name">${esc(it.name)}</span>${secBadge(it.sec_display)}${sta}${inc}${ign}${wrn}</div>
              <div class="ac-sub">${esc(it.region_name)}${sov}</div>
            </div>`;
          }).join('');
        }
        dropdown.classList.remove('hidden');
      } catch {}
    }, 150);
  });
  dropdown.addEventListener('click', e => {
    const item = e.target.closest('.ac-item[data-sys-id]');
    if (!item) return;
    dropdown.classList.add('hidden');
    updateSettings({ target_system_id: Number(item.dataset.sysId) }, true);
  });
  document.addEventListener('click', e => {
    if (!e.target.closest('.autocomplete-wrap')) dropdown.classList.add('hidden');
  });

  // Dread filter panel
  document.getElementById('btn-toggle-dreads').addEventListener('click', () => {
    document.getElementById('dread-filter-panel').classList.toggle('hidden');
  });
  document.querySelector('.dread-cat-bar').addEventListener('click', e => {
    const classesSet = new Set((state.settings && state.settings.ship_filter_classes) || []);
    const catsSet = new Set((state.settings && state.settings.ship_filter_categories) || []);
    const factionsSet = new Set((state.settings && state.settings.ship_filter_factions) || []);

    const applyDimensions = () => {
      const hasAny = classesSet.size > 0 || catsSet.size > 0 || factionsSet.size > 0;
      const nextIds = hasAny
        ? state.dreads.filter(d => matchesHullDimensions(d, classesSet, catsSet, factionsSet)).map(d => d.type_id)
        : [];
      const patch = {
        ship_filter_classes: Array.from(classesSet),
        ship_filter_categories: Array.from(catsSet),
        ship_filter_factions: Array.from(factionsSet),
        selected_dreads: nextIds,
      };
      // If dimensions selected match 0 ships, keep a sentinel or handle cleanly via empty-dim fallback
      updateSettings(patch, false).then(renderDreadChips);
    };

    const clsBtn = e.target.closest('button[data-class]');
    if (clsBtn) {
      const v = clsBtn.dataset.class;
      if (classesSet.has(v)) classesSet.delete(v); else classesSet.add(v);
      applyDimensions();
      return;
    }
    const catBtn = e.target.closest('button[data-cat]');
    if (catBtn) {
      const cat = catBtn.dataset.cat;
      if (cat === 'ALL' || cat === 'CLEAR') {
        classesSet.clear();
        catsSet.clear();
        factionsSet.clear();
        updateSettings({
          ship_filter_classes: [],
          ship_filter_categories: [],
          ship_filter_factions: [],
          selected_dreads: [],
        }, false).then(renderDreadChips);
        return;
      }
      if (catsSet.has(cat)) catsSet.delete(cat); else catsSet.add(cat);
      applyDimensions();
      return;
    }
    const facBtn = e.target.closest('button[data-faction]');
    if (facBtn) {
      const v = facBtn.dataset.faction;
      if (factionsSet.has(v)) factionsSet.delete(v); else factionsSet.add(v);
      applyDimensions();
    }
  });
  document.getElementById('dread-chips').addEventListener('click', e => {
    const btn = e.target.closest('.chip-btn[data-tid]');
    if (!btn) return;
    const tid = Number(btn.dataset.tid);
    const cur = new Set((state.settings && state.settings.selected_dreads) || []);
    if (cur.has(tid)) cur.delete(tid); else cur.add(tid);
    updateSettings({
      ship_filter_classes: [],
      ship_filter_categories: [],
      ship_filter_factions: [],
      selected_dreads: Array.from(cur),
    }, false).then(renderDreadChips);
  });

  // Contracts sorting
  document.querySelector('#contracts-table thead').addEventListener('click', e => {
    const th = e.target.closest('th[data-sort]');
    if (!th) return;
    const key = th.dataset.sort;
    if (state.sort.key === key) state.sort.dir = state.sort.dir === 'asc' ? 'desc' : 'asc';
    else state.sort = { key, dir: key === 'delta_isk' || key === 'delta_pct' || key === 'jumps' ? 'asc' : 'asc' };
    renderContractsTable();
  });

  // Delegated inline copy icon buttons across tables and drawers
  document.addEventListener('click', async e => {
    const btn = e.target.closest('button.inline-copy-btn[data-copy-text]');
    if (!btn) return;
    e.stopPropagation();
    try {
      await navigator.clipboard.writeText(btn.dataset.copyText);
      btn.classList.add('copied');
      btn.innerHTML = CHECK_SVG_SM;
      setTimeout(() => {
        btn.classList.remove('copied');
        btn.innerHTML = COPY_SVG_SM;
      }, 1200);
    } catch {}
  });

  // Contracts row expand + actions
  document.getElementById('contracts-tbody').addEventListener('click', async e => {
    const copyBtn = e.target.closest('button[data-copy-btn]');
    if (copyBtn) {
      e.stopPropagation();
      const span = copyBtn.querySelector('span');
      const origLabel = copyBtn.dataset.copyLabel || 'Copy';
      try {
        await navigator.clipboard.writeText(copyBtn.dataset.copyBtn);
        if (span) span.textContent = 'Copied!';
        setTimeout(() => { if (span) span.textContent = origLabel; }, 1500);
      } catch {}
      return;
    }
    const janiceBtn = e.target.closest('button[data-open-janice]');
    if (janiceBtn) {
      e.stopPropagation();
      const span = janiceBtn.querySelector('span');
      janiceBtn.disabled = true;
      if (span) span.textContent = 'Opening...';
      try {
        const res = await apiJson(`/api/contracts/${janiceBtn.dataset.openJanice}/janice`, 'POST', {});
        window.open(res.url, '_blank', 'noopener,noreferrer');
      } catch (err) {
        showError(`Janice appraisal failed: ${err.message}`);
      } finally {
        janiceBtn.disabled = false;
        if (span) span.textContent = 'Janice';
      }
      return;
    }
    const row = e.target.closest('tr.data-row[data-cid]');
    if (!row || hasTextSelection()) return;
    const cid = Number(row.dataset.cid);
    if (state.expandedContractIds.has(cid)) state.expandedContractIds.delete(cid);
    else state.expandedContractIds.add(cid);
    renderContractsTable();
  });

  // Hulls table sorting & click
  document.querySelector('#hulls-table thead').addEventListener('click', e => {
    const th = e.target.closest('th[data-hsort]');
    if (!th) return;
    const key = th.dataset.hsort;
    if (state.hullSort.key === key) state.hullSort.dir = state.hullSort.dir === 'asc' ? 'desc' : 'asc';
    else state.hullSort = { key, dir: 'asc' };
    renderHullsTable();
  });
  document.getElementById('hulls-tbody').addEventListener('click', async e => {
    const grpRow = e.target.closest('tr.group-header-row[data-toggle-group]');
    if (grpRow && !hasTextSelection()) {
      const key = grpRow.dataset.toggleGroup;
      const cur = new Set((state.settings && state.settings.collapsed_hull_groups) || []);
      if (cur.has(key)) cur.delete(key); else cur.add(key);
      const next = Array.from(cur);
      if (state.settings) state.settings.collapsed_hull_groups = next;
      renderHullsTable();
      apiJson('/api/settings', 'PUT', { collapsed_hull_groups: next }).catch(() => {});
      return;
    }
    const row = e.target.closest('tr.data-row[data-hull-id]');
    if (!row || hasTextSelection()) return;
    location.hash = `#/hulls/${row.dataset.hullId}`;
  });

  // Hull sample row expand
  document.getElementById('hull-samples-tbody').addEventListener('click', e => {
    const row = e.target.closest('tr.data-row[data-sample-cid]');
    if (!row || hasTextSelection()) return;
    const cid = Number(row.dataset.sampleCid);
    if (state.expandedSampleIds.has(cid)) state.expandedSampleIds.delete(cid);
    else state.expandedSampleIds.add(cid);
    if (state.hullDetailId) loadHullDetail(state.hullDetailId);
  });

  // Hull filter bar (composable multi-select: OR within dimension, AND across dimensions)
  const hullFilterBar = document.querySelector('.hull-filter-bar');
  if (hullFilterBar) {
    hullFilterBar.addEventListener('click', e => {
      if (e.target.closest('[data-hclear]') || e.target.closest('[data-hall]')) {
        state.hullFilter = { classes: new Set(), categories: new Set(), factions: new Set(), search: '' };
        const sIn = document.getElementById('input-hull-search');
        if (sIn) sIn.value = '';
        renderHullsTable();
        return;
      }
      const clsBtn = e.target.closest('button[data-hclass]');
      if (clsBtn) {
        const val = clsBtn.dataset.hclass;
        if (state.hullFilter.classes.has(val)) state.hullFilter.classes.delete(val);
        else state.hullFilter.classes.add(val);
        renderHullsTable();
        return;
      }
      const catBtn = e.target.closest('button[data-hcat]');
      if (catBtn) {
        const val = catBtn.dataset.hcat;
        if (state.hullFilter.categories.has(val)) state.hullFilter.categories.delete(val);
        else state.hullFilter.categories.add(val);
        renderHullsTable();
        return;
      }
      const facBtn = e.target.closest('button[data-hfaction]');
      if (facBtn) {
        const val = facBtn.dataset.hfaction;
        if (state.hullFilter.factions.has(val)) state.hullFilter.factions.delete(val);
        else state.hullFilter.factions.add(val);
        renderHullsTable();
      }
    });
  }
  const hullSearch = document.getElementById('input-hull-search');
  if (hullSearch) {
    hullSearch.addEventListener('input', e => {
      state.hullFilter.search = e.target.value;
      renderHullsTable();
    });
  }

  // Ignore Systems autocomplete & actions
  const avoidInput = document.getElementById('avoid-input');
  const avoidDropdown = document.getElementById('avoid-dropdown');
  if (avoidInput && avoidDropdown) {
    avoidInput.addEventListener('input', () => {
      state.avoidSelectedSystem = null;
      clearTimeout(state.avoidAcTimer);
      const q = avoidInput.value.trim();
      if (!q) { avoidDropdown.classList.add('hidden'); return; }
      state.avoidAcTimer = setTimeout(async () => {
        try {
          const items = await apiGet(`/api/systems?q=${encodeURIComponent(q)}&limit=20`);
          avoidDropdown.innerHTML = items.length === 0
            ? `<div class="ac-item"><span class="muted">No matching system</span></div>`
            : items.map(it => {
                const sta = houseIconHtml(it.has_npc_station);
                const sov = it.sov_owner ? ` · <span class="sov-tag">${esc(it.sov_owner)}</span>` : '';
                return `<div class="ac-item" data-avoid-sys-id="${it.system_id}" data-avoid-sys-name="${esc(it.name)}">
                  <div><span class="ac-name">${esc(it.name)}</span>${secBadge(it.sec_display)}${sta}</div>
                  <div class="ac-sub">${esc(it.region_name)}${sov}</div>
                </div>`;
              }).join('');
          avoidDropdown.classList.remove('hidden');
        } catch {}
      }, 150);
    });
    avoidDropdown.addEventListener('click', e => {
      const item = e.target.closest('.ac-item[data-avoid-sys-id]');
      if (!item) return;
      state.avoidSelectedSystem = { id: Number(item.dataset.avoidSysId), name: item.dataset.avoidSysName };
      avoidInput.value = item.dataset.avoidSysName;
      avoidDropdown.classList.add('hidden');
    });
  }
  const addAvoidBtn = document.getElementById('btn-add-avoid');
  if (addAvoidBtn) {
    addAvoidBtn.addEventListener('click', async () => {
      clearError();
      if (!state.avoidSelectedSystem) {
        showError('Select a system from the autocomplete dropdown first.');
        return;
      }
      const noteEl = document.getElementById('avoid-note');
      const modeEl = document.getElementById('avoid-mode');
      try {
        await apiJson('/api/ignored-systems', 'POST', {
          system_id: state.avoidSelectedSystem.id,
          note: noteEl ? noteEl.value.trim() : '',
          mode: modeEl ? modeEl.value : 'ignore',
        });
        state.avoidSelectedSystem = null;
        if (avoidInput) avoidInput.value = '';
        if (noteEl) noteEl.value = '';
        await Promise.all([loadIgnoredSystems(), loadContracts()]);
      } catch (err) {
        showError(`Failed to save system: ${err.message}`);
      }
    });
  }
  const avoidTbody = document.getElementById('avoid-tbody');
  if (avoidTbody) {
    avoidTbody.addEventListener('click', async e => {
      const toggleBtn = e.target.closest('button[data-toggle-avoid-mode]');
      if (toggleBtn) {
        const sid = Number(toggleBtn.dataset.toggleAvoidMode);
        const nextMode = toggleBtn.dataset.curMode === 'warn' ? 'ignore' : 'warn';
        const note = toggleBtn.dataset.curNote || '';
        try {
          await apiJson('/api/ignored-systems', 'POST', { system_id: sid, note, mode: nextMode });
          await Promise.all([loadIgnoredSystems(), loadContracts()]);
        } catch (err) {
          showError(`Failed to toggle mode: ${err.message}`);
        }
        return;
      }
      const btn = e.target.closest('button[data-remove-avoid]');
      if (!btn) return;
      try {
        await fetch(`/api/ignored-systems/${btn.dataset.removeAvoid}`, { method: 'DELETE' });
        await Promise.all([loadIgnoredSystems(), loadContracts()]);
      } catch (err) {
        showError(`Failed to remove system: ${err.message}`);
      }
    });
  }

  // Admin buttons
  const adminSync = document.getElementById('btn-admin-sync');
  if (adminSync) adminSync.addEventListener('click', () => triggerRefresh(false));
  const adminForceSync = document.getElementById('btn-admin-force-sync');
  if (adminForceSync) adminForceSync.addEventListener('click', () => triggerRefresh(true));
  const adminCheck = document.getElementById('btn-admin-check');
  if (adminCheck) adminCheck.addEventListener('click', async () => {
    const res = await apiGet('/api/check-update');
    if (state.status) {
      state.status.update_available = !!res.update_available;
      state.status.remote_empty = !!res.remote_empty;
      renderStatus();
    }
    if (res.remote_empty) {
      showInfo('EVE Ref latest archive is empty (< 10 KB), likely due to game/ESI downtime. Keeping cached snapshot.');
    } else {
      showInfo(res.update_available ? 'A newer EVE Ref contracts snapshot is available!' : 'Already on the latest EVE Ref snapshot.');
    }
  });
  const adminSov = document.getElementById('btn-admin-sov');
  if (adminSov) adminSov.addEventListener('click', async () => {
    adminSov.disabled = true;
    try {
      const res = await apiJson('/api/admin/sov-refresh?force=true', 'POST', {});
      showInfo(`Sov dump synced: ${fmtInt(res.sov_systems)} systems (+${res.added || 0} / ~${res.updated || 0} / -${res.removed || 0}) across ${fmtInt(res.unique_alliances)} alliances (${fmtInt(res.alliances_cached)} labeled offline).`);
      await Promise.all([loadAdmin(), loadContracts()]);
    } catch (err) {
      showError(`Sov sync failed: ${err.message}`);
    } finally {
      adminSov.disabled = false;
    }
  });
  const adminSde = document.getElementById('btn-admin-sde');
  if (adminSde) adminSde.addEventListener('click', async () => {
    adminSde.disabled = true;
    try {
      const res = await apiJson('/api/sde/update', 'POST', {});
      showInfo(`SDE updated: ${fmtInt(res.systems)} systems, ${fmtInt(res.dread_hulls)} capital hulls.`);
      await Promise.all([loadAdmin(), loadDreads()]);
    } catch (err) {
      showError(`SDE update failed: ${err.message}`);
    } finally {
      adminSde.disabled = false;
    }
  });
  const adminReloadLogs = document.getElementById('btn-admin-reload-logs');
  if (adminReloadLogs) adminReloadLogs.addEventListener('click', loadAdminLogs);
  const saveAllyBtn = document.getElementById('btn-save-ally');
  if (saveAllyBtn) saveAllyBtn.addEventListener('click', async () => {
    const idEl = document.getElementById('input-ally-id');
    const nmEl = document.getElementById('input-ally-name');
    const tgEl = document.getElementById('input-ally-ticker');
    const aid = Number(idEl.value);
    const name = nmEl.value.trim();
    const ticker = tgEl.value.trim();
    if (!aid || !name) { showError('Enter both Alliance ID and Alliance Name.'); return; }
    try {
      await apiJson('/api/admin/alliances', 'POST', { alliance_id: aid, name, ticker });
      idEl.value = ''; nmEl.value = ''; tgEl.value = '';
      showInfo(`Saved offline alliance label: ${name}${ticker ? ` <${ticker}>` : ''}.`);
      await Promise.all([loadAdmin(), loadContracts()]);
    } catch (err) {
      showError(`Failed to save alliance label: ${err.message}`);
    }
  });

  // Resizable columns for Contracts & Hull Prices tables
  initResizableTable('contracts-table', 'eve_dread_cols_contracts_v3');
  initResizableTable('hulls-table', 'eve_dread_cols_hulls_v1');
}

function initResizableTable(tableId, storageKey) {
  const table = document.getElementById(tableId);
  if (!table) return;
  const ths = Array.from(table.querySelectorAll('thead th'));
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(storageKey) || '{}') || {}; } catch {}

  const applySaved = () => {
    let any = false;
    ths.forEach((th, i) => {
      if (saved[i]) {
        th.style.width = `${saved[i]}px`;
        any = true;
      } else {
        th.style.width = '';
      }
    });
    table.style.tableLayout = any ? 'fixed' : '';
  };
  applySaved();

  ths.forEach((th, idx) => {
    if (th.querySelector('.col-resizer')) return;
    const handle = document.createElement('div');
    handle.className = 'col-resizer';
    handle.title = 'Drag to resize column (double-click to reset)';
    th.appendChild(handle);

    handle.addEventListener('click', e => e.stopPropagation());
    handle.addEventListener('dblclick', e => {
      e.stopPropagation();
      saved = {};
      try { localStorage.removeItem(storageKey); } catch {}
      applySaved();
    });

    handle.addEventListener('mousedown', e => {
      e.preventDefault();
      e.stopPropagation();
      // Lock all column widths on first drag so others don't jump
      if (table.style.tableLayout !== 'fixed') {
        ths.forEach((h, i) => {
          const w = Math.round(h.getBoundingClientRect().width);
          h.style.width = `${w}px`;
          saved[i] = w;
        });
        table.style.tableLayout = 'fixed';
      }
      const startX = e.clientX;
      const startW = th.getBoundingClientRect().width;
      handle.classList.add('resizing');

      const onMove = (ev) => {
        const nextW = Math.max(48, Math.round(startW + (ev.clientX - startX)));
        th.style.width = `${nextW}px`;
        saved[idx] = nextW;
      };
      const onUp = () => {
        handle.classList.remove('resizing');
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
        try { localStorage.setItem(storageKey, JSON.stringify(saved)); } catch {}
      };
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    });
  });
}

// ---------------- Init ----------------
async function init() {
  wireEvents();
  try {
    await loadStatus();
    await loadSettings();
    await loadDreads();
    await loadContracts();
    await handleRoute();
    checkForUpdate();
  } catch (err) {
    showError(`Initialization error: ${err.message}`);
  }
}

init();
