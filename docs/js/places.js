/* Promise ledger: Places. One page, two countries. The United States drills from the state map into a state
   and then into a county; the United Kingdom drills from the nations into a constituency on a hexagon map.
   Every view has its own address (?state=TX, ?state=TX&county=48453, ?nation=Scotland, ?seat=<GSS code>),
   so Back and shared links work. Nothing is shown that the data files do not hold. */
{
const { $, esc, fmt, pct, day, chip, link } = PL;

const S = { country: 'US', usm: 'people', cm: '2024', ukm: 'party', state: '', county: '', nation: '', region: '', seat: '', sort: 'people', dir: -1 };
const SURFACE = '#0a0e1d', NONE = '#3d4157', ENOUGH = PL.MIN_FINDINGS;
const UNIT = { LA: ['Parishes', 'parish'], AK: ['Boroughs and census areas', 'borough or census area'], DC: ['The District', 'county equivalent'], PR: ['Municipalities', 'municipality'] };
let META = null, US = null, UK = null, SUM = null, tick = 0;
let ST = { code: null };      /* the state the panels are showing */
let UKV = null;               /* everything the UK view has worked out */

const num = v => typeof v === 'number' && isFinite(v) ? v : 0;
const cnt = v => typeof v === 'number' ? v : num(v && v.n);
const plural = (n, one, many) => `${fmt(n) || '0'} ${n === 1 ? one : many || one + 's'}`;
const fold = s => String(s == null ? '' : s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
/* Party keys: one of PL.PARTY, 'Oth' for a party outside that list, '' when the roster gives no party at all. */
const pkey = k => !k ? '' : PL.PARTY[k] ? k : 'Oth';
const party = k => k === '' ? ['No party recorded', PL.OTHER] : PL.party(k);
const dot = k => `<i class="dot" style="background:${party(k)[1]}" title="${esc(party(k)[0])}"></i>`;
const one = n => (Math.round(n * 10) / 10).toFixed(1);
const getJson = u => fetch(u, { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).catch(() => null);
/* Optional files (summaries.json) are asked for unless meta.json lists the optional files that exist and leaves this one out. */
const metaReady = PL.load('meta.json');
const optional = path => metaReady.then(m => m && Array.isArray(m.optional) && !m.optional.includes(path) ? null : PL.load(path));

/* ---------- small building blocks ---------- */
/* The text colour that reads on a fill. */
const ink = hex => { const c = parseInt(hex.slice(1), 16); return ((c >> 16 & 255) * 299 + (c >> 8 & 255) * 587 + (c & 255) * 114) / 1000 > 140 ? '#0b0b0b' : '#ffffff'; };
/* One whole split by party. Each block is in the party's colour and prints the party's name and count where there
   is room (fitBars trims what does not fit); the key underneath names every party with its count. */
function partyBar(counts, fixed) {
  const m = new Map();
  for (const [k, n] of Object.entries(counts || {})) if (n > 0) m.set(pkey(k), (m.get(pkey(k)) || 0) + n);
  const rows = fixed ? fixed.filter(k => m.get(k)).map(k => [k, m.get(k)]) : [...m].sort((a, b) => b[1] - a[1] || party(a[0])[0].localeCompare(party(b[0])[0]));
  const total = rows.reduce((t, r) => t + r[1], 0); if (!total) return '';
  const says = rows.map(([k, n]) => `${party(k)[0]} ${fmt(n)} (${pct(n, total)})`).join(', ');
  return `<div class="pbar" role="img" aria-label="${esc(says)}">` + rows.map(([k, n]) => { const [nm, col] = party(k);
    return `<span style="flex:${n} 0 0;background:${col};color:${ink(col)}" title="${esc(`${nm}: ${fmt(n)} of ${fmt(total)} (${pct(n, total)})`)}" data-full="${esc(nm + ' ' + fmt(n))}" data-short="${fmt(n)}"></span>`; }).join('') + '</div>' +
    `<div class="legend pkey">${rows.map(([k, n]) => `<span class="chip round"><i style="background:${party(k)[1]}"></i>${esc(party(k)[0])} <small>${fmt(n)}</small></span>`).join('')}</div>`;
}
/* Print in each block the longest label that fits: name and count, then count alone, then nothing. */
function fitBars() {
  document.querySelectorAll('.pbar span[data-full]').forEach(s => { if (!s.offsetParent) return;
    const em = s.firstChild || s.appendChild(document.createElement('em'));
    for (const t of [s.dataset.full, s.dataset.short, '']) { em.textContent = t; if (!t || em.offsetWidth + 7 <= s.clientWidth) break; } });
}
const tally = (list, f) => { const o = {}; for (const x of list) { const k = f(x); o[k] = (o[k] || 0) + 1; } return o; };
const records = p => { const c = cnt(p.claims), m = cnt(p.promises); return p.claims === undefined && p.promises === undefined ? '' : c || m ? `${plural(c, 'fact-checked claim')} · ${plural(m, 'promise')}` : 'No records linked'; };
const who = (p, sub) => `<a class="who" href="people.html?id=${encodeURIComponent(p.id)}"><b>${dot(pkey(p.party))}${esc(p.name)}</b><span>${esc([pkey(p.party) ? PL.party(pkey(p.party))[0] : '', sub].filter(Boolean).join(' · '))}</span><span>${records(p)}${p.current === 0 || p.current === false ? ' · no longer in office' : ''}</span></a>`;
const rateText = c => chip('rating', c.rating, (PL.RT[c.rating] || PL.RT.unrated).label) + (c.rating_label ? `<small>“${esc(c.rating_label)}”</small>` : '');
function aiSummary(s) {
  if (!s || !s.text) return '';
  const b = s.basis || {}, from = [b.claims != null ? plural(num(b.claims), 'fact-check') : '', b.promises != null ? plural(num(b.promises), 'promise') : ''].filter(Boolean).join(' and ');
  return `<div class="aisum"><div class="row"><span class="ai">AI summary</span><span class="src">${[from ? 'Written from ' + from : '', s.model ? 'by ' + esc(s.model) : '', s.generated ? day(String(s.generated).slice(0, 10)) : ''].filter(Boolean).join(' · ')}. Not reviewed by a person.</span></div><p>${esc(s.text)}</p></div>`;
}
/* The mix of ratings and of promise statuses for a place, each as one bar. */
function mixes(claims, promises, name) {
  const cn = cnt(claims), pn = cnt(promises), out = [];
  if (cn) out.push(`<div class="sub"><h3>Fact-check ratings: ${plural(cn, 'claim')}</h3>${PL.share('rating', PL.RATING.map(m => ({ k: m.k, n: num(claims.ratings && claims.ratings[m.k]) })))}${PL.legend('rating', PL.RATING.filter(m => num(claims.ratings && claims.ratings[m.k])).map(m => m.k))}<p class="src">Fact-checkers choose what to check, so this mix is not a sample of everything said in or about ${esc(name)}.</p></div>`);
  if (pn) out.push(`<div class="sub"><h3>Promise statuses: ${plural(pn, 'promise')}</h3>${PL.share('status', PL.STATUS.map(m => ({ k: m.k, n: num(promises.statuses && promises.statuses[m.k]) })))}${PL.legend('status', PL.STATUS.filter(m => num(promises.statuses && promises.statuses[m.k])).map(m => m.k))}<p class="src">Each promise’s own record says who gave its status: a named tracker, or an AI assessment made from linked evidence.</p></div>`);
  return out.length ? `<div class="${out.length > 1 ? 'two' : 'sub'}">${out.join('')}</div>` : `<p>No fact-checked claims or recorded promises are tied to ${esc(name)} yet.</p>`;
}
/* A table that shows its first rows, with a button for the rest. Rows carry a button[data-i] that opens record i. */
function longTable(el, head, rows, onOpen, first = 12) {
  const draw = all => { el.innerHTML = `<div class="scroll"><table><thead><tr>${head.map(h => `<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${(all ? rows : rows.slice(0, first)).join('')}</tbody></table></div>` +
    (rows.length > first ? `<button class="mini more" type="button" aria-expanded="${all}">${all ? `Show the first ${first} only` : `Show all ${fmt(rows.length)}`}</button>` : ''); PL.rows(el); };
  el.onclick = e => { const m = e.target.closest('button.more'); if (m) { draw(m.getAttribute('aria-expanded') !== 'true'); el.querySelector('button.more').focus(); return; }
    const b = e.target.closest('button[data-i]'); if (b) onOpen(+b.dataset.i); };
  draw(false);
}
/* Plotly in a box that can also say "nothing here". */
function plot(id, traces, layout, onClick, cfg) {
  const el = $(id); if (!el || !window.Plotly) return;
  if (el.classList.contains('is-empty')) { el.classList.remove('is-empty'); el.innerHTML = ''; }
  /* the maps are for picking a place: no scroll-zoom to trap the page, no tool buttons over the shapes */
  const done = PL.draw(el, traces, layout, { scrollZoom: false, displayModeBar: false, ...(cfg || {}) });
  if (onClick && !el._bound) { el._bound = true; el.on('plotly_click', e => e && e.points && e.points[0] && onClick(e.points[0])); }
  return done;
}
function noPlot(id, msg) { const el = $(id); if (!el) return; if (window.Plotly) Plotly.purge(el); el._bound = false; el.classList.add('is-empty'); PL.empty(el, msg); const tv = $(id + '-tv'); if (tv) tv.remove(); }
const say = (id, text) => { const el = $(id); el.hidden = !text; el.textContent = text || ''; };
function scrollTo(id, block) { const el = $(id); if (el) el.scrollIntoView({ behavior: PL.reduced() ? 'auto' : 'smooth', block: block || 'start' }); }
function paintSegs() { document.querySelectorAll('.seg[data-k]').forEach(g => g.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(String(S[g.dataset.k]) === b.dataset.v)))); }

/* ---------- address ---------- */
function readUrl() {
  const q = new URLSearchParams(location.search);
  S.state = (q.get('state') || '').toUpperCase(); S.county = S.state ? (q.get('county') || '') : '';
  S.nation = q.get('nation') || ''; S.region = q.get('region') || ''; S.seat = q.get('seat') || '';
  S.country = S.state ? 'US' : (S.nation || S.region || S.seat || (q.get('country') || '').toUpperCase() === 'UK') ? 'UK' : 'US';
}
function query(v = S) {
  const q = new URLSearchParams();
  if (v.country === 'US') { if (v.state) { q.set('state', v.state); if (v.county) q.set('county', v.county); } }
  else { if (v.nation) q.set('nation', v.nation); if (v.region) q.set('region', v.region); if (v.seat) q.set('seat', v.seat); if (![...q.keys()].length) q.set('country', 'UK'); }
  const s = q.toString(); return s ? '?' + s : '';
}
const href = patch => 'places.html' + query({ ...S, ...patch });
function go(patch, then, keepFocus) {
  const prev = { ...S }; Object.assign(S, patch);
  const u = location.pathname + query();
  if (u !== location.pathname + location.search) history.pushState(null, '', u);
  return render().then(() => { if (!keepFocus) land(prev); if (then) then(); });
}
/* After a click opens or closes something, focus moves to it so that a keyboard or screen reader carries on from there. */
function land(prev) {
  const f = id => { const el = $(id); if (el && !el.closest('[hidden]')) { if (!el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1'); el.focus({ preventScroll: true }); } };
  if (S.country !== prev.country) return;
  if (S.country === 'US') { if (S.state !== prev.state) f(S.state ? 'stname' : 'ustitle'); else if (S.county !== prev.county) f(S.county ? 'county' : 'cotitle'); }
  else if (S.seat !== prev.seat) f(S.seat ? 'seat' : 'hextitle');
  else if (S.nation !== prev.nation || S.region !== prev.region) f(S.nation ? 'ntitle' : 'hextitle');
}
addEventListener('popstate', () => { PL.closeDrawer(); readUrl(); render(); });
/* Links inside the page that only change the view are followed without a reload. */
document.addEventListener('click', e => {
  const a = e.target.closest('a[data-nav]'); if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
  e.preventDefault(); const prev = { ...S }; history.pushState(null, '', a.getAttribute('href')); readUrl();
  const to = a.dataset.nav; render().then(() => { land(prev); if (to) scrollTo(to); });
});

function sections() {
  const list = S.country === 'UK' ? [['#nations', 'Nations'], ['#ukmap', 'Seats'], S.nation && !$('nation').hidden ? ['#nation', S.nation] : null]
    : S.state && ST.ok ? [['#state', ST.name], ['#office', 'Office'], ['#counties', 'Counties'], ['#statepeople', 'People'], ['#stateclaims', 'Claims'], ['#statepromises', 'Promises']]
    : [['#usmap', 'States']];
  PL.chrome('places', [...list.filter(Boolean), ['#covers', 'Coverage']]);
}

async function render() {
  const t = ++tick; paintSegs();
  $('us').hidden = S.country !== 'US'; $('uk').hidden = S.country !== 'UK';
  if (S.country === 'US') { $('usmap').hidden = !!S.state; $('usState').hidden = !S.state; await (S.state ? stateView(t) : nationView(t)); }
  else await ukView(t);
  if (t !== tick) return;
  document.title = (S.country === 'UK' ? (seatName() || S.nation || 'United Kingdom') : S.state && ST.ok ? (countyName() ? countyName() + ', ' : '') + ST.name : 'United States') + ' · Places · Promise ledger';
  sections(); fitBars();
}

/* =====================================================================================
   United States: every state
   ===================================================================================== */
const peopleN = s => { const p = s.people || {}; return num(p.federal) + num(p.state) + num(p.local); };
/* The same sum as on the Ledger page: PL.falseShare, of the fact-checks that carry any finding. */
const foundN = c => PL.findings(c && c.ratings), falseShare = c => PL.falseShare(c && c.ratings);
const MEAS = {
  people: { name: 'People in office on record', th: 'People', v: s => peopleN(s), show: v => fmt(v),
    note: 'Members of Congress, statewide officers and state legislators now in office for each state. Click a state, or pick one from the table, to open it.',
    none: 'No office-holders are on record for any state yet.' },
  claims: { name: 'Fact-checked claims', th: 'Claims', v: s => cnt(s.claims), show: v => fmt(v),
    note: 'Fact-checked claims that could be tied to a state. Many claims are national and are tied to none. Click a state, or pick one from the table, to open it.',
    none: 'No fact-checked claims have been tied to a state yet. Pick a state from the table to see who holds office there.' },
  false: { name: 'Rated false or mostly false, % of fact-checks with a finding', th: 'False or mostly false', v: s => falseShare(s.claims), show: v => v == null ? 'too few' : Math.round(v) + '%',
    note: `Of each state's fact-checks that carry any finding (all but those shown as “No rating given”), the share a fact-checker rated false or mostly false. One found misleading or unsupported is in the total and is not counted as false. Fact-checkers choose what to check, so this is not a sample of everything said in a state. States with fewer than ${ENOUGH} fact-checks that carry a finding are shown as too few.`,
    none: `No state has ${ENOUGH} or more fact-checks that carry a finding yet, so no shares are shown. Pick a state from the table to see who holds office there.` },
  promises: { name: 'Promises tracked', th: 'Promises', v: s => cnt(s.promises), show: v => fmt(v),
    note: 'Promises on record that are tied to a state. Click a state, or pick one from the table, to open it.',
    none: 'No recorded promises have been tied to a state yet. Pick a state from the table to see who holds office there.' },
};

async function nationView(t) {
  if (!US) US = await PL.load('places/us.json');
  if (t !== tick) return;
  if (!US || !Array.isArray(US.states) || !US.states.length) { $('usnote').textContent = ''; noPlot('pStates', 'The state figures (places/us.json) have not been built yet.'); $('stTable').innerHTML = ''; $('uskey').hidden = true; say('usmsg', ''); return; }
  drawStates();
}

function drawStates() {
  const L = US.states, m = MEAS[S.usm], vals = L.map(m.v), have = vals.filter(v => v != null), max = Math.max(0, ...have);
  $('usnote').textContent = m.note;
  const tip = s => `<b>${esc(s.name)}</b><br>In office on record: ${fmt(peopleN(s)) || 0}<br>Fact-checked claims: ${fmt(cnt(s.claims)) || 0}<br>` +
    (falseShare(s.claims) == null ? `Too few fact-checks with a finding for a share (${foundN(s.claims)})` : `Rated false or mostly false: ${Math.round(falseShare(s.claims))}% of the ${fmt(foundN(s.claims))} with a finding`) + `<br>Promises tracked: ${fmt(cnt(s.promises)) || 0}`;
  $('uskey').hidden = true;
  if (!have.length || !max) noPlot('pStates', m.none);
  else {
    const geo = { scope: 'usa', projection: { type: 'albers usa' }, bgcolor: 'rgba(0,0,0,0)', showlakes: false, showland: true, landcolor: '#080b16', subunitcolor: '#2f3759', showframe: false, showcoastlines: false };
    const yes = L.filter((s, i) => vals[i] != null), no = L.filter((s, i) => vals[i] == null);
    const top = S.usm === 'false' ? Math.max(10, Math.ceil(max / 10) * 10) : max;
    const traces = [{ type: 'choropleth', locationmode: 'USA-states', locations: yes.map(s => s.code), z: yes.map(m.v), text: yes.map(tip), hovertemplate: '%{text}<extra></extra>',
      colorscale: PL.SEQ, zmin: 0, zmax: top, marker: { line: { color: '#04050b', width: .8 } },
      colorbar: { orientation: 'h', y: -.04, yanchor: 'top', thickness: 8, len: .8, outlinewidth: 0, ticksuffix: S.usm === 'false' ? '%' : '', title: { text: m.name, side: 'top', font: { size: 12, color: '#c3c9e6' } } } }];
    if (no.length) { traces.push({ type: 'choropleth', locationmode: 'USA-states', locations: no.map(s => s.code), z: no.map(() => 0), text: no.map(tip), hovertemplate: '%{text}<extra></extra>',
      colorscale: [[0, NONE], [1, NONE]], showscale: false, marker: { line: { color: '#04050b', width: .8 } } });
      $('uskey').hidden = false; $('uskey').innerHTML = `<span class="chip"><i style="background:${NONE}"></i>Too few: under ${ENOUGH} fact-checks with a finding</span>`; }
    plot('pStates', traces, PL.LAY({ margin: { l: 0, r: 0, t: 0, b: 58 }, dragmode: false, geo }), p => go({ state: p.location }, () => scrollTo('state')));
  }
  /* key message: figures only */
  const tot = have.reduce((a, b) => a + b, 0), order = L.map((s, i) => [s, vals[i]]).filter(x => x[1] != null).sort((a, b) => b[1] - a[1]);
  let msg = '';
  if (order.length && max) {
    const [hi, hv] = order[0], [lo, lv] = order[order.length - 1];
    if (S.usm === 'people') msg = `${fmt(tot)} people now in office are on record across ${L.length} states and territories. ${hi.name} has the most (${fmt(hv)}: ${fmt(num(hi.people.federal))} in Congress and ${fmt(num(hi.people.state))} in state office) and ${lo.name} the fewest (${fmt(lv)}).`;
    else if (S.usm === 'false') msg = `${order.length} of ${L.length} states and territories have ${ENOUGH} or more fact-checks that carry a finding. Among them the share rated false or mostly false runs from ${Math.round(lv)}% in ${lo.name} to ${Math.round(hv)}% in ${hi.name}. The figure reflects which claims fact-checkers chose to check.`;
    else { const zero = vals.filter(v => !v).length, what = S.usm === 'claims' ? 'fact-checked claims' : 'recorded promises';
      msg = `${fmt(tot)} ${what} are tied to a state. ${hi.name} has the most (${fmt(hv)})${order[1] && order[1][1] ? `, then ${order[1][0].name} (${fmt(order[1][1])})` : ''}. ${zero ? `${zero} of ${L.length} states and territories have none.` : 'Every state and territory has at least one.'}`; }
  }
  say('usmsg', msg);
  stateTable();
}

function stateTable() {
  const cols = [['name', 'State', s => s.name], ['people', MEAS.people.th, MEAS.people.v], ['claims', MEAS.claims.th, MEAS.claims.v], ['false', MEAS.false.th, MEAS.false.v], ['promises', MEAS.promises.th, MEAS.promises.v]];
  const f = cols.find(c => c[0] === S.sort) || cols[1];
  const rows = US.states.slice().sort((a, b) => { const x = f[2](a), y = f[2](b);
    if (S.sort === 'name') return S.dir * String(x).localeCompare(String(y));
    return (x == null) - (y == null) || S.dir * ((x || 0) - (y || 0)) || a.name.localeCompare(b.name); });
  $('stTable').innerHTML = `<table><thead><tr>${cols.map(c => `<th${c[0] === 'name' ? '' : ' class="n"'} aria-sort="${c[0] === S.sort ? (S.dir > 0 ? 'ascending' : 'descending') : 'none'}"><button type="button" data-sort="${c[0]}"${c[0] === S.usm ? ' class="on"' : ''}>${esc(c[1])}<span aria-hidden="true">${c[0] === S.sort ? (S.dir > 0 ? ' ▲' : ' ▼') : ''}</span></button></th>`).join('')}</tr></thead><tbody>` +
    rows.map(s => `<tr><td><a data-nav="state" href="${esc(href({ country: 'US', state: s.code, county: '' }))}">${esc(s.name)}</a></td><td class="n">${fmt(peopleN(s)) || 0}</td><td class="n">${fmt(cnt(s.claims)) || 0}</td><td class="n">${falseShare(s.claims) == null ? '<span class="few">too few</span>' : Math.round(falseShare(s.claims)) + '%'}</td><td class="n">${fmt(cnt(s.promises)) || 0}</td></tr>`).join('') + '</tbody></table>';
}
$('stTable').addEventListener('click', e => { const b = e.target.closest('button[data-sort]'); if (!b) return;
  const k = b.dataset.sort; if (S.sort === k) S.dir = -S.dir; else { S.sort = k; S.dir = k === 'name' ? 1 : -1; }
  stateTable(); const again = $('stTable').querySelector(`button[data-sort="${k}"]`); if (again) again.focus(); });

/* =====================================================================================
   United States: one state
   ===================================================================================== */
const CHAMBER = /\b(Senate|House|Assembly|Delegates|Representatives|Legislature|Council)\b/i;
/* Which list a person belongs in. Decided from the body's name and level only. */
function groupOf(p) {
  if (p.body === 'US Senate' || p.body === 'US House') return p.body;
  if (p.level === 'state') return CHAMBER.test(p.body) ? (/\bSenate\b/i.test(p.body) ? 'upper' : /\b(Legislature|Council)\b/i.test(p.body) ? 'single' : 'lower') : 'officers';
  if (p.level === 'local') return 'local';
  return 'other';
}
const isNow = p => p.current === 1 || p.current === true;
const officeRank = p => p.body === 'Governor' ? 0 : p.body === 'Lieutenant Governor' ? 1 : 2;
const rowsToPeople = t => { const cols = t && Array.isArray(t.cols) ? t.cols : [], rows = t && Array.isArray(t.rows) ? t.rows : []; return rows.map(r => Object.fromEntries(cols.map((c, i) => [c, r[i]]))); };
const seatText = d => !d ? '' : /^\d+[A-Za-z]?$/.test(d) ? 'District ' + d : String(d);
const seatOf = p => p.body === 'US House' ? (p.district || p.body) : groupOf(p) === 'officers' || groupOf(p) === 'local' ? p.body + (p.district ? ', ' + p.district : '') : seatText(p.district) || p.body;

function stateShell(ok) { for (const id of ['office', 'counties', 'statepeople', 'stateclaims', 'statepromises']) $(id).hidden = !ok; }

async function stateView(t) {
  const code = S.state;
  if (ST.code !== code) {
    ST = { code, ok: false, name: code };
    $('crumbs').innerHTML = `<a data-nav href="places.html">United States</a><span aria-hidden="true">›</span><span>${esc(code)}</span>`;
    $('stname').textContent = ''; $('ststats').innerHTML = ''; $('stsum').innerHTML = ''; $('strate').innerHTML = ''; stateShell(false);
    const [us, sum] = await Promise.all([US || PL.load('places/us.json'), SUM || optional('summaries.json')]);
    US = us; SUM = sum;
    const list = US && Array.isArray(US.states) ? US.states : null, known = list ? list.find(s => s.code === code) : null;
    /* a state file is asked for only if the code is one the ledger lists (or the list itself is missing) */
    const d = /^[A-Z]{2}$/.test(code) && (known || !list) ? await PL.load(`places/us/${code}.json`) : null;
    if (t !== tick) return;
    if (!d || !d.state) {
      const maybe = !list && /^[A-Z]{2}$/.test(code);      /* no list of states to check the code against */
      $('stname').textContent = known ? known.name : maybe ? code : 'No such state';
      PL.empty('strate', known ? `The file for ${known.name} (places/us/${code}.json) has not been built yet.` : maybe ? `The state files have not been built yet: places/us/${code}.json is missing.` : `There is no state or territory with the code “${code}” in the ledger.`);
      ST.name = known ? known.name : code; return;
    }
    ST = { code, ok: true, name: d.state.name || code, d, people: rowsToPeople(d.people), counties: Array.isArray(d.counties) ? d.counties : [], shapes: null };
    stateShell(true); fillState();
    PL.load('promises.json').then(p => { if (ST.code === code) fillPromises('sprlist', ST.name, ST.d.promises, p); });
    topo().then(tp => { if (ST.code !== code) return; ST.shapes = tp ? countyShapes(tp, String(d.state.fips || '')) : false; if (S.state === code) { crumbs(); drawCounties(); countyPanel(); document.title = (countyName() ? countyName() + ', ' : '') + ST.name + ' · Places · Promise ledger'; } });
  }
  if (!ST.ok) return;
  crumbs(); drawCounties(); countyPanel();
}
const countyOf = fips => ST.ok ? ST.counties.find(c => c.fips === fips) || (ST.shapes && ST.shapes.names.has(fips) ? { fips, name: ST.shapes.names.get(fips), bare: true } : null) : null;
const countyName = () => { const c = S.county && countyOf(S.county); return c ? c.name : ''; };
function crumbs() {
  const c = countyName();
  $('crumbs').innerHTML = `<a data-nav href="places.html">United States</a><span aria-hidden="true">›</span>` + (c ? `<a data-nav="counties" href="${esc(href({ county: '' }))}">${esc(ST.name)}</a><span aria-hidden="true">›</span><span aria-current="page">${esc(c)}</span>` : `<span aria-current="page">${esc(ST.name)}</span>`);
}

function fillState() {
  const s = ST.d.state, P = ST.people, now = P.filter(isNow), name = ST.name;
  $('stname').textContent = name;
  const fed = now.filter(p => p.level === 'national').length, st = now.filter(p => p.level === 'state').length, former = P.length - now.length;
  $('ststats').innerHTML = [[fmt(now.length) || 0, `in office now: ${fmt(fed) || 0} in Congress, ${fmt(st) || 0} in state office${now.length - fed - st ? `, ${fmt(now.length - fed - st)} in local office` : ''}`], [fmt(former) || 0, `former office-holder${former === 1 ? '' : 's'} since 2016`],
    [fmt(cnt(s.claims)) || 0, `fact-checked claim${cnt(s.claims) === 1 ? '' : 's'} tied to ${name}`], [fmt(cnt(s.promises)) || 0, `promise${cnt(s.promises) === 1 ? '' : 's'} on record`], [fmt(ST.counties.length || num(s.counties)) || 0, (UNIT[ST.code] || ['Counties'])[0].toLowerCase().replace('the district', 'county equivalent')]]
    .map(([b, l]) => `<div class="stat"><b>${b}</b>${esc(l)}</div>`).join('');
  $('stsum').innerHTML = aiSummary(SUM && SUM.places && SUM.places['US-' + ST.code]);
  $('strate').innerHTML = mixes(s.claims, s.promises, name);

  /* officers */
  const officers = now.filter(p => groupOf(p) === 'officers').sort((a, b) => officeRank(a) - officeRank(b) || a.body.localeCompare(b.body) || a.name.localeCompare(b.name));
  if (s.governor && s.governor.id && !officers.some(p => p.id === s.governor.id)) officers.unshift({ ...s.governor, body: 'Governor', current: 1 });
  $('officers').innerHTML = officers.length ? `<h3>Statewide officers</h3><div class="people">${officers.map(p => who(p, p.body)).join('')}</div>` : `<div class="empty">No governor or other statewide officer is in the roster for ${esc(name)} yet.</div>`;

  /* party make-up, people now in office */
  const sen = now.filter(p => p.body === 'US Senate'), rep = now.filter(p => p.body === 'US House'), blocks = [];
  if (sen.length + rep.length) blocks.push([`Delegation to Congress`, `${plural(sen.length + rep.length, 'member')} on record: ${plural(sen.length, 'senator')} and ${plural(rep.length, 'representative')}`, [...sen, ...rep]]);
  const chambers = new Map();
  for (const p of now) { const g = groupOf(p); if (g === 'upper' || g === 'lower' || g === 'single') { if (!chambers.has(p.body)) chambers.set(p.body, { g, list: [] }); chambers.get(p.body).list.push(p); } }
  const rank = { upper: 0, single: 1, lower: 2 };
  [...chambers].sort((a, b) => rank[a[1].g] - rank[b[1].g] || a[0].localeCompare(b[0])).forEach(([body, c]) => blocks.push([body, `${plural(c.list.length, 'member')} on record`, c.list]));
  $('makeup').innerHTML = blocks.length ? blocks.map(([h, sub, list]) => `<div class="sub"><h3>${esc(h)} <small>${esc(sub)}</small></h3>${partyBar(tally(list, p => pkey(p.party)))}</div>`).join('') +
    `<p class="msg">Largest group among those in office: ${blocks.map(([h, , list]) => { const t = Object.entries(tally(list, p => pkey(p.party))).sort((a, b) => b[1] - a[1]), where = h === 'Delegation to Congress' ? 'delegation to Congress' : h;
      return t.length > 1 && t[0][1] === t[1][1] ? `level at ${fmt(t[0][1])} each in the ${esc(where)}` : `${esc(party(t[0][0])[0])} with ${fmt(t[0][1])} of ${fmt(list.length)} in the ${esc(where)}`; }).join('; ')}.</p>` +
    `<p class="src">Counts are of people in the roster who are in office now, so a vacant seat is simply missing.</p>` : `<div class="empty">Nobody now in office is in the roster for ${esc(name)} yet.</div>`;

  /* people, grouped by body */
  const order = ['US Senate', 'US House', 'officers', 'upper', 'single', 'lower', 'local', 'other'], groups = new Map();
  for (const p of P) { const g = groupOf(p), title = g === 'officers' ? 'Statewide officers' : g === 'local' ? (p.body === 'Mayor' ? 'Mayors' : 'Local office') : g === 'other' ? 'Other offices' : p.body, k = order.indexOf(g) + '|' + title;
    if (!groups.has(k)) groups.set(k, [title, []]); groups.get(k)[1].push(p); }
  $('sptitle').textContent = `People on record in ${name}`;
  mountPeople($('splist'), [...groups].sort((a, b) => a[0].localeCompare(b[0], 'en', { numeric: true })).map(x => x[1]), `No people are in the roster for ${name} yet.`);

  /* newest claims */
  const claims = Array.isArray(ST.d.claims) ? ST.d.claims : [];
  $('sctitle').textContent = `Newest fact-checked claims tied to ${name}`;
  if (!claims.length) PL.empty('sclist', `No fact-checked claims are tied to ${name} yet.`);
  else longTable($('sclist'), ['Checked', 'Claim', 'Rating', 'Fact-checker'], claims.map((c, i) => `<tr><td class="d">${day(c.reviewed_on || c.said_on)}</td><td><button class="open" type="button" data-open data-i="${i}">${esc(PL.short(c.text, 200))}</button><small>${esc(c.speaker || 'Unattributed')}</small></td><td>${rateText(c)}</td><td>${link(c.url, c.checker || PL.host(c.url))}</td></tr>`),
    i => claims[i] && PL.drawer(PL.claimHtml(claims[i])));

  $('sprtitle').textContent = `Promises tied to ${name}`;
  $('sprlist').innerHTML = (ST.d.promises || []).length ? '<p class="src">Loading the promises…</p>' : `<div class="empty">No recorded promises are tied to ${esc(name)} yet.</div>`;

  /* counties: the list for the keyboard, the map follows when the shapes arrive */
  const unit = UNIT[ST.code] || ['Counties', 'county'];
  $('cotitle').textContent = ST.code === 'DC' ? 'The District of Columbia' : `${unit[0]} of ${name}`;
  $('conote').textContent = `How each ${unit[1]} voted for president. This is context about the place: nothing on this site tests whether its vote has any bearing on what its representatives say or do.`;
  $('colab').textContent = unit[1][0].toUpperCase() + unit[1].slice(1);
  noPlot('pCounty', 'Loading the county outlines…'); $('cokey').innerHTML = ''; say('comsg', '');
}

/* The promises of a state or a nation: `ids` are the ones its place file lists, in order. */
function fillPromises(box, name, ids, all) {
  if (!ids || !ids.length) return;
  if (!all || !Array.isArray(all.promises)) return PL.empty(box, `${plural(ids.length, 'promise')} ${ids.length === 1 ? 'is' : 'are'} tied to ${name}, but the promise file (promises.json) could not be loaded.`);
  const by = new Map(all.promises.map(p => [p.id, p])), list = ids.map(i => by.get(i)).filter(Boolean), lost = ids.length - list.length;
  if (!list.length) return PL.empty(box, `${plural(ids.length, 'promise')} ${ids.length === 1 ? 'is' : 'are'} tied to ${name}, but none could be found in promises.json.`);
  $(box).innerHTML = PL.share('status', PL.STATUS.map(m => ({ k: m.k, n: list.filter(p => (PL.ST[p.status] ? p.status : 'not-rated') === m.k).length }))) + PL.legend('status', PL.STATUS.filter(m => list.some(p => (PL.ST[p.status] ? p.status : 'not-rated') === m.k)).map(m => m.k)) +
    `<div id="${box}-t"></div>` + (lost ? `<p class="src">${plural(lost, 'promise')} listed for ${esc(name)} could not be found in promises.json and ${lost === 1 ? 'is' : 'are'} not shown.</p>` : '');
  longTable($(box + '-t'), ['Promise', 'Made by', 'Status, and who gave it', 'Source', 'Updated'], list.map((p, i) => `<tr><td><button class="open" type="button" data-open data-i="${i}">${esc(PL.short(p.title, 160))}</button></td><td>${esc(p.made_by || '')}</td><td>${PL.statusCell(p)}</td><td>${PL.statusSource(p)}</td><td class="d">${day(p.updated_on)}</td></tr>`),
    i => list[i] && PL.drawer(PL.promiseHtml(list[i])));
}

/* A list of people as cards under headings, with a name filter and two switches. `groups` is [[title, people]].
   A long group shows its first cards and a button for the rest; typing a name searches all of them. */
const GROUP_FIRST = 24;
function mountPeople(el, groups, none) {
  const total = groups.reduce((t, g) => t + g[1].length, 0);
  if (!total) return PL.empty(el, none);
  const st = { q: '', cur: groups.some(g => g[1].some(isNow)), rec: false, open: new Set() }, keys = new Map();
  el.innerHTML = `<div class="row tools"><input type="search" placeholder="Filter by name or district" aria-label="Filter people by name or district"><button class="mini" type="button" data-t="cur" aria-pressed="${st.cur}">In office now</button><button class="mini" type="button" data-t="rec" aria-pressed="false">Has records</button><span class="src" data-count aria-live="polite"></span></div><div class="groups" data-list></div>`;
  const key = p => keys.get(p) || keys.set(p, fold(p.name + ' ' + (p.district || '') + ' ' + p.body)).get(p);
  const paint = () => { let shown = 0;
    const html = groups.map(([title, list], gi) => { const hit = list.filter(p => (!st.cur || isNow(p)) && (!st.rec || cnt(p.claims) + cnt(p.promises) > 0) && (!st.q || key(p).includes(st.q)));
      if (!hit.length) return ''; shown += hit.length;
      const cards = hit.slice().sort((a, b) => isNow(b) - isNow(a) || officeRank(a) - officeRank(b) || (a.body === b.body ? 0 : String(a.body).localeCompare(String(b.body))) || String(a.district || '').localeCompare(String(b.district || ''), 'en', { numeric: true }) || a.name.localeCompare(b.name));
      const all = st.q || st.open.has(gi) || cards.length <= GROUP_FIRST + 6;
      return `<div class="sub"><h3>${esc(title)} <small>${fmt(hit.length)}</small></h3><div class="people">${(all ? cards : cards.slice(0, GROUP_FIRST)).map(p => who(p, seatOf(p))).join('')}</div>${cards.length > GROUP_FIRST + 6 && !st.q ? `<button class="mini more" type="button" data-g="${gi}" aria-expanded="${st.open.has(gi)}">${st.open.has(gi) ? `Show the first ${GROUP_FIRST} only` : `Show all ${fmt(cards.length)}`}</button>` : ''}</div>`; }).join('');
    el.querySelector('[data-list]').innerHTML = html || `<div class="empty">Nobody matches. ${st.rec ? 'Turn off “Has records” to see everyone in the roster.' : 'Try a shorter name, or turn off “In office now”.'}</div>`;
    el.querySelector('[data-count]').textContent = `${fmt(shown) || 0} of ${fmt(total)} shown`; };
  el.querySelector('input').addEventListener('input', debounce(e => { st.q = fold(e.target.value.trim()); paint(); }, 120));
  el.querySelectorAll('button[data-t]').forEach(b => b.onclick = () => { st[b.dataset.t] = !st[b.dataset.t]; b.setAttribute('aria-pressed', String(st[b.dataset.t])); paint(); });
  el.querySelector('[data-list]').onclick = e => { const b = e.target.closest('button[data-g]'); if (!b) return; const g = +b.dataset.g; st.open.has(g) ? st.open.delete(g) : st.open.add(g); paint(); const again = el.querySelector(`button[data-g="${g}"]`); if (again) again.focus(); };
  paint();
}

/* ---------- county shapes ---------- */
let TOPO = null;
const topo = () => TOPO || (TOPO = getJson('topojson/us-counties-10m.json'));
/* TopoJSON to GeoJSON for the geometries of one object that pass `keep`. Arcs are stored as quantised steps;
   a negative index means the arc is walked backwards. */
function topoFeatures(tp, name, keep) {
  const tf = tp.transform, memo = new Map();
  const arc = i => { const k = i < 0 ? ~i : i; let pts = memo.get(k);
    if (!pts) { let x = 0, y = 0; pts = tp.arcs[k].map(p => tf ? [(x += p[0]) * tf.scale[0] + tf.translate[0], (y += p[1]) * tf.scale[1] + tf.translate[1]] : [p[0], p[1]]); memo.set(k, pts); }
    return i < 0 ? pts.slice().reverse() : pts; };
  const ring = ids => { const out = []; ids.forEach((i, n) => { const pts = arc(i); for (let j = n ? 1 : 0; j < pts.length; j++) out.push(pts[j]); }); return out; };
  const geom = g => g.type === 'Polygon' ? { type: 'Polygon', coordinates: g.arcs.map(ring) } : g.type === 'MultiPolygon' ? { type: 'MultiPolygon', coordinates: g.arcs.map(p => p.map(ring)) } : null;
  const obj = tp.objects && tp.objects[name];
  return (obj && obj.geometries || []).filter(keep).map(g => ({ type: 'Feature', id: String(g.id), properties: g.properties || {}, geometry: geom(g) })).filter(f => f.geometry);
}
function countyShapes(tp, fips2) {
  if (!fips2) return false;
  const features = topoFeatures(tp, 'counties', g => String(g.id).padStart(5, '0').slice(0, 2) === fips2);
  if (!features.length) return false;
  /* Alaska's western Aleutians lie across the 180th meridian: keep them beside the rest of the state. */
  const each = f => { (f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates).forEach(poly => poly.forEach(r => r.forEach(f2))); };
  let wrap = false, x0 = 999, x1 = -999, y0 = 99, y1 = -99;
  let f2 = p => { if (p[0] > 0) wrap = true; };
  features.forEach(each);
  f2 = p => { if (wrap && p[0] > 0) p[0] -= 360; if (p[0] < x0) x0 = p[0]; if (p[0] > x1) x1 = p[0]; if (p[1] < y0) y0 = p[1]; if (p[1] > y1) y1 = p[1]; };
  features.forEach(each);
  return { geojson: { type: 'FeatureCollection', features }, ids: features.map(f => f.id), names: new Map(features.map(f => [f.id, f.properties.name || f.id])), box: [x0, y0, x1, y1] };
}
/* Plotly asks for a base map whenever a choropleth is on a geo plot. The county map draws no base layer, so an
   empty one is registered here and nothing is fetched. */
function baseStub() {
  const A = window.PlotlyGeoAssets = window.PlotlyGeoAssets || { topojson: {} }, none = { type: 'GeometryCollection', geometries: [] };
  if (!A.topojson.world_110m) A.topojson.world_110m = { type: 'Topology', arcs: [], transform: { scale: [1, 1], translate: [0, 0] }, objects: { coastlines: none, land: none, ocean: none, lakes: none, rivers: none, countries: none, subunits: none } };
}
const D = party('D'), R = party('R');
const LEAD = [[0, D[1]], [.5, '#262a3d'], [1, R[1]]], LEAD_MAX = 60;
const pres = (c, y) => { const r = c && c.pres && c.pres[y]; return r && num(r.total) > 0 ? r : null; };
const lead = r => 100 * (num(r.R) - num(r.D)) / r.total;      /* above zero: Republican lead; below: Democratic lead */
const leadText = v => Math.abs(v) < .05 ? 'Level' : `${v < 0 ? D[0] : R[0]} lead of ${one(Math.abs(v))} points`;
const leadShort = v => Math.abs(v) < .05 ? 'Level' : `${v < 0 ? 'D' : 'R'} +${one(Math.abs(v))}`;
const share = (n, t) => one(100 * n / t) + '%';

function drawCounties() {
  if (!ST.ok) return;
  const unit = UNIT[ST.code] || ['Counties', 'county'], C = ST.counties, byFips = new Map(C.map(c => [c.fips, c]));
  /* the list, for keyboards and for counties the map cannot show */
  const sel = $('cosel'), names = new Map(C.map(c => [c.fips, c.name]));
  if (ST.shapes) for (const [id, n] of ST.shapes.names) if (!names.has(id)) names.set(id, n);
  sel.innerHTML = `<option value="">Choose a ${esc(unit[1])}</option>` + [...names].sort((a, b) => a[1].localeCompare(b[1])).map(([f, n]) => `<option value="${esc(f)}">${esc(n)}</option>`).join('');
  sel.value = names.has(S.county) ? S.county : '';
  const year = S.cm, hasYear = year !== 'none' && C.some(c => pres(c, year));
  if (ST.shapes === null) return;
  if (!ST.shapes) { noPlot('pCounty', C.length ? `The county outlines (topojson/us-counties-10m.json) could not be loaded. Choose a ${unit[1]} from the list instead.` : `No counties are on record for ${ST.name} yet.`); $('cokey').innerHTML = ''; }
  else {
    baseStub();
    const sh = ST.shapes, ids = sh.ids;
    const tip = id => { const c = byFips.get(id), nm = esc(sh.names.get(id)); if (!c) return `<b>${nm}</b><br>No figures on record`;
      return `<b>${esc(c.name || nm)}</b>` + ['2024', '2020', '2016'].map(y => { const r = pres(c, y); return r ? `<br>${y}: ${D[0]} ${share(num(r.D), r.total)}, ${R[0]} ${share(num(r.R), r.total)}. ${leadText(lead(r))}` : ''; }).join('') + (['2024', '2020', '2016'].some(y => pres(c, y)) ? '' : '<br>No presidential result on record'); };
    const withV = hasYear ? ids.filter(i => pres(byFips.get(i), year)) : [], without = ids.filter(i => !withV.includes(i));
    const pick = () => ({ color: SURFACE, width: .6 });
    const traces = [];
    if (withV.length) traces.push({ type: 'choropleth', geojson: sh.geojson, featureidkey: 'id', locations: withV, z: withV.map(i => Math.max(-LEAD_MAX, Math.min(LEAD_MAX, lead(pres(byFips.get(i), year))))), text: withV.map(tip), hovertemplate: '%{text}<extra></extra>',
      colorscale: LEAD, zmin: -LEAD_MAX, zmax: LEAD_MAX, zmid: 0, marker: { line: pick() },
      colorbar: { orientation: 'h', y: -.02, yanchor: 'top', thickness: 8, len: .86, outlinewidth: 0, tickvals: [-60, -30, 0, 30, 60], ticktext: ['D +60', 'D +30', 'Level', 'R +30', 'R +60'], title: { text: `${year} presidential vote: lead in points`, side: 'top', font: { size: 12, color: '#c3c9e6' } } } });
    if (without.length) traces.push({ type: 'choropleth', geojson: sh.geojson, featureidkey: 'id', locations: without, z: without.map(() => 0), text: without.map(tip), hovertemplate: '%{text}<extra></extra>',
      colorscale: [[0, hasYear ? NONE : '#1b2244'], [1, hasYear ? NONE : '#1b2244']], showscale: false, marker: { line: hasYear ? pick() : { color: '#55608f', width: .7 } } });
    if (ids.includes(S.county)) traces.push({ type: 'choropleth', geojson: sh.geojson, featureidkey: 'id', locations: [S.county], z: [0], text: [tip(S.county)], hovertemplate: '%{text}<extra></extra>',
      colorscale: [[0, 'rgba(0,0,0,0)'], [1, 'rgba(0,0,0,0)']], showscale: false, marker: { line: { color: '#d9b25f', width: 3 } } });
    /* An equal-area conic projection centred on the state. Plotly fits the map inside the box of the longitude and
       latitude ranges, so those are set to the state's own extent rather than left at the whole world. */
    const [x0, y0, x1, y1] = sh.box, dx = Math.max(x1 - x0, .02), dy = Math.max(y1 - y0, .02);
    plot('pCounty', traces, PL.LAY({ margin: { l: 0, r: 0, t: 0, b: withV.length ? 58 : 6 }, dragmode: false,
      geo: { visible: false, bgcolor: 'rgba(0,0,0,0)', fitbounds: 'locations', lonaxis: { range: [x0 - dx * .04, x1 + dx * .04] }, lataxis: { range: [y0 - dy * .04, y1 + dy * .04] }, center: { lon: (x0 + x1) / 2, lat: (y0 + y1) / 2 },
        projection: { type: 'albers', parallels: [y0 + dy / 6, y1 - dy / 6], rotation: { lon: (x0 + x1) / 2 } } } }),
      p => go({ county: String(p.location) }, () => { if (innerWidth <= 860) scrollTo('county'); }));
    $('cokey').innerHTML = hasYear ? `<span class="chip round"><i style="background:${D[1]}"></i>${D[0]} lead</span><span class="chip round"><i style="background:${R[1]}"></i>${R[0]} lead</span><span class="src">in points: the gap between the two parties' shares of all votes cast. Darker means closer; the scale stops at ${LEAD_MAX}.</span>` + (without.length ? `<span class="chip"><i style="background:${NONE}"></i>No ${year} result on record</span>` : '')
      : year === 'none' ? '' : `<span class="src">No ${year} presidential results by ${esc(unit[1])} are on record for ${esc(ST.name)}, so only the outlines are drawn.${(() => { const ys = ['2024', '2020', '2016'].filter(y => C.some(c => pres(c, y))); return ys.length ? ` Results are on record for ${ys.reverse().join(' and ')}.` : ''; })()}</span>`;
    const lost = C.filter(c => !sh.names.has(c.fips)).length;
    if (lost) $('cokey').innerHTML += `<span class="src">${plural(lost, unit[1], unit[1] === 'county' ? 'counties' : undefined)} in the data ${lost === 1 ? 'has' : 'have'} no outline in the map file and can only be opened from the list.</span>`;
  }
  /* key message and the table twin */
  if (hasYear) {
    const got = C.filter(c => pres(c, year)).map(c => [c, lead(pres(c, year))]), dem = got.filter(x => x[1] < 0), rep = got.filter(x => x[1] > 0);
    const wide = got.slice().sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))[0], close = got.slice().sort((a, b) => Math.abs(a[1]) - Math.abs(b[1]))[0];
    const tv = got.reduce((t, x) => t + x[0].pres[year].total, 0), td = got.reduce((t, x) => t + num(x[0].pres[year].D), 0), trr = got.reduce((t, x) => t + num(x[0].pres[year].R), 0);
    say('comsg', got.length === 1 ? `In ${year}, ${got[0][0].name} voted ${D[0]} ${share(td, tv)}, ${R[0]} ${share(trr, tv)}. ${leadText(got[0][1])}.`
      : `In ${year} the ${D[0]} candidate led in ${plural(dem.length, unit[1], unit[1] === 'county' ? 'counties' : undefined)} and the ${R[0]} candidate in ${fmt(rep.length) || 0}, out of ${fmt(got.length)} with a result. Across them the vote was ${D[0]} ${share(td, tv)}, ${R[0]} ${share(trr, tv)}. Widest gap: ${wide[0].name} (${leadText(wide[1])}). Closest: ${close[0].name} (${leadText(close[1])}).`);
  } else say('comsg', '');
  if (ST.shapes && C.length && $('pCounty') && !$('pCounty').classList.contains('is-empty'))
    PL.tableView('pCounty', [unit[1][0].toUpperCase() + unit[1].slice(1), ...['2016', '2020', '2024'].flatMap(y => [`${y} ${D[0]}`, `${y} ${R[0]}`, `${y} all votes`])],
      C.slice().sort((a, b) => a.name.localeCompare(b.name)).map(c => [c.name, ...['2016', '2020', '2024'].flatMap(y => { const r = pres(c, y); return r ? [num(r.D), num(r.R), r.total] : ['', '', '']; })]));
}
$('cosel').addEventListener('change', e => go({ county: e.target.value }, null, true));

/* Districts are compared as written, after dropping the word "district", punctuation and leading zeros. */
const dkey = s => fold(s).replace(/\b(congressional|district|at[- ]large)\b/g, m => /at/.test(m) ? 'al' : '').replace(/[^a-z0-9]+/g, ' ').trim().split(' ').map(w => w.replace(/^0+(?=\d)/, '')).join(' ').replace(/^([a-z]{2}) (0|98|al)$/, '$1 al');

function countyPanel() {
  const el = $('county'); if (!ST.ok) return;
  const unit = UNIT[ST.code] || ['Counties', 'county'];
  if (!S.county) return void (el.innerHTML = `<div class="empty">Pick a ${esc(unit[1])} on the map or from the list to see how it voted and who represents it.</div>`);
  const c = countyOf(S.county);
  if (!c) return void (el.innerHTML = `<div class="empty">There is no ${esc(unit[1])} with the code “${esc(S.county)}” in ${esc(ST.name)}.</div>`);
  const years = ['2016', '2020', '2024'].filter(y => pres(c, y));
  const bars = years.map(y => { const r = pres(c, y), d = num(r.D), rr = num(r.R), o = Math.max(0, r.total - d - rr);
    return `<div class="yr"><b>${y}</b><div class="pbar mid" role="img" aria-label="${esc(`${y}: ${D[0]} ${share(d, r.total)}, other candidates ${share(o, r.total)}, ${R[0]} ${share(rr, r.total)}`)}">` +
      [[d, D[1], D[0]], [o, PL.OTHER, 'Other candidates'], [rr, R[1], R[0]]].filter(x => x[0] > 0).map(([n, col, nm]) => `<span style="flex:${n} 0 0;background:${col};color:${ink(col)}" title="${esc(`${nm}: ${fmt(n)} votes (${share(n, r.total)})`)}" data-full="${share(n, r.total)}" data-short=""></span>`).join('') + '</div></div>'; }).join('');
  const cell = (y, f) => { const r = pres(c, y), d = num(r.D), rr = num(r.R), n = f === 'D' ? d : f === 'R' ? rr : Math.max(0, r.total - d - rr); return `<td class="n">${fmt(n) || 0}<small>${share(n, r.total)}</small></td>`; };
  const table = years.length ? `<div class="scroll"><table class="small"><thead><tr><th></th>${years.map(y => `<th class="n">${y}</th>`).join('')}</tr></thead><tbody>` +
    [[D[0], 'D'], [R[0], 'R'], ['Other candidates', 'O']].map(([nm, f]) => `<tr><th scope="row">${esc(nm)}</th>${years.map(y => cell(y, f)).join('')}</tr>`).join('') +
    `<tr><th scope="row">All votes</th>${years.map(y => `<td class="n">${fmt(pres(c, y).total)}</td>`).join('')}</tr><tr><th scope="row">Lead, points</th>${years.map(y => `<td class="n"><abbr title="${esc(leadText(lead(pres(c, y))))}">${leadShort(lead(pres(c, y)))}</abbr></td>`).join('')}</tr></tbody></table></div>` : '';
  /* who represents it */
  const now = ST.people.filter(isNow), sens = now.filter(p => p.body === 'US Senate'), govs = now.filter(p => p.body === 'Governor');
  const card = (p, sub) => who(p, sub);
  const match = (list, labels) => labels.map(l => [l, list.filter(p => dkey(p.district) === dkey(l) || dkey(ST.code + ' ' + p.district) === dkey(l))]);
  const parts = [];
  const hasCd = Array.isArray(c.cds), hasU = Array.isArray(c.sldu), hasL = Array.isArray(c.sldl);
  if (hasCd) { const m = match(now.filter(p => p.body === 'US House'), c.cds);
    parts.push(`<h4>US House: ${plural(c.cds.length, 'district')} ${c.cds.length === 1 ? 'covers' : 'overlap'} this ${esc(unit[1])}</h4>` + (m.some(x => x[1].length) ? `<div class="people">${m.flatMap(([l, ps]) => ps.map(p => card(p, 'US House, ' + l))).join('')}</div>` : '') +
      m.filter(x => !x[1].length).map(([l]) => `<p class="src">${esc(l)}: no sitting member on record.</p>`).join('')); }
  parts.push(`<h4>Statewide</h4>` + (sens.length + govs.length ? `<div class="people">${[...govs.map(p => card(p, 'Governor')), ...sens.map(p => card(p, 'US Senate'))].join('')}</div>` : `<p class="src">No sitting governor or US senator is on record for ${esc(ST.name)}.</p>`));
  for (const [has, labels, kinds, word] of [[hasU, c.sldu, ['upper', 'single'], 'State senate'], [hasL, c.sldl, ['lower'], 'State house']]) {
    if (!has || !labels.length) continue;
    const list = now.filter(p => kinds.includes(groupOf(p))), body = list.length ? list[0].body : word, m = match(list, labels);
    parts.push(`<h4>${esc(body)}: ${plural(labels.length, 'district')}</h4>` + (m.some(x => x[1].length) ? `<div class="people">${m.flatMap(([l, ps]) => ps.map(p => card(p, `${p.body}, district ${l}`))).join('')}</div>` : '') +
      (m.filter(x => !x[1].length).length ? `<p class="src">No sitting member on record for ${m.filter(x => !x[1].length).length === 1 ? 'district' : 'districts'} ${m.filter(x => !x[1].length).map(x => esc(x[0])).join(', ')}.</p>` : ''));
  }
  const gap = !hasCd && !hasU && !hasL ? `District boundaries for this ${unit[1] === 'county' ? 'county' : 'place'} have not been loaded yet, so only statewide office-holders are shown.`
    : !hasCd ? 'Congressional district boundaries for this place have not been loaded yet, so its US House members are not listed.' : !hasU && !hasL ? 'State legislative district boundaries for this place have not been loaded yet, so its state legislators are not listed.' : '';
  el.innerHTML = `<div class="row between"><h3 class="big">${esc(c.name)}${ST.code === 'DC' ? '' : ', ' + esc(ST.name)}</h3><a class="mini" data-nav href="${esc(href({ county: '' }))}">Close</a></div>
    <p class="src">${esc(unit[1][0].toUpperCase() + unit[1].slice(1))} code ${esc(c.fips)}</p>
    <h4>Presidential results</h4>${years.length ? `<div class="yrs">${bars}</div><div class="legend pkey"><span class="chip round"><i style="background:${D[1]}"></i>${D[0]}</span><span class="chip round"><i style="background:${PL.OTHER}"></i>Other candidates</span><span class="chip round"><i style="background:${R[1]}"></i>${R[0]}</span><span class="src">Share of all votes; the tick marks half. In the table, D is a ${D[0]} lead and R a ${R[0]} lead.</span></div>${table}` : `<div class="empty">No presidential results are on record for this ${esc(unit[1])}.</div>`}
    <h4 class="rule">Who represents this ${esc(unit[1] === 'county' ? 'county' : 'place')}</h4>${gap ? `<p class="note">${esc(gap)}</p>` : ''}${parts.join('')}`;
  fitBars();
}

/* =====================================================================================
   United Kingdom
   ===================================================================================== */
let HEX = null;
const hexjson = () => HEX || (HEX = getJson('topojson/uk-constituencies.hexjson'));
const seatName = () => { const s = UKV && S.seat && UKV.byGss.get(S.seat); return s ? s.name : ''; };
/* Centre of a hexagon whose corners are 1 from its centre. Rows count upwards in a HexJSON file. */
function hexXY(q, r, layout) {
  const W = Math.sqrt(3), oddR = Math.abs(r) % 2 === 1, oddQ = Math.abs(q) % 2 === 1;
  switch (layout) {
    case 'even-r': return [W * (q + (oddR ? 0 : .5)), -1.5 * r];
    case 'odd-q': return [1.5 * q, -W * (r + (oddQ ? .5 : 0))];
    case 'even-q': return [1.5 * q, -W * (r + (oddQ ? 0 : .5))];
    default: return [W * (q + (oddR ? .5 : 0)), -1.5 * r];           /* odd-r */
  }
}
const hexPath = (x, y, flat, k) => { let d = ''; for (let i = 0; i < 6; i++) { const a = Math.PI / 180 * (60 * i + (flat ? 0 : 30)); d += (i ? 'L' : 'M') + (k * (x + Math.cos(a))).toFixed(1) + ' ' + (k * (y + Math.sin(a))).toFixed(1); } return d + 'Z'; };
/* A colour from the one-hue scale for t between 0 and 1. */
function seq(t) {
  const s = PL.SEQ; t = Math.max(0, Math.min(1, t)); let i = 1; while (i < s.length - 1 && t > s[i][0]) i++;
  const a = s[i - 1], b = s[i], f = (t - a[0]) / (b[0] - a[0] || 1), h = c => [1, 3, 5].map(j => parseInt(c.slice(j, j + 2), 16)), ca = h(a[1]), cb = h(b[1]);
  return '#' + ca.map((v, j) => Math.round(v + (cb[j] - v) * f).toString(16).padStart(2, '0')).join('');
}

async function ukView(t) {
  if (!UKV) {
    const [uk, hx, commons, devo, sum] = await Promise.all([PL.load('places/uk.json'), hexjson(), PL.load('people/uk-commons.json'), PL.load('people/uk-devolved.json'), SUM || optional('summaries.json')]);
    if (t !== tick) return;
    UK = uk; SUM = sum;
    if (!UK || !Array.isArray(UK.constituencies)) { PL.empty('ntiles', 'The UK figures (places/uk.json) have not been built yet.'); $('ukmap').hidden = true; $('nation').hidden = true; $('ukcrumbs').innerHTML = ''; return; }
    const seats = UK.constituencies.map(s => ({ ...s })), byGss = new Map(seats.map(s => [s.gss, s]));
    const hexes = hx && hx.hexes && Object.keys(hx.hexes).length ? hx : null;
    if (hexes) for (const [g, h] of Object.entries(hexes.hexes)) if (!byGss.has(g)) { const s = { gss: g, name: h.n || g, nation: '', region: '', claims: 0, extra: true }; seats.push(s); byGss.set(g, s); }
    UKV = { seats, byGss, hexes, mps: new Map(((commons && commons.people) || []).map(p => [p.id, p])), commonsOk: !!(commons && commons.people), devo: devo && Array.isArray(devo.people) ? devo.people : null,
      nations: Array.isArray(UK.nations) ? UK.nations : [], regions: Array.isArray(UK.regions) ? UK.regions : [] };
    $('ukmap').hidden = false;
    $('seatlist').innerHTML = seats.map(s => `<option value="${esc(s.name)}">${s.mp ? esc(s.mp.name) : ''}</option>`).join('') + seats.filter(s => s.mp).map(s => `<option value="${esc(s.mp.name)}">${esc(s.name)}</option>`).join('');
  }
  const V = UKV;
  if (S.nation && !V.nations.some(n => n.name === S.nation) && !V.seats.some(s => s.nation === S.nation)) S.nation = '';
  if (S.region && !V.seats.some(s => s.region === S.region)) S.region = '';
  const seat = S.seat && V.byGss.get(S.seat);
  $('ukcrumbs').innerHTML = (S.nation || S.region || seat ? `<a data-nav href="places.html?country=UK">United Kingdom</a>` : `<span aria-current="page">United Kingdom</span>`) + (S.nation ? `<span aria-hidden="true">›</span>${seat || S.region ? `<a data-nav href="${esc(href({ seat: '', region: '' }))}">${esc(S.nation)}</a>` : `<span aria-current="page">${esc(S.nation)}</span>`}` : '') +
    (S.region ? `<span aria-hidden="true">›</span>${seat ? `<a data-nav href="${esc(href({ seat: '' }))}">${esc(S.region)}</a>` : `<span aria-current="page">${esc(S.region)}</span>`}` : '') + (seat ? `<span aria-hidden="true">›</span><span aria-current="page">${esc(seat.name)}</span>` : '');
  nationTiles(); nationMsg(); ukSelects(); drawHex(); seatPanel(); nationPanel();
}
const inView = s => (!S.nation || s.nation === S.nation) && (!S.region || s.region === S.region);
const devoOf = nation => UKV.devo ? UKV.devo.filter(p => p.area === nation && p.level !== 'national') : [];

function nationTiles() {
  const V = UKV;
  $('ntiles').innerHTML = V.nations.map(n => {
    const seats = V.seats.filter(s => s.nation === n.name && !s.extra), vac = seats.filter(s => !s.mp).length, dv = devoOf(n.name).filter(isNow), bodies = [...new Set(dv.map(p => p.body))];
    return `<article class="ntile${S.nation === n.name ? ' on' : ''}"><div class="row between"><h3 class="big">${esc(n.name)}</h3><a class="mini${S.nation === n.name ? ' on' : ''}" data-nav="ukmap" href="${esc(href(S.nation === n.name ? { nation: '', region: '', seat: '' } : { nation: n.name, region: '', seat: '' }))}">${S.nation === n.name ? 'Show all nations' : 'Open ' + esc(n.name)}</a></div>
      <p class="src">${plural(cnt(n.claims), 'fact-checked claim')} and ${plural(cnt(n.promises), 'promise')} tied to ${esc(n.name)}</p>
      <h4>House of Commons <small>${plural(seats.length, 'seat')}${vac ? `, ${fmt(vac)} vacant or not matched` : ''}</small></h4>${partyBar(tally(seats.filter(s => s.mp), s => pkey(s.mp.party))) || '<p class="src">No sitting MPs are matched to seats here yet.</p>'}
      ${!V.devo ? '<p class="src">The roster of devolved members (people/uk-devolved.json) could not be loaded.</p>' : bodies.length ? bodies.map(b => `<h4>${esc(b)} <small>${plural(dv.filter(p => p.body === b).length, 'member')} on record</small></h4>${partyBar(tally(dv.filter(p => p.body === b), p => pkey(p.party)))}`).join('') : `<p class="src">No devolved legislature is on record for ${esc(n.name)}.</p>`}</article>`; }).join('') || '<div class="empty">No nations are listed in places/uk.json.</div>';
}
function nationMsg() {
  const parts = UKV.nations.map(n => { const seats = UKV.seats.filter(s => s.nation === n.name && !s.extra), t = Object.entries(tally(seats.filter(s => s.mp), s => pkey(s.mp.party))).sort((a, b) => b[1] - a[1]);
    return !t.length ? '' : t.length > 1 && t[0][1] === t[1][1] ? `${n.name}, level at ${fmt(t[0][1])} each` : `${n.name}, ${party(t[0][0])[0]} with ${fmt(t[0][1])} of ${plural(seats.length, 'seat')}`; }).filter(Boolean);
  say('nationmsg', parts.length ? `Largest group of sitting MPs in each nation: ${parts.join('; ')}.` : '');
}
function ukSelects() {
  const V = UKV, ns = $('nsel'), rs = $('rsel');
  ns.innerHTML = '<option value="">All nations</option>' + V.nations.map(n => `<option>${esc(n.name)}</option>`).join(''); ns.value = S.nation;
  const regs = V.regions.filter(r => !S.nation || r.nation === S.nation);
  rs.innerHTML = '<option value="">All regions</option>' + regs.map(r => `<option value="${esc(r.name)}">${esc(r.name)} (${fmt(r.constituencies)})</option>`).join(''); rs.value = S.region; rs.disabled = !regs.length;
}
$('nsel').addEventListener('change', e => go({ nation: e.target.value, region: '', seat: '' }, null, true));
$('rsel').addEventListener('change', e => { const r = UKV.regions.find(x => x.name === e.target.value); go({ region: e.target.value, nation: r && r.nation ? r.nation : S.nation, seat: '' }, null, true); });
function findSeat(text) {
  const q = fold(text.trim()); if (!q || !UKV) return null;
  return UKV.seats.find(s => fold(s.name) === q) || UKV.seats.find(s => s.mp && fold(s.mp.name) === q) || null;
}
$('seatq').addEventListener('input', debounce(e => { const s = findSeat(e.target.value); if (s) go({ seat: s.gss }, () => { if (innerWidth <= 860) scrollTo('seat'); }, true); else if (UKV && !UKV.hexes) seatList(); }, 150));
$('seatq').addEventListener('keydown', e => { if (e.key !== 'Enter' || !UKV) return; const q = fold(e.target.value.trim()); if (!q) return;
  const hits = UKV.seats.filter(s => fold(s.name).includes(q) || (s.mp && fold(s.mp.name).includes(q))); if (hits.length === 1) go({ seat: hits[0].gss }, null, true); });

function drawHex() {
  const V = UKV, live = V.seats.filter(inView), mode = S.ukm;
  $('hextitle').textContent = `${fmt(V.seats.filter(s => !s.extra).length)} constituencies${V.hexes ? ', one hexagon each' : ''}`;
  const maxC = Math.max(0, ...V.seats.map(s => num(s.claims)));
  const fill = s => !s.mp ? NONE : mode === 'party' ? party(pkey(s.mp.party))[1] : seq(maxC ? Math.log1p(num(s.claims)) / Math.log1p(maxC) : 0);
  /* key */
  const where = S.region || S.nation || 'the United Kingdom', vacant = live.filter(s => !s.mp).length;
  if (mode === 'party') {
    const t = tally(live.filter(s => s.mp), s => pkey(s.mp.party)), rows = Object.entries(t).sort((a, b) => b[1] - a[1] || party(a[0])[0].localeCompare(party(b[0])[0]));
    $('hexkey').innerHTML = `<div class="legend pkey">${rows.map(([k, n]) => `<span class="chip round"><i style="background:${party(k)[1]}"></i>${esc(party(k)[0])} <small>${fmt(n)}</small></span>`).join('')}${vacant ? `<span class="chip"><i style="background:${NONE}"></i>Vacant or not matched <small>${fmt(vacant)}</small></span>` : ''}</div>`;
    say('hexmsg', rows.length ? `Of the ${plural(live.length, 'seat')} in ${where}, ${(rows.length <= 4 ? rows : rows.slice(0, 3)).map(([k, n], i) => `${party(k)[0]} MPs ${i ? '' : 'hold '}${fmt(n)}`).join(', ')}${rows.length > 4 ? ` and MPs of ${fmt(rows.length - 3)} other groups ${fmt(rows.slice(3).reduce((a, r) => a + r[1], 0))}` : ''}.${vacant ? ` ${plural(vacant, 'seat')} ${vacant === 1 ? 'is' : 'are'} vacant or could not be matched to an MP.` : ''}` : `No sitting MP is matched to any of the ${plural(live.length, 'seat')} in ${where} yet.`);
  } else {
    const ticks = [0, 1, 3, 10, 30, 100, 300, 1000, 3000].filter(v => v <= maxC), withC = live.filter(s => num(s.claims) > 0).sort((a, b) => b.claims - a.claims);
    $('hexkey').innerHTML = maxC ? `<div class="ramp"><span class="src">Fact-checked claims linked to the sitting MP</span><div class="grad" style="background:linear-gradient(90deg,${PL.SEQ.map(s => `${s[1]} ${s[0] * 100}%`).join(',')})"></div><div class="ticks">${ticks.map(v => `<i style="left:${100 * Math.log1p(v) / Math.log1p(maxC)}%">${fmt(v) || 0}</i>`).join('')}</div></div>${vacant ? `<div class="legend pkey"><span class="chip"><i style="background:${NONE}"></i>Vacant or not matched <small>${fmt(vacant)}</small></span></div>` : ''}<p class="src">The scale is stretched at the low end so that seats with a handful of claims can be told from seats with none. Fact-checkers choose what to check: a count is not a measure of how accurate an MP is.</p>` : '';
    say('hexmsg', withC.length ? `Fact-checked claims are linked to the MPs for ${fmt(withC.length)} of the ${plural(live.length, 'seat')} in ${where}. The most are linked to the MP for ${withC[0].name} (${fmt(withC[0].claims)}).` : `No fact-checked claims are linked to the MP for any of the ${plural(live.length, 'seat')} in ${where} yet.`);
  }
  if (!V.hexes) { $('hexnote').textContent = 'The hexagon layout (topojson/uk-constituencies.hexjson) could not be loaded, so the seats are listed instead. Search by constituency or MP, or filter by nation and region.'; $('hextip').hidden = true; return seatList(); }
  const K = 10, lay = V.hexes.layout || 'odd-r', flat = /-q$/.test(lay), pos = new Map();
  for (const [g, h] of Object.entries(V.hexes.hexes)) if (isFinite(h.q) && isFinite(h.r)) pos.set(g, hexXY(+h.q, +h.r, lay));
  const box = list => { let a = 1e9, b = 1e9, c = -1e9, d = -1e9; for (const s of list) { const p = pos.get(s.gss); if (!p) continue; a = Math.min(a, p[0]); b = Math.min(b, p[1]); c = Math.max(c, p[0]); d = Math.max(d, p[1]); } return c < a ? null : [K * (a - 1.6), K * (b - 1.6), K * (c - a + 3.2), K * (d - b + 3.2)]; };
  const vb = box(live.length ? live : V.seats) || box(V.seats) || [0, 0, 100, 100];
  const paths = V.seats.filter(s => pos.has(s.gss)).sort((a, b) => inView(a) - inView(b)).map(s => { const p = pos.get(s.gss), on = inView(s);
    return `<path d="${hexPath(p[0], p[1], flat, K)}" data-g="${esc(s.gss)}" fill="${on ? fill(s) : '#10152b'}"${on ? '' : ' class="off"'}/>`; }).join('');
  const sp = S.seat && pos.get(S.seat);
  $('hexmap').innerHTML = `<svg viewBox="${vb.map(v => v.toFixed(1)).join(' ')}" style="aspect-ratio:${(vb[2] / vb[3]).toFixed(3)}" role="img" aria-label="Hexagon map of House of Commons constituencies in ${esc(where)}, coloured by ${mode === 'party' ? 'the party of the sitting MP' : 'the number of fact-checked claims linked to the sitting MP'}. The table below holds the same information."><g>${paths}</g>${sp ? `<path class="sel" d="${hexPath(sp[0], sp[1], flat, K)}"/>` : ''}</svg>`;
  const missing = V.seats.filter(s => !pos.has(s.gss) && inView(s)).length;
  $('hexnote').textContent = 'Every House of Commons seat is drawn the same size and placed roughly where it sits on the map, so a city seat counts for as much as a rural one. Pick a hexagon, or search by name, to open a seat.' + (missing ? ` ${plural(missing, 'seat')} ${missing === 1 ? 'has' : 'have'} no hexagon in the layout file and can only be opened by searching.` : '');
  PL.tableView('hexmap', ['Constituency', 'Nation', 'Region', 'MP', 'Party', 'Fact-checked claims'], live.filter(s => !s.extra || s.mp).slice().sort((a, b) => a.name.localeCompare(b.name)).map(s => [s.name, s.nation, s.region, s.mp ? s.mp.name : 'Vacant or not matched', s.mp ? party(pkey(s.mp.party))[0] : '', num(s.claims)]), [false, false, false, false, false, true]);
}
function seatList() {
  const V = UKV, q = fold($('seatq').value.trim()), rows = V.seats.filter(inView).filter(s => !q || fold(s.name).includes(q) || (s.mp && fold(s.mp.name).includes(q))).sort((a, b) => a.name.localeCompare(b.name));
  const tv = $('hexmap-tv'); if (tv) tv.remove();
  $('hexmap').innerHTML = rows.length ? `<div class="ttable"><table><thead><tr><th>Constituency</th><th>MP</th><th class="n">Claims</th></tr></thead><tbody>${rows.map(s => `<tr${s.gss === S.seat ? ' class="on"' : ''}><td><a data-nav href="${esc(href({ seat: s.gss }))}">${esc(s.name)}</a><small>${esc([s.nation, s.region].filter((v, i, a) => v && a.indexOf(v) === i).join(' · '))}</small></td><td>${s.mp ? dot(pkey(s.mp.party)) + ' ' + esc(s.mp.name) + `<small>${esc(party(pkey(s.mp.party))[0])}</small>` : '<span class="few">Vacant or not matched</span>'}</td><td class="n">${fmt(num(s.claims)) || 0}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">No constituency matches.</div>';
}
/* hover and click on the hexagons */
{
  const wrap = $('hexwrap'), tip = $('hextip');
  const at = e => { const p = e.target.closest && e.target.closest('path[data-g]'); return p && !p.classList.contains('off') && UKV ? UKV.byGss.get(p.dataset.g) : null; };
  wrap.addEventListener('pointermove', e => { const s = e.pointerType === 'touch' ? null : at(e); if (!s) return void (tip.hidden = true);
    tip.innerHTML = `<b>${esc(s.name)}</b>` + (s.mp ? `<span>${dot(pkey(s.mp.party))} ${esc(s.mp.name)}</span><span>${esc(party(pkey(s.mp.party))[0])}</span>` : '<span>Seat vacant or not matched</span>') + (S.ukm === 'claims' && s.mp ? `<span>${plural(num(s.claims), 'fact-checked claim')}</span>` : '');
    tip.hidden = false; const r = wrap.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
    tip.style.left = Math.max(0, Math.min(r.width - tip.offsetWidth, x + 14)) + 'px'; tip.style.top = (y + tip.offsetHeight + 24 > r.height ? y - tip.offsetHeight - 10 : y + 16) + 'px'; });
  wrap.addEventListener('pointerleave', () => { tip.hidden = true; });
  wrap.addEventListener('click', e => { const s = at(e); if (s) { tip.hidden = true; go({ seat: s.gss }, () => { if (innerWidth <= 860) scrollTo('seat'); }); } });
}

function seatPanel() {
  const V = UKV, el = $('seat'), s = S.seat && V.byGss.get(S.seat);
  if (!S.seat) return void (el.innerHTML = `<div class="empty">Pick a ${V.hexes ? 'hexagon' : 'constituency'} or search by name to see who sits for a seat.</div>`);
  if (!s) return void (el.innerHTML = `<div class="empty">There is no constituency with the code “${esc(S.seat)}” in the ledger.</div>`);
  const mp = s.mp && V.mps.get(s.mp.id), claims = mp ? cnt(mp.claims) : num(s.claims), proms = mp ? cnt(mp.promises) : null;
  el.innerHTML = `<div class="row between"><h3 class="big">${esc(s.name)}</h3><a class="mini" data-nav href="${esc(href({ seat: '' }))}">Close</a></div>
    <p class="src">${esc([s.nation, s.region, s.gss].filter((v, i, a) => v && a.indexOf(v) === i).join(' · '))}</p>
    <h4>Member of Parliament</h4>` + (s.mp ? `<div class="people"><a class="who" href="people.html?id=${encodeURIComponent(s.mp.id)}"><b>${dot(pkey(s.mp.party))}${esc(s.mp.name)}</b><span>${esc((mp && mp.party_name) || party(pkey(s.mp.party))[0])} · House of Commons</span></a></div>
    <div class="stats tight"><div class="stat"><b>${fmt(claims) || 0}</b>fact-checked claims linked</div><div class="stat"><b>${proms == null ? '–' : fmt(proms) || 0}</b>${proms == null ? 'promises: the Commons roster could not be loaded' : 'promises linked'}</div></div>
    ${mp && mp.claims && cnt(mp.claims) ? PL.share('rating', PL.RATING.map(m => ({ k: m.k, n: num(mp.claims.ratings && mp.claims.ratings[m.k]) }))) + PL.legend('rating', PL.RATING.filter(m => num(mp.claims.ratings && mp.claims.ratings[m.k])).map(m => m.k)) + '<p class="src">Fact-checkers choose what to check, so this mix is not a sample of everything the MP says.</p>' : ''}
    <p><a href="people.html?id=${encodeURIComponent(s.mp.id)}">Open ${esc(s.mp.name)}’s page</a></p>` : `<div class="empty">Seat vacant or not matched.</div><p class="src">Either nobody sits for this seat at the moment, or the roster's name for it did not match this constituency exactly. No MP is guessed.</p>`);
}

function nationPanel() {
  const V = UKV, n = S.nation && V.nations.find(x => x.name === S.nation), el = $('nation');
  el.hidden = !n; if (!n) return;
  const seats = V.seats.filter(s => s.nation === n.name && !s.extra), dv = devoOf(n.name), now = dv.filter(isNow), bodies = [...new Set(dv.map(p => p.body))];
  $('ntitle').textContent = n.name;
  $('nstats').innerHTML = [[fmt(seats.length) || 0, 'House of Commons seats'], [fmt(now.length) || 0, bodies.length === 1 ? `members of the ${bodies[0]} in office` : 'devolved members in office'], [fmt(cnt(n.claims)) || 0, `fact-checked claim${cnt(n.claims) === 1 ? '' : 's'} tied to ${n.name}`], [fmt(cnt(n.promises)) || 0, `promise${cnt(n.promises) === 1 ? '' : 's'} on record`]]
    .map(([b, l]) => `<div class="stat"><b>${b}</b>${esc(l)}</div>`).join('');
  $('nsum').innerHTML = aiSummary(SUM && SUM.places && SUM.places['UK-' + n.name]);
  $('nrate').innerHTML = mixes(n.claims, n.promises, n.name);
  $('nmakeup').innerHTML = `<div class="sub"><h3>House of Commons <small>${plural(seats.filter(s => s.mp).length, 'sitting MP')} matched to ${plural(seats.length, 'seat')}</small></h3>${partyBar(tally(seats.filter(s => s.mp), s => pkey(s.mp.party))) || '<p class="src">No sitting MPs are matched to seats here yet.</p>'}</div>` +
    bodies.map(b => `<div class="sub"><h3>${esc(b)} <small>${plural(now.filter(p => p.body === b).length, 'member')} in office on record</small></h3>${partyBar(tally(now.filter(p => p.body === b), p => pkey(p.party))) || '<p class="src">Nobody now in office is on record.</p>'}</div>`).join('');
  $('nprtitle').textContent = `Promises tied to ${n.name}`;
  $('nprlist').innerHTML = (n.promise_ids || []).length ? '<p class="src">Loading the promises…</p>' : `<div class="empty">No recorded promises are tied to ${esc(n.name)} yet.</div>`;
  PL.load('promises.json').then(p => { if (S.nation === n.name) fillPromises('nprlist', n.name, n.promise_ids, p); });
  $('nmtitle').textContent = bodies.length ? `Members of the ${bodies.join(' and the ')}` : 'Devolved members';
  const flat = dv.map(p => ({ ...p, claims: cnt(p.claims), promises: cnt(p.promises) }));
  if (!V.devo) PL.empty('nmembers', 'The roster of devolved members (people/uk-devolved.json) could not be loaded.');
  else mountPeople($('nmembers'), bodies.map(b => [b, flat.filter(p => p.body === b)]), `No devolved legislature is on record for ${n.name}, so only its House of Commons seats are shown.`);
}

/* =====================================================================================
   What this covers
   ===================================================================================== */
const DATASETS = [
  ['Members of Congress, presidents and vice presidents', 'congress-legislators', 'https://github.com/unitedstates/congress-legislators', /congress/i],
  ['US governors, statewide officers, state legislators and big-city mayors', 'Open States people', 'https://github.com/openstates/people', /open ?states/i],
  ['UK MPs, peers and members of the devolved legislatures', 'mySociety parlparse', 'https://github.com/mysociety/parlparse', /parlparse/i],
  ['UK constituencies with their nations and regions', 'mySociety 2025-constituencies', 'https://github.com/mysociety/2025-constituencies', /constituenc/i],
  ['The hexagon layout', 'Open Innovations hexmaps', 'https://github.com/odileeds/hexmaps', /hexmap/i],
  ['US county and state outlines', 'us-atlas, built from US Census Bureau boundary files', 'https://github.com/topojson/us-atlas', /us-?atlas/i],
  ['Presidential results by county', 'US County Level Election Results 08-24', 'https://github.com/tonmcg/US_County_Level_Election_Results_08-24', /county.?level|election.?results/i],
];
function covers() {
  const src = META && META.sources && typeof META.sources === 'object' ? META.sources : {};
  const seen = re => { const k = Object.keys(src).find(n => re.test(n)); const s = k && src[k]; return s && s.last_success ? `, last read ${day(String(s.last_success).slice(0, 10))}` : ''; };
  $('coverlist').innerHTML = `<li><b>Rosters come from open data sets.</b> ${DATASETS.map(([what, name, url, re]) => `${esc(what)}: ${link(url, name)}${seen(re)}`).join('. ')}. A person appears here only if one of these lists them.</li>
    <li><b>County results are context only.</b> They show how a county voted for president in 2016, 2020 and 2024. Nothing on this page tests whether a place's politics has any bearing on the record of the people who represent it. A result is attached to a county only when both its code and its name match the map, so a place that reports its results by some other unit has none here.</li>
    <li><b>Not yet included:</b> UK councils and councillors, and US county officials such as commissioners and sheriffs.</li>
    <li><b>Boundaries</b> are the UK constituencies used at the 2024 general election and the districts of the current Congress. A county is linked to a district only where a boundary file says they overlap, never by name.</li>
    <li><b>Counts are of what has been published.</b> A place or person with no fact-checks has not been cleared or criticised: no source we read has published a check tied to them.</li>`;
}

/* ---------- start ---------- */
PL.chrome('places', [['#covers', 'Coverage']]);
readUrl();
PL.seg(S, k => {
  if (k === 'country') go({ state: '', county: '', nation: '', region: '', seat: '' });
  else if (k === 'usm') { S.sort = S.usm; S.dir = -1; if (US && US.states) drawStates(); }
  else if (k === 'cm') { if (ST.ok) drawCounties(); }
  else if (k === 'ukm') { if (UKV) drawHex(); }
});
addEventListener('resize', debounce(fitBars, 150));
metaReady.then(m => { META = m; $('asof').innerHTML = PL.asOf(m); $('preview').hidden = !(m && m.preview); covers(); });
covers();
render().then(() => { if (!location.hash && (S.county || S.seat)) scrollTo(S.county ? 'counties' : 'ukmap'); });
}
