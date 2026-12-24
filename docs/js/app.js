/* Promise ledger, the main page: filters, the play-through-time control and every panel.
   The data files sit in data/ and are rebuilt by pipeline/; their shapes are in pipeline/DATA.md.
   Any file may be missing. Each panel then says plainly what is not there yet. */
{
const { $, esc, fmt, pct, day, short, link, STATUS, RATING, ST, RT, CAT, OTHER, SEQ, LAY, AX, chip, share, party, dot, refline, load, tableView } = PL;

PL.chrome('index', [['#promises', 'Promises'], ['#journeys', 'Time'], ['#numbers', 'Numbers'], ['#claims', 'Claims'], ['#speakers', 'Speakers'], ['#map', 'Map'], ['#search', 'Search'], ['#method', 'Method']]);

const MON = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');
const mi = s => { s = String(s || ''); const y = +s.slice(0, 4), m = +s.slice(5, 7); return y > 0 && m >= 1 && m <= 12 ? y * 12 + m - 1 : NaN; };   // "2024-03-09" -> month number
const isM = s => { const m = mi(s); return m === m; };
const im = i => Math.floor(i / 12) + '-' + String(i % 12 + 1).padStart(2, '0');
const yr = i => Math.floor(i / 12);
const monthName = i => MON[i % 12] + ' ' + yr(i);
const arr = x => Array.isArray(x) ? x : [];
const obj = x => x && typeof x === 'object' ? x : {};
const zero = keys => Object.fromEntries(keys.map(k => [k, 0]));
const plural = (n, one, many) => `${fmt(n)} ${n === 1 ? one : many || one + 's'}`;
/* Plotly reads a little HTML in labels, so anything from the data has its angle brackets taken out first. */
const px = s => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const lower = s => s.charAt(0).toLowerCase() + s.slice(1);
const listing = a => a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1];

const COUNTRIES = ['UK', 'US'], CNAME = { UK: 'United Kingdom', US: 'United States' };
const NATIONS = ['England', 'Scotland', 'Wales', 'Northern Ireland'];
const SK = STATUS.map(s => s.k), RK = RATING.map(r => r.k);
const SI = Object.fromEntries(SK.map((k, i) => [k, i]));
const sk = k => ST[k] ? k : 'not-rated', rk = k => RT[k] ? k : 'unrated';
const SURFACE = '#0a0e1d', INK = '#e4e8ff', HAZE = '#969fc4';
/* Stacks are listed in the legend in the order they are stacked, first to last. */
const LEG = { orientation: 'h', x: 0, y: 1.02, yanchor: 'bottom', font: { color: '#c3c9e6' }, traceorder: 'normal' };

let META = {}, PROM = [], CI = null, PAIRS = [], PEOPLE = null, US = [], UKN = [], IV = [];
let Y0 = 2016, Y1 = 2026, START = 2016 * 12, END = 2026 * 12 + 11, HASC = false;
const GOV = new Map(), GOVRANK = new Map(), PID = new Map(), PARTYOF = new Map(), PC = {};
const DEF = { country: 'Both', gov: '', party: '', topic: '', by: '', from: 2016 };
const S = { ...DEF, speed: '1', shape: 'tree', gran: 'year', cmode: 'count', who: 'person', mapBy: 'claims', kind: 'promises', pair: '', q: '', rate: '', cyear: 0, page: 0 };
/* The player holds the month in view. At the last month the whole record shows; before it, every dated panel is cut off there. */
const P = { on: false, auto: false, raf: 0, m: 0, f: 0, last: 0 };
const cutAt = () => P.m < END ? P.m : null;

/* ---------- drawing helpers ---------- */
function say(id, text) { const e = $('k-' + id); if (!e) return; if (e.textContent !== text) e.textContent = text || ''; e.hidden = !text; }
/* Say plainly that a panel has nothing to show, and take away its table and key message. */
function blank(id, msg) {
  const el = $(id); if (!el) return;
  if (window.Plotly && (el.data || el._fullLayout)) { Plotly.purge(el); el._bound = false; }
  el._kind = ''; el.classList.add('is-empty'); PL.empty(el, msg);
  for (const x of ['-tv', '-lg']) { const part = $(id + x); if (part) part.hidden = true; }
  say(id, '');
}
const fill = (id, html) => { const el = $(id); el.classList.remove('is-empty'); el.innerHTML = html; if (id === 'results' || id === 'changes') PL.rows(el); };
function plot(id, traces, layout, kind, cfg) {
  const el = $(id);
  if (el.classList.contains('is-empty')) { el.classList.remove('is-empty'); el.innerHTML = ''; }
  if (el._kind && el._kind !== kind && window.Plotly) { Plotly.purge(el); el._bound = false; }
  el._kind = kind;
  PL.draw(el, traces, layout, cfg);
  return el;
}
const onClick = (el, fn) => { if (el && el.on && !el._bound) { el._bound = true; el.on('plotly_click', e => { if (e && e.points && e.points[0]) fn(e.points[0]); }); } };
function twin(id, cols, rows, numeric) { tableView(id, cols, rows, numeric); const tv = $(id + '-tv'); if (tv) tv.hidden = false; }
const note = (id, parts) => { const e = $(id), t = parts.filter(Boolean).join(' '); e.textContent = t; e.hidden = !t; };
/* Whole numbers on an axis of counts, with no repeated ticks when the counts are small. */
const counts = max => max < 6 ? { tickformat: ',d', dtick: 1 } : { tickformat: ',d' };
/* A line where the month in view is, as on the Hire/Fire index. */
const cutLine = () => cutAt() == null ? [] : [{ type: 'line', xref: 'x', yref: 'paper', x0: im(P.m) + '-15', x1: im(P.m) + '-15', y0: 0, y1: 1, line: { color: 'rgba(217,178,95,.6)', width: 1 }, layer: 'below' }];
let gl = null;
const hasGL = () => { if (gl == null) { try { const c = document.createElement('canvas'); gl = !!(window.WebGLRenderingContext && (c.getContext('webgl') || c.getContext('experimental-webgl'))); } catch (e) { gl = false; } } return gl; };

/* ---------- filters ---------- */
const inCountry = c => S.country === 'Both' || c === S.country;
const baseP = p => inCountry(p.country) && (!S.gov || p.gov === S.gov) && (!S.party || p.party === S.party) && (!S.topic || p.topic === S.topic) && p._y0 >= S.from;
/* A promise holds the rating of its latest recorded event on or before the month in view. */
const eventAt = (p, c) => { let e = p._ev[0]; for (const x of p._ev) { if (x.m > c) break; e = x; } return e; };
const nonePromises = () => !PROM.length ? 'No promises have been loaded yet. The first refresh fills this in.' : view().places.R.length ? 'Only states and nations have promises in view. They are listed by place under “States and nations”.' : cutAt() != null ? `No promise in view had been made, or added to this ledger, by ${monthName(P.m)}.` : 'No promises match these filters.';
const noneClaims = () => !HASC ? 'No fact-checks have been loaded yet. The first refresh fills this in.' : cutAt() != null ? `No fact-checks in view had been published by ${monthName(P.m)}.` : 'No fact-checks match these filters.';

/* Put a promise's dated events in order. It counts from the first of them; with no history it counts from the date it was last updated.
   Every event says who gave the status: a named tracker, the AI pass, or nobody yet (on the register, awaiting assessment). */
function prep(p) {
  const by = p.rated_by === 'tracker' || p.rated_by === 'ai' || p.rated_by === 'none' ? p.rated_by : p.status_label ? 'tracker' : 'none';
  p._by = by; p.status = by === 'none' ? 'not-rated' : sk(p.status);
  const whose = h => h.kind === 'ai-assessment' ? 'ai' : by === 'tracker' ? 'tracker' : by === 'ai' && sk(h.status) !== 'not-rated' ? 'ai' : 'none';
  /* On one day, being put on the register comes before being assessed. */
  const turn = h => h.kind === 'first-seen' ? 0 : 1;
  const ev = arr(p.history).filter(h => h && isM(h.date) && !(by === 'tracker' && h.kind === 'ai-assessment')).sort((a, b) => a.date < b.date ? -1 : a.date > b.date ? 1 : turn(a) - turn(b)).map(h => { const w = whose(h); return { date: h.date, m: mi(h.date), status: w === 'none' ? 'not-rated' : sk(h.status), by: w, label: h.status_label || '', url: h.url || '', title: h.title || '' }; });
  const g = GOV.get(p.gov), ran = by === 'ai' && p.ai && isM(p.ai.run) ? p.ai.run : p.updated_on, first = [ran, p.updated_on, p.made_on, p.first_seen, g && g.start].find(isM) || '';
  const now = (date, m) => ({ date, m, status: p.status, by, label: p.status_label || '', url: p.url || '', title: '' });
  if (!ev.length) ev.push(now(first, first ? mi(first) : END));
  else { const last = ev[ev.length - 1], ok = isM(ran) && ran >= last.date;
    /* Where the record's status differs from its last dated event and no later date is given, the record's status is taken to hold only now. */
    if (last.status !== p.status || last.by !== by) ev.push(now(ok ? ran : '', ok ? mi(ran) : END)); }
  /* A promise on the ledger's own register counts from the day it was made: until someone assesses it, it is awaiting assessment. */
  if (by !== 'tracker' && isM(p.made_on) && (!ev[0].date || p.made_on < ev[0].date)) ev.unshift({ date: p.made_on, m: mi(p.made_on), status: 'not-rated', by: 'none', label: '', url: p.source_made || p.url || '', title: 'Promise made' });
  /* This ledger's own assessments began in December 2026. For the months before a promise was first assessed, it is shown with the status that
     assessment gave it, from the month it was made: the mark says how the promise turned out, not how it stood then. The page says so. */
  const k = by === 'tracker' ? -1 : ev.findIndex(e => e.by === 'ai');
  if (k > 0) ev.splice(0, k + 1, { ...ev[k], m: ev[0].m });
  ev.forEach(e => { e.m = Math.min(END, e.m); });
  p._ev = ev; p._m0 = Math.max(START, ev[0].m); p._y0 = yr(p._m0); p._first = ev[0].status; p._now = p.status; p._byNow = by;
  p._moves = [];
  for (let i = 1; i < ev.length; i++) if (ev[i].status !== ev[i - 1].status) p._moves.push({ p, date: ev[i].date, m: ev[i].m, a: ev[i - 1], b: ev[i] });
}

/* The fact-checks in view. Monthly counts carry a country but no party or topic; with a topic chosen the yearly topic counts are used instead. */
function claimScope() {
  const g = S.gov ? GOV.get(S.gov) : null, tot = zero(RK), rows = [];
  let m0 = Math.max(START, S.from * 12), m1 = P.m, unit = 'month', n = 0;
  if (g) { if (isM(g.start)) m0 = Math.max(m0, mi(g.start)); if (isM(g.end)) m1 = Math.min(m1, mi(g.end)); }
  const okC = c => inCountry(c) && (!g || c === g.country);
  const add = (t, r) => { const k = rk(r.rating), v = +r.n || 0; if (!v) return; rows.push([t, k, v]); tot[k] += v; n += v; };
  if (CI && m0 <= m1) {
    if (S.topic) { unit = 'year'; for (const r of arr(CI.by_topic_year)) if (r && r.topic === S.topic && okC(r.country) && r.year >= yr(m0) && r.year <= yr(m1)) add(+r.year, r); }
    else for (const r of arr(CI.by_month)) { const m = r ? mi(r.m) : NaN; if (m >= m0 && m <= m1 && okC(r.country)) add(m, r); }
  }
  return { rows, tot, n, unit, m0, m1, y0: yr(m0), y1: yr(m1), gov: g, okC, whole: m0 % 12 === 0 && (m1 % 12 === 11 || m1 === END) };
}

/* A promise by a governor, a devolved government or a mayor belongs to its place and to no national government. It counts in the
   tiles, the map and the search; the walls and the charts of promises keep to national governments and trackers' national lists. */
const ofPlace = p => !GOV.has(p.gov) && ['state', 'devolved', 'local'].includes(p.level);
const tally = () => ({ R: [], n: zero(SK), ai: zero(SK), by: { tracker: 0, ai: 0, none: 0 } });
let VKEY = '', V = null;
/* What is in view: { R, n, ai, by } for national promises, the same again as `places` for the states and nations and `all` for both. */
function view() {
  const key = [S.country, S.gov, S.party, S.topic, S.by, S.from, P.m].join('|');
  if (key === VKEY) return V;
  const national = tally(), places = tally(), all = tally();
  for (const p of PROM) if (baseP(p) && p._m0 <= P.m) { const e = eventAt(p, P.m); if (S.by && e.by !== S.by) continue;
    p._now = e.status; p._byNow = e.by; for (const t of [all, ofPlace(p) ? places : national]) { t.n[e.status]++; t.by[e.by]++; if (e.by === 'ai') t.ai[e.status]++; t.R.push(p); } }
  VKEY = key; V = { ...national, places, all, claims: claimScope() };
  return V;
}
/* Who gave the statuses in view, in words. Used under every promise chart so an AI assessment is never read as a tracker's rating. */
const whoRated = v => { const b = v.by, parts = [];
  if (b.ai) parts.push(`${fmt(b.ai)} ${b.ai === 1 ? 'is an AI assessment' : 'are AI assessments'} made from the evidence linked on the record`);
  if (b.tracker) parts.push(`${fmt(b.tracker)} ${b.tracker === 1 ? 'is a rating' : 'are ratings'} by a named tracker`);
  if (b.none) parts.push(`${fmt(b.none)} ${b.none === 1 ? 'awaits' : 'await'} assessment`);
  return parts.length ? `Of the ${plural(v.R.length, 'status', 'statuses')} shown, ${listing(parts)}.` : ''; };

/* ---------- number tiles ---------- */
const peopleIn = (x, c) => { const p = obj(x.people); if (S.party) return +obj(p.by_party)[S.party] || 0; return c === 'US' ? (+p.federal || 0) + (+p.state || 0) : (+p.commons || 0) + (+p.lords || 0) + (+p.devolved || 0); };
function peopleCount() {
  if (PEOPLE) return PEOPLE.rows.filter(r => inCountry(r[PC.country]) && (!S.party || r[PC.party] === S.party)).length;
  if (US.length || UKN.length) return (inCountry('US') ? US.reduce((t, s) => t + peopleIn(s, 'US'), 0) : 0) + (inCountry('UK') ? UKN.reduce((t, s) => t + peopleIn(s, 'UK'), 0) : 0);
  return S.country === 'Both' && !S.party ? +obj(META.counts).people || 0 : 0;
}
const ivCountry = v => { const ids = arr(v.speakers).map(s => s && s.person_id).filter(Boolean); return !ids.length ? '' : ids.every(i => /^uk:/.test(i)) ? 'UK' : ids.every(i => /^us/.test(i)) ? 'US' : 'Both'; };
const ivCount = () => IV.filter(v => { if (!v) return false; const m = mi(v.date), c = ivCountry(v); return (!(m === m) || (m <= P.m && yr(m) >= S.from)) && (S.country === 'Both' || c === S.country || c === 'Both'); }).length;
function stats() {
  const v = view().all, c = view().claims, all = S.party ? ', all parties' : '', small = n => `${n ? fmt(n) : 'none'} AI-assessed`;
  const tiles = [[v.R.length, 'promises on record', v.by.none ? `${fmt(v.by.none)} awaiting assessment` : ''], [v.n.kept, 'kept', small(v.ai.kept)], [v.n.broken, 'broken', small(v.ai.broken)], [v.n['in-progress'] + v.n.stalled, 'in progress or stalled', small(v.ai['in-progress'] + v.ai.stalled)],
    [c.n, 'fact-checks stored' + all], [c.tot.false + c.tot['mostly-false'], 'rated false or mostly false by fact-checkers' + all, c.n ? `of ${fmt(PL.findings(c.tot))} that carry a finding` : ''], [peopleCount(), 'people on record'], [ivCount(), 'interviews checked']];
  $('stats').innerHTML = tiles.map(([n, t, s]) => `<div class="stat"><b>${fmt(n)}</b>${esc(t)}${s ? `<small>${esc(s)}</small>` : ''}</div>`).join('');
}

/* ---------- promises, government by government ---------- */
const govDates = g => `${isM(g.start) ? day(g.start) : 'Start not recorded'} to ${g.end ? day(g.end) : 'now'}`;
const govRank = k => GOVRANK.has(k) ? GOVRANK.get(k) : 1e6;
const trackerKey = p => 't:' + (p.country || '') + ':' + (p.tracker || 'Tracker not named');
const groupOf = p => GOV.has(p.gov) ? p.gov : trackerKey(p);
function wallGroups(v) {
  const by = new Map();
  for (const p of v.R) { const k = groupOf(p); if (!by.has(k)) by.set(k, []); by.get(k).push(p); }
  const out = [], gaps = [], seen = [...new Set([...COUNTRIES, ...v.R.map(p => p.country || '')])];
  for (const c of seen) {
    for (const g of [...GOV.values()].filter(x => x.country === c).sort((a, b) => govRank(a.key) - govRank(b.key))) {
      const list = by.get(g.key);
      if (list) out.push({ key: g.key, country: c, gov: g, label: g.label || g.key, list });
      /* A government in view with no promises is still named, once it has taken office, so a gap in coverage can be seen. */
      else if (inCountry(c) && (!S.gov || g.key === S.gov) && (!S.party || g.party === S.party) && !S.topic && mi(g.start) <= P.m && !(isM(g.end) && yr(mi(g.end)) < S.from)) gaps.push({ country: c, gov: g, tracked: PROM.some(p => p.gov === g.key) });
    }
    [...by.keys()].filter(k => k.startsWith('t:' + c + ':')).sort().forEach(k => out.push({ key: k, country: c, gov: null, label: by.get(k)[0].tracker || 'Tracker not named', list: by.get(k) }));
  }
  const WI = { tracker: 0, ai: 1, none: 2 };
  for (const g of out) { g.list.sort((a, b) => SI[a._now] - SI[b._now] || WI[a._byNow] - WI[b._byNow] || String(a.title || '').localeCompare(String(b.title || ''))); g.n = zero(SK); g.list.forEach(p => { g.n[p._now]++; }); }
  return { groups: out, gaps };
}
const wallSig = g => g.list.length + ':' + g.list.map(p => SI[p._now] + p._byNow[0]).join('');
const trackerLink = (name, gov) => { const t = arr(META.trackers).filter(x => x && x.name === name); const hit = t.find(x => x.gov === gov) || t[0]; return hit ? link(hit.url, name) : esc(name); };
const WHO = { ai: 'AI-assessed', none: 'awaiting assessment' };
/* How a row's promises were rated, in words: AI assessments, each tracker by name, and those still waiting. */
function howRated(g) {
  const ai = g.list.filter(p => p._byNow === 'ai'), none = g.list.filter(p => p._byNow === 'none').length, tr = new Map(), parts = [];
  for (const p of g.list) if (p._byNow === 'tracker') { const k = p.tracker || 'a tracker that is not named'; tr.set(k, (tr.get(k) || 0) + 1); }
  const seen = ai.filter(p => p.ai && p.ai.reviewed).length;
  if (ai.length) parts.push(`${fmt(ai.length)} assessed by AI from linked evidence${seen ? ` (${fmt(seen)} reviewed by a person)` : ''}`);
  for (const [name, n] of [...tr].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))) parts.push(`${fmt(n)} rated by ${trackerLink(name, g.key)}`);
  if (none) parts.push(`${fmt(none)} awaiting assessment`);
  return { text: parts.join(', ') + '.', tag: ai.length ? PL.aiTag({ reviewed: seen === ai.length }) : '' };
}
function wallBody(g) {
  const how = howRated(g);
  return `<div class="sharerow">${share('status', SK.map(k => ({ k, n: g.n[k] })))}${how.tag}</div><p class="how">${how.text}</p><div class="wall">` + g.list.map(p => {
    const t = esc(`${p.title || 'Untitled promise'}: ${ST[p._now].label}, ${p._byNow === 'tracker' ? 'rated by ' + (p.tracker || 'a tracker') : WHO[p._byNow]}`);
    return `<button type="button" data-open data-id="${esc(p.id)}"${p._byNow === 'ai' ? ' class="ai-set"' : ''} style="background:${ST[p._now].color}" title="${t}" aria-label="${t}"></button>`; }).join('') + '</div>';
}
/* A government's AI summary describes its whole list as it stands now, so it shows only while nothing narrows the view (.whole on #walls).
   It is open on a wide screen and one press away on a narrow one. */
let SUMS = {};
const WIDE = matchMedia('(min-width:861px)').matches;
const wholeView = () => cutAt() == null && !S.topic && !S.by && !S.party && S.from === DEF.from;
function wallSummary(g) {
  const x = SUMS[g.key];
  return x && x.text ? `<details class="gsum"${WIDE ? ' open' : ''}><summary><span class="ai">AI summary</span><small>${[x.model ? 'by ' + esc(x.model) : '', x.generated ? day(String(x.generated).slice(0, 10)) : ''].filter(Boolean).join(', ')}. ${x.reviewed === true ? 'Reviewed.' : 'Not reviewed by a person.'}</small></summary><p>${esc(x.text)}</p></details>` : '';
}
/* The governments in view that have no wall, in one line for each country. */
function wallGaps(gaps, c) {
  const line = (list, lead) => list.length ? `<p class="none">${lead} ${list.map(x => `${esc(x.gov.label || x.gov.key)} (${esc(govDates(x.gov))})`).join('; ')}.</p>` : '';
  const mine = gaps.filter(x => x.country === c);
  return line(mine.filter(x => !x.tracked), 'No promises have been loaded for:') + line(mine.filter(x => x.tracked), 'No promises in view for:');
}
function wallSide(g) {
  const x = g.gov;
  return `<div class="side"><h3>${esc(g.label)}</h3>${x ? `<small>${esc(govDates(x))}</small>` : ''}${x && x.party ? `<small>${dot(x.party)}${esc(party(x.party)[0])}</small>` : ''}${x && x.note ? `<small>${esc(x.note)}</small>` : ''}<small class="count">${plural(g.list.length, 'promise')}</small></div>`;
}
/* Promises by state and nation: how many, and a link to the place that lists them. */
function pPlaces() {
  const v = view().places, names = new Map(US.filter(s => s && s.code).map(s => [s.code, s.name || s.code])), by = new Map();
  for (const p of v.R) { const k = (p.country || '') + ':' + (p.area || ''); by.set(k, (by.get(k) || 0) + 1); }
  const rows = [...by].map(([k, n]) => { const c = k.slice(0, 2), a = k.slice(3); return { c, a, n, name: (c === 'US' && names.get(a)) || a || 'Place not recorded' }; }).sort((x, y) => x.name.localeCompare(y.name)), cs = COUNTRIES.filter(c => rows.some(r => r.c === c));
  if (!rows.length) return blank('byplace', !PROM.some(ofPlace) ? 'No promises by states or nations have been loaded yet.' : 'No promises by states or nations match these filters.');
  fill('byplace', cs.map(c => `<div class="byplace"><h4>${esc(CNAME[c])}</h4><ul>${rows.filter(r => r.c === c).map(r => `<li>${r.a ? `<a href="places.html?${c === 'US' ? 'state' : 'nation'}=${encodeURIComponent(r.a)}">${esc(r.name)}</a>` : esc(r.name)} <b>${fmt(r.n)}</b></li>`).join('')}</ul></div>`).join(''));
  say('byplace', `${plural(v.R.length, 'promise')} in view by ${listing(cs.map(c => { const n = rows.filter(r => r.c === c).length; return c === 'US' ? plural(n, 'US state or territory', 'US states and territories') : plural(n, 'UK nation'); }))}: ${listing(STATUS.filter(s => v.n[s.k]).map(s => `${fmt(v.n[s.k])} ${lower(s.label)}`))}. ${whoRated(v)}`);
}
let wallKeys = null; const wallSigs = new Map();
function pWalls(level) {
  pPlaces();
  const v = view(), { groups, gaps } = wallGroups(v), el = $('walls');
  if (!groups.length || !PROM.length) { wallKeys = null; blank('walls', nonePromises()); return; }
  el.classList.toggle('whole', wholeView());
  const keys = groups.map(g => g.key).concat(gaps.map(x => '-' + x.gov.key)).join('\n'), cs = [...new Set(groups.map(g => g.country))];
  if (level && keys === wallKeys) {                // a player step: only the rows that changed are rebuilt
    const rows = el.querySelectorAll('.wallrow');
    groups.forEach((g, i) => { const s = wallSig(g); if (wallSigs.get(g.key) === s || !rows[i]) return; wallSigs.set(g.key, s);
      rows[i].querySelector('.body').innerHTML = wallBody(g); rows[i].querySelector('.count').textContent = plural(g.list.length, 'promise'); });
  } else {
    let html = '';
    for (const c of cs) { if (cs.length > 1) html += `<h3 class="ctry">${esc(CNAME[c] || c || 'Country not recorded')}</h3>`;
      for (const g of groups) if (g.country === c) { html += `<div class="wallrow">${wallSide(g)}<div class="body">${wallBody(g)}</div>${wallSummary(g)}</div>`; wallSigs.set(g.key, wallSig(g)); }
      html += wallGaps(gaps, c); }
    fill('walls', html); wallKeys = keys;
  }
  twin('walls', ['Government or list', 'Country', 'Promises', ...STATUS.map(s => s.label), 'AI-assessed', 'Rated by a tracker', 'Awaiting assessment'], groups.map(g => [g.label, g.country, g.list.length, ...SK.map(k => g.n[k]), ...['ai', 'tracker', 'none'].map(w => g.list.filter(p => p._byNow === w).length)]), [false, false, true, ...SK.map(() => true), true, true, true]);
  const N = v.R.length, n = v.n;
  say('walls', `${cutAt() == null ? 'The ledger holds' : `Of the promises made by ${monthName(P.m)}, the ledger holds`} ${plural(N, v.places.R.length ? 'national promise' : 'promise')} in view across ${plural(groups.length, 'government or list', 'governments and lists')}: ${fmt(n.kept)} kept (${pct(n.kept, N)}), ${fmt(n['partly-kept'])} partly kept (${pct(n['partly-kept'], N)}), ${fmt(n['in-progress'])} in progress (${pct(n['in-progress'], N)}), ${fmt(n.stalled)} stalled (${pct(n.stalled, N)}), ${fmt(n.broken)} broken (${pct(n.broken, N)}) and ${fmt(n['not-rated'])} not yet rated (${pct(n['not-rated'], N)}). ${whoRated(v)}`);
}

/* ---------- how the ratings moved ---------- */
let FKEY = '', F = null;
/* How many promises stood at each status in each month, for the filters in force. Worked out once, then cut off at the month in view. */
function flow() {
  const key = [S.country, S.gov, S.party, S.topic, S.by, S.from].join('|');
  if (key === FKEY) return F;
  const a = Math.max(START, S.from * 12), n = Math.max(0, END - a + 1), d = SK.map(() => new Array(n + 1).fill(0)), w = { ai: new Array(n + 1).fill(0), tracker: new Array(n + 1).fill(0), none: new Array(n + 1).fill(0) };
  const span = (e, i, j) => { if (S.by && e.by !== S.by) return; d[SI[e.status]][i - a]++; d[SI[e.status]][j - a]--; w[e.by][i - a]++; w[e.by][j - a]--; };
  for (const p of PROM) {
    if (!baseP(p) || ofPlace(p) || p._m0 < a) continue;
    let cur = eventAt(p, p._m0), at = p._m0;
    for (const e of p._ev) { if (e.m <= p._m0 || (e.status === cur.status && e.by === cur.by)) continue; span(cur, at, e.m); cur = e; at = e.m; }
    span(cur, at, END + 1);
  }
  const run = row => { let t = 0; return row.slice(0, n).map(x => (t += x)); }, y = d.map(run), total = [];
  for (let i = 0; i < n; i++) total.push(y.reduce((t, row) => t + row[i], 0));
  FKEY = key; F = { a, n, x: total.map((_, i) => im(a + i) + '-15'), y, total, max: Math.max(0, ...total), who: { ai: run(w.ai), tracker: run(w.tracker), none: run(w.none) } };
  return F;
}
function pFlow() {
  const f = flow(), k = Math.min(f.n, P.m - f.a + 1);
  if (!PROM.length || k <= 0 || !f.total[k - 1]) return blank('pFlow', nonePromises());
  if (f.n < 2) return blank('pFlow', `Every promise in view dates from ${monthName(f.a)}, so there is nothing to draw over time yet.`);
  const traces = STATUS.map((s, i) => ({ type: 'scatter', mode: 'lines', name: s.label, x: f.x.slice(0, k), y: f.y[i].slice(0, k), stackgroup: 'all', line: { width: 1, color: SURFACE, shape: 'hv' }, fillcolor: s.color, hovertemplate: '%{y:,}' }));
  plot('pFlow', traces, LAY({ legend: LEG, hovermode: 'x unified', xaxis: AX({ type: 'date', range: [im(f.a) + '-01', im(END + 1) + '-01'], hoverformat: '%b %Y' }), yaxis: AX({ title: { text: 'Promises' }, range: [0, f.max * 1.06 || 1], ...counts(f.max) }), shapes: cutLine() }), 'flow');
  twin('pFlow', ['Month', ...STATUS.map(s => s.label), 'All', 'AI-assessed', 'Rated by a tracker', 'Awaiting assessment'], f.total.slice(0, k).map((t, i) => [monthName(f.a + i), ...f.y.map(row => row[i]), t, f.who.ai[i], f.who.tracker[i], f.who.none[i]]).reverse());
  const now = k - 1, was = now - 12, c = SK.map((s, j) => f.y[j][now]), N = f.total[now], who = [];
  if (f.who.ai[now]) who.push(`${fmt(f.who.ai[now])} of the statuses ${f.who.ai[now] === 1 ? 'is an AI assessment' : 'are AI assessments'}`);
  if (f.who.tracker[now]) who.push(`${fmt(f.who.tracker[now])} ${f.who.tracker[now] === 1 ? 'is a rating' : 'are ratings'} by a named tracker`);
  if (f.who.none[now]) who.push(`${fmt(f.who.none[now])} ${f.who.none[now] === 1 ? 'promise awaits' : 'promises await'} assessment`);
  say('pFlow', `${plural(N, view().places.R.length ? 'national promise' : 'promise')} in view ${N === 1 ? 'was' : 'were'} made by ${monthName(f.a + now)}${was >= 0 && f.total[was] ? `, ${fmt(N - f.total[was])} of them in the last twelve months` : ''}: ${fmt(c[SI.kept])} kept, ${fmt(c[SI['partly-kept']])} partly kept, ${fmt(c[SI.broken])} broken, ${fmt(c[SI['in-progress']] + c[SI.stalled])} in progress or stalled and ${fmt(c[SI['not-rated']])} not yet rated. ${who.length ? listing(who).replace(/^./, x => x.toUpperCase()) + '.' : ''}`);
}

function pSankey() {
  const v = view(), N = v.R.length, now = cutAt() == null;
  /* With nothing moved there is nothing to draw: one line says so in place of an empty chart. */
  const still = N > 0 && !v.R.some(p => p._moves.some(x => x.m <= P.m));
  $('sankeybox').hidden = still; $('nomoves').hidden = !still; if (still) return;
  $('sankeytitle').textContent = now ? 'From first status to the status now' : `From first status to the status in ${monthName(P.m)}`;
  if (!N) { blank('pSankey', nonePromises()); return; }
  const M = SK.map(() => SK.map(() => 0));
  for (const p of v.R) M[SI[p._first]][SI[p._now]]++;
  const L = M.map(r => r.reduce((a, b) => a + b, 0)), R = SK.map((_, j) => M.reduce((a, r) => a + r[j], 0));
  const node = { label: [], color: [], x: [], y: [], customdata: [] }, li = [], ri = [];
  /* Both columns keep the fixed order of ratings, top to bottom. */
  const H = Math.max(200, ($('pSankey').clientHeight || 400) - 36), GAP = 18;
  const place = (tot, right) => { let cum = 0; const shown = tot.filter(Boolean).length, pad = GAP / H, room = 1 - pad * Math.max(0, shown - 1); let seen = 0;
    tot.forEach((n, i) => { if (!n) return; (right ? ri : li)[i] = node.label.length; const s = ST[SK[i]];
      node.label.push(`${s.label} ${fmt(n)}`); node.color.push(s.color); node.x.push(right ? 0.999 : 0.001);
      node.y.push(Math.min(0.999, Math.max(0.001, (cum + n / 2) / N * room + seen * pad))); cum += n; seen++;
      node.customdata.push(`${plural(n, 'promise')} ${right ? (now ? 'now' : 'then') : 'first given as'} ${px(lower(s.label))}`); }); };
  place(L, false); place(R, true);
  const lk = { source: [], target: [], value: [], customdata: [] }, rows = [];
  M.forEach((row, i) => row.forEach((n, j) => { if (!n) return; lk.source.push(li[i]); lk.target.push(ri[j]); lk.value.push(n);
    lk.customdata.push(i === j ? `${plural(n, 'promise')} first given as ${lower(ST[SK[i]].label)} and ${now ? 'still so' : 'still so then'}` : `${plural(n, 'promise')} first given as ${lower(ST[SK[i]].label)}, ${now ? 'now' : 'by then'} ${lower(ST[SK[j]].label)}`);
    rows.push([ST[SK[i]].label, ST[SK[j]].label, n]); }));
  plot('pSankey', [{ type: 'sankey', arrangement: 'fixed', valueformat: ',d',
    node: { ...node, pad: GAP, thickness: 16, line: { width: 0 }, hovertemplate: '%{customdata}<extra></extra>' },
    link: { ...lk, color: 'rgba(150,159,196,0.22)', hovertemplate: '%{customdata}<extra></extra>' },
    textfont: { family: PL.FONT, size: 13, color: INK, shadow: 'none' } }],
    LAY({ margin: { l: 6, r: 6, t: 26, b: 10 }, annotations: [{ xref: 'paper', yref: 'paper', x: 0, y: 1, xanchor: 'left', yanchor: 'bottom', yshift: 6, showarrow: false, text: 'First status', font: { size: 12, color: HAZE } },
      { xref: 'paper', yref: 'paper', x: 1, y: 1, xanchor: 'right', yanchor: 'bottom', yshift: 6, showarrow: false, text: now ? 'Status now' : 'Status in ' + monthName(P.m), font: { size: 12, color: HAZE } }] }), 'sankey');
  twin('pSankey', ['First status', now ? 'Status now' : 'Status in ' + monthName(P.m), 'Promises'], rows, [false, false, true]);
  const moves = v.R.flatMap(p => p._moves.filter(x => x.m <= P.m)), moved = new Set(moves.map(x => x.p)).size, byAI = moves.filter(x => x.b.by === 'ai').length, rest = moves.filter(x => x.b.by === 'tracker').length, back = moves.length - byAI - rest;
  let best = null; M.forEach((row, i) => row.forEach((n, j) => { if (i !== j && n && (!best || n > best[0])) best = [n, i, j]; }));
  say('pSankey', `${fmt(moved)} of ${plural(N, 'promise')} in view (${pct(moved, N) || '0%'}) ${moved === 1 ? 'has' : 'have'} changed status since ${N === 1 ? 'it was' : 'they were'} first given one.${moves.length ? ` Of the ${plural(moves.length, 'change')}, ${fmt(byAI)} ${byAI === 1 ? 'is an AI assessment' : 'are AI assessments'} and ${fmt(rest)} ${rest === 1 ? 'is a rating by a named tracker' : 'are ratings by named trackers'}${back ? `; ${fmt(back)} went back to awaiting assessment` : ''}.` : ''}${best ? ` The commonest path is from ${lower(ST[SK[best[1]]].label)} at first to ${lower(ST[SK[best[2]]].label)} ${now ? 'now' : 'in ' + monthName(P.m)}: ${plural(best[0], 'promise')}.` : ''}`);
}
function pChanges() {
  const v = view(), all = [];
  for (const p of v.R) p._ev.forEach((e, i) => { const a = i ? p._ev[i - 1] : null; if (e.by !== 'none' && isM(e.date) && mi(e.date) <= P.m && (!a || a.status !== e.status || a.by !== e.by)) all.push({ p, date: e.date, a, b: e }); });
  if (!all.length) return blank('changes', !v.R.length ? nonePromises() : cutAt() != null ? `None of the promises in view had been given a status by ${monthName(P.m)}.` : 'None of the promises in view has been given a status yet.');
  /* Newest first; on one day, the promise made last. */
  all.sort((a, b) => a.date !== b.date ? (a.date < b.date ? 1 : -1) : String(b.p.made_on || '').localeCompare(String(a.p.made_on || '')) || String(a.p.title || '').localeCompare(String(b.p.title || '')));
  /* A tracker's rating is shown in the tracker's words; an AI assessment is shown on the common scale with its label. */
  const cell = (e, p) => e.by === 'ai' ? chip('status', e.status) + ' ' + PL.aiTag(e === p._ev[p._ev.length - 1] ? p.ai : null) : e.by === 'none' ? chip('status', 'not-rated', 'Awaiting assessment') : chip('status', e.status, e.label || ST[e.status].label);
  fill('changes', `<div class="scroll"><table class="changes"><thead><tr><th>Date</th><th>Promise</th><th>Before</th><th>Status</th><th>Source</th></tr></thead><tbody>${all.slice(0, 12).map(x => `<tr><td class="d">${esc(day(x.date))}</td>
    <td><button type="button" class="linkish" data-open data-id="${esc(x.p.id)}">${esc(short(x.p.title || 'Untitled promise', 110))}</button><small>${esc(x.p.government || x.p.tracker || '')}</small></td>
    <td>${x.a ? cell(x.a, x.p) : '<span class="src">First status</span>'}</td><td>${cell(x.b, x.p)}</td>
    <td>${x.b.by === 'tracker' ? link(x.b.url || x.p.url, x.p.tracker || PL.host(x.b.url || x.p.url) || 'Source') : link(x.p.source_made || x.p.url, 'Where it was promised')}</td></tr>`).join('')}</tbody></table></div>`);
}

/* ---------- where the promises are ---------- */
const NOTOPIC = 'No topic given';
function shapeCells(v) {
  const G = new Map(), T = new Map();
  for (const p of v.R) {
    const gk = groupOf(p), tk = p.topic || NOTOPIC;
    if (!G.has(gk)) G.set(gk, { key: gk, label: GOV.has(p.gov) ? GOV.get(p.gov).label || p.gov : p.tracker || 'Tracker not named', n: 0, t: new Map() });
    const g = G.get(gk); if (!g.t.has(tk)) g.t.set(tk, SK.map(() => 0));
    g.t.get(tk)[SI[p._now]]++; g.n++; T.set(tk, (T.get(tk) || 0) + 1);
  }
  return { govs: [...G.values()].sort((a, b) => govRank(a.key) - govRank(b.key) || a.label.localeCompare(b.label)), topics: [...T].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(e => e[0]), T };
}
const mixText = (c, low) => SK.map((k, i) => c[i] ? `${low ? ST[k].label.toLowerCase() : ST[k].label} ${fmt(c[i])}` : '').filter(Boolean).join(', ');
/* The commonest rating in a cell, or -1 when two or more share the lead. */
const lead = c => { let best = 0, k = -1; c.forEach((n, i) => { if (n > best) { best = n; k = i; } else if (n === best && n) k = -1; }); return k; };
function pShape() {
  const v = view(), el = $('pShape'), warn = $('shapewarn');
  let kind = S.shape; warn.hidden = true;
  if (kind === 'cube' && !hasGL()) { kind = 'heat'; warn.textContent = 'This browser cannot draw 3D charts, so the topic by rating heat map is shown in its place.'; warn.hidden = false; }
  $('shapenote').textContent = kind === 'tree' ? 'Promises in view by government, then topic, then rating. Each block is sized by the number of promises. Press a block to open it and the bar above it to go back.'
    : kind === 'heat' ? 'Promises in view by topic and rating, every government in view added together. Lighter cells hold more promises.'
    : 'One column for each government and topic, as tall as the number of promises and coloured by the commonest rating among them. Hover a column for the full breakdown. Drag to turn it, scroll to zoom.';
  if (!v.R.length) { el.style.height = ''; return blank('pShape', nonePromises()); }
  const C = shapeCells(v);
  const cols = ['Government or list', 'Topic', ...STATUS.map(s => s.label), 'All'], rows = [];
  C.govs.forEach(g => C.topics.forEach(t => { const c = g.t.get(t); if (c) rows.push([g.label, t, ...c, c.reduce((a, b) => a + b, 0)]); }));
  const numeric = [false, false, ...SK.map(() => true), true];
  if (kind === 'tree') {
    const ids = [], labels = [], parents = [], values = [], colors = [], inks = [], cd = [];
    const push = (id, label, parent, value, color, ink, text) => { ids.push(id); labels.push(px(label)); parents.push(parent); values.push(value); colors.push(color); inks.push(ink); cd.push(px(text)); };
    C.govs.forEach(g => { push(g.key, g.label, '', g.n, '#11162c', INK, g.label);
      for (const t of C.topics) { const c = g.t.get(t); if (!c) continue; const id = g.key + '\n' + t; push(id, t, g.key, c.reduce((a, b) => a + b, 0), '#171d3a', INK, `${g.label} · ${t}`);
        c.forEach((n, i) => { if (n) push(id + '\n' + SK[i], STATUS[i].label, id, n, STATUS[i].color, STATUS[i].ink, `${g.label} · ${t} · ${STATUS[i].label}`); }); } });
    el.style.height = '560px';
    plot('pShape', [{ type: 'treemap', ids, labels, parents, values, customdata: cd, branchvalues: 'total', sort: false, marker: { colors, line: { color: SURFACE, width: 2 } }, tiling: { pad: 2 },
      textinfo: 'label+value', textfont: { family: PL.FONT, size: 13, color: inks }, pathbar: { visible: true, thickness: 24, textfont: { family: PL.FONT, size: 12, color: INK } },
      hovertemplate: '%{customdata}<br>%{value:,} promises<extra></extra>' }], LAY({ margin: { l: 0, r: 0, t: 4, b: 0 } }), 'tree');
    twin('pShape', cols, rows, numeric);
    const big = rows.reduce((m, r) => !m || r[r.length - 1] > m[m.length - 1] ? r : m, null);
    say('pShape', `${plural(v.R.length, 'promise')} in view sit under ${plural(C.govs.length, 'government or list', 'governments and lists')} and ${plural(C.topics.length, 'topic')}. The largest block is ${big[1]} under ${big[0]}: ${plural(big[big.length - 1], 'promise')} (${mixText(big.slice(2, 8), true)}). ${whoRated(v)}`);
  } else if (kind === 'heat') {
    const z = C.topics.map(t => SK.map((_, i) => C.govs.reduce((a, g) => a + ((g.t.get(t) || [])[i] || 0), 0)));
    const fits = C.topics.length <= 24;
    el.style.height = Math.max(300, Math.min(700, C.topics.length * 30 + 110)) + 'px';
    plot('pShape', [{ type: 'heatmap', x: STATUS.map(s => s.label), y: C.topics.map(t => px(short(t, 26))), z, text: z.map(r => r.map(n => n ? fmt(n) : '')), texttemplate: fits ? '%{text}' : '', textfont: { family: PL.FONT, size: 12 },
      customdata: C.topics.map(t => SK.map(() => px(t))), colorscale: SEQ, zmin: 0, xgap: 2, ygap: 2, hovertemplate: '%{customdata}, %{x}: %{z:,} promises<extra></extra>',
      colorbar: { title: { text: 'Promises', side: 'right' }, thickness: 12, outlinewidth: 0, tickfont: { color: HAZE } } }],
      LAY({ margin: { l: 10, r: 10, t: 34, b: 10 }, xaxis: AX({ side: 'top', showgrid: false, fixedrange: true }), yaxis: AX({ autorange: 'reversed', showgrid: false, fixedrange: true }) }), 'heat');
    twin('pShape', ['Topic', ...STATUS.map(s => s.label), 'All'], C.topics.map((t, i) => [t, ...z[i], z[i].reduce((a, b) => a + b, 0)]));
    let best = null; z.forEach((r, i) => r.forEach((n, j) => { if (n && (!best || n > best[0])) best = [n, i, j]; }));
    say('pShape', best ? `The fullest cell is ${C.topics[best[1]]}, ${lower(STATUS[best[2]].label)}: ${plural(best[0], 'promise')} of the ${fmt(v.R.length)} in view. ${whoRated(v)}` : '');
  } else {
    const groups = [...STATUS.map(s => ({ name: s.label, color: s.color })), { name: 'No single commonest rating', color: OTHER }].map(g => ({ ...g, x: [], y: [], z: [], i: [], j: [], k: [], text: [] }));
    const FACES = [[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]], w = 0.34;
    let tall = null;
    C.govs.forEach((g, gi) => C.topics.forEach((t, ti) => { const c = g.t.get(t); if (!c) return; const n = c.reduce((a, b) => a + b, 0), k = lead(c), T = groups[k < 0 ? SK.length : k], b = T.x.length;
      const text = `${px(g.label)}<br>${px(t)}<br>${plural(n, 'promise')}<br>${px(mixText(c))}`;
      for (let q = 0; q < 8; q++) { T.x.push(gi + (q % 4 === 1 || q % 4 === 2 ? w : -w)); T.y.push(ti + (q % 4 >= 2 ? w : -w)); T.z.push(q < 4 ? 0 : n); T.text.push(text); }
      FACES.forEach(f => { T.i.push(b + f[0]); T.j.push(b + f[1]); T.k.push(b + f[2]); });
      if (!tall || n > tall.n) tall = { n, g: g.label, t, k, c }; }));
    const ax = (names, title) => ({ title: { text: title, font: { size: 12 } }, tickmode: 'array', tickvals: names.map((_, i) => i), ticktext: names.map(n => px(short(n, 26))), tickfont: { size: 10 }, range: [-0.7, names.length - 0.3],
      gridcolor: '#1c2342', linecolor: '#2f3759', zerolinecolor: '#1c2342', showbackground: false, color: HAZE });
    el.style.height = '620px';
    plot('pShape', groups.filter(g => g.x.length).map(g => ({ type: 'mesh3d', name: g.name, showlegend: true, x: g.x, y: g.y, z: g.z, i: g.i, j: g.j, k: g.k, text: g.text, hoverinfo: 'text', color: g.color, flatshading: true,
      lighting: { ambient: 0.72, diffuse: 0.7, specular: 0.08, roughness: 0.9, fresnel: 0.05 }, lightposition: { x: 200, y: -400, z: 900 } })),
      LAY({ margin: { l: 0, r: 0, t: 30, b: 0 }, uirevision: 'cube', scene: { xaxis: ax(C.govs.map(g => g.label), ''), yaxis: ax(C.topics, ''),
        zaxis: { title: { text: 'Promises', font: { size: 12 } }, gridcolor: '#1c2342', linecolor: '#2f3759', zerolinecolor: '#2f3759', showbackground: false, color: HAZE, rangemode: 'tozero', tickfont: { size: 10 } },
        camera: { eye: { x: 1.8, y: -1.95, z: 1.05 }, center: { x: 0, y: 0, z: -0.18 } }, aspectmode: 'manual', aspectratio: { x: Math.max(0.7, Math.min(1.5, C.govs.length / 5)), y: Math.max(0.9, Math.min(1.8, C.topics.length / 7)), z: 0.75 } } }), 'cube');
    twin('pShape', [...cols, 'Commonest rating'], rows.map(r => { const k = lead(r.slice(2, 8)); return [...r, k < 0 ? 'No single commonest rating' : STATUS[k].label]; }), [...numeric, false]);
    say('pShape', tall ? `The tallest column is ${tall.t} under ${tall.g}: ${plural(tall.n, 'promise')} (${mixText(tall.c, true)}). ${whoRated(v)}` : '');
  }
}

/* ---------- promise against the numbers ---------- */
const two = n => String(n).padStart(2, '0');
const lastDay = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate();
/* A period is a day, a month, a quarter or a year. Each is drawn at its middle and counted as known once its last month has passed. */
function period(s) {
  s = String(s == null ? '' : s); let m;
  if ((m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s)) && isM(s)) return { a: s, b: s, x: s, label: day(s), m: mi(s) };
  if ((m = /^(\d{4})-(\d{2})$/.exec(s)) && isM(s)) return { a: s + '-01', b: s + '-' + two(lastDay(+m[1], +m[2])), x: s + '-15', label: day(s), m: mi(s) };
  if ((m = /^(\d{4})-Q([1-4])$/.exec(s))) { const y = +m[1], f = (+m[2] - 1) * 3 + 1; return { a: `${y}-${two(f)}-01`, b: `${y}-${two(f + 2)}-${two(lastDay(y, f + 2))}`, x: `${y}-${two(f + 1)}-15`, label: `Q${m[2]} ${y}`, m: y * 12 + f + 1 }; }
  if ((m = /^(\d{4})$/.exec(s))) return { a: s + '-01-01', b: s + '-12-31', x: s + '-07-01', label: s, m: +s * 12 + 11 };
  return null;
}
const num = v => v == null || isNaN(v) ? '' : (+(+v).toFixed(2)).toLocaleString('en-GB', { maximumFractionDigits: 2 });
const withUnit = (v, u) => { u = String(u || ''); const n = num(v); return u === '%' ? n + '%' : /^[£$€]/.test(u) ? u[0] + n + u.slice(1) : u ? n + ' ' + u : n; };
const targetText = q => { const v = withUnit(q._tv, q.target_unit || obj(q.series).units); return q.target_direction === 'at_or_below' ? v + ' or lower' : q.target_direction === 'at_or_above' ? v + ' or higher' : q.target_direction === 'below' ? 'below ' + v : q.target_direction === 'above' ? 'above ' + v : v; };
function prepPair(q) {
  q._pts = arr(q.points).map(r => { const p = Array.isArray(r) ? period(r[0]) : null, v = p ? +r[1] : NaN; return p && r[1] != null && v === v ? { ...p, v } : null; }).filter(Boolean).sort((a, b) => a.a < b.a ? -1 : a.a > b.a ? 1 : 0);
  q._tv = q.target_value == null || isNaN(+q.target_value) ? null : +q.target_value;
  q._unit = q.target_unit || obj(q.series).units || '';
  return q;
}
const pointAt = (pts, d) => { let hit = null; for (const p of pts) { if (p.a <= d && d <= p.b) return p; if (p.b < d) hit = p; } return hit; };
const hitPair = q => { const m = isM(q.date_made) ? Math.max(START, mi(q.date_made)) : START; return inCountry(q.country) && (!S.gov || q.gov === S.gov) && (!S.party || q.party === S.party) && m <= P.m && yr(m) >= S.from; };
const pairsInView = () => PAIRS.filter(hitPair).sort((a, b) => COUNTRIES.indexOf(a.country) - COUNTRIES.indexOf(b.country) || String(b.date_made || '').localeCompare(String(a.date_made || '')) || String(a.title || '').localeCompare(String(b.title || '')));
const nonePairs = () => !PAIRS.length ? 'The official series have not been downloaded yet.' : cutAt() != null ? `No promise with an official series had been made by ${monthName(P.m)}.` : 'No promise with an official series matches these filters.';
const pairTitle = q => q.title || obj(q.series).name || 'Untitled promise';
let pairKeys = '';
function pPair() {
  const list = pairsInView(), sel = $('pairsel');
  note('pairscope', [S.topic && PAIRS.length ? 'These promises are not sorted by topic, so the topic filter is not applied here.' : '']);
  const keys = list.map(q => q.id).join('\n');
  if (keys !== pairKeys) { pairKeys = keys; sel.innerHTML = list.map(q => `<option value="${esc(q.id)}">${esc(short(pairTitle(q), 80))}${q.government ? ' · ' + esc(q.government) : ''}</option>`).join(''); }
  sel.parentNode.hidden = !list.length;
  $('pairfacts').hidden = !list.length;
  if (!list.length) { fill('pairfacts', ''); return blank('pPair', nonePairs()); }
  const q = list.find(x => x.id === S.pair) || list[0]; S.pair = q.id; sel.value = q.id;
  const u = q._unit, pts = q._pts.filter(p => p.m <= P.m), all = q._pts;
  const ys = all.map(p => p.v).concat(q._tv == null ? [] : [q._tv]), lo = Math.min(...ys), hi = Math.max(...ys), padY = (hi - lo || Math.abs(hi) || 1) * 0.1;
  const dates = [all[0].a, all[all.length - 1].b, q.date_made, q.deadline].filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d || '')).sort(), t0 = Date.parse(dates[0]), t1 = Date.parse(dates[dates.length - 1]), padX = (t1 - t0 || 864e5 * 365) * 0.04;
  const frac = d => (Date.parse(d) - (t0 - padX)) / (t1 - t0 + 2 * padX);
  const shapes = cutLine(), ann = [];
  const mark = (d, text, row) => { if (!/^\d{4}-\d{2}-\d{2}$/.test(d || '')) return; const f = frac(d);
    shapes.push({ type: 'line', xref: 'x', yref: 'paper', x0: d, x1: d, y0: 0, y1: 1, line: { color: HAZE, width: 1 } });
    ann.push({ xref: 'x', yref: 'paper', x: d, y: 1, xanchor: f > 0.5 ? 'right' : 'left', yanchor: 'bottom', yshift: 3 + row * 17, xshift: f > 0.5 ? -4 : 4, showarrow: false, text, font: { size: 12, color: '#c3c9e6' } }); };
  mark(q.date_made, 'Promise made ' + day(q.date_made), 0); mark(q.deadline, 'Deadline ' + day(q.deadline), 1);
  if (q._tv != null) { const r = refline(q._tv, 'Target: ' + px(targetText(q)));
    if (pts.length && Math.abs(pts[0].v - q._tv) > Math.abs(pts[pts.length - 1].v - q._tv)) { r.note.x = 0; r.note.xanchor = 'left'; }
    r.note.bgcolor = 'rgba(10,14,29,.75)'; shapes.push(r.shape); ann.push(r.note); }
  plot('pPair', [{ type: 'scatter', mode: 'lines+markers', name: px(obj(q.series).name || 'Official figure'), x: pts.map(p => p.x), y: pts.map(p => p.v), text: pts.map(p => p.label), line: { color: CAT[0], width: 2 }, marker: { color: CAT[0], size: all.length > 60 ? 4 : 6 },
    hovertemplate: '%{text}: %{y:,.2~f}' + px(u === '%' ? '%' : u ? ' ' + u : '') + '<extra></extra>' }],
    LAY({ showlegend: false, margin: { l: 54, r: 14, t: 46, b: 36 }, shapes, annotations: ann, xaxis: AX({ type: 'date', range: [new Date(t0 - padX).toISOString().slice(0, 10), new Date(t1 + padX).toISOString().slice(0, 10)] }),
      yaxis: AX({ title: { text: px(String(obj(q.series).units || u || '').split(/[,(]/)[0].trim().slice(0, 44)) }, range: [lo - padY, hi + padY], ticksuffix: u === '%' ? '%' : '' }) }), 'pair');
  twin('pPair', ['Period', obj(q.series).name || 'Official figure'], pts.map(p => [p.label, withUnit(p.v, u)]).reverse(), [false, true]);
  /* The key message states figures and nothing else. */
  const base = isM(q.baseline_date) ? pointAt(all, q.baseline_date) : null, made = !base && isM(q.date_made) ? pointAt(all, q.date_made) : null, latest = pts[pts.length - 1];
  const isDay = /^\d{4}-\d{2}-\d{2}$/.test(q.deadline || ''), before = isDay ? pts.filter(p => p.b < q.deadline).pop() : null;
  /* A daily or weekly series may have no figure for the day itself (a public holiday): then the last one before it, if it is no more than ten days old. */
  const due = !isDay ? null : pts.find(p => p.a <= q.deadline && q.deadline <= p.b) || (before && before.a === before.b && pts[pts.length - 1].b > q.deadline && Date.parse(q.deadline) - Date.parse(before.b) <= 864e6 ? before : null), s = [];
  if (base) s.push(`The baseline figure was ${withUnit(base.v, u)} (${base.label})${isM(q.date_made) ? `; the promise was made on ${day(q.date_made)}` : ''}.`);
  else if (made) s.push(`Around the time the promise was made, on ${day(q.date_made)}, the figure was ${withUnit(made.v, u)} (${made.label}).`);
  if (q._tv != null) s.push(`The target is ${targetText(q)}${q.deadline ? ' by ' + day(q.deadline) : q.deadline_note ? ` (no date was given: ${q.deadline_note})` : ''}.`);
  if (due && due !== latest) s.push(`The figure for ${due.label}, ${due === before ? 'the last before the deadline' : 'the period of the deadline'}, was ${withUnit(due.v, u)}.`);
  s.push(latest ? `The latest figure${cutAt() == null ? '' : ' in ' + monthName(P.m)} is ${withUnit(latest.v, u)} (${latest.label}).` : `No figure had been published by ${monthName(P.m)}.`);
  say('pPair', s.join(' '));
  const sr = obj(q.series);
  fill('pairfacts', `${q.quote ? `<blockquote class="quote">${esc(q.quote)}</blockquote>` : ''}
    <p class="src">${esc(q.speaker || 'Speaker not recorded')}${q.date_made ? ', ' + esc(day(q.date_made)) : ''}${q.government ? ' · ' + esc(q.government) : ''}${q.party ? ` · ${dot(q.party)} ${esc(party(q.party)[0])}` : ''} · ${link(q.source_url, 'Where this was said')}${PL.safeUrl(q.tracker_url) ? ' · ' + link(q.tracker_url, 'The tracker’s page on this promise') : ''}</p>
    <p class="src">Official series: ${esc(sr.name || 'not named')}${sr.frequency ? ', ' + esc(sr.frequency) : ''}${sr.units ? ', ' + esc(sr.units) : ''}. Published by ${link(sr.url, sr.source || PL.host(sr.url) || 'the source')}.</p>
    ${q.note ? `<p>${esc(q.note)}</p>` : ''}${q.caveats ? `<p class="note">${esc(q.caveats)}</p>` : ''}${PID.has(q.id) ? `<div><button type="button" class="mini" data-open data-id="${esc(q.id)}">See the record</button></div>` : ''}`);
}
function spark(q) {
  const pts = q._pts.filter(p => p.m <= P.m), all = q._pts, ys = all.map(p => p.v).concat(q._tv == null ? [] : [q._tv]), lo = Math.min(...ys), hi = Math.max(...ys), t0 = Date.parse(all[0].x), t1 = Date.parse(all[all.length - 1].x);
  const X = d => (4 + 192 * (t1 > t0 ? (Date.parse(d) - t0) / (t1 - t0) : 0.5)).toFixed(1), Y = v => (42 - 38 * (hi > lo ? (v - lo) / (hi - lo) : 0.5)).toFixed(1);
  return `<svg class="spark" viewBox="0 0 200 46" preserveAspectRatio="none" aria-hidden="true">${q._tv == null ? '' : `<line x1="0" x2="200" y1="${Y(q._tv)}" y2="${Y(q._tv)}" stroke="${HAZE}" stroke-width="1.2" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"/>`}
    ${pts.length > 1 ? `<polyline points="${pts.map(p => X(p.x) + ',' + Y(p.v)).join(' ')}" fill="none" stroke="${CAT[0]}" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>` : ''}</svg>`;
}
function pPairGrid() {
  const list = pairsInView();
  $('pairgridtitle').hidden = $('pairgrid').hidden = !list.length;
  if (!list.length) return;
  const cur = list.find(x => x.id === S.pair) || list[0];
  $('pairgrid').innerHTML = list.map(q => { const pts = q._pts.filter(p => p.m <= P.m), last = pts[pts.length - 1];
    return `<button type="button" class="card" data-id="${esc(q.id)}" aria-pressed="${q === cur}"><b>${esc(short(pairTitle(q), 70))}</b>${spark(q)}<span>${last ? `${esc(last.label)}: ${esc(withUnit(last.v, q._unit))}` : 'No figure yet'}${q._tv == null ? '' : ` · target ${esc(targetText(q))}`}</span><span>${esc(q.government || CNAME[q.country] || '')}</span></button>`; }).join('');
}

/* ---------- fact-checked claims ---------- */
const QN = i => 'Q' + (Math.floor(i % 12 / 3) + 1) + ' ' + yr(i);
function pClaims() {
  const c = view().claims, gran = c.unit === 'year' ? 'year' : S.gran, shareMode = S.cmode === 'share';
  const g = c.gov, yrs = c.y0 === c.y1 ? String(c.y0) : `${c.y0} to ${c.y1}`;
  note('claimscope', [g && HASC ? `Showing fact-checks published in the ${CNAME[g.country] || g.country} from ${monthName(c.m0)} to ${monthName(c.m1)}, the months covered by “${g.label}”. The month in which a government changed counts for both.` : '',
    S.party && HASC ? 'Fact-check counts are not split by party, so the party filter is not applied in this panel.' : '',
    S.topic && HASC ? `With a topic chosen the counts come by calendar year, so the chart covers the whole of ${yrs}.` : '',
    HASC && !c.whole && c.m0 <= c.m1 ? `The fact-checker and topic breakdowns are stored by calendar year, so they cover the whole of ${yrs}.` : '']);
  if (!HASC || !c.n) return blank('pClaims', noneClaims());
  /* bucket: the year, or the first month of the quarter or month */
  const key = t => c.unit === 'year' ? t : gran === 'year' ? yr(t) : gran === 'quarter' ? t - t % 3 : t, B = new Map();
  for (const [t, k, n] of c.rows) { const b = key(t); if (!B.has(b)) B.set(b, zero(RK)); B.get(b)[k] += n; }
  const keys = [...B.keys()].sort((a, b) => a - b), tot = keys.map(b => RK.reduce((t, k) => t + B.get(b)[k], 0));
  const xOf = b => gran === 'year' ? b : gran === 'quarter' ? im(b + 1) + '-15' : im(b) + '-15', nameOf = b => gran === 'year' ? String(b) : gran === 'quarter' ? QN(b) : monthName(b);
  const traces = RATING.map(r => ({ type: 'bar', name: r.label, x: keys.map(xOf), y: keys.map((b, i) => shareMode ? 100 * B.get(b)[r.k] / tot[i] : B.get(b)[r.k]), customdata: keys.map((b, i) => [nameOf(b), fmt(B.get(b)[r.k]), pct(B.get(b)[r.k], tot[i]) || '0%', gran === 'year' ? b : yr(b)]),
    marker: { color: r.color, line: { color: SURFACE, width: gran === 'month' ? 1 : 2 } }, hovertemplate: `%{customdata[0]}<br>${r.label}: %{customdata[1]} (%{customdata[2]})<extra></extra>` }));
  const x0 = Math.max(START, S.from * 12), xr = gran === 'year' ? [yr(x0) - 0.6, Y1 + 0.6] : [im(x0 - 1) + '-15', im(END + 1) + '-15'];
  const el = plot('pClaims', traces, LAY({ showlegend: PL.plotLegend('pClaims', 'rating'), legend: LEG, barmode: 'stack', bargap: gran === 'year' ? 0.35 : 0.15, xaxis: AX(gran === 'year' ? { dtick: 1, tickformat: 'd', range: xr } : { type: 'date', range: xr }),
    yaxis: AX(shareMode ? { title: { text: 'Share of fact-checks' }, range: [0, 100], ticksuffix: '%' } : { title: { text: 'Fact-checks' }, rangemode: 'tozero', ...counts(Math.max(...tot)) }), shapes: gran === 'year' ? [] : cutLine() }), 'claims');
  onClick(el, pt => { const y = pt.customdata && +pt.customdata[3]; if (y >= Y0 && y <= Y1) pick({ from: y, to: y }); });
  twin('pClaims', [gran === 'year' ? 'Year' : gran === 'quarter' ? 'Quarter' : 'Month', ...RATING.map(r => r.label), 'All'], keys.map((b, i) => [nameOf(b), ...RK.map(k => B.get(b)[k]), tot[i]]).reverse(), [false, ...RK.map(() => true), true]);
  const f = c.tot.false + c.tot['mostly-false'], t = c.tot.true + c.tot['mostly-true'], found = PL.findings(c.tot), of = n => `${fmt(n)} (${pct(n, found) || '0%'})`, top = keys.reduce((m, b, i) => m == null || tot[i] > tot[m] ? i : m, null);
  say('pClaims', `${plural(c.n, 'fact-check')} in view, published ${c.unit === 'year' ? 'in ' + yrs : `from ${nameOf(keys[0])} to ${nameOf(keys[keys.length - 1])}`}. ${!found ? 'None of them carries a finding on the common scale.' : `Of the ${fmt(found)} that carry a finding, ${of(f)} were rated false or mostly false, ${of(t)} true or mostly true, ${of(c.tot.mixed)} mixed, ${of(c.tot.misleading)} misleading or missing context, and ${of(c.tot.unsupported)} unsupported or disputed.${c.tot.unrated ? ` For the other ${fmt(c.tot.unrated)} no rating is given.` : ''}`}${keys.length > 1 ? ` The ${gran} with the most is ${nameOf(keys[top])}, with ${fmt(tot[top])}.` : ''}`);
}
function pCheckers() {
  const c = view().claims, info = new Map(arr(META.checkers).filter(x => x && x.name).map(x => [x.name, x])), M = new Map();
  const rows = arr(CI && CI.by_checker_year);
  if (rows.length) { for (const r of rows) { if (!r || !(r.year >= c.y0 && r.year <= c.y1) || c.m0 > c.m1) continue; const i = info.get(r.checker), country = i ? i.country : '';
      if (!(S.country === 'Both' || country === S.country) || (c.gov && country !== c.gov.country)) continue;
      if (!M.has(r.checker)) M.set(r.checker, zero(RK)); M.get(r.checker)[rk(r.rating)] += +r.n || 0; } }
  else if (cutAt() == null && S.from === Y0 && !S.gov) for (const i of info.values()) if (inCountry(i.country)) { const z = zero(RK); for (const [k, n] of Object.entries(obj(i.ratings))) z[rk(k)] += +n || 0; M.set(i.name, z); }
  const list = [...M].map(([name, z]) => ({ name, z, n: RK.reduce((t, k) => t + z[k], 0), i: info.get(name) })).filter(x => x.n).sort((a, b) => a.name.localeCompare(b.name));
  if (!list.length) return blank('checkers', !HASC && !info.size ? 'No fact-checks have been loaded yet. The first refresh fills this in.' : rows.length ? noneClaims() : 'Counts by fact-checker and year have not been loaded, so this table cannot follow the filters in force.');
  fill('checkers', `<div class="scroll"><table><thead><tr><th>Fact-checker</th><th class="n">In view</th><th>Ratings in view</th></tr></thead><tbody>${list.map(x => { const i = x.i || {}, site = /^[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(i.site || '') ? 'https://' + i.site : '';
    return `<tr><td>${link(site, x.name)}<small>${esc([CNAME[i.country] || i.country, i.from || i.to ? `${day(String(i.from || '').slice(0, 7))} to ${day(String(i.to || '').slice(0, 7))}` : ''].filter(Boolean).join(' · '))}</small></td><td class="n">${fmt(x.n)}</td><td>${share('rating', RK.map(k => ({ k, n: x.z[k] })), true)}</td></tr>`; }).join('')}</tbody></table></div>`);
  twin('checkers', ['Fact-checker', ...RATING.map(r => r.label), 'All'], list.map(x => [x.name, ...RK.map(k => x.z[k]), x.n]));
}
function pTopics() {
  const c = view().claims, M = new Map(), el = $('pTopics'), shareMode = S.cmode === 'share';
  if (c.m0 <= c.m1) for (const r of arr(CI && CI.by_topic_year)) { if (!r || !(r.year >= c.y0 && r.year <= c.y1) || !c.okC(r.country) || (S.topic && r.topic !== S.topic)) continue;
    const t = r.topic || NOTOPIC; if (!M.has(t)) M.set(t, zero(RK)); M.get(t)[rk(r.rating)] += +r.n || 0; }
  const list = [...M].map(([t, z]) => ({ t, z, n: RK.reduce((a, k) => a + z[k], 0) })).filter(x => x.n).sort((a, b) => b.n - a.n || a.t.localeCompare(b.t));
  $('topiclegend').innerHTML = list.length ? PL.legend('rating') : '';
  if (!list.length) { el.style.height = ''; return blank('pTopics', !HASC ? 'No fact-checks have been loaded yet. The first refresh fills this in.' : !arr(CI.by_topic_year).length ? 'Fact-checks have not been sorted by topic yet.' : noneClaims()); }
  el.style.height = Math.max(160, list.length * 30 + 50) + 'px';
  const names = list.map(x => px(short(x.t, 24)));
  plot('pTopics', RATING.map(r => ({ type: 'bar', orientation: 'h', name: r.label, y: names, x: list.map(x => shareMode ? 100 * x.z[r.k] / x.n : x.z[r.k]), customdata: list.map(x => [px(x.t), fmt(x.z[r.k]), pct(x.z[r.k], x.n) || '0%']),
    marker: { color: r.color, line: { color: SURFACE, width: 2 } }, hovertemplate: `%{customdata[0]}<br>${r.label}: %{customdata[1]} (%{customdata[2]})<extra></extra>` })),
    LAY({ barmode: 'stack', bargap: 0.38, showlegend: false, margin: { l: 10, r: 14, t: 6, b: 36 },
      xaxis: AX(shareMode ? { range: [0, 100], ticksuffix: '%', fixedrange: true } : { fixedrange: true, ...counts(list[0].n) }), yaxis: AX({ autorange: 'reversed', showgrid: false, fixedrange: true }) }), 'topics');
  twin('pTopics', ['Topic', ...RATING.map(r => r.label), 'All'], list.map(x => [x.t, ...RK.map(k => x.z[k]), x.n]));
}

/* ---------- who gets checked most ---------- */
const mixOf = s => { const z = zero(RK); for (const [k, n] of Object.entries(obj(s.ratings))) z[rk(k)] += +n || 0; const rest = (+s.n || 0) - RK.reduce((t, k) => t + z[k], 0); if (rest > 0) z.unrated += rest; return z; };
/* A party colour is only ever shown with the party's name beside it. */
const whoHtml = s => `${s.party ? dot(s.party) : '<i class="nodot"></i>'}${s.person_id ? `<a href="people.html?id=${encodeURIComponent(s.person_id)}">${esc(s.speaker || 'Name not recorded')}</a>` : `<span>${esc(s.speaker || 'Name not recorded')}</span>`}${s.party ? ` <small class="pty">${esc(party(s.party)[0])}</small>` : ''}`;
function pSpeakers() {
  const all = arr(CI && CI.speakers).filter(s => s && (S.who === 'person' ? s.kind === 'person' : s.kind !== 'person') && (S.country === 'Both' || s.country === S.country) && (!S.party || s.party === S.party) && +s.n > 0);
  const dated = cutAt() != null || S.from > Y0 || S.gov || S.topic;
  note('speakerscope', [dated && HASC ? `Each claimant's count is a total from ${monthName(START)} to ${monthName(END)}. The government, topic and year filters and the player are not applied in this panel.` : '']);
  $('mixlegend').innerHTML = all.length ? PL.legend('rating') : '';
  if (!all.length) { blank('mix', !arr(CI && CI.speakers).length ? 'No fact-checks have been loaded yet. The first refresh fills this in.' : 'No claimants match these filters.'); return blank('spk', !arr(CI && CI.speakers).length ? 'No fact-checks have been loaded yet. The first refresh fills this in.' : 'No claimants match these filters.'); }
  const top = all.slice().sort((a, b) => b.n - a.n || String(a.speaker).localeCompare(String(b.speaker))).slice(0, 25), max = top[0].n;
  fill('spk', `<ol class="hbars">${top.map(s => `<li title="${esc(`${s.speaker}: ${plural(+s.n, 'fact-check')}${s.first ? `, ${day(s.first)} to ${day(s.last || s.first)}` : ''}`)}"><span class="nm">${whoHtml(s)}</span><span class="track"><i style="width:${(100 * s.n / max).toFixed(1)}%"></i></span><span class="val">${fmt(s.n)}</span></li>`).join('')}</ol>`);
  twin('spk', ['Claimant', 'Party', 'Country', 'Fact-checks', 'First', 'Latest'], top.map(s => [s.speaker || '', s.party ? party(s.party)[0] : '', s.country || '', +s.n, day(s.first), day(s.last)]), [false, false, false, true, false, false]);
  const many = all.filter(s => s.n >= 20).sort((a, b) => String(a.speaker).localeCompare(String(b.speaker)));
  if (!many.length) blank('mix', 'No claimant in view has 20 or more fact-checks.');
  else { fill('mix', `<div class="mixbox" tabindex="0" role="region" aria-label="Rating mix by claimant"><ul class="mix">${many.map(s => `<li><span class="nm">${whoHtml(s)}</span>${share('rating', RK.map(k => ({ k, n: mixOf(s)[k] })), true)}<span class="val">${fmt(s.n)}</span></li>`).join('')}</ul></div>`);
    twin('mix', ['Claimant', 'Fact-checks', ...RATING.map(r => r.label)], many.map(s => { const z = mixOf(s); return [s.speaker || '', +s.n, ...RK.map(k => z[k])]; })); }
  say('spk', `${top[0].speaker} has the most stored fact-checks in this list, ${fmt(top[0].n)}. ${fmt(many.length)} of the ${plural(all.length, 'claimant')} in view ${many.length === 1 ? 'has' : 'have'} 20 or more. The counts measure how often fact-checkers looked, not how accurate anyone is.`);
}

/* ---------- corrections to the official record: drawn by js/corrections.js ---------- */
const pCorr = () => PL.corrections.panel({ country: S.country, from: S.from, to: P.m, end: END, other: S.gov || S.party || S.topic, blank, plot, twin, say, note });

/* ---------- across the map ---------- */
/* The places Plotly's state map can draw: the fifty states and the District of Columbia. Territories stay in the table. */
const DRAWN = new Set('AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split(' '));
const MAPS = { claims: 'Fact-checked claims', falseshare: 'Share rated false or mostly false', people: 'People on record', promises: 'Promises' };
function mapData() {
  const by = S.mapBy, area = { US: new Map(), UK: new Map() }, v = view().all;
  if (by === 'claims' || by === 'falseshare') {
    const rows = arr(CI && CI.by_area);
    for (const r of rows) { if (!r || !area[r.country] || !r.area) continue; const m = area[r.country]; if (!m.has(r.area)) m.set(r.area, zero(RK)); m.get(r.area)[rk(r.rating)] += +r.n || 0; }
    if (!rows.length) { for (const s of US) if (s && s.claims && +s.claims.n) area.US.set(s.code, { ...zero(RK), ...mixOf(s.claims) }); for (const s of UKN) if (s && s.claims && +s.claims.n) area.UK.set(s.name, { ...zero(RK), ...mixOf(s.claims) }); }
    const val = z => by === 'claims' ? RK.reduce((t, k) => t + z[k], 0) : PL.falseShare(z);
    return { US: new Map([...area.US].map(([k, z]) => [k, val(z)])), UK: new Map([...area.UK].map(([k, z]) => [k, val(z)])), has: area.US.size + area.UK.size > 0 };
  }
  if (by === 'people') return { US: new Map(US.filter(s => s && s.code).map(s => [s.code, peopleIn(s, 'US')])), UK: new Map(UKN.filter(s => s && s.name).map(s => [s.name, peopleIn(s, 'UK')])), has: US.length + UKN.length > 0 };
  const out = { US: new Map(), UK: new Map(), has: PROM.length > 0 };
  if (PROM.length) { for (const p of v.R) if (p.area && out[p.country]) out[p.country].set(p.area, (out[p.country].get(p.area) || 0) + 1); }
  else { for (const s of US) if (s && s.promises && +s.promises.n) { out.US.set(s.code, +s.promises.n); out.has = true; } for (const s of UKN) if (s && s.promises && +s.promises.n) { out.UK.set(s.name, +s.promises.n); out.has = true; } }
  return out;
}
function pMap() {
  const by = S.mapBy, D = mapData(), isShare = by === 'falseshare', label = MAPS[by], dated = cutAt() != null || S.from > Y0 || S.gov || S.topic;
  const show = v => v == null ? '' : isShare ? Math.round(v) + '%' : fmt(v);
  note('mapscope', !D.has ? [] : [by === 'claims' || isShare ? 'Only fact-checks that could be tied to a state or a nation are counted.' : '', isShare ? `The share is of fact-checks that carry any finding: all but those shown as “No rating given”. One found misleading or unsupported is in the total and is not counted as false. Fact-checkers choose what to check, so it is not a sample of everything said in a place and places cannot be ranked by it. A place with fewer than ${PL.MIN_FINDINGS} fact-checks that carry a finding is not coloured on the map and is marked “too few” in the list.` : '',
    (by === 'claims' || isShare) && (dated || S.party) ? 'Fact-checks by place are stored as totals since January 2016, so only the country filter applies to this view.' : '',
    by === 'people' && (dated) ? 'People are counted as the roster stands today, so the government, topic and year filters and the player are not applied to this view.' : '',
    by === 'promises' ? 'Only promises made for one state or one nation are placed. Promises made for a whole country are not on this view.' : '',
    inCountry('US') && [...D.US].some(e => e[1] && !DRAWN.has(e[0])) ? 'US territories are listed in the table but are not drawn on the map.' : '']);
  const names = new Map(US.filter(s => s && s.code).map(s => [s.code, s.name || s.code]));
  const noneMsg = by === 'people' ? 'No places have been loaded yet. The first refresh fills this in.' : by === 'promises' ? (PROM.length ? 'No promise in view was made for a single state or nation.' : nonePromises()) : 'No fact-checks tied to a state or a nation have been loaded yet.';
  /* United States */
  let us = [...D.US].filter(e => e[1] != null && (by === 'people' || isShare || e[1] > 0)).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (!inCountry('US')) blank('pMap', 'The United States is not in view. Choose Both or US to see the state map.');
  else if (!us.some(e => DRAWN.has(e[0]))) blank('pMap', D.has && isShare ? `No state has ${PL.MIN_FINDINGS} or more fact-checks that carry a finding.` : noneMsg);
  else {
    const all = us; us = us.filter(e => DRAWN.has(e[0]));
    const max = Math.max(...us.map(e => e[1]), isShare ? 10 : 1);
    const el = plot('pMap', [{ type: 'choropleth', locationmode: 'USA-states', locations: us.map(e => e[0]), z: us.map(e => e[1]), text: us.map(e => px(names.get(e[0]) || e[0])), customdata: us.map(e => show(e[1])), colorscale: SEQ, zmin: 0, zmax: isShare ? Math.ceil(max / 10) * 10 : max,
      marker: { line: { color: SURFACE, width: 1 } }, hovertemplate: `%{text}<br>${label}: %{customdata}<extra></extra>`,
      colorbar: { orientation: 'h', x: 0.5, xanchor: 'center', y: 0, yanchor: 'top', len: 0.7, thickness: 10, outlinewidth: 0, ticksuffix: isShare ? '%' : '', tickfont: { color: HAZE, size: 11 }, title: { text: label, side: 'top', font: { color: '#c3c9e6', size: 12 } } } }],
      LAY({ margin: { l: 0, r: 0, t: 0, b: 56 }, dragmode: false, geo: { scope: 'usa', bgcolor: 'rgba(0,0,0,0)', landcolor: '#262833', showlakes: false, subunitcolor: '#2f3759', projection: { type: 'albers usa' } } }), 'map', { scrollZoom: false });
    onClick(el, pt => { if (pt.location) location.href = 'places.html?state=' + encodeURIComponent(pt.location); });
    twin('pMap', ['State or territory', label], all.map(e => [names.get(e[0]) || e[0], show(e[1])]), [false, true]); us = all;
  }
  $('gostatelab').hidden = !US.length || !inCountry('US');
  /* United Kingdom */
  const order = [...NATIONS, ...[...D.UK.keys()].filter(k => !NATIONS.includes(k)).sort()].filter(k => D.UK.has(k) || UKN.some(n => n && n.name === k));
  const uk = order.map(k => [k, D.UK.has(k) ? D.UK.get(k) : (isShare ? null : 0)]);
  if (!inCountry('UK')) blank('nations', 'The United Kingdom is not in view. Choose Both or UK to see the four nations.');
  else if (!uk.length || !uk.some(e => e[1])) blank('nations', D.has && isShare && uk.length ? `No nation has ${PL.MIN_FINDINGS} or more fact-checks that carry a finding.` : noneMsg);
  else { const max = Math.max(...uk.map(e => e[1] || 0), 1);
    fill('nations', `<ol class="hbars">${uk.map(([k, v]) => `<li title="${esc(`${k}: ${v == null ? `fewer than ${PL.MIN_FINDINGS} fact-checks that carry a finding` : show(v)}`)}"><span class="nm"><a href="places.html?nation=${encodeURIComponent(k)}">${esc(k)}</a></span><span class="track"><i style="width:${v ? (100 * v / (isShare ? 100 : max)).toFixed(1) : 0}%${v ? '' : ';min-width:0'}"></i></span><span class="val">${v == null ? '<small>too few</small>' : show(v)}</span></li>`).join('')}</ol><p class="src">${esc(label)}${isShare ? ', of the fact-checks that carry a finding. A full bar is 100%' : ''}.</p>`); }
  /* key message */
  const lines = [];
  if (inCountry('US') && us.length) lines.push(isShare ? `Among the ${plural(us.length, 'US state or territory', 'US states and territories')} with ${PL.MIN_FINDINGS} or more fact-checks that carry a finding, the share rated false or mostly false runs from ${show(us[us.length - 1][1])} to ${show(us[0][1])}.`
    : `Of the US states and territories listed, ${names.get(us[0][0]) || us[0][0]} has the most ${by === 'claims' ? 'fact-checks tied to it' : by === 'people' ? 'people on record' : 'promises in view'}, ${show(us[0][1])}; ${(n => `${fmt(n)} of them ${n === 1 ? 'has' : 'have'}`)(us.filter(e => e[1] > 0).length)} at least one.`);
  const ukv = uk.filter(e => e[1] != null && e[1] > 0);
  if (inCountry('UK') && ukv.length) lines.push(isShare ? `For the UK nations with ${PL.MIN_FINDINGS} or more it runs from ${show(Math.min(...ukv.map(e => e[1])))} to ${show(Math.max(...ukv.map(e => e[1])))}.` : `Of the UK nations, ${ukv.slice().sort((a, b) => b[1] - a[1])[0][0]} has the most, ${show(Math.max(...ukv.map(e => e[1])))}.`);
  say('pMap', lines.join(' '));
}

/* ---------- search ---------- */
const hayP = p => p._hay || (p._hay = [p.title, p.quote, p.made_by, p.tracker, p.government, p.topic, p.status_label, p._by === 'ai' ? 'AI-assessed' : ''].filter(Boolean).join(' \n ').toLowerCase());
const hayC = c => c._hay || (c._hay = [c.text, c.title, c.speaker, c.checker, c.rating_label, c.context].filter(Boolean).join(' \n ').toLowerCase());
let rowsNow = [], rowsKind = '', searchJob = 0;
function table(rows, kind) {
  const per = matchMedia('(max-width:640px)').matches ? 15 : 50, pages = Math.max(1, Math.ceil(rows.length / per)); S.page = Math.max(0, Math.min(pages - 1, S.page));
  const part = rows.slice(S.page * per, S.page * per + per); rowsNow = part; rowsKind = kind;
  $('pager').hidden = rows.length <= per; $('prev').disabled = S.page === 0; $('next').disabled = S.page >= pages - 1;
  $('pageinfo').textContent = rows.length ? `Rows ${fmt(S.page * per + 1)} to ${fmt(S.page * per + part.length)} of ${fmt(rows.length)}` : '';
  if (!rows.length) return blank('results', kind === 'promises' ? (S.q || S.rate ? 'No promise in view matches this search.' : nonePromises()) : (S.q || S.rate ? `No fact-check from ${S.cyear} in view matches this search.` : `No fact-check from ${S.cyear} matches these filters.`));
  fill('results', `<div class="scroll"><table><thead><tr><th>${kind === 'promises' ? 'Status set on' : 'Published'}</th><th>Who</th><th>${kind === 'promises' ? 'Promise' : 'Claim'}</th><th>${kind === 'promises' ? 'Status, and who gave it' : 'Rating, in the fact-checker’s words'}</th><th>Source</th></tr></thead><tbody>${part.map((r, i) => {
    if (kind === 'promises') { const e = eventAt(r, P.m);
      /* A tracker's rating is shown in the tracker's words. An AI assessment is shown on the common scale with its label, never as a tracker's. */
      const how = e.by === 'ai' ? chip('status', e.status) + ' ' + PL.aiTag(e === r._ev[r._ev.length - 1] ? r.ai : null) : e.by === 'none' ? chip('status', 'not-rated', 'Awaiting assessment') : chip('status', e.status, e.label || ST[e.status].label);
      return `<tr data-open data-i="${i}"><td class="d">${esc(day(e.date || r.updated_on || ''))}</td><td>${esc(r.made_by || '')}</td><td><button type="button" class="linkish" data-open>${esc(r.title || 'Untitled promise')}</button><small>${esc([r.government, r.topic].filter(Boolean).join(' · '))}</small></td><td title="${esc('Common scale: ' + ST[e.status].label)}">${how}</td><td>${e.by === 'tracker' ? link(r.url, r.tracker || PL.host(r.url) || 'Source') : link(r.source_made || r.url, 'Where it was promised')}</td></tr>`; }
    const k = rk(r.rating);
    return `<tr data-open data-i="${i}"><td class="d">${esc(day(r.reviewed_on || ''))}</td><td>${esc(r.speaker || '')}</td><td><button type="button" class="linkish" data-open>${esc(short(r.text || r.title || 'No text recorded', 260))}</button></td><td title="${esc('Common scale: ' + RT[k].label)}">${chip('rating', k, r.rating_label || RT[k].label)}</td><td>${link(r.url, r.checker || PL.host(r.url) || 'Source')}</td></tr>`; }).join('')}</tbody></table></div>`);
}
function pSearch() {
  const q = S.q.trim().toLowerCase(), mine = ++searchJob, sel = $('cyear');
  if (S.kind === 'promises') {
    sel.hidden = true;
    const rows = view().all.R.filter(p => (!S.rate || p._now === S.rate) && (!q || hayP(p).includes(q)));
    const when = p => eventAt(p, P.m).date || p.updated_on || '';
    rows.sort((a, b) => when(b).localeCompare(when(a)) || String(a.title || '').localeCompare(String(b.title || '')));
    $('searchcount').textContent = PROM.length ? `${plural(rows.length, 'promise')} of the ${fmt(view().all.R.length)} in view ${rows.length === 1 ? 'matches' : 'match'}.` : '';
    return table(rows, 'promises');
  }
  const c = view().claims, years = arr(CI && CI.years).map(Number).filter(y => y >= c.y0 && y <= c.y1 && c.m0 <= c.m1).sort((a, b) => b - a);
  sel.hidden = !years.length;
  if (!years.length) { $('searchcount').textContent = ''; $('pager').hidden = true; return blank('results', noneClaims()); }
  if (!years.includes(S.cyear)) S.cyear = years[0];
  sel.innerHTML = years.map(y => `<option value="${y}">Fact-checks from ${y}</option>`).join(''); sel.value = S.cyear;
  const year = S.cyear;
  $('searchcount').textContent = `Loading the fact-checks from ${year}.`;
  load(`claims/${year}.json`).then(d => {
    if (mine !== searchJob) return;
    const list = arr(d && d.claims);
    if (!d) { $('searchcount').textContent = ''; $('pager').hidden = true; return blank('results', `The fact-checks from ${year} could not be loaded.`); }
    const rows = list.filter(x => { if (!x) return false; const m = isM(x.reviewed_on) ? mi(x.reviewed_on) : year * 12 + 11;
      return c.okC(x.country) && m >= c.m0 && m <= c.m1 && (!S.topic || arr(x.topics).includes(S.topic)) && (!S.party || (x.person_id && PARTYOF.get(x.person_id) === S.party)) && (!S.rate || rk(x.rating) === S.rate) && (!q || hayC(x).includes(q)); });
    rows.sort((a, b) => String(b.reviewed_on || '').localeCompare(String(a.reviewed_on || '')));
    $('searchcount').textContent = `${plural(rows.length, 'fact-check')} of the ${fmt(list.length)} published in ${year} ${rows.length === 1 ? 'matches' : 'match'}. Fact-checks load one year at a time: this is ${year}.${S.party ? ' With a party chosen, only fact-checks linked to a person on record are listed.' : ''}`;
    table(rows, 'claims');
  });
}
function openRow(el) {
  const tr = el.closest('tr[data-open]'); if (!tr || el.closest('a')) return;
  const r = rowsNow[+tr.dataset.i]; if (!r) return;
  const b = tr.querySelector('button'); if (b) b.focus();
  PL.drawer(rowsKind === 'promises' ? PL.promiseHtml(r) : PL.claimHtml(r));
}
function openPromise(e) {
  const b = e.target.closest('button[data-id]'); if (!b) return;
  const p = PID.get(b.dataset.id); if (!p) return;
  b.focus(); PL.drawer(PL.promiseHtml(p));
}

/* ---------- how this works: credits and the state of every source ---------- */
function credits() {
  const uniq = (list, key) => { const seen = new Set(); return list.filter(x => x && x.name && !seen.has(key(x)) && seen.add(key(x))); };
  const tr = uniq(arr(META.trackers), t => t.name + '|' + (t.url || '')), ch = uniq(arr(META.checkers), c => c.name), pubs = [...new Set(PAIRS.map(q => obj(q.series).source).filter(Boolean))];
  const site = c => /^[a-z0-9-]+(\.[a-z0-9-]+)+$/i.test(c.site || '') ? 'https://' + c.site : '';
  const parts = [];
  const own = t => /^promise ledger register$/i.test(t.name || ''), named = tr.filter(t => !own(t));
  if (tr.some(own)) parts.push('Promises: the ledger’s own list, taken from the documents the promises were made in.');
  if (named.length) parts.push('Promise trackers: ' + named.map(t => link(t.url, t.name) + (t.country ? ` (${esc(t.country)})` : '')).join(', ') + '.');
  if (ch.length) parts.push('Fact-checkers: ' + ch.map(c => link(site(c), c.name) + (c.country ? ` (${esc(c.country)})` : '')).join(', ') + '.');
  if (pubs.length) parts.push('Official figures: ' + pubs.map(esc).join(', ') + '.');
  $('credits').innerHTML = parts.length ? parts.join(' ') + ' Ratings and wording belong to the organisations named. The ledger stores a short quotation and a link, and sends you to the source for the rest.' : 'No sources have been loaded yet. The first refresh lists them here.';
  const off = x => !x.ok && /\bno (?:key\b|\w+ is set)/i.test(x.error || '');        /* a source that needs a key nobody has set has not failed */
  const src = Object.entries(obj(META.sources)).filter(e => e[1] && typeof e[1] === 'object').sort((a, b) => a[0].localeCompare(b[0])), bad = src.filter(e => !e[1].ok && !off(e[1]));
  $('sourcebox').hidden = !src.length; $('sourcebox').open = bad.length > 0;
  $('sourcebox').querySelector('summary').textContent = `Every source and when it last worked${bad.length ? `: ${bad.length} of ${src.length} failed on the last run` : ''}${src.some(([, x]) => off(x)) ? `${bad.length ? ', ' : ': '}${src.filter(([, x]) => off(x)).length} not switched on` : ''}`;
  $('srows').innerHTML = src.map(([name, s]) => `<tr><td>${esc(name)}</td><td class="d">${esc(day(String(s.last_success || '').slice(0, 10)))}</td><td class="d">${esc(day(String(s.ran || '').slice(0, 10)))}</td><td${s.ok || off(s) ? '' : ' class="failed"'}>${s.ok ? 'Working' : off(s) ? 'Not switched on' : 'Failed on the last run'}</td><td>${off(s) ? 'It needs a key, and none is set.' : esc(s.error || '')}</td></tr>`).join('');
}

/* ---------- drawing only what is on screen ---------- */
/* While the player runs, 'month' panels are redrawn every month and 'year' panels when the year changes; the rest wait until it stops. */
const PANELS = [['walls', pWalls, 'month'], ['pFlow', pFlow, 'month'], ['pSankey', pSankey, 'year'], ['changes', pChanges, 'year'], ['pShape', pShape, 'year'], ['pPair', pPair, 'month'], ['pairwrap', pPairGrid, 'year'],
  ['pClaims', pClaims, 'month'], ['checkers', pCheckers, 'year'], ['pTopics', pTopics, 'year'], ['spk', pSpeakers, ''], ['pCorr', pCorr, 'month'], ['pMap', pMap, 'year'], ['results', pSearch, '']];
const onScreen = new Set(), stale = new Set();
const run = (id, level) => { const p = PANELS.find(x => x[0] === id); stale.delete(id); try { p[1](level); } catch (e) { console.error('Panel ' + id + ' could not be drawn', e); } };
const watcher = 'IntersectionObserver' in window ? new IntersectionObserver(es => es.forEach(e => {
  if (!e.isIntersecting) return onScreen.delete(e.target.id);
  onScreen.add(e.target.id);
  if (stale.has(e.target.id)) run(e.target.id);
}), { rootMargin: '300px' }) : null;
function controls() {
  document.querySelectorAll('.seg[data-k]').forEach(g => g.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(String(S[g.dataset.k]) === b.dataset.v))));
  document.querySelectorAll('[data-k=gran] button').forEach(b => { b.disabled = !!S.topic && b.dataset.v !== 'year'; if (S.topic) b.setAttribute('aria-pressed', String(b.dataset.v === 'year')); });
  options();
  $('gov').value = S.gov; $('party').value = S.party; $('topic').value = S.topic; $('by').value = S.by; $('from').value = S.from; $('to').value = yr(P.m);
  $('scrub').value = P.m; $('playmonth').textContent = monthName(P.m);
  $('play').textContent = P.on ? 'Pause' : 'Play through time'; $('play').setAttribute('aria-pressed', String(P.on));
  $('stats').setAttribute('aria-live', P.on ? 'off' : 'polite');
}
let job = 0;
/* level: undefined = everything, 'year' or 'month' = a player step */
function render(level) {
  controls(); stats();
  if (level) { for (const [id, , mode] of PANELS) { if (!mode || (level === 'month' && mode !== 'month')) continue; if (watcher && !onScreen.has(id)) stale.add(id); else run(id, level); } return; }
  /* Panels on screen are drawn at once; the rest follow in turn so a filter never makes the page wait. */
  const mine = ++job, later = [];
  for (const [id] of PANELS) { if (!watcher || onScreen.has(id)) run(id); else { stale.add(id); later.push(id); } }
  const next = () => { if (mine !== job) return; const id = later.shift(); if (!id) return; if (stale.has(id)) run(id); setTimeout(next, 0); };
  setTimeout(next, 0);
}

/* ---------- filter options ---------- */
let optKey = null;
function options() {
  if (optKey === S.country) return; optKey = S.country;
  const cs = COUNTRIES.filter(inCountry);
  $('gov').innerHTML = '<option value="">All governments</option>' + cs.map(c => { const list = [...GOV.values()].filter(g => g.country === c).sort((a, b) => govRank(a.key) - govRank(b.key));
    return list.length ? `<optgroup label="${esc(CNAME[c])}">${list.map(g => `<option value="${esc(g.key)}">${esc(g.label || g.key)}</option>`).join('')}</optgroup>` : ''; }).join('');
  const seen = new Set();
  PROM.forEach(p => p.party && seen.add(p.party)); arr(CI && CI.speakers).forEach(s => s && s.party && seen.add(s.party)); PAIRS.forEach(q => q.party && seen.add(q.party)); GOV.forEach(g => g.party && seen.add(g.party));
  const home = k => k === 'D' || k === 'R' || k === 'I' ? 'US' : k === 'Oth' || !PL.PARTY[k] ? '' : 'UK';
  const group = (c, label) => { const list = [...seen].filter(k => home(k) === c).sort((a, b) => party(a)[0].localeCompare(party(b)[0])); return list.length ? `<optgroup label="${esc(label)}">${list.map(k => `<option value="${esc(k)}">${esc(PL.PARTY[k] ? party(k)[0] : k)}</option>`).join('')}</optgroup>` : ''; };
  $('party').innerHTML = '<option value="">All parties</option>' + cs.map(c => group(c, CNAME[c])).join('') + group('', 'Other');
  if (S.gov && !(GOV.has(S.gov) && inCountry(GOV.get(S.gov).country))) S.gov = '';
  if (S.party && home(S.party) && !inCountry(home(S.party))) S.party = '';
}

/* ---------- acting on the filters and the player ---------- */
/* Any touch on a filter stops the player. If it was the run that starts by itself, the whole record comes back. */
function touch() { const auto = P.on && P.auto; stop(); if (auto) P.m = END; }
function pick(o) {
  touch();
  if (o.to != null) { P.m = Math.min(END, o.to * 12 + 11); delete o.to; }
  Object.assign(S, o);
  if (S.from * 12 > P.m) { if (o.from != null) P.m = Math.min(END, S.from * 12 + 11); else S.from = yr(P.m); }
  S.page = 0; render();
}
function stop() { if (!P.on) return; P.on = false; P.auto = false; cancelAnimationFrame(P.raf); }
/* The player moves a month at a time; a year takes 1.3 seconds at normal speed. At the last month it rests, then stops with the whole record in view. */
function frame(now) {
  if (!P.on) return;
  P.raf = requestAnimationFrame(frame);
  P.f += Math.min(250, now - P.last) / (1300 / +S.speed) * 12; P.last = now;
  if (P.f > END + 9) { stop(); P.m = END; render(); return; }
  const m = Math.min(END, Math.floor(P.f));
  if (m === P.m) return;
  const level = yr(m) !== yr(P.m) ? 'year' : 'month';
  P.m = m; render(level);
}
function play(auto) {
  if (P.on) { stop(); render(); return; }
  if (cutAt() == null) P.m = Math.max(START, S.from * 12);
  P.on = true; P.auto = auto === true; P.f = P.m; P.last = performance.now();
  render('year');
  P.raf = requestAnimationFrame(frame);
}

/* ---------- start ---------- */
Promise.all(['meta.json', 'promises.json', 'claims/index.json', 'pairs.json', 'people/index.json', 'places/us.json', 'places/uk.json', 'interviews/index.json'].map(load)).then(([meta, prom, ci, pairs, people, us, uk, iv]) => {
  META = obj(meta);
  CI = ci && typeof ci === 'object' ? ci : null;
  HASC = !!CI && (arr(CI.by_month).length > 0 || arr(CI.by_topic_year).length > 0);
  US = arr(us && us.states); UKN = arr(uk && uk.nations); IV = arr(iv && iv.interviews);
  if (people && Array.isArray(people.cols) && Array.isArray(people.rows)) { people.cols.forEach((c, i) => { PC[c] = i; }); if (PC.id != null && PC.country != null) { PEOPLE = people; for (const r of people.rows) PARTYOF.set(r[PC.id], r[PC.party]); } }

  /* the months the record runs over */
  Y0 = +META.first_year || 2016; START = Y0 * 12;
  const raw = arr(prom && prom.promises).filter(p => p && p.id);
  let last = mi(String(META.generated || '').slice(0, 7));
  if (!(last === last)) { last = 0; for (const r of arr(CI && CI.by_month)) { const m = r ? mi(r.m) : NaN; if (m > last) last = m; }
    for (const p of raw) for (const d of [p.updated_on, ...arr(p.history).map(h => h && h.date)]) { const m = mi(d); if (m > last) last = m; }
    if (!last) { const d = new Date(); last = d.getFullYear() * 12 + d.getMonth(); } }
  END = Math.max(START, last); Y1 = yr(END); P.m = END; DEF.from = S.from = Y0;

  arr(META.governments).forEach(g => { if (g && g.key) GOV.set(g.key, g); });
  /* Governments are always listed the same way: UK then US, newest first. */
  [...GOV.values()].sort((a, b) => (COUNTRIES.indexOf(a.country) + 9) % 9 - (COUNTRIES.indexOf(b.country) + 9) % 9 || String(b.start || '').localeCompare(String(a.start || ''))).forEach((g, i) => GOVRANK.set(g.key, i));
  PROM = raw; PROM.forEach(p => { prep(p); PID.set(p.id, p); });
  /* Optional: asked for unless meta.json lists the optional files that exist and leaves it out. The walls are drawn without waiting for it. */
  if (!Array.isArray(META.optional) || META.optional.includes('summaries.json')) load('summaries.json').then(x => { SUMS = obj(obj(x).governments); if (Object.keys(SUMS).length) { wallKeys = null; run('walls'); } });
  PAIRS = arr(pairs && pairs.pairs).filter(q => q && q.id).map(prepPair).filter(q => q._pts.length);

  $('asof').innerHTML = meta ? PL.asOf(META) + (obj(META.coverage).claims_from ? `. Fact-checks from ${esc(day(META.coverage.claims_from))} to ${esc(day(META.coverage.claims_to))}` : '') + (obj(META.coverage).promises_updated_to ? `. Promise ratings updated to ${esc(day(META.coverage.promises_updated_to))}` : '') + '.' : PROM.length || HASC || PEOPLE || US.length ? 'The date of the last refresh has not been recorded.' : 'No data has been loaded yet. The first refresh fills the ledger in.';
  $('preview').hidden = !META.preview;
  if (META.generated && $('foot')) $('foot').textContent = `Promise ledger. Data to ${day(META.generated.slice(0, 10))}. Every record links to its source: check the source before relying on any one entry.`;

  /* controls */
  const topics = [...new Set([...arr(META.topics), ...PROM.map(p => p.topic), ...arr(CI && CI.by_topic_year).map(r => r && r.topic)].filter(Boolean))].sort((a, b) => a.localeCompare(b));
  $('topic').innerHTML = '<option value="">All topics</option>' + topics.map(t => `<option value="${esc(t)}">${esc(t)}</option>`).join('');
  const years = []; for (let y = Y0; y <= Y1; y++) years.push(`<option value="${y}">${y}</option>`);
  $('from').innerHTML = years.map(o => o.replace('">', '">From ')).join(''); $('to').innerHTML = years.map(o => o.replace('">', '">To ')).join('');
  $('scrub').min = START; $('scrub').max = END; $('scrub').step = 1;
  $('walllegend').innerHTML = PL.legend('status') + '<div class="legend"><span class="chip"><i></i>Square: rated by a named tracker, or awaiting assessment</span><span class="chip round"><i></i>Round: AI-assessed from linked evidence</span></div>';
  const rates = () => { $('rate').innerHTML = `<option value="">Any rating</option>` + (S.kind === 'promises' ? STATUS : RATING).map(r => `<option value="${r.k}">${esc(r.label)}</option>`).join(''); $('rate').value = S.rate = ''; };
  rates();
  $('gostate').innerHTML = '<option value="">Choose a state</option>' + US.filter(s => s && s.code).slice().sort((a, b) => String(a.name || a.code).localeCompare(String(b.name || b.code))).map(s => `<option value="${esc(s.code)}">${esc(s.name || s.code)}</option>`).join('');
  credits();
  /* Open the map on the first measure there is anything to show for. */
  if (!arr(CI && CI.by_area).length && ![...US, ...UKN].some(x => x && x.claims && +x.claims.n)) S.mapBy = US.length || UKN.length ? 'people' : PROM.some(p => p.area) ? 'promises' : 'claims';

  PL.seg(S, k => {
    if (k === 'country') { touch(); S.page = 0; render(); }
    else if (k === 'shape') run('pShape');
    else if (k === 'gran' || k === 'cmode') { run('pClaims'); run('pTopics'); }
    else if (k === 'who') run('spk');
    else if (k === 'mapBy') run('pMap');
    else if (k === 'kind') { rates(); S.page = 0; $('q').placeholder = S.kind === 'promises' ? 'Title, quote, speaker or tracker' : 'Claim, speaker or fact-checker'; run('results'); }
  });
  ['gov', 'party', 'topic', 'by'].forEach(k => { $(k).onchange = e => pick({ [k]: e.target.value }); });
  $('from').onchange = e => pick({ from: +e.target.value });
  $('to').onchange = e => pick({ to: +e.target.value });
  $('reset').onclick = () => { stop(); P.m = END; Object.assign(S, DEF); S.page = 0; render(); };
  $('play').onclick = () => play();
  $('scrub').oninput = e => { stop(); P.m = Math.max(START, Math.min(END, +e.target.value)); if (S.from * 12 > P.m) S.from = yr(P.m); render('year'); };
  $('scrub').onchange = () => render();
  $('pairsel').onchange = e => { S.pair = e.target.value; run('pPair'); run('pairwrap'); };
  $('pairgrid').onclick = e => { const c = e.target.closest('.card'); if (!c) return; S.pair = c.dataset.id; run('pPair'); run('pairwrap'); $('pairgrid').querySelector('[aria-pressed=true]').focus(); };
  $('gostate').onchange = e => { if (e.target.value) location.href = 'places.html?state=' + encodeURIComponent(e.target.value); };
  let typing = 0;
  $('q').oninput = e => { clearTimeout(typing); typing = setTimeout(() => { S.q = e.target.value; S.page = 0; run('results'); }, 160); };
  $('rate').onchange = e => { S.rate = e.target.value; S.page = 0; run('results'); };
  $('cyear').onchange = e => { S.cyear = +e.target.value; S.page = 0; run('results'); };
  const turn = d => { S.page += d; run('results'); if ($('results').getBoundingClientRect().top < 0) $('search').scrollIntoView(); };
  $('prev').onclick = () => turn(-1); $('next').onclick = () => turn(1);
  $('results').onclick = e => openRow(e.target);
  $('walls').onclick = openPromise; $('changes').onclick = openPromise; $('pairfacts').onclick = openPromise;

  /* room under the sticky bars, for the tall charts and for links to sections */
  let roomWas = '';
  const room = () => { const b = $('filters'), fixed = getComputedStyle(b).position === 'sticky' ? b.offsetHeight : 0, v = Math.round(innerHeight - 60 - fixed - 16) + 'px';
    document.documentElement.style.scrollPaddingTop = (60 + fixed + 14) + 'px';
    if (v === roomWas) return;
    roomWas = v; document.documentElement.style.setProperty('--room', v);
    document.querySelectorAll('.plot.fit').forEach(e => { if (e.data && window.Plotly) Plotly.Plots.resize(e); }); };
  room(); addEventListener('resize', room); if ('ResizeObserver' in window) new ResizeObserver(room).observe($('filters'));

  PANELS.forEach(p => { stale.add(p[0]); if (watcher) watcher.observe($(p[0])); });
  render();
  /* Start one run through time, unless the visitor has asked for less motion or there is nothing dated to show. */
  const earliest = PROM.length ? Math.min(...PROM.map(p => p._m0)) : END;
  if (!PL.reduced() && ((PROM.length && END - earliest >= 12) || HASC)) play(true);

  /* a few real series for the faint tiles in the background */
  if (window.Sky) {
    const feed = [], f = PROM.length ? flow() : null;
    const thin = (v, n = 90) => { const k = Math.max(1, Math.floor(v.length / n)); return v.filter((_, i) => i % k === 0); };
    if (f && f.max) { feed.push({ label: 'promises on record', v: thin(f.total), kind: 'line' }, { label: 'promises kept', v: thin(f.y[SI.kept]), kind: 'line', gold: true }, { label: 'promises broken', v: thin(f.y[SI.broken]), kind: 'line' }); }
    const byYear = pred => { const m = new Map(); for (const r of arr(CI && CI.by_month)) if (r && isM(r.m) && pred(r)) m.set(yr(mi(r.m)), (m.get(yr(mi(r.m))) || 0) + (+r.n || 0)); const out = []; for (let y = Y0; y <= Y1; y++) out.push(m.get(y) || 0); return out; };
    if (HASC && arr(CI.by_month).length) { feed.push({ label: 'fact-checks by year', v: byYear(() => true), kind: 'bars', gold: true }, { label: 'UK fact-checks', v: byYear(r => r.country === 'UK'), kind: 'bars' }, { label: 'US fact-checks', v: byYear(r => r.country === 'US'), kind: 'bars', gold: true }); }
    PAIRS.slice(0, 4).forEach((q, i) => { const lo = Math.min(...q._pts.map(p => p.v)); feed.push({ label: lower(short(obj(q.series).name || pairTitle(q), 28)), v: thin(q._pts.map(p => p.v - Math.min(0, lo))), kind: 'line', gold: i % 2 === 1 }); });
    if (feed.length) Sky.setData(feed);
  }
});
}
