/* Promise ledger: People. Without ?id this is a directory built from people/index.json alone: search, filters,
   two small charts of whoever is in view, and cards 60 to a page. With ?id=<person id> it is one person's page:
   their roles since 2016, the fact-checks and promises linked to them and, kept apart, the tone of public posts. */
{
const { $, esc, fmt, pct, day, chip, link } = PL;
const PHONE = matchMedia('(max-width:640px)').matches, PER_PAGE = PHONE ? 30 : 60, PER_TABLE = PHONE ? 10 : 25, SURFACE = '#0a0e1d';
const STATES = Object.fromEntries('AL Alabama|AK Alaska|AZ Arizona|AR Arkansas|CA California|CO Colorado|CT Connecticut|DE Delaware|DC District of Columbia|FL Florida|GA Georgia|HI Hawaii|ID Idaho|IL Illinois|IN Indiana|IA Iowa|KS Kansas|KY Kentucky|LA Louisiana|ME Maine|MD Maryland|MA Massachusetts|MI Michigan|MN Minnesota|MS Mississippi|MO Missouri|MT Montana|NE Nebraska|NV Nevada|NH New Hampshire|NJ New Jersey|NM New Mexico|NY New York|NC North Carolina|ND North Dakota|OH Ohio|OK Oklahoma|OR Oregon|PA Pennsylvania|RI Rhode Island|SC South Carolina|SD South Dakota|TN Tennessee|TX Texas|UT Utah|VT Vermont|VA Virginia|WA Washington|WV West Virginia|WI Wisconsin|WY Wyoming|AS American Samoa|GU Guam|MP Northern Mariana Islands|PR Puerto Rico|VI U.S. Virgin Islands'.split('|').map(s => [s.slice(0, 2), s.slice(3)]));
const COUNTRY = { US: 'United States', UK: 'United Kingdom' };
const LEVELS = ['national', 'devolved', 'state', 'local'];

const num = v => typeof v === 'number' && isFinite(v) ? v : 0;
const cnt = v => typeof v === 'number' ? v : num(v && v.n);
const plural = (n, one, many) => `${fmt(n) || '0'} ${n === 1 ? one : many || one + 's'}`;
const fold = s => String(s == null ? '' : s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
/* A name as plain words: "Seán O'Brien-Smith" is found by sean, obrien, brien and smith. */
const words = s => fold(s).replace(/[^a-z0-9'’]+/g, ' ');
const nameKey = s => { const w = words(s); return ' ' + w.replace(/['’]/g, '').trim() + '  ' + w.replace(/['’]/g, ' ').replace(/ +/g, ' ').trim(); };
const tokens = s => words(s).replace(/['’]/g, '').split(' ').filter(Boolean);
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
/* Party keys: one of PL.PARTY, 'Oth' for a party outside that list, '' when the roster gives no party at all. */
const pkey = k => !k ? '' : PL.PARTY[k] ? k : 'Oth';
const party = k => k === '' ? ['No party recorded', PL.OTHER] : PL.party(k);
const dot = k => `<i class="dot" style="background:${party(k)[1]}" title="${esc(party(k)[0])}"></i>`;
const areaName = (country, a) => country === 'US' ? STATES[a] || a || '' : a || '';
const seatText = d => !d ? '' : /^\d+[A-Za-z]?$/.test(d) ? 'District ' + d : d;
const say = (id, text) => { const el = $(id); el.hidden = !text; el.textContent = text || ''; };

/* The text colour that reads on a fill. */
const ink = hex => { const c = parseInt(hex.slice(1), 16); return ((c >> 16 & 255) * 299 + (c >> 8 & 255) * 587 + (c & 255) * 114) / 1000 > 140 ? '#0b0b0b' : '#ffffff'; };
/* One whole split by party: each block in the party's colour, printing the party's name and count where there is
   room (fitBars trims what does not fit), with a key underneath that names every party and its count. */
function partyBar(counts) {
  const rows = Object.entries(counts || {}).filter(r => r[1] > 0).sort((a, b) => b[1] - a[1] || party(a[0])[0].localeCompare(party(b[0])[0]));
  const total = rows.reduce((t, r) => t + r[1], 0); if (!total) return '';
  const says = rows.map(([k, n]) => `${party(k)[0]} ${fmt(n)} (${pct(n, total)})`).join(', ');
  return `<div class="pbar" role="img" aria-label="${esc(says)}">` + rows.map(([k, n]) => { const [nm, col] = party(k);
    return `<span style="flex:${n} 0 0;background:${col};color:${ink(col)}" title="${esc(`${nm}: ${fmt(n)} of ${fmt(total)} (${pct(n, total)})`)}" data-full="${esc(nm + ' ' + fmt(n))}" data-short="${fmt(n)}"></span>`; }).join('') + '</div>' +
    `<div class="legend pkey">${rows.map(([k, n]) => `<span class="chip round"><i style="background:${party(k)[1]}"></i>${esc(party(k)[0])} <small>${fmt(n)}</small></span>`).join('')}</div>`;
}
function fitBars() {
  document.querySelectorAll('.pbar span[data-full]').forEach(s => { if (!s.offsetParent) return;
    const em = s.firstChild || s.appendChild(document.createElement('em'));
    for (const t of [s.dataset.full, s.dataset.short, '']) { em.textContent = t; if (!t || em.offsetWidth + 7 <= s.clientWidth) break; } });
}
function plot(id, traces, layout, onClick, cfg) {
  const el = $(id); if (!el || !window.Plotly) return;
  if (el.classList.contains('is-empty')) { el.classList.remove('is-empty'); el.innerHTML = ''; }
  PL.draw(el, traces, layout, { displayModeBar: PHONE ? false : 'hover', ...(cfg || {}) });      /* on a phone the toolbar would sit on the legend */
  if (onClick && !el._bound) { el._bound = true; el.on('plotly_click', e => e && e.points && e.points[0] && onClick(e.points[0])); }
}
function noPlot(id, msg) { const el = $(id); if (!el) return; if (window.Plotly) Plotly.purge(el); el._bound = false; el.classList.add('is-empty'); PL.empty(el, msg); for (const x of ['-tv', '-lg']) { const part = $(id + x); if (part) part.remove(); } }
function pager(el, page, pages, onGo) {
  el.innerHTML = pages > 1 ? `<button class="mini" type="button" data-p="-1"${page <= 1 ? ' disabled' : ''}>Previous</button><span>Page ${fmt(page)} of ${fmt(pages)}</span><button class="mini" type="button" data-p="1"${page >= pages ? ' disabled' : ''}>Next</button>` : '';
  el.onclick = e => { const b = e.target.closest('button[data-p]'); if (b && !b.disabled) onGo(page + +b.dataset.p); };
}

let META = null, IDX = null, C = {};
/* Stacked bars keep the order of their scale in the legend too. */
const LEG = { ...PL.LAY().legend, traceorder: 'normal' };

/* =====================================================================================
   Directory
   ===================================================================================== */
const F = { q: '', country: '', body: '', party: '', area: '', cur: false, rec: false, page: 1 };
let ORDER = [], KEY = [], HIT = [];
const at = (r, k) => C[k] == null ? '' : r[C[k]];

function readFilters() {
  const q = new URLSearchParams(location.search);
  F.q = q.get('q') || ''; F.country = q.get('country') || ''; F.body = q.get('body') || ''; F.party = q.get('party') || ''; F.area = q.get('area') || '';
  F.cur = q.get('now') === '1'; F.rec = q.get('records') === '1'; F.page = Math.max(1, parseInt(q.get('page'), 10) || 1);
}
function writeFilters() {
  const q = new URLSearchParams();
  if (F.q.trim()) q.set('q', F.q.trim()); for (const k of ['country', 'body', 'party', 'area']) if (F[k]) q.set(k, F[k]);
  if (F.cur) q.set('now', '1'); if (F.rec) q.set('records', '1'); if (F.page > 1) q.set('page', F.page);
  const s = q.toString(), u = location.pathname + (s ? '?' + s : '');
  if (u !== location.pathname + location.search) history.replaceState(null, '', u);
}

function directory() {
  $('dir').hidden = false; $('profile').hidden = true; $('pcrumbs').hidden = true;
  PL.chrome('people', [['#bodies', 'By body'], ['#parties', 'Parties'], ['#results', 'Results']]);
  if (!IDX) { $('filters').hidden = true; noPlot('pBody', 'Nothing to chart: the people index (people/index.json) has not been built yet.'); PL.empty('pParty', 'Nothing to chart yet.'); $('count').textContent = 'People'; PL.empty('cards', 'The people index (people/index.json) has not been built yet, so there is nobody to list.'); return; }
  const R = IDX.rows, coll = new Intl.Collator('en', { sensitivity: 'base' }), sk = C.sort != null ? C.sort : C.name;
  KEY = R.map(r => nameKey(r[C.name]));
  const sortKey = R.map(r => String(r[sk] || '').replace(/^[^\p{L}\p{N}]+/u, ''));      /* a name that opens with a quote mark files under its first letter */
  ORDER = R.map((r, i) => i).sort((a, b) => coll.compare(sortKey[a], sortKey[b]) || coll.compare(R[a][C.name] || '', R[b][C.name] || ''));
  readFilters(); options(); controls(); apply(false);
}

/* The choices in each list follow the country chosen, and a choice that no longer exists is dropped. */
function options() {
  const R = IDX.rows, inC = R.filter(r => !F.country || at(r, 'country') === F.country);
  const fill = (id, first, rows, value) => { const el = $(id); el.innerHTML = `<option value="">${esc(first)}</option>` + rows; if ([...el.options].some(o => o.value === value)) el.value = value; else { el.value = ''; return ''; } return value; };
  const countries = [...new Set(R.map(r => at(r, 'country')).filter(Boolean))].sort().reverse();
  F.country = fill('fcountry', 'Both countries', countries.map(c => `<option value="${esc(c)}">${esc(COUNTRY[c] || c)}</option>`).join(''), F.country);
  const bodies = new Map(); for (const r of inC) { const b = at(r, 'body'); if (!b) continue; const o = bodies.get(b) || { n: 0, lv: LEVELS.indexOf(at(r, 'level')), c: at(r, 'country') }; o.n++; bodies.set(b, o); }
  const lv = x => x < 0 ? 9 : x;
  F.body = fill('fbody', 'Every body', [...bodies].sort((a, b) => lv(a[1].lv) - lv(b[1].lv) || (a[1].lv <= 1 && a[1].lv >= 0 ? b[1].n - a[1].n : 0) || a[0].localeCompare(b[0])).map(([b, o]) => `<option value="${esc(b)}">${esc(b)} (${fmt(o.n)})</option>`).join(''), F.body);
  const parties = new Map(); for (const r of inC) { const k = pkey(at(r, 'party')); parties.set(k, (parties.get(k) || 0) + 1); }
  F.party = fill('fparty', 'Every party', [...parties].sort((a, b) => b[1] - a[1]).map(([k, n]) => `<option value="${esc(k || '-')}">${esc(party(k)[0])} (${fmt(n)})</option>`).join(''), F.party);
  const areas = new Map(); for (const r of inC) { const a = at(r, 'area'); if (a) areas.set(at(r, 'country') + '|' + a, areaName(at(r, 'country'), a)); }
  const group = c => [...areas].filter(x => x[0].startsWith(c + '|')).sort((a, b) => a[1].localeCompare(b[1])).map(([k, n]) => `<option value="${esc(k.slice(k.indexOf('|') + 1))}">${esc(n)}</option>`).join('');
  F.area = fill('farea', F.country === 'UK' ? 'Every nation' : F.country === 'US' ? 'Every state' : 'Every state or nation', F.country ? group(F.country) : countries.map(c => `<optgroup label="${esc(COUNTRY[c] || c)}">${group(c)}</optgroup>`).join(''), F.area);
}
function controls() {
  $('q').value = F.q; $('fcur').setAttribute('aria-pressed', String(F.cur)); $('frec').setAttribute('aria-pressed', String(F.rec));
  if (controls.done) return; controls.done = true;
  $('q').addEventListener('input', debounce(e => { F.q = e.target.value; F.page = 1; apply(); }, 140));
  for (const [id, k] of [['fcountry', 'country'], ['fbody', 'body'], ['fparty', 'party'], ['farea', 'area']]) $(id).addEventListener('change', e => { F[k] = e.target.value; F.page = 1; if (k === 'country') options(); apply(); });
  for (const [id, k] of [['fcur', 'cur'], ['frec', 'rec']]) $(id).addEventListener('click', e => { F[k] = !F[k]; e.currentTarget.setAttribute('aria-pressed', String(F[k])); F.page = 1; apply(); });
  $('reset').addEventListener('click', () => { Object.assign(F, { q: '', country: '', body: '', party: '', area: '', cur: false, rec: false, page: 1 }); options(); controls(); apply(); $('q').focus(); });
  addEventListener('resize', debounce(fitBars, 150));
}

function apply(write = true) {
  const R = IDX.rows, toks = tokens(F.q); HIT = [];
  for (const i of ORDER) { const r = R[i];
    if (F.country && at(r, 'country') !== F.country) continue;
    if (F.body && at(r, 'body') !== F.body) continue;
    if (F.party && (pkey(at(r, 'party')) || '-') !== F.party) continue;
    if (F.area && at(r, 'area') !== F.area) continue;
    if (F.cur && !at(r, 'current')) continue;
    if (F.rec && !(num(at(r, 'claims')) + num(at(r, 'promises')))) continue;
    if (toks.length && !toks.every(t => KEY[i].includes(' ' + t))) continue;
    HIT.push(i); }
  const pages = Math.max(1, Math.ceil(HIT.length / PER_PAGE)); F.page = Math.min(F.page, pages);
  if (write) writeFilters();
  cards(); charts();
}

function cards() {
  const R = IDX.rows, n = HIT.length, pages = Math.max(1, Math.ceil(n / PER_PAGE)), from = (F.page - 1) * PER_PAGE, any = F.q.trim() || F.country || F.body || F.party || F.area || F.cur || F.rec;
  $('count').textContent = n ? `${plural(n, 'person', 'people')}${any ? ' match' + (n === 1 ? 'es' : '') : ' in the ledger'}${pages > 1 ? `, showing ${fmt(from + 1)} to ${fmt(Math.min(n, from + PER_PAGE))}` : ''}` : 'Nobody matches';
  if (!n) { PL.empty('cards', F.rec ? 'Nobody matches. Turn off “Has records” to see people with no linked fact-checks or promises.' : 'Nobody matches. Try fewer letters of the name or clear a filter.'); $('pager').innerHTML = ''; return; }
  $('cards').innerHTML = '<div class="people">' + HIT.slice(from, from + PER_PAGE).map(i => { const r = R[i], c = num(at(r, 'claims')), p = num(at(r, 'promises')), co = at(r, 'country');
    return `<a class="who" href="people.html?id=${encodeURIComponent(r[C.id])}"><b>${dot(pkey(at(r, 'party')))}${esc(r[C.name])}</b><span>${esc([pkey(at(r, 'party')) ? PL.party(pkey(at(r, 'party')))[0] : '', at(r, 'body'), seatText(at(r, 'district')) || areaName(co, at(r, 'area'))].filter(Boolean).join(' · '))}</span><span>${c || p ? `${plural(c, 'claim')} · ${plural(p, 'promise')}` : 'No records linked'}${at(r, 'current') ? '' : ' · no longer in office'}</span></a>`; }).join('') + '</div>';
  pager($('pager'), F.page, pages, p => { F.page = p; writeFilters(); cards(); $('results').scrollIntoView({ behavior: PL.reduced() ? 'auto' : 'smooth', block: 'start' }); $('count').focus({ preventScroll: true }); });
}

function charts() {
  const R = IDX.rows, n = HIT.length, by = new Map(), pt = {}, ptc = new Map(), lvl = new Map();
  for (const i of HIT) { const b = at(R[i], 'body') || 'Not recorded'; by.set(b, (by.get(b) || 0) + 1); lvl.set(b, at(R[i], 'level')); const k = pkey(at(R[i], 'party')); pt[k] = (pt[k] || 0) + 1;
    const c = at(R[i], 'country') || ''; if (!ptc.has(c)) ptc.set(c, {}); ptc.get(c)[k] = (ptc.get(c)[k] || 0) + 1; }
  if (!n) { noPlot('pBody', 'Nobody is in view, so there is nothing to chart.'); say('bodymsg', ''); PL.empty('pParty', 'Nobody is in view, so there is nothing to chart.'); say('partymsg', ''); return; }
  const all = [...by].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  /* With many bodies in view the state chambers are drawn as two bars, senates and lower houses, so that they can be
     set beside the national bodies; anything still left over is folded into one last bar. */
  let bars = all.map(([b, v]) => ({ name: b, n: v, body: b }));
  if (all.length > 12) {
    const fold = { upper: { name: 'State senates', n: 0, k: 0 }, lower: { name: 'State houses and assemblies', n: 0, k: 0 } }, keep = [];
    for (const x of bars) { const g = lvl.get(x.body) === 'state' ? (/\bSenate$/.test(x.body) ? 'upper' : /\b(House|Assembly|House of Delegates|House of Representatives)$/.test(x.body) ? 'lower' : '') : ''; if (g) { fold[g].n += x.n; fold[g].k++; } else keep.push(x); }
    bars = [...keep, ...Object.values(fold).filter(f => f.k > 1).map(f => ({ name: `${f.name} (${fmt(f.k)} bodies)`, n: f.n, grouped: true }))].sort((a, b) => b.n - a.n || a.name.localeCompare(b.name));
    if (bars.length > 12) { const rest = bars.slice(11); bars = [...bars.slice(0, 11), { name: `${fmt(rest.length)} other bodies`, n: rest.reduce((t, x) => t + x.n, 0), other: true }]; }
  }
  plot('pBody', [{ type: 'bar', orientation: 'h', y: bars.map(x => PL.short(x.name, 34)), x: bars.map(x => x.n), customdata: bars.map(x => [x.name, x.body || '']), width: .55,
    marker: { color: bars.map(x => x.other ? PL.OTHER : PL.CAT[0]) }, hovertemplate: '%{customdata[0]}: %{x:,} people<extra></extra>' }],
    PL.LAY({ margin: { l: 10, r: 18, t: 6, b: 34 }, showlegend: false, dragmode: false, xaxis: PL.AX({ rangemode: 'tozero', tickformat: ',d', title: { text: 'People in view', font: { size: 12 } } }), yaxis: PL.AX({ autorange: 'reversed', showgrid: false, ticks: 'outside', ticklen: 6, tickcolor: 'rgba(0,0,0,0)', type: 'category' }) }),
    p => { const b = p.customdata && p.customdata[1]; if (!b || !by.has(b) || b === 'Not recorded') return; F.body = F.body === b ? '' : b; F.page = 1; if (![...$('fbody').options].some(o => o.value === b)) options(); $('fbody').value = F.body; apply(); }, { displayModeBar: false });   /* the bars are buttons here: no zoom tools over them */
  PL.tableView('pBody', ['Body', 'People in view'], all);
  const big = bars.filter(x => !x.other)[0];
  say('bodymsg', all.length === 1 ? `All ${plural(n, 'person', 'people')} in view ${n === 1 ? 'sits or sat' : 'sit or sat'} in one body: ${all[0][0]}.` : `The ${plural(n, 'person', 'people')} in view are spread over ${fmt(all.length)} bodies. The largest single body is ${all[0][0]} (${fmt(all[0][1])}, ${pct(all[0][1], n)})${all[1] ? `, then ${all[1][0]} (${fmt(all[1][1])})` : ''}.${big && big.grouped ? ` Taken together, ${big.name.replace(/ \(.*$/, '').toLowerCase()} account for ${fmt(big.n)} (${pct(big.n, n)}).` : ''}`);
  /* one bar for each country in view: the two party systems are not one scale */
  $('pParty').innerHTML = [...ptc].sort((a, b) => b[0].localeCompare(a[0])).map(([c, o]) => `<div class="sub"><h3>${esc(COUNTRY[c] || c || 'Country not recorded')} <small>${plural(Object.values(o).reduce((t, v) => t + v, 0), 'person', 'people')}</small></h3>${partyBar(o)}</div>`).join(''); fitBars();
  const pr = Object.entries(pt).sort((a, b) => b[1] - a[1] || party(a[0])[0].localeCompare(party(b[0])[0]));
  let listed = false;
  const phrase = ([k, v]) => k === '' ? `${fmt(v)} ${v === 1 ? 'has' : 'have'} no party recorded (${pct(v, n)})` : `${fmt(v)} ${listed ? '' : (listed = true, (v === 1 ? 'is' : 'are') + ' listed ')}as ${party(k)[0]} (${pct(v, n)})`;
  say('partymsg', pr.length === 1 ? (pr[0][0] === '' ? `None of the ${plural(n, 'person', 'people')} in view has a party recorded.` : `All ${plural(n, 'person', 'people')} in view are listed as ${party(pr[0][0])[0]}.`)
    : `Of the ${plural(n, 'person', 'people')} in view, ${pr.slice(0, 3).map(phrase).join(', ')}${pr.length > 3 ? `; ${fmt(pr.slice(3).reduce((t, r) => t + r[1], 0))} are under ${plural(pr.length - 3, 'other label')}` : ''}.`);
}

/* =====================================================================================
   One person
   ===================================================================================== */
/* A US Cabinet member has no seat and no place on the map, so the office itself is named: "Secretary of State · US Cabinet". */
const CABINET = 'US Cabinet';
const office = p => p.body !== CABINET || !Array.isArray(p.roles) ? '' : (p.roles.filter(r => r.body === p.body && r.start === p.start && r.end === p.end).pop() || {}).title || '';
const roleLine = p => [office(p), p.body, seatText(p.district), p.area_name || areaName(p.country, p.area)].filter((v, i, a) => v && a.indexOf(v) === i).join(' · ');
function aiSummary(s) {
  if (!s || !s.text) return '';
  const b = s.basis || {};
  return `<div class="aisum"><div class="row"><span class="ai">AI summary</span><span class="src">Written from ${plural(num(b.claims), 'fact-check')} and ${plural(num(b.promises), 'promise')}${s.model ? ' by ' + esc(s.model) : ''}${s.generated ? ', ' + day(String(s.generated).slice(0, 10)) : ''}. Not reviewed by a person.</span></div><p>${esc(s.text)}</p></div>`;
}

function unknown(id, why) {
  $('dir').hidden = true; $('profile').hidden = true; $('asof').hidden = true;
  PL.chrome('people', []);
  $('pcrumbs').hidden = false; $('pcrumbs').innerHTML = '<a href="people.html">People</a><span aria-hidden="true">›</span><span aria-current="page">Not found</span>';
  $('h1').textContent = 'No such person in the ledger'; document.title = 'No such person · People · Promise ledger';
  $('lede').innerHTML = `${why || `Nobody is on record under the id “${esc(id)}”.`} <a href="people.html">Back to everyone in the ledger</a>.`;
}

async function profile(id) {
  if (!IDX) return unknown(id, 'The people index (people/index.json) could not be loaded, so this person cannot be looked up.');
  const row = IDX.rows.find(r => r[C.id] === id);
  if (!row) return unknown(id);
  const shardName = at(row, 'shard'), has = num(at(row, 'claims')) + num(at(row, 'promises')) > 0;
  /* summaries.json and reaction.json are optional: they are asked for unless meta.json lists the optional files that exist and leaves them out */
  const optional = path => META && Array.isArray(META.optional) && !META.optional.includes(path) ? null : PL.load(path);
  const [shard, rec, sums, react] = await Promise.all([shardName ? PL.load(`people/${shardName}.json`) : null, has ? PL.load(`people/records/${id.replace(/:/g, '-')}.json`) : null, optional('summaries.json'), optional('reaction.json')]);
  const full = shard && Array.isArray(shard.people) ? shard.people.find(x => x.id === id) : null;
  const p = full || { id, name: at(row, 'name'), country: at(row, 'country'), level: at(row, 'level'), body: at(row, 'body'), party: at(row, 'party'), area: at(row, 'area'), district: at(row, 'district'), current: !!at(row, 'current'), roles: [], links: [] };
  const claims = rec && Array.isArray(rec.claims) ? rec.claims : [], pids = rec && Array.isArray(rec.promises) ? rec.promises : [];
  const nC = claims.length || cnt(p.claims) || num(at(row, 'claims')), nP = pids.length || cnt(p.promises) || num(at(row, 'promises'));
  /* A Prime Minister or President answers for a government: what the party or a minister promised for it stands on this page too, apart from their own words. */
  const heads = ((META && META.governments) || []).filter(g => g && g.leader_id === id), file = nP || heads.length ? await PL.load('promises.json') : null, all = file && Array.isArray(file.promises) ? file.promises : null;
  const led = heads.map(g => [g, (all || []).filter(x => x.gov === g.key && !pids.includes(x.id))]).filter(x => x[1].length).sort((a, b) => String(b[0].start).localeCompare(String(a[0].start))), nG = led.reduce((t, x) => t + x[1].length, 0);

  $('dir').hidden = true; $('profile').hidden = false;
  document.title = `${p.name} · People · Promise ledger`;
  $('h1').textContent = p.name;
  const pk = pkey(p.party), place = p.country === 'US' && STATES[p.area] ? `places.html?state=${encodeURIComponent(p.area)}` : p.country === 'UK' && p.area ? `places.html?nation=${encodeURIComponent(p.area)}` : '';
  $('pcrumbs').hidden = false;
  $('pcrumbs').innerHTML = `<a href="people.html">People</a><span aria-hidden="true">›</span>${p.country ? `<a href="people.html?country=${encodeURIComponent(p.country)}">${esc(COUNTRY[p.country] || p.country)}</a><span aria-hidden="true">›</span>` : ''}<span aria-current="page">${esc(p.name)}</span>`;
  const gone = p.current ? '' : p.end ? `Left office on ${day(p.end)}` : 'No longer in office';
  $('lede').innerHTML = `<span class="pline">${dot(pk)} ${esc(p.party_name || party(pk)[0])}</span> · ${esc(roleLine(p))}<br><span class="status">${p.current ? 'In office now' : esc(gone)}</span>${place ? ` · <a href="${place}">${esc(p.area_name || areaName(p.country, p.area))} on the Places page</a>` : ''}`
    /* The roster lists some people twice, once for each office. The pages point to each other; nothing is claimed beyond the name, the place and the dates. */
    + ((Array.isArray(p.also) ? p.also : []).length ? `<br><span class="status">The roster also lists ${p.also.map(a => `<a href="people.html?id=${encodeURIComponent(a.id)}">${esc([p.name, a.body, a.area_name || a.area].filter(Boolean).join(', '))}${a.start || a.end ? `, ${esc(a.start ? a.start.slice(0, 4) : 'until')}${a.start ? ' to ' : ' '}${esc(a.current ? 'now' : a.end ? a.end.slice(0, 4) : 'date not recorded')}` : ''}</a>`).join(' and ')} (probably the same person: the sources keep each office apart)</span>` : '');

  /* on record */
  const roles = Array.isArray(p.roles) ? p.roles : [];
  $('ptiles').innerHTML = [[p.current ? 'In office' : 'Not in office', p.current ? (p.start ? `in this role since ${day(p.start)}` : 'now') : gone ? gone.replace(/^Left office on /, 'left on ').replace(/^No longer in office$/, 'date of leaving not recorded') : ''],
    [fmt(nC) || 0, 'fact-checked claims linked'], [fmt(nP) || 0, nG ? 'promises made in person' : 'promises on record'], ...(nG ? [[fmt(nG), 'more promises for the government they led']] : []), [fmt(roles.length) || 0, roles.length === 1 ? 'role since 2016' : 'roles since 2016']].map(([b, l]) => `<div class="stat"><b>${esc(b)}</b>${esc(l)}</div>`).join('');
  const links = (Array.isArray(p.links) ? p.links : []).filter(l => l && PL.safeUrl(l.url));
  $('plinks').innerHTML = links.length ? `<p class="src">Links: ${links.map(l => link(l.url, l.label || PL.host(l.url))).join(' · ')}</p>` : '';
  $('psum').innerHTML = aiSummary(sums && sums.people && sums.people[id]);
  $('pnone').innerHTML = (!full ? `<p class="note">The full record for this person (people/${esc(shardName || '?')}.json) could not be loaded, so their roles and links are missing.</p>` : '') +
    (!nC && !nP && !nG ? `<div class="empty">No fact-checks or promises on record are linked to this person. That says nothing about their record: it means no source we read has published one under this name.</div>` : '') +
    (has && !rec ? `<p class="note">The index lists records for this person, but their record file (people/records/${esc(id.replace(/:/g, '-'))}.json) could not be loaded.</p>` : '');

  timeline(roles, p);
  $('claims').hidden = !nC; if (nC) claimsBlock(claims, p, nC);
  $('promises').hidden = !nP && !nG; if (nP || nG) promisesBlock(pids, p, all, led);
  const nK = cnt(p.corrections); $('corrections').hidden = !nK; if (nK) PL.corrections.person(id);
  const rx = react && react.people && Array.isArray(react.people[id]) ? react.people[id] : [], seen = react && react.attention && react.attention[id];
  const nV = seen && Array.isArray(seen.days) ? seen.days.length : 0;
  $('reaction').hidden = !rx.length && !nV; if (rx.length || nV) { reactionBlock(rx, react); viewsBlock(nV ? seen : null); }
  PL.chrome('people', [['#about', 'On record'], ['#roles', 'Roles'], nC ? ['#claims', 'Claims'] : null, nP || nG ? ['#promises', 'Promises'] : null, nK ? ['#corrections', 'Corrections'] : null, rx.length || nV ? ['#reaction', 'Reaction'] : null].filter(Boolean));
  fitBars();
}

/* ---------- roles on a date axis ---------- */
function timeline(roles, p) {
  const el = $('timeline');
  if (!roles.length) return PL.empty(el, 'No roles since 2016 are recorded for this person.');
  const t = s => Date.parse(s + 'T00:00:00Z'), y0 = (META && META.first_year) || 2016, a = t(y0 + '-01-01');
  const asof = META && META.generated ? String(META.generated).slice(0, 10) : new Date().toISOString().slice(0, 10), b = Math.max(t(asof), a + 864e5), x = v => Math.max(0, Math.min(100, 100 * (v - a) / (b - a)));
  const years = []; for (let y = y0; t(y + '-01-01') <= b; y++) years.push(y);
  const step = years.length > 8 ? 2 : 1, grid = years.map(y => `<s style="left:${x(t(y + '-01-01')).toFixed(2)}%"></s>`).join('');
  $('rolenote').textContent = `One bar for each office held on or after 1 January ${y0}. A role that has not ended runs to ${day(asof)}, when the data was last refreshed.${roles.some(r => r.body === CABINET) ? ' “US Cabinet” means the heads of the 15 executive departments and the other posts the White House of the day gave Cabinet rank.' : ''}`;
  el.innerHTML = `<div class="tl"><div class="tlrow axis" aria-hidden="true"><span></span><div class="track">${years.filter((y, i) => i % step === 0).map(y => `<em style="left:${x(t(y + '-01-01')).toFixed(2)}%">${y}</em>`).join('')}</div></div>` +
    roles.map(r => { const s = r.start ? t(r.start) : NaN, e = r.end ? t(r.end) : b, ok = isFinite(s) && isFinite(e), l = ok ? x(s) : 0, w = ok ? Math.max(.6, x(e) - l) : 0;
      const when = r.start ? `${day(r.start)} to ${r.end ? day(r.end) : 'now'}` : 'dates not recorded', where = [seatText(r.district), areaName(p.country, r.area)].filter((v, i, arr) => v && arr.indexOf(v) === i).join(' · ');
      return `<div class="tlrow"><span class="lab2">${dot(pkey(r.party))}<span><b>${esc(r.title || r.body || 'Role')}</b>${r.title && r.body ? `<small>${esc(r.body)}</small>` : ''}<small>${esc([where, party(pkey(r.party))[0]].filter(Boolean).join(' · '))}</small><small>${esc(when)}</small></span></span>
        <div class="track" aria-hidden="true">${grid}${ok ? `<i class="${isFinite(s) && s < a ? 'before ' : ''}${r.end ? '' : 'open'}" style="left:${l.toFixed(2)}%;width:${w.toFixed(2)}%" title="${esc((r.title || r.body || 'Role') + ': ' + when)}"></i>` : ''}</div></div>`; }).join('') + '</div>' +
    (roles.some(r => r.start && t(r.start) < a) ? `<p class="src">A bar that starts at the left edge began before ${y0}; its real start date is printed beside it.</p>` : '');
}

/* ---------- fact-checked claims ---------- */
const dateOf = c => c.reviewed_on || c.said_on || '';
function claimsBlock(claims, p, n) {
  if (!claims.length) {   /* counts are known from the roster, the list is not */
    const r = (p.claims && p.claims.ratings) || {};
    $('ctiles').innerHTML = `<div class="stat"><b>${fmt(n)}</b>fact-checked claims linked</div>`;
    $('cshare').innerHTML = PL.share('rating', PL.RATING.map(m => ({ k: m.k, n: num(r[m.k]) }))) + PL.legend('rating', PL.RATING.filter(m => num(r[m.k])).map(m => m.k));
    $('cyears').hidden = true; $('clistwrap').hidden = true; return;
  }
  $('cyears').hidden = false; $('clistwrap').hidden = false;
  const key = c => PL.RT[c.rating] ? c.rating : 'unrated', dates = claims.map(dateOf).filter(Boolean).sort(), checkers = new Set(claims.map(c => c.checker || PL.host(c.url)).filter(Boolean));
  const by = k => claims.filter(c => key(c) === k).length;
  $('ctiles').innerHTML = [[fmt(claims.length), claims.length === 1 ? 'fact-checked claim' : 'fact-checked claims'], [dates.length ? day(dates[0]) : 'Not dated', 'earliest fact-check'], [dates.length ? day(dates[dates.length - 1]) : 'Not dated', 'latest fact-check'], [fmt(checkers.size), checkers.size === 1 ? 'fact-checker' : 'fact-checkers']]
    .map(([b, l]) => `<div class="stat"><b>${esc(b)}</b>${esc(l)}</div>`).join('');
  $('cshare').innerHTML = PL.share('rating', PL.RATING.map(m => ({ k: m.k, n: by(m.k) }))) + PL.legend('rating', PL.RATING.filter(m => by(m.k)).map(m => m.k));

  /* by year, stacked in the fixed order of the scale */
  const yr = c => +dateOf(c).slice(0, 4), dated = claims.filter(c => yr(c) > 1900), ys = dated.map(yr);
  if (!dated.length) { noPlot('pYear', 'None of these fact-checks carries a date, so they cannot be set out by year.'); say('yearmsg', ''); }
  else {
    const lo = Math.min(...ys), hi = Math.max(...ys), years = []; for (let y = lo; y <= hi; y++) years.push(y);
    const table = years.map(y => PL.RATING.map(m => dated.filter(c => yr(c) === y && key(c) === m.k).length)), used = PL.RATING.map((m, j) => table.some(r => r[j]));
    const pad = Math.max(0, (6 - years.length) / 2);
    plot('pYear', PL.RATING.map((m, j) => ({ type: 'bar', name: m.label, x: years, y: table.map(r => r[j]), marker: { color: m.color, line: { color: SURFACE, width: 2 } }, hovertemplate: `%{x}: %{y} ${m.k === 'unrated' ? 'with no rating given' : 'rated ' + m.label.toLowerCase()}<extra></extra>` })).filter((tr, j) => used[j]),
      PL.LAY({ showlegend: PL.plotLegend('pYear', 'rating', PL.RATING.filter((m, j) => used[j]).map(m => m.k)), barmode: 'stack', bargap: .45, legend: LEG, margin: { l: 40, r: 10, t: 34, b: 30 }, xaxis: PL.AX({ dtick: years.length > 12 ? 2 : 1, tickformat: 'd', range: [lo - .6 - pad, hi + .6 + pad], showgrid: false }), yaxis: PL.AX({ rangemode: 'tozero', tickformat: ',d', dtick: Math.max(...table.map(r => r.reduce((x, v) => x + v, 0))) < 6 ? 1 : undefined, title: { text: 'Fact-checks', font: { size: 12 } } }) }));
    PL.tableView('pYear', ['Year', ...PL.RATING.filter((m, j) => used[j]).map(m => m.label), 'All'], years.map((y, i) => [String(y), ...table[i].filter((v, j) => used[j]), table[i].reduce((x, v) => x + v, 0)]));
    const tot = table.map(r => r.reduce((x, v) => x + v, 0)), peak = tot.indexOf(Math.max(...tot)), t2 = by('true') + by('mostly-true'), f2 = by('mostly-false') + by('false');
    say('yearmsg', `Fact-checkers published ${plural(claims.length, 'check')} of ${p.name}'s claims${lo === hi ? ` in ${lo}` : ` between ${lo} and ${hi}`}: ${fmt(t2) || 0} rated true or mostly true, ${fmt(by('mixed')) || 0} mixed, ${fmt(by('misleading')) || 0} misleading or missing context, ${fmt(by('unsupported')) || 0} unsupported or disputed${by('unrated') ? ',' : ' and'} ${fmt(f2) || 0} mostly false or false${by('unrated') ? ` and ${fmt(by('unrated'))} with no rating given` : ''}.${years.length > 1 ? ` The most were published in ${years[peak]} (${fmt(tot[peak])}).` : ''}${dated.length < claims.length ? ` ${plural(claims.length - dated.length, 'check')} with no date ${claims.length - dated.length === 1 ? 'is' : 'are'} left off the chart.` : ''}`);
  }

  /* the table, 25 to a page */
  const st = { rating: '', page: 1 };
  $('crate').innerHTML = `<option value="">All ratings (${fmt(claims.length)})</option>` + PL.RATING.filter(m => by(m.k)).map(m => `<option value="${m.k}">${esc(m.label)} (${fmt(by(m.k))})</option>`).join('');
  const paint = () => { const list = claims.filter(c => !st.rating || key(c) === st.rating), pages = Math.max(1, Math.ceil(list.length / PER_TABLE)); st.page = Math.min(st.page, pages); const from = (st.page - 1) * PER_TABLE, view = list.slice(from, from + PER_TABLE);
    $('ccount').textContent = `${fmt(from + 1)} to ${fmt(from + view.length)} of ${fmt(list.length)}`;
    $('ctable').innerHTML = `<div class="scroll"><table><thead><tr><th>Checked</th><th>Claim</th><th>Rating</th><th>Fact-checker</th></tr></thead><tbody>` + view.map((c, i) => `<tr><td class="d">${day(dateOf(c)) || 'Not dated'}</td><td><button class="open" type="button" data-open data-i="${from + i}">${esc(PL.short(c.text, 220))}</button>${c.said_on && c.said_on !== c.reviewed_on ? `<small>Said ${day(c.said_on)}${c.context ? ', ' + esc(c.context) : ''}</small>` : ''}</td><td>${chip('rating', key(c), PL.RT[key(c)].label)}${c.rating_label ? `<small>“${esc(c.rating_label)}”</small>` : ''}</td><td>${link(c.url, c.checker || PL.host(c.url))}</td></tr>`).join('') + '</tbody></table></div>';
    PL.rows('ctable');
    $('ctable').onclick = e => { const b = e.target.closest('button[data-i]'); if (b && list[+b.dataset.i]) PL.drawer(PL.claimHtml(list[+b.dataset.i])); };
    pager($('cpager'), st.page, pages, pg => { st.page = pg; paint(); $('clistwrap').scrollIntoView({ behavior: PL.reduced() ? 'auto' : 'smooth', block: 'start' }); }); };
  $('crate').onchange = e => { st.rating = e.target.value; st.page = 1; paint(); };
  paint();
}

/* ---------- promises ---------- */
/* One list of promises: the mix of statuses, a line that sums it up, and the table. */
function promiseList(el, list, intro, maker) {
  const key = x => PL.ST[x.status] ? x.status : 'not-rated', pages = Math.max(1, Math.ceil(list.length / PER_TABLE)); let page = 1;
  el.innerHTML = PL.share('status', PL.STATUS.map(m => ({ k: m.k, n: list.filter(x => key(x) === m.k).length }))) + PL.legend('status', PL.STATUS.filter(m => list.some(x => key(x) === m.k)).map(m => m.k)) +
    `<p class="msg">${intro}: ${PL.statusSummary(list)}.</p><div class="ptab"></div><div class="pager"></div>`;
  const tab = el.querySelector('.ptab');
  const paint = () => { const from = (page - 1) * PER_TABLE;
    tab.innerHTML = `<div class="scroll"><table><thead><tr><th>Promise</th>${maker ? '<th>Made by</th>' : ''}<th>Status, and who gave it</th><th>Source</th><th>Updated</th></tr></thead><tbody>` +
      list.slice(from, from + PER_TABLE).map((x, i) => `<tr><td><button class="open" type="button" data-open data-i="${from + i}">${esc(PL.short(x.title, 200))}</button>${x.government || x.topic ? `<small>${esc([maker ? '' : x.government, x.topic].filter(Boolean).join(' · '))}</small>` : ''}</td>${maker ? `<td>${esc(x.made_by || '')}</td>` : ''}<td>${PL.statusCell(x)}</td><td>${PL.statusSource(x)}</td><td class="d">${day(x.updated_on || (x.ai && x.ai.run) || '')}</td></tr>`).join('') + '</tbody></table></div>';
    PL.rows(tab);
    pager(el.querySelector('.pager'), page, pages, pg => { page = pg; paint(); el.scrollIntoView({ behavior: PL.reduced() ? 'auto' : 'smooth', block: 'start' }); }); };
  tab.onclick = e => { const b = e.target.closest('button[data-i]'); if (b && list[+b.dataset.i]) PL.drawer(PL.promiseHtml(list[+b.dataset.i])); };
  paint();
}
/* The person's own promises, then those of each government they led that the party or another minister made. */
function promisesBlock(ids, p, all, led) {
  const own = $('prown'), gov = $('prgov'); own.innerHTML = gov.innerHTML = '';
  if (p.promises && !ids.length && cnt(p.promises)) {      /* counts are known from the roster, the list is not */
    const s = p.promises.statuses || {};
    own.innerHTML = PL.share('status', PL.STATUS.map(m => ({ k: m.k, n: num(s[m.k]) }))) + PL.legend('status', PL.STATUS.filter(m => num(s[m.k])).map(m => m.k)) + '<div class="empty">The list of this person’s promises could not be loaded.</div>';
  } else if (ids.length && !all) own.innerHTML = `<div class="empty">${plural(ids.length, 'promise')} ${ids.length === 1 ? 'is' : 'are'} linked to this person, but the promise file (promises.json) could not be loaded.</div>`;
  else if (ids.length) {
    const by = new Map(all.map(x => [x.id, x])), list = ids.map(i => by.get(i)).filter(Boolean), lost = ids.length - list.length;
    if (list.length) promiseList(own, list, `Of ${plural(list.length, 'promise')} on record made by ${esc(p.name)} in person`);
    if (lost) own.insertAdjacentHTML('beforeend', `<p class="src">${plural(lost, 'promise')} linked to this person could not be found in promises.json and ${lost === 1 ? 'is' : 'are'} not shown.</p>`);
  }
  for (const [g, list] of led) {
    const box = document.createElement('div'); box.className = 'sub'; gov.append(box);
    box.innerHTML = `<h3>The government they led: ${esc(g.label)}</h3><p>Made for this government by the party, by the government itself or by another of its members, not by ${esc(p.name)} in person.</p><div class="sub"></div>`;
    promiseList(box.lastElementChild, list, `Of ${plural(list.length, 'such promise')} on record`, true);
  }
}

/* ---------- public reaction: shown apart from every rating ---------- */
function reactionBlock(list, R) {
  const min = num(R.min_sample) || 0, TONE = PL.TONE.map(([k, c]) => [k[0].toUpperCase() + k.slice(1), c]);
  $('rcaveat').hidden = !R.caveat || !list.length; $('rcaveat').textContent = R.caveat || '';
  $('rmodel').textContent = [R.model && list.length ? `Tone was labelled by ${R.model}` : '', R.updated ? `last updated ${day(String(R.updated).slice(0, 10))}` : '', 'Only daily totals are kept: no post text and no usernames.'].filter(Boolean).join(' · ');
  $('rlist').innerHTML = list.map((s, i) => `<div class="sub"><h3>${esc(s.source || 'Source')} <small>${plural(num(s.n), 'post')} read${s.from ? `, ${day(s.from)}${s.to !== s.from ? ' to ' + day(s.to) : ''}` : ''}</small></h3>${s.query ? `<p class="src">Posts were found with this search: <span class="query">${esc(s.query)}</span>. At most 200 a day are read, one per author, so a bar does not show how much was posted.</p>` : ''}<div class="plot" id="pReact${i}" style="height:260px"></div><p class="msg" id="reactmsg${i}" hidden></p></div>`).join('');
  list.forEach((s, i) => {
    const days = (Array.isArray(s.days) ? s.days : []).filter(d => Array.isArray(d) && d[0]).sort((a, b) => a[0].localeCompare(b[0])), n = num(s.n) || days.reduce((t, d) => t + num(d[1]) + num(d[2]) + num(d[3]), 0);
    if (n < min || !days.length) return noPlot('pReact' + i, n < min ? `Too few posts to chart: ${fmt(n) || 0} found, and at least ${fmt(min)} are needed before tone is shown.` : 'No daily counts were stored for this source.');
    const sum = j => days.reduce((t, d) => t + num(d[j]), 0), tot = sum(1) + sum(2) + sum(3);
    if (days.length < 4) {                                                            /* two or three days are no trend: one bar says it better */
      const box = $('pReact' + i), parts = TONE.map(([name, color], j) => [name, color, sum(j + 1)]).filter(x => x[2]), says = parts.map(x => `${x[0]} ${fmt(x[2])} (${pct(x[2], tot)})`).join(', ');
      box.className = ''; box.style.height = 'auto';
      box.innerHTML = `<div class="share" role="img" aria-label="${esc(says)}" title="${esc(says)}">${parts.map(([, color, v]) => `<span style="flex:${v} 0 0;background:${color};color:${ink(color)}">${v / tot >= .09 ? pct(v, tot) : ''}</span>`).join('')}</div><p class="tones">${parts.map(([name, color, v]) => `<span class="chip"><i style="background:${color}"></i>${name} ${fmt(v)}</span>`).join('')}</p>`;
    } else {
    plot('pReact' + i, TONE.map(([name, color], j) => ({ type: 'bar', name, x: days.map(d => d[0]), y: days.map(d => num(d[j + 1])), width: 864e5 * .7, marker: { color, line: { color: SURFACE, width: days.length > 45 ? 0 : 2 } }, hovertemplate: `%{x|%-d %b %Y}: %{y:,} ${name.toLowerCase()}<extra></extra>` })),
      PL.LAY({ barmode: 'stack', bargap: .3, legend: LEG, margin: { l: 44, r: 10, t: 34, b: 30 }, xaxis: PL.AX({ type: 'date', tickformat: '%-d %b', showgrid: false, ...(days.length <= 10 ? { dtick: 864e5, tick0: days[0][0], range: [Date.parse(days[0][0]) - 432e5, Date.parse(days[days.length - 1][0]) + 432e5] } : {}) }), yaxis: PL.AX({ rangemode: 'tozero', tickformat: ',d', title: { text: 'Posts read a day', font: { size: 12 } } }) }));
    PL.tableView('pReact' + i, ['Day', 'Positive', 'Neutral', 'Negative'], days.map(d => [day(d[0]), num(d[1]), num(d[2]), num(d[3])]));
    }
    say('reactmsg' + i, tot ? `Of ${plural(tot, 'post')} counted on ${s.source || 'this source'}, ${fmt(sum(1)) || 0} were labelled positive (${pct(sum(1), tot)}), ${fmt(sum(2)) || 0} neutral (${pct(sum(2), tot)}) and ${fmt(sum(3)) || 0} negative (${pct(sum(3), tot)}). This describes the posts, not whether anything the person said is true.` : '');
  });
}

/* How often the person's English Wikipedia article was opened, day by day. Interest, for good or bad reasons: never tone. */
function viewsBlock(a) {
  const box = $('rviews'); box.hidden = !a; if (!a) return;
  const days = a.days.filter(d => Array.isArray(d) && /^\d{4}-\d{2}-\d{2}$/.test(d[0] || '')).map(d => [d[0], num(d[1]) || 0]).sort((x, y) => x[0].localeCompare(y[0]));
  const n = days.length, sum = days.reduce((t, d) => t + d[1], 0), top = days.reduce((m, d) => d[1] > m[1] ? d : m, ['', -1]);
  box.innerHTML = `<h3>Wikipedia <small>${n ? `${day(days[0][0])}${n > 1 ? ' to ' + day(days[n - 1][0]) : ''}` : ''}</small></h3><p class="src">How often the English article ${link('https://en.wikipedia.org/wiki/' + encodeURIComponent(String(a.article || '').replace(/ /g, '_')), a.article || 'about them')} was opened. It shows interest, for good or bad reasons, not approval.</p><div class="plot" id="pViews" style="height:240px"></div><p class="msg" id="viewsmsg" hidden></p>`;
  if (n < 3) return noPlot('pViews', 'Fewer than three days are on record, so there is nothing to draw yet.');
  plot('pViews', [{ type: 'scatter', mode: n > 45 ? 'lines' : 'lines+markers', x: days.map(d => d[0]), y: days.map(d => d[1]), line: { color: PL.CAT[1], width: 2 }, marker: { size: 6, color: PL.CAT[1] }, fill: 'tozeroy', fillcolor: 'rgba(183,143,47,.12)', hovertemplate: '%{x|%-d %b %Y}<br><b>%{y:,}</b> views<extra></extra>' }],
    PL.LAY({ showlegend: false, hovermode: 'x', margin: { l: 58, r: 12, t: 10, b: 30 }, xaxis: PL.AX({ type: 'date', tickformat: '%-d %b', showgrid: false }), yaxis: PL.AX({ rangemode: 'tozero', tickformat: '~s', title: { text: 'Views a day', font: { size: 12 } } }) }));
  PL.tableView('pViews', ['Day', 'Views'], days.map(d => [day(d[0]), d[1]]).reverse(), [false, true]);
  say('viewsmsg', `The article was opened ${plural(sum, 'time')} in ${plural(n, 'day')}, about ${fmt(Math.round(sum / n))} a day. The busiest day was ${day(top[0])}, with ${plural(top[1], 'view')}.`);
}

/* ---------- start ---------- */
PL.chrome('people', []);
(async () => {
  const id = PL.param('id');
  const [meta, idx] = await Promise.all([PL.load('meta.json'), PL.load('people/index.json')]);
  META = meta; $('asof').innerHTML = PL.asOf(meta); $('preview').hidden = !(meta && meta.preview);
  if (idx && Array.isArray(idx.cols) && Array.isArray(idx.rows) && idx.cols.includes('id') && idx.cols.includes('name')) { IDX = idx; C = Object.fromEntries(idx.cols.map((c, i) => [c, i])); }
  if (id) await profile(id); else directory();
})();
}
