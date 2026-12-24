/* Interviews: a political interview, one statement at a time, set against the record.
   The console has three parts. The stage shows the statement in view like a caption. The read-out lists
   what the scheduled run found for it: published fact-checks, official figures, the record, the AI finding
   drawn from those, and (apart from all of that) the tone of public reaction. The strip is the whole interview.
   Nothing here scores a voice, a face or body language, and nothing is worked out while the visitor watches:
   every finding was written by the scheduled run. The one part that computes in the browser is
   "Check a transcript yourself", which only starts when the visitor presses its button. */
{
const { $, esc, fmt, pct, day, param, short, link, host, safeUrl, chip } = PL;
PL.chrome('interviews', [['#picker', 'Interviews'], ['#desk', 'Console'], ['#statements', 'Statements'], ['#check', 'Check your own'], ['#method', 'Method']]);

const SURFACE = '#0a0e1d', GOLD = '#d9b25f', HAZE = '#969fc4';
const METER_NOTE = 'This number is not a measure of honesty, and it does not say how true the statement is.';
/* The big number is named for what it is: the model's confidence in its own finding, or how close the nearest fact-check's wording is. */
const meterName = m => m.basis === 'ai' ? 'AI confidence in its finding' : m.basis === 'match' ? 'Closest fact-check: similarity' : 'Evidence found';
/* Short names for the four AI findings, for tiles and buttons. The full wording is PL.AV[k].label. */
const BRIEF = { supported: 'Supported', mixed: 'Partly supported', contradicted: 'Contradicted', 'no-evidence': 'Not enough evidence' };
/* Reaction colours are deliberately not the rating colours. */
const TONE = PL.TONE;
const NONE = '<span class="quiet">none found</span>';
const S = { list: [], shown: innerWidth < 640 ? 4 : 12, q: '', id: null, iv: null, at: null, reaction: null, show: 'all', walk: 0 };
/* `licence` says how much of the transcript may be kept: all of it ("open") or only the checked statements ("excerpts"). */
const excerpts = iv => iv.licence === 'excerpts';

const num = v => typeof v === 'number' && isFinite(v);
const plural = (n, one, many) => `${fmt(n)} ${n === 1 ? one : many || one + 's'}`;
/* 754.2 -> "12:34"; an hour or more -> "1:02:03" */
const clock = t => { if (!num(t)) return ''; const s = Math.max(0, Math.floor(t)), h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
  return (h ? h + ':' + String(m).padStart(2, '0') : String(m).padStart(2, '0')) + ':' + String(s % 60).padStart(2, '0'); };
/* "2026-10" -> "Oct 2026"; "2026-Q3" -> "Q3 2026" */
const period = p => { const q = /^(\d{4})-Q([1-4])$/.exec(p || ''); return q ? `Q${q[2]} ${q[1]}` : day(p || ''); };
const places = (...v) => Math.min(3, Math.max(0, ...v.filter(num).map(x => { const s = String(x), i = s.indexOf('.'); return i < 0 || s.includes('e') ? 0 : s.length - i - 1; })));
/* A figure with its unit: 2 with "%" and one decimal place -> "2.0%". */
function figure(v, unit, d) {
  if (!num(v)) return 'not given';
  const n = v.toLocaleString('en-GB', { minimumFractionDigits: d, maximumFractionDigits: d }), u = String(unit || '').trim();
  return !u ? n : u[0] === '%' ? n + u : /^[£$€]/.test(u) ? u[0] + n + (u.length > 1 ? ' ' + u.slice(1).trim() : '') : n + ' ' + u;
}

/* ---------- reading an interview file ---------- */
/* The read-out's number: the AI's confidence in its finding, or the closest fact-check's similarity when there is no finding
   (or the finding is "not enough evidence", where a confidence would not describe any evidence). Never a measure of honesty. */
function strength(s) {
  const a = s._ai, best = s._m.length && num(+s._m[0].sim) ? Math.max(0, Math.min(1, +s._m[0].sim)) : null;
  if (a && a.verdict !== 'no-evidence' && num(a.confidence)) return { v: Math.max(0, Math.min(1, a.confidence)), basis: 'ai' };
  return best != null ? { v: best, basis: 'match' } : { v: null, basis: 'none' };
}
function prepare(iv) {
  const st = (Array.isArray(iv.statements) ? iv.statements : []).filter(s => s && typeof s === 'object');
  st.forEach((s, pos) => {
    s._pos = pos; s._i = Number.isInteger(s.i) ? s.i : pos; s._ok = !!s.checkworthy;
    s._m = (Array.isArray(s.matches) ? s.matches : []).filter(m => m && typeof m === 'object').slice().sort((a, b) => (+b.sim || 0) - (+a.sim || 0));
    s._ai = s.ai && typeof s.ai === 'object' && PL.AV[s.ai.verdict] ? s.ai : null;
    s._ev = (s._ai && Array.isArray(s._ai.evidence) ? s._ai.evidence : []).filter(e => e && typeof e === 'object');
    s._str = strength(s);
  });
  iv._st = st; iv._ck = st.filter(s => s._ok); iv._timed = st.length > 0 && st.every(s => num(s.t));
  /* With excerpts the file holds fewer statements than the interview had: the index entry keeps the full count. */
  const listed = (S.list.find(v => v.id === iv.id) || {}).statements;
  iv._total = Math.max(st.length, num(listed) ? listed : 0);
  return iv;
}
const cur = () => S.iv && S.iv._st.find(s => s._i === S.at);
/* Where a statement sits when there are no timestamps: its number in the whole interview, which is not its place in the file when only excerpts are kept. */
const label = s => clock(s.t) || 'No. ' + (s._i + 1);
/* The label that goes wherever an interview's AI findings are shown together. */
function aiTag(iv) {
  const ai = iv._ck.filter(s => s._ai), rev = ai.filter(s => s._ai.reviewed === true).length;
  if (!ai.length) return '';
  return rev === ai.length ? '<span class="ai soft">Reviewed</span>' : '<span class="ai">AI-assessed, not reviewed</span>' + (rev ? `<span class="src">${rev} of ${ai.length} reviewed by a person</span>` : '');
}
const kindOf = (s, ...kinds) => s._ev.filter(e => kinds.includes(e.kind));
const recordOf = s => s._ev.filter(e => e.kind !== 'fact-check' && e.kind !== 'official-data');

/* ---------- B. picker ---------- */
const BAR_MIN = 5;
function card(v) {
  const who = (v.speakers || []).map(p => p && p.name).filter(Boolean).join(', ');
  const parts = PL.AIV.map(m => ({ k: m.k, n: +((v.verdicts || {})[m.k]) || 0 }));
  /* PL.share builds a div; inside a button it has to be a span. One finding would fill the whole bar with one colour,
     which says far more than one finding can: below BAR_MIN the counts are written out instead. */
  const few = parts.reduce((t, m) => t + m.n, 0) < BAR_MIN, said = parts.filter(m => m.n).map(m => `${fmt(m.n)} ${BRIEF[m.k].toLowerCase()}`).join(', ');
  const bar = few ? said && `<span class="quiet">Too few for a bar: ${esc(said)}</span>` : PL.share('ai', parts, true).replace(/^<div/, '<span').replace(/<\/div>$/, '</span>');
  return `<button class="card" type="button" data-id="${esc(v.id)}" aria-pressed="${v.id === S.id}"><b>${esc(v.title || 'Untitled interview')}</b>
    ${who ? `<span class="by">${esc(who)}</span>` : ''}<span>${esc([v.outlet, day(v.date)].filter(Boolean).join(' · '))}</span>
    <span class="count">${num(v.checked) ? fmt(v.checked) : 'No'} of ${num(v.statements) ? fmt(v.statements) : 'its'} statements checked</span>${bar || '<span class="quiet">No AI findings yet</span>'}</button>`;
}
function paintPicker() {
  $('pickerkey').hidden = $('pickerlegend').hidden = !S.list.length;
  $('pickerlegend').innerHTML = PL.AIV.map(m => chip('ai', m.k)).join('');
  if (!S.list.length) { PL.empty('cards', 'No interviews have been checked yet. They appear here after the first scheduled run.'); $('q').hidden = true; $('morerow').hidden = true; return; }
  $('q').hidden = S.list.length < 2;
  const q = S.q.trim().toLowerCase();
  const hit = S.list.filter(v => !q || [v.title, v.outlet, ...(v.speakers || []).map(p => p && p.name)].join(' ').toLowerCase().includes(q));
  if (!hit.length) { PL.empty('cards', 'No checked interview matches that search.'); $('morerow').hidden = true; return; }
  const show = q ? hit : hit.slice(0, S.shown);
  $('cards').innerHTML = `<div class="cards">${show.map(card).join('')}</div>`;
  $('morerow').hidden = show.length >= hit.length; $('more').textContent = `Show all ${fmt(hit.length)} interviews`;
}

/* ---------- C. the console ---------- */
function ytId(u) {
  try { const x = new URL(u), h = x.hostname.replace(/^(www|m|music)\./, ''); let id = '';
    if (h === 'youtu.be') id = x.pathname.slice(1).split('/')[0];
    else if (h === 'youtube.com' || h === 'youtube-nocookie.com') id = x.pathname === '/watch' ? x.searchParams.get('v') || '' : (/^\/(?:embed|live|shorts|v)\/([^/?#]+)/.exec(x.pathname) || [])[1] || '';
    return /^[\w-]{6,20}$/.test(id) ? id : '';
  } catch (e) { return ''; }
}
/* A YouTube link opened at a moment: watch?v=…&t=83s, or youtu.be/…?t=83s */
const atMoment = (u, t) => { try { const x = new URL(u); x.searchParams.set('t', t + 's'); return x.href; } catch (e) { return u; } };

function paintHead() {
  const iv = S.iv, who = (iv.speakers || []).filter(p => p && p.name);
  $('ivtitle').textContent = iv.title || 'Untitled interview';
  $('ivmeta').innerHTML = [who.map(p => p.person_id ? `<a href="people.html?id=${encodeURIComponent(p.person_id)}">${esc(p.name)}</a>` : esc(p.name)).join(', '),
    esc(iv.outlet || ''), day(iv.date), safeUrl(iv.source_url) ? link(iv.source_url, 'Source: ' + (host(iv.source_url) || 'link')) : '',
    iv.licence === 'open' ? 'Full transcript, open licence' : excerpts(iv) ? 'Checked statements only: the full interview is at the source' : iv.licence ? 'Transcript: ' + esc(iv.licence) : ''].filter(Boolean).join(' · ');
  $('stmnote').innerHTML = excerpts(iv) ? `Only the statements that were checked are kept here, because this transcript is not under an open licence. ${safeUrl(iv.source_url) ? link(iv.source_url, 'The full interview is at the source') : 'The full interview is at the source'}. Select a statement to see what was found for it.`
    : 'The whole transcript in order. Lines with a coloured edge were picked out and checked: select one to see what was found for it. The rest were not checked, which says nothing about whether they are right.';
  $('ivsum').innerHTML = iv.summary ? `<span class="ai soft">AI summary</span>${esc(iv.summary)}` : ''; $('ivsum').hidden = !iv.summary;
}

function paintStage(s) {
  const iv = S.iv, st = iv._st, t = num(s.t) ? Math.max(0, Math.floor(s.t)) : null;
  $('stwhere').textContent = [iv.outlet, day(iv.date)].filter(Boolean).join(' · ');
  const name = s.speaker || ((iv.speakers || [])[0] || {}).name || '', pid = s.person_id || ((iv.speakers || []).find(p => p && p.name === name) || {}).person_id;
  $('stwho').innerHTML = name ? (pid ? `<a href="people.html?id=${encodeURIComponent(pid)}" title="Everything on ${esc(name)}">${esc(name)}</a>` : esc(name)) : '';
  $('stbefore').innerHTML = st.slice(Math.max(0, s._pos - 2), s._pos).map(p => { const tag = [clock(p.t), p.speaker && p.speaker !== s.speaker ? p.speaker : ''].filter(Boolean).join(' · ');
    return `<p>${tag ? `<span>${esc(tag)}</span>` : ''}${esc(p.text || '')}</p>`; }).join('');
  $('stnow').textContent = s.text || '';
  $('strail').firstElementChild.style.setProperty('--p', (st.length > 1 ? 100 * s._pos / (st.length - 1) : 100).toFixed(2) + '%');
  $('sttime').textContent = label(s);
  $('stnow').className = 'st-now' + ((s.text || '').length > 260 ? ' long' : (s.text || '').length > 130 ? ' mid' : '');
  const k = iv._ck.indexOf(s);
  $('stpos').textContent = excerpts(iv) ? (k >= 0 ? `Checked statement ${k + 1} of ${iv._ck.length}` : `Statement ${fmt(s._pos + 1)} of ${fmt(st.length)} kept`)
    : `Statement ${fmt(s._pos + 1)} of ${fmt(st.length)}` + (k >= 0 ? ` · checked ${k + 1} of ${iv._ck.length}` : ' · not checked');
  $('prev').disabled = !step(-1); $('next').disabled = !step(1);
  const src = safeUrl(iv.source_url), yt = ytId(src), a = $('srcat');
  a.hidden = !src;
  if (src) { a.href = yt && t != null ? atMoment(src, t) : src; a.textContent = yt && t != null ? 'Open the source at this moment' : 'Open the source'; }
  $('loadvid').hidden = !yt;
  $('stnote').textContent = !src ? 'No source link is stored for this interview.' : yt ? 'The video is only fetched from YouTube if you press “Load the video here”.'
    : t != null ? `The source opens at its start: this statement is at ${clock(t)}.` : '';
}

/* -- the signals -- */
function sigChecks(s) {
  const ms = s._m, also = kindOf(s, 'fact-check').filter(e => !ms.some(m => m.url && m.url === e.url));
  if (!ms.length && !also.length) return NONE;
  const rated = m => `${chip('rating', m.rating, m.rating_label || PL.meta('rating', m.rating).label)}<span class="src">rated by ${link(m.url, m.checker || host(m.url) || 'the fact-checker')}${m.reviewed_on ? ', ' + day(m.reviewed_on) : ''}</span>`;
  let h = '';
  if (ms.length) {
    h += `<div class="lead"><b>${plural(ms.length, 'matching fact-check')}</b></div><div class="lead">${rated(ms[0])}</div>
      <details><summary>${ms.length === 1 ? 'The match and its similarity' : `All ${ms.length} matches and their similarity`}</summary><ul class="mlist">${ms.map(m =>
        `<li><span class="sim" title="Similarity of the fact-checked claim to this statement">${num(+m.sim) ? (+m.sim).toFixed(2) : ''}</span><div><q>${esc(m.text || '')}</q><div class="row">${rated(m)}</div></div></li>`).join('')}</ul></details>`;
  }
  if (also.length) h += `<ul class="rec">${also.map(e => `<li>${link(e.url, e.title || host(e.url) || 'Fact-check')}<small>fact-check cited by the AI finding</small></li>`).join('')}</ul>`;
  return h;
}
function sigFigures(s) {
  const items = kindOf(s, 'official-data');
  if (!items.length) return NONE;
  return items.map(e => {
    const d = e.data && typeof e.data === 'object' ? e.data : null, name = link(e.url, e.title || (d && d.series) || 'Official figure');
    if (!d || (!num(d.claimed) && !num(d.published))) return `<div class="fig">${name}<span class="quiet">No comparison was stored for this figure.</span></div>`;
    const dp = places(d.claimed, d.published, d.tolerance), c = figure(d.claimed, d.unit, dp), p = figure(d.published, d.unit, dp), when = period(d.period);
    const a = num(d.claimed) ? d.claimed : 0, b = num(d.published) ? d.published : 0, lo = Math.min(0, a, b), hi = Math.max(0, a, b), span = hi - lo || 1;
    const bar = (v, col) => `<span><i style="left:${(100 * (Math.min(0, v) - lo) / span).toFixed(1)}%;width:${(100 * Math.abs(v) / span).toFixed(1)}%;background:${col}"></i></span>`;
    const tol = num(d.tolerance) ? ` (tolerance ±${d.tolerance.toLocaleString('en-GB')})` : '';
    const word = d.agrees === true ? `<b>agrees</b> with the published figure${tol}` : d.agrees === false ? `<b>differs</b> from the published figure${tol}` : 'was not compared with the published figure';
    return `<div class="fig">${name}
      <div class="nums"><span><i style="background:${PL.CAT[0]}"></i>claimed <b>${esc(c)}</b></span><span><i style="background:${PL.CAT[1]}"></i>published <b>${esc(p)}</b>${when ? ' (' + esc(when) + ')' : ''}</span></div>
      <div class="duo${lo < 0 ? ' zero' : ''}" style="--z:${(100 * -lo / span).toFixed(1)}%" role="img" aria-label="Claimed ${esc(c)}, published ${esc(p)}">${bar(a, PL.CAT[0])}${bar(b, PL.CAT[1])}</div>
      <span class="agree"><i></i><span>The figure said ${word}.</span></span></div>`;
  }).join('');
}
function sigRecord(s) {
  const items = recordOf(s);
  if (!items.length) return NONE;
  const what = { official: 'vote, law or government document', 'earlier-statement': 'earlier statement by the speaker' };
  return `<ul class="rec">${items.map(e => `<li>${link(e.url, e.title || host(e.url) || 'Source')}<small>${what[e.kind] || 'other source'}</small></li>`).join('')}</ul>`;
}
function sigAi(s) {
  const a = s._ai;
  if (!a) return '<span class="quiet">none recorded</span>';
  const ev = s._ev.filter(e => safeUrl(e.url));
  return `<div class="lead">${chip('ai', a.verdict)}<span class="ai${a.reviewed === true ? ' soft' : ''}">${a.reviewed === true ? 'Reviewed' : 'AI-assessed, not reviewed'}</span></div>
    ${a.why ? `<p class="why">${esc(a.why)}</p>` : ''}
    <p class="src">${esc(a.model || S.iv.model || 'Model not named')}${a.run ? ', run ' + day(a.run) : ''}. ${ev.length ? 'Drawn from: ' + ev.map(e => link(e.url, short(e.title || host(e.url), 48))).join(' · ') : 'No evidence links were stored.'}</p>`;
}
const OPEN_SEARCH = ['2024-02-06', 'February 2024'];       /* interviews_from in pipeline/config/reaction.yml */
function reaction() {
  const R = S.reaction, list = R && R.interviews && R.interviews[S.id], made = String((S.iv && S.iv.date) || '').slice(0, 10);
  if (!R || !Array.isArray(list) || !list.length) return `<span class="quiet">${!made || made >= OPEN_SEARCH[0] ? 'not collected yet' : 'not collected: the post search used here begins in ' + OPEN_SEARCH[1]}</span>`;
  const min = num(R.min_sample) ? R.min_sample : 50;
  return list.filter(x => x && typeof x === 'object').map(x => {
    const tot = [0, 0, 0]; (Array.isArray(x.days) ? x.days : []).forEach(d => { if (Array.isArray(d)) for (let k = 0; k < 3; k++) tot[k] += +d[k + 1] || 0; });
    const sum = tot[0] + tot[1] + tot[2], n = num(x.n) ? x.n : sum, span = x.from && x.to ? `, ${day(x.from)}${x.to !== x.from ? ' to ' + day(x.to) : ''}` : '';
    const headline = `<div><b>${esc(x.source || 'Source not named')}</b> <span class="quiet">${x.query ? plural(n, 'post') : plural(n, 'comment')} read${span}</span></div>`
      + (x.query ? `<p class="how">Posts that mention ${esc(String(x.query).replace(/^"|"$/g, ''))} by name, on the day of the interview and the day after. Not all of them are about the interview. At most 200 a day are read.</p>` : '');
    if (n < min) return `<div class="rx">${headline}<span class="quiet">too few posts to chart (fewer than ${fmt(min)})</span></div>`;
    if (!sum) return `<div class="rx">${headline}<span class="quiet">no breakdown by tone was stored</span></div>`;
    const name = TONE.map(([w], k) => `${w} ${pct(tot[k], sum)}`).join(', ');
    return `<div class="rx">${headline}<div class="share thin" role="img" aria-label="${esc(name)}" title="${esc(name)}">${TONE.map(([, col], k) => tot[k] ? `<span style="flex:${tot[k]} 0 0;background:${col}"></span>` : '').join('')}</div>
      <div class="nums">${TONE.map(([w, col], k) => `<span><i style="background:${col}"></i>${w} <b>${pct(tot[k], sum)}</b></span>`).join('')}</div></div>`;
  }).join('') + (R.caveat ? `<p>${esc(R.caveat)}</p>` : '') + (R.model ? `<p>Tone read by ${esc(R.model)}.</p>` : '');
}

function paintReadout(s) {
  const iv = S.iv, a = s._ai, m = s._str, p = m.v == null ? null : Math.round(m.v * 100);
  const run = (a && a.run) || (iv.generated || '').slice(0, 10), model = (a && a.model) || iv.model || '';
  const basis = m.basis === 'ai' ? `The model is ${p}% confident in its finding, shown beside the number. This says how sure the model is, not how true the statement is.` : m.basis === 'match' ? 'How closely the wording of the nearest published fact-check matches this statement. It says nothing about whether the statement is right.' : s._ok ? 'Nothing was found to set this statement against.' : 'This statement was not checked, so nothing was looked up.';
  const sig = (n, name, html) => `<div class="sig" style="--n:${n}"><dt>${name}</dt><dd>${html}</dd></div>`;
  const off = '<span class="quiet">not looked up: this statement was not checked</span>';
  const el = $('readout');
  el.classList.toggle('reveal', !PL.reduced());
  el.innerHTML = `<div class="r-head"><span class="k"><i>Checked</i><span>${run ? day(run) : 'date not stored'}${model ? ' · ' + esc(model) : ''}</span></span>${a ? `<span class="ai${a.reviewed === true ? ' soft' : ''}">${a.reviewed === true ? 'Reviewed' : 'AI-assessed, not reviewed'}</span>` : ''}</div>
    <div class="r-sec" style="--n:0"><span class="lbl" id="meterlbl">${meterName(m)}</span>
      <div class="meter" role="meter" aria-labelledby="meterlbl" aria-describedby="meterwhat" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${p == null ? 0 : p}" aria-valuetext="${p == null ? 'Nothing found' : p + ' percent'}" title="${esc(METER_NOTE)}">
        <div class="num">${p == null ? '–' : p + '<small>%</small>'}</div>${m.basis === 'ai' ? `<div class="finding">${chip('ai', a.verdict)}</div>` : ''}<div class="track"><i style="--w:${p == null ? 0 : p}%"></i></div><div class="scale" aria-hidden="true"><span>0</span><span>50</span><span>100</span></div>
        <div class="what" id="meterwhat">${esc(basis)} ${esc(METER_NOTE)}</div></div></div>
    <div class="r-sec" style="--n:1"><span class="lbl">Claim</span><blockquote class="claim">“${esc(s.text || '')}”</blockquote></div>
    <div class="r-sec" style="--n:2"><span class="lbl">Signals</span><dl class="sigs">
      ${sig(3, 'Fact-checks', s._ok ? sigChecks(s) : off)}${sig(4, 'Official figures', s._ok ? sigFigures(s) : off)}${sig(5, 'The record', s._ok ? sigRecord(s) : off)}${sig(6, 'AI finding', s._ok ? sigAi(s) : off)}</dl></div>
    <div class="r-sec r-rx" style="--n:7"><hr class="rule"><span class="lbl">Public reaction</span>${reaction()}<p class="apart">Tone is reaction. It plays no part in the finding above.</p></div>`;
}

/* -- the strip: the whole interview -- */
const stripX = s => S.iv._timed ? s.t : s._i + 1;
/* How many axis labels fit across a chart without turning on their side: fewer on a phone. */
const ticksFor = id => Math.max(3, Math.min(9, Math.floor(($(id).clientWidth || 900) / 105)));
const goldLine = s => [{ type: 'line', xref: 'x', yref: 'paper', x0: stripX(s), x1: stripX(s), y0: 0, y1: 1, line: { color: GOLD, width: 1.5 } }];
const findingOf = s => !s._ok ? 'Not checked' : s._ai ? PL.AV[s._ai.verdict].label : 'No AI finding recorded';
function drawStrip() {
  const iv = S.iv, st = iv._st, ck = iv._ck, timed = iv._timed, Y = s => s._str.v == null ? 0 : Math.round(s._str.v * 100);
  const un = st.filter(s => !s._ok), sx = [], sy = [];
  ck.forEach(s => { sx.push(stripX(s), stripX(s), null); sy.push(0, Y(s), null); });
  const marks = (name, list, marker) => ({ type: 'scatter', mode: 'markers', name, x: list.map(stripX), y: list.map(Y), marker,
    customdata: list.map(s => [s._i, esc(label(s) + (s.speaker ? ' · ' + s.speaker : '')), esc('“' + short(s.text || '', 64) + '”'), esc(findingOf(s)), s._str.v == null ? 'Nothing found to match' : esc(meterName(s._str)) + ' ' + Y(s) + '%']),
    hovertemplate: '%{customdata[1]}<br><b>%{customdata[2]}</b><br>%{customdata[3]}<br>%{customdata[4]}<extra></extra>' });
  const traces = [
    { type: 'scatter', mode: 'markers', x: un.map(stripX), y: un.map(() => 0), hoverinfo: 'skip', marker: { symbol: 'line-ns', size: 7, line: { width: 1, color: 'rgba(150,159,196,.4)' } } },
    { type: 'scatter', mode: 'lines', x: sx, y: sy, hoverinfo: 'skip', line: { color: '#2f3759', width: 1.5 } },
    ...PL.AIV.map(m => marks(m.label, ck.filter(s => s._ai && s._ai.verdict === m.k), { size: 13, color: m.color, line: { color: SURFACE, width: 2 } })),
    marks('No AI finding recorded', ck.filter(s => !s._ai), { size: 11, symbol: 'circle-open', color: HAZE, line: { width: 1.5 } }),
  ];
  const xs = st.map(stripX), lo = Math.min(...xs), hi = Math.max(...xs), pad = Math.max((hi - lo) * 0.03, timed ? 2 : 0.6);
  const xaxis = PL.AX({ range: [lo - pad, hi + pad], showgrid: false, zeroline: false, fixedrange: true, title: { text: timed ? 'Time in the interview' : 'Statement number', font: { size: 12 }, standoff: 6 } });
  if (timed) { const fit = ticksFor('pStrip'), stepS = [15, 30, 60, 120, 300, 600, 900, 1800, 3600].find(v => (hi - lo) / v <= fit) || 7200, tv = [];
    for (let v = Math.ceil(lo / stepS) * stepS; v <= hi; v += stepS) tv.push(v);
    xaxis.tickvals = tv; xaxis.ticktext = tv.map(clock); }
  const sel = cur();
  PL.draw('pStrip', traces, PL.LAY({ margin: { l: 52, r: 16, t: 12, b: 44 }, showlegend: false, hovermode: 'closest', dragmode: false, xaxis,
    yaxis: PL.AX({ range: [-14, 114], tickvals: [0, 50, 100], ticksuffix: '%', fixedrange: true, zeroline: true, title: { text: ck.some(s => s._ai) ? 'AI confidence' : 'Similarity', font: { size: 12 }, standoff: 4 } }),
    shapes: sel ? goldLine(sel) : [] }), { displayModeBar: false });
  const el = $('pStrip');
  if (el.on && !el._wired) { el._wired = true; el.on('plotly_click', e => { const p = (e.points || []).find(q => q.customdata); if (p) select(p.customdata[0], { by: 'strip' }); }); }

  const best = ck.reduce((b, s) => s._m[0] && num(+s._m[0].sim) && (!b || +s._m[0].sim > +b._m[0].sim) ? s : b, null);
  const withAi = ck.filter(s => s._ai).length, cnt = k => ck.filter(s => s._ai && s._ai.verdict === k).length;
  $('striph').textContent = timed ? 'The whole interview, by time' : 'The whole interview, by statement';
  $('striplegend').innerHTML = `<div class="legend">${PL.AIV.map(m => chip('ai', m.k)).join('')}${withAi < ck.length ? `<span class="chip round"><i style="background:none;border:1.5px solid ${HAZE}"></i>No AI finding recorded</span>` : ''}${aiTag(iv)}</div>`;
  $('stripmsg').textContent = !ck.length ? `None of the ${plural(iv._total, 'statement')} in this interview was checked.`
    : `${fmt(ck.length)} of ${plural(iv._total, 'statement')} ${ck.length === 1 ? 'was' : 'were'} checked. ` + (withAi ? `The evidence found supports ${cnt('supported')}, partly supports ${cnt('mixed')}, contradicts ${cnt('contradicted')} and was not enough for ${cnt('no-evidence')}. ` : 'No AI finding is recorded for them. ')
      + (best ? `The closest published fact-check (similarity ${(+best._m[0].sim).toFixed(2)}) is for the statement at ${label(best)}.` : 'No published fact-check matched any of them.')
      + (excerpts(iv) ? ' Each mark’s colour is the AI finding and its height is the model’s confidence in that finding (or, with no finding, how closely the nearest fact-check matches). The gold line is the statement in view. Only the checked statements are kept here.'
        : ' Each mark’s colour is the AI finding and its height is the model’s confidence in that finding (or, with no finding, how closely the nearest fact-check matches). Faint ticks are statements that were not checked, and the gold line is the statement in view.');
  const rows = (st.length > 500 ? ck : st).map(s => [label(s), s.speaker || '', s.text || '', findingOf(s),
    s._m[0] ? `${s._m[0].rating_label || PL.meta('rating', s._m[0].rating).label}, ${s._m[0].checker || host(s._m[0].url)}${num(+s._m[0].sim) ? ' (similarity ' + (+s._m[0].sim).toFixed(2) + ')' : ''}` : '']);
  PL.tableView('pStrip', [timed ? 'Time' : 'No.', 'Speaker', 'Statement', 'AI finding', 'Best fact-check match'], rows, [false, false, false, false, false]);
}
function markStrip(s) { const el = $('pStrip'); if (window.Plotly && el && el.data) Plotly.relayout(el, { shapes: goldLine(s) }); }

/* The share of negative tone by day, for the reaction source with the most posts, when there are enough days to draw.
   A day with only a handful of posts would swing from 0% to 100% on one post, so those days are kept for the table only. */
const DAY_MIN = 5;
function drawTone() {
  const R = S.reaction, list = R && R.interviews && R.interviews[S.id], min = R && num(R.min_sample) ? R.min_sample : 50, box = $('tonebox'), tot = d => d[1] + d[2] + d[3];
  const pick = (Array.isArray(list) ? list : []).filter(x => x && Array.isArray(x.days)).map(x => {
    const days = x.days.filter(d => Array.isArray(d) && d.length >= 4).map(d => [String(d[0]), +d[1] || 0, +d[2] || 0, +d[3] || 0]).sort((a, b) => a[0].localeCompare(b[0]));
    return { x, days, drawn: days.filter(d => tot(d) >= DAY_MIN), n: days.reduce((t, d) => t + tot(d), 0) };
  }).filter(o => o.n >= min && o.drawn.length >= 3).sort((a, b) => b.n - a.n)[0];
  box.hidden = !pick; if (!pick) return;
  const d = pick.drawn, left = pick.days.length - d.length, spanDays = Math.max(1, Math.round((Date.parse(d[d.length - 1][0]) - Date.parse(d[0][0])) / 864e5) + 1);
  $('toneh').textContent = `Public reaction: share of negative tone by day, ${pick.x.source || 'source not named'}`;
  PL.draw('pTone', [{ type: 'scatter', mode: 'lines+markers', x: d.map(r => r[0]), y: d.map(r => 100 * r[3] / tot(r)), customdata: d.map(tot),
    line: { color: PL.CAT[4], width: 2 }, marker: { size: 6, color: PL.CAT[4], line: { color: SURFACE, width: 1.5 } }, fill: 'tozeroy', fillcolor: 'rgba(233,124,72,.16)',
    hovertemplate: '%{x|%-d %b %Y}<br><b>%{y:.0f}%</b> negative, of %{customdata:,} posts<extra></extra>' }],
    PL.LAY({ margin: { l: 52, r: 16, t: 8, b: 30 }, showlegend: false, dragmode: false, hovermode: 'x',
      xaxis: PL.AX({ type: 'date', fixedrange: true, showgrid: false, tickformat: '%-d %b', tick0: d[0][0], dtick: 864e5 * Math.max(1, Math.ceil(spanDays / (ticksFor('pTone') - 1))) }),
      yaxis: PL.AX({ range: [0, 100], tickvals: [0, 50, 100], ticksuffix: '%', fixedrange: true }) }), { displayModeBar: false });
  const sum = pick.days.reduce((t, r) => [t[0] + r[1], t[1] + r[2], t[2] + r[3]], [0, 0, 0]), peak = d.reduce((m, r) => r[3] / tot(r) > m[3] / tot(m) ? r : m);
  $('tonenote').textContent = `Of ${plural(pick.n, 'post or comment', 'posts and comments')}, ${pct(sum[2], pick.n)} were negative in tone, ${pct(sum[1], pick.n)} neutral and ${pct(sum[0], pick.n)} positive. The most negative day was ${day(peak[0])}: ${pct(peak[3], tot(peak))} of ${fmt(tot(peak))} posts.`
    + (left ? ` ${plural(left, 'day')} with fewer than ${DAY_MIN} posts ${left === 1 ? 'is' : 'are'} left out of the chart and kept in the table.` : '') + ' Tone is reaction, not evidence: it plays no part in any finding.';
  PL.tableView('pTone', ['Day', 'Posts', 'Positive', 'Neutral', 'Negative', 'Negative share'], pick.days.map(r => [day(r[0]), tot(r), r[1], r[2], r[3], pct(r[3], tot(r)) || 'no posts']));
}

/* ---------- D. every statement ---------- */
function paintTiles() {
  const iv = S.iv, ck = iv._ck, tile = (n, label) => `<div class="stat"><b>${fmt(n)}</b>${label}</div>`;
  $('tiles').innerHTML = tile(iv._total, 'statements') + tile(ck.length, 'checked') + tile(ck.filter(s => s._m.length).length, 'with a matching fact-check') + tile(ck.filter(s => kindOf(s, 'official-data').length).length, 'with an official figure')
    + PL.AIV.map(m => tile(ck.filter(s => s._ai && s._ai.verdict === m.k).length, `<span title="${esc(m.label)}">${chip('ai', m.k, BRIEF[m.k])}</span>`)).join('');
}
function paintScript() {
  const iv = S.iv, f = S.show, list = iv._st.filter(s => f === 'all' ? true : f === 'checked' ? s._ok : s._ok && s._ai && s._ai.verdict === f);
  $('showcount').innerHTML = `${fmt(list.length)} of ${plural(iv._st.length, 'statement')}${excerpts(iv) ? ' kept here' : ''}`; $('stmai').innerHTML = aiTag(iv);
  if (!list.length) { PL.empty('script', f === 'checked' ? 'No statement in this interview was checked.' : 'No statement in this interview has that finding.'); return; }
  let last = null;
  $('script').innerHTML = list.map(s => {
    const who = s.speaker && s.speaker !== last ? `<span class="spk">${esc(s.speaker)}</span>` : '', when = `<time>${esc(label(s))}</time>`; last = s.speaker;
    if (!s._ok) return `<div class="line">${when}<div>${who}${esc(s.text || '')}</div></div>`;
    const m = s._ai ? PL.AV[s._ai.verdict] : null, nm = s._m.length, nf = kindOf(s, 'official-data').length, nr = recordOf(s).length;
    const counts = [nm ? plural(nm, 'fact-check match', 'fact-check matches') : '', nf ? plural(nf, 'official figure') : '', nr ? plural(nr, 'record link') : ''].filter(Boolean).join(' · ') || 'nothing found to set it against';
    return `<div class="line checked" role="button" tabindex="0" data-i="${s._i}" aria-current="${s._i === S.at}" style="border-left-color:${m ? m.color : PL.OTHER}">${when}<div>${who}${esc(s.text || '')}
      <div class="meta">${m ? chip('ai', s._ai.verdict) : `<span class="chip round"><i style="background:none;border:1.5px solid ${HAZE}"></i>No AI finding recorded</span>`}<span class="src">${counts}</span></div></div></div>`;
  }).join('');
}
/* Mark the line in view and bring it into sight inside the transcript's own scroll box, without moving the page. */
function markScript() {
  const box = $('script'); let on = null;
  box.querySelectorAll('.line.checked').forEach(l => { const hit = +l.dataset.i === S.at; l.setAttribute('aria-current', String(hit)); if (hit) on = l; });
  if (on && (on.offsetTop < box.scrollTop || on.offsetTop + on.offsetHeight > box.scrollTop + box.clientHeight)) box.scrollTop = Math.max(0, on.offsetTop - (box.clientHeight - on.offsetHeight) / 2);
}

/* ---------- moving between statements ---------- */
/* The next (dir 1) or previous (dir -1) checked statement from the one in view, or null at either end. */
function step(dir) {
  const iv = S.iv, c = cur(); if (!iv || !c) return null;
  const list = dir > 0 ? iv._ck.filter(s => s._pos > c._pos) : iv._ck.filter(s => s._pos < c._pos);
  return (dir > 0 ? list[0] : list[list.length - 1]) || null;
}
function setUrl() {
  if (!S.id) return;
  try { history.replaceState(null, '', location.pathname + '?id=' + encodeURIComponent(S.id) + (S.at != null ? '&s=' + S.at : '') + location.hash); } catch (e) { /* a sandboxed frame may refuse; the page still works */ }
}
function select(i, o = {}) {
  const iv = S.iv; if (!iv) return;
  const s = iv._st.find(x => x._i === i) || iv._ck[0] || iv._st[0]; if (!s) return;
  S.at = s._i;
  paintStage(s); paintReadout(s); markStrip(s); markScript(); setUrl();
  if (o.by === 'script') { $('desk').scrollIntoView({ behavior: PL.reduced() ? 'auto' : 'smooth', block: 'start' }); $('stage').focus({ preventScroll: true }); }
}

/* Walk through: steps to the next checked statement every few seconds. It never starts by itself and stops on any interaction. */
const WALK_MS = 4500;
function paintWalk() {
  const b = $('walk'), still = PL.reduced(), few = !S.iv || S.iv._ck.length < 2;
  b.textContent = S.walk ? 'Stop the walk-through' : 'Walk through'; b.setAttribute('aria-pressed', String(!!S.walk));
  b.setAttribute('aria-disabled', String(still || few));
  b.title = still ? 'Off because your device asks for reduced motion. Use Previous and Next instead.' : few ? 'There are not enough checked statements to walk through.' : `Steps through the checked statements, one every ${WALK_MS / 1000} seconds. Any key, click or scroll stops it.`;
}
function walkStop() { if (S.walk) { clearInterval(S.walk); S.walk = 0; paintWalk(); } }
function walkStart() {
  if (S.walk || PL.reduced() || !S.iv || S.iv._ck.length < 2) return;
  if (!step(1)) select(S.iv._ck[0]._i);          // at the end: begin again from the first checked statement
  S.walk = setInterval(() => { const n = step(1); if (n) select(n._i); if (!n || !step(1)) walkStop(); }, WALK_MS);
  paintWalk();
}

function closeVideo() { const box = $('stvideo'); box.innerHTML = ''; box.hidden = true; $('loadvid').textContent = 'Load the video here'; }
/* Only ever called from the button: this is the one place the page asks YouTube for anything. */
function loadVideo() {
  const iv = S.iv, s = cur(), id = iv && ytId(safeUrl(iv.source_url)); if (!id) return;
  const box = $('stvideo'), t = s && num(s.t) ? Math.max(0, Math.floor(s.t)) : 0;
  box.innerHTML = `<iframe src="https://www.youtube-nocookie.com/embed/${encodeURIComponent(id)}?start=${t}&amp;rel=0" title="${esc('Video: ' + (iv.title || 'the interview'))}" allow="encrypted-media; picture-in-picture; fullscreen" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>
    <button class="mini quiet" type="button" id="closevid">Close the video</button>`;
  box.hidden = false; $('loadvid').textContent = 'Move the video to this moment'; $('closevid').onclick = closeVideo;
}

async function openInterview(id, wanted) {
  walkStop(); closeVideo(); S.id = id; S.iv = null; S.at = null; paintPicker();
  const desk = $('desk'), miss = $('ivmissing');
  /* reaction.json is optional and only matters once an interview is open, so it is not asked for on an empty site */
  const [iv, rx] = await Promise.all([/^[\w.-]+$/.test(id) ? PL.load('interviews/' + encodeURIComponent(id) + '.json') : null, PL.load('reaction.json')]);
  if (S.id !== id) return;                        // a later choice has overtaken this one
  S.reaction = rx;
  desk.hidden = false;
  const ok = !!(iv && Array.isArray(iv.statements) && iv.statements.length);
  $('deck').hidden = !ok; desk.querySelector('.strip').hidden = !ok; $('statements').hidden = !ok; miss.hidden = ok;
  if (!ok) { const v = S.list.find(x => x.id === id) || {}; $('ivtitle').textContent = v.title || 'Interview'; $('ivmeta').textContent = ''; $('ivsum').hidden = true;
    PL.empty(miss, iv ? 'This interview has no statements stored yet.' : 'The file for this interview could not be loaded. It may not have been published yet: try again after the next scheduled run.'); setUrl(); return; }
  S.iv = prepare(iv);
  const n = wanted == null || wanted === '' ? NaN : parseInt(wanted, 10), start = iv._st.find(s => s._i === n) || iv._ck[0] || iv._st[0];
  S.at = start._i;
  paintHead(); paintTiles(); paintScript(); drawStrip(); drawTone(); paintWalk(); select(start._i);
}

/* ---------- E. check a transcript yourself ---------- */
/* Pinned: @huggingface/transformers 4.3.2 (npm "latest" on 24 Dec 2026). The file is the package's own "jsdelivr" entry,
   the one https://cdn.jsdelivr.net/npm/@huggingface/transformers@4.3.2 resolves to: a single self-contained ES module
   that fetches its WebAssembly runtime from jsDelivr as well. */
const TF_VERSION = '4.3.2';
const TF_URL = 'https://cdn.jsdelivr.net/npm/@huggingface/transformers@4.3.2/dist/transformers.min.js';
/* Download size of the quantised (q8) model file, for the note shown before anything is fetched. */
const MODEL_MB = { 'Xenova/bge-small-en-v1.5': 34, 'Xenova/gte-small': 34, 'Xenova/all-MiniLM-L6-v2': 23, 'onnx-community/all-MiniLM-L6-v2-ONNX': 23 };
const MAX_SENTENCES = 200, MIN_WORDS = 6, KEEP = 5, FLOOR = 0.6, FIRST_YEARS = 3;
const M = { index: null, extractor: null, busy: false, out: null, thr: 0.8 };
class Plain extends Error {}                      // a failure with wording that can be shown as it is
const pause = () => new Promise(r => setTimeout(r));
/* The model, its revision and its pooling come from the search index, so the browser embeds exactly as the pipeline did. */
const modelOf = idx => ({ id: String(idx.model), revision: typeof idx.revision === 'string' && /^[\w.-]+$/.test(idx.revision) ? idx.revision : 'main', mb: MODEL_MB[idx.model], pooling: idx.pooling === 'mean' ? 'mean' : 'cls' });

/* Split pasted text into sentences: on a full stop, question mark or exclamation mark followed by a space and a capital or digit,
   and on blank lines. Leading caption times are dropped. "2.3%" and "Mr. Smith" do not end a sentence. */
const ABBR = /(?:^|[\s(“"'.])(?:Mr|Mrs|Ms|Dr|Prof|Sen|Rep|Gov|Hon|Rt|St|No|vs|Lt|Gen|Col|Jr|Sr|[A-Z])\.$/;
function sentences(text) {
  const out = [];
  String(text || '').replace(/\r/g, '').split(/\n\s*\n+/).forEach(par => {
    const flat = par.split('\n').map(l => l.replace(/^\s*[[(]?\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?[\])]?\s*(?:-->\s*[\d:.,]+)?\s*[-–—]?\s*/, '').trim()).filter(Boolean).join(' ').replace(/\s+/g, ' ');
    const re = /[.!?…]+["'”’)\]]*\s+(?=["'“‘([]?[A-Z0-9])/g; let start = 0, m;
    while ((m = re.exec(flat))) { const end = m.index + m[0].length, piece = flat.slice(start, end).trim(); if (ABBR.test(piece)) continue; if (piece) out.push(piece); start = end; }
    const tail = flat.slice(start).trim(); if (tail) out.push(tail);
  });
  return out;
}
const words = s => (s.match(/\S+/g) || []).length;

/* The embedder: sentences in, one unit vector each out. A test can replace it by defining window.__PL_TEST_EMBED. */
async function embed(list, tick = () => {}) {
  if (typeof window.__PL_TEST_EMBED === 'function') return window.__PL_TEST_EMBED(list);
  const mdl = modelOf(M.index);
  if (!M.extractor) {
    if (typeof WebAssembly !== 'object' || typeof WebAssembly.instantiate !== 'function') throw new Plain('This browser cannot run the language model: WebAssembly is switched off or not supported. Nothing was downloaded and nothing you typed was sent.');
    tick('Loading the matching library from jsDelivr', 0.02);
    let lib; try { lib = await import(TF_URL); } catch (e) { throw new Plain('The matching library could not be loaded from jsDelivr. Check your connection, or whether a content blocker is stopping cdn.jsdelivr.net, then try again. Nothing you typed was sent.'); }
    tick('Downloading the language model from Hugging Face', 0.05);
    try { M.extractor = await lib.pipeline('feature-extraction', mdl.id, { dtype: 'q8', device: 'wasm', revision: mdl.revision,
      progress_callback: p => { if (p && (p.status === 'progress_total' || (p.status === 'progress' && /\.onnx/.test(p.file || ''))) && num(p.progress)) tick('Downloading the language model from Hugging Face', p.progress / 100); } }); }
    catch (e) { throw new Plain(`The language model (${mdl.id}) could not be loaded from Hugging Face. Check your connection and try again. Nothing you typed was sent.`); }
  }
  const out = [], B = 8;
  for (let i = 0; i < list.length; i += B) {
    const part = list.slice(i, i + B);
    let t; try { t = await M.extractor(part, { pooling: mdl.pooling, normalize: true }); } catch (e) { throw new Plain('The language model stopped while reading your text. Try again with a shorter piece.'); }
    const dim = t.dims[t.dims.length - 1];
    for (let r = 0; r < part.length; r++) out.push(Float32Array.from(t.data.subarray(r * dim, (r + 1) * dim)));
    tick('Reading your sentences', Math.min(1, (i + B) / list.length)); await pause();
  }
  return out;
}

/* The stored claims. search/index.json names the model and lists one part per year, newest first; each part is
   search/<year>.json (the rows) and search/<year>.bin (the vectors). The earlier single pair, search/claims.json and
   search/claims.bin, is read as one part so the page works with either. */
async function loadIndex() {
  if (M.index) return M.index;
  const NOT_BUILT = 'The search index has not been built yet. It appears after the first scheduled run.';
  let idx = await PL.load('search/index.json');
  if (idx && Array.isArray(idx.years)) idx = { ...idx, parts: idx.years.filter(y => y && /^\d{4}$/.test(String(y.year))).map(y => ({ file: String(y.year), year: +y.year, n: +y.n || 0 })).sort((a, b) => b.year - a.year) };
  else { idx = await PL.load('search/claims.json'); if (idx && Array.isArray(idx.rows)) idx = { ...idx, parts: idx.rows.length ? [{ file: 'claims', year: null, n: idx.rows.length, rows: idx.rows }] : [] }; }
  if (!idx || !Array.isArray(idx.parts) || !idx.parts.length || !num(idx.dim) || idx.dim < 1) throw new Plain(NOT_BUILT);
  if (!idx.model) throw new Plain('The search index does not name the language model it was built with, so matching cannot run. This is fixed by the next scheduled run.');
  if (idx.quant && idx.quant !== 'int8') throw new Plain('The search index is stored in a form this page does not read yet.');
  return (M.index = idx);
}
/* One part's rows and vectors: `dim` signed bytes per claim, each a unit vector multiplied by 127. */
async function loadPart(idx, part) {
  if (part.bin) return part;
  const name = part.year ? 'for ' + part.year : '';
  if (!part.rows) { const d = await PL.load('search/' + part.file + '.json'); if (!d || !Array.isArray(d.rows)) throw new Plain(`The list of fact-checked claims ${name} could not be loaded. Try again after the next scheduled run.`); part.rows = d.rows; }
  let buf; try { const r = await fetch('data/search/' + part.file + '.bin', { cache: 'no-cache' }); if (!r.ok) throw new Error(String(r.status)); buf = await r.arrayBuffer(); }
  catch (e) { throw new Plain(`The search index is incomplete: the stored claim vectors ${name} could not be loaded. Try again after the next scheduled run.`); }
  if (buf.byteLength !== part.rows.length * idx.dim) throw new Plain(`The two search index files ${name} do not match each other, so matching would be unreliable. They are rebuilt by the next scheduled run.`);
  part.bin = new Int8Array(buf); part.norms = new Float32Array(part.rows.length);
  return part;
}
/* Cosine similarity of every sentence against every stored claim in the given parts, a slice at a time so the page stays responsive.
   Adds to `tops`: for each sentence its closest claims as [similarity, row] pairs, best first, at most KEEP of them. */
async function score(vecs, dim, parts, tops, tick) {
  const qn = vecs.map(v => { let t = 0; for (let k = 0; k < dim; k++) t += v[k] * v[k]; return Math.sqrt(t) || 1; });
  const all = parts.reduce((t, p) => t + p.rows.length, 0); let done = 0, t0 = performance.now();
  for (const part of parts) {
    const { bin, norms, rows } = part;
    for (let j = 0; j < rows.length; j++, done++) {
      const off = j * dim;
      if (!norms[j]) { let t = 0; for (let k = 0; k < dim; k++) t += bin[off + k] * bin[off + k]; norms[j] = Math.sqrt(t) || Infinity; }   // 127, but for rounding
      const rn = norms[j];
      for (let q = 0; q < vecs.length; q++) {
        const v = vecs[q]; let d = 0;
        for (let k = 0; k < dim; k++) d += v[k] * bin[off + k];
        const sim = d / (qn[q] * rn);
        if (sim >= FLOOR) { const top = tops[q]; if (top.length < KEEP || sim > top[top.length - 1][0]) { top.push([sim, rows[j]]); top.sort((a, b) => b[0] - a[0]); if (top.length > KEEP) top.pop(); } }
      }
      if ((j & 31) === 31 && performance.now() - t0 > 24) { tick(done / all); await pause(); t0 = performance.now(); }
    }
  }
  tick(1);
}

function progress(label, f) {
  let box = $('mprog');
  if (!box) { $('mstate').innerHTML = '<div class="prog"><span id="mlabel"></span><div class="bar2" id="mprog" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-labelledby="mlabel"><i></i></div></div>'; box = $('mprog'); }
  if ($('mlabel').textContent !== label) $('mlabel').textContent = label;
  const p = Math.round(100 * Math.max(0, Math.min(1, f))); box.setAttribute('aria-valuenow', p); box.firstChild.style.width = p + '%';
}
const say = (msg, bad) => { $('mstate').innerHTML = msg ? `<p class="${bad ? 'bad' : 'src'}"${bad ? ' role="alert"' : ''}>${esc(msg)}</p>` : ''; };
const agreed = () => { try { return localStorage.getItem('pl-matcher-ok') === TF_VERSION; } catch (e) { return false; } };
function askDownload(idx) {
  const mdl = modelOf(idx);
  $('mstate').innerHTML = `<div class="note ask"><p>Finding matches needs a download the first time: the transformers.js library (${TF_VERSION}) and its runtime from jsDelivr, and a language model of ${mdl.mb ? 'about ' + fmt(mdl.mb) + ' MB' : 'a few tens of megabytes'} (<code>${esc(mdl.id)}</code>) from Hugging Face. Your browser keeps them for later visits. They run on your device: your text is not sent anywhere.</p>
    <div class="row"><button class="mini" type="button" id="godl">Download and find matches</button><button class="mini quiet" type="button" id="nodl">Not now</button></div></div>`;
  $('godl').onclick = () => { try { localStorage.setItem('pl-matcher-ok', TF_VERSION); } catch (e) { /* private mode: ask again next time */ } findMatches(true); };
  $('nodl').onclick = () => say('Nothing was downloaded.');
  $('godl').focus();
}
/* "2024 to 2026", or nothing for the single-file index, which is not split by year */
const yearsOf = parts => { const y = parts.map(p => p.year).filter(Boolean); return y.length ? (Math.min(...y) === Math.max(...y) ? String(y[0]) : `${Math.min(...y)} to ${Math.max(...y)}`) : ''; };

function paintMatches() {
  const R = M.out, box = $('mresults'); if (!R) { box.innerHTML = ''; return; }
  const thr = M.thr - 1e-9, rows = R.list.map((s, q) => ({ s, hits: R.tops[q].filter(h => h[0] >= thr) })), got = rows.filter(r => r.hits.length), not = rows.filter(r => !r.hits.length);
  const hit = ([sim, row]) => { const [, text, rating, label, checker, url, speaker, date] = Array.isArray(row) ? row : [];
    return `<div class="mhit"><span class="sim">${sim.toFixed(2)}<small>similarity</small></span><div><q>${esc(text || '')}</q><div class="row">${chip('rating', rating, label || PL.meta('rating', rating).label)}
      <span class="src">${speaker ? 'said by ' + esc(speaker) + ' · ' : ''}rated by ${link(url, checker || host(url) || 'the fact-checker')}${date ? ', ' + day(date) : ''}</span></div></div></div>`; };
  const n = R.used.reduce((t, p) => t + p.rows.length, 0), span = yearsOf(R.used), rest = M.index.parts.filter(p => !R.used.includes(p));
  const left = [R.short ? `${plural(R.short, 'sentence')} under ${MIN_WORDS} words ${R.short === 1 ? 'was' : 'were'} left out` : '', R.over ? `only the first ${MAX_SENTENCES} sentences were read` : ''].filter(Boolean).join('; ');
  box.innerHTML = `<p class="msg" id="msummary">${fmt(got.length)} of ${plural(rows.length, 'sentence')} ${got.length === 1 ? 'has' : 'have'} a stored fact-check at or above a similarity of ${M.thr.toFixed(2)}. Each was compared with ${plural(n, 'rated claim')}${span ? ' from ' + span : ''}.${left ? ' ' + left[0].toUpperCase() + left.slice(1) + '.' : ''}</p>`
    + (rest.length ? `<div class="row"><button class="mini" type="button" id="older">Also compare with ${esc(yearsOf(rest))} (${plural(rest.reduce((t, p) => t + p.n, 0), 'more claim')})</button></div>` : '')
    + got.map(r => `<div class="mrow"><q>${esc(r.s)}</q>${r.hits.map(hit).join('')}</div>`).join('')
    + (not.length ? `<details class="unmatched"><summary>${plural(not.length, 'sentence')} with no stored fact-check at this level</summary><ul>${not.map(r => `<li>${esc(r.s)}</li>`).join('')}</ul></details>` : '');
  if ($('older')) $('older').onclick = () => findMatches(true, true);
}

/* Press of "Find matching fact-checks". `older` re-uses the vectors already made and adds the earlier years. */
async function findMatches(confirmed, older) {
  if (M.busy) return;
  const all = sentences($('mytext').value), fit = all.filter(s => words(s) >= MIN_WORDS), list = older && M.out ? M.out.list : fit.slice(0, MAX_SENTENCES);
  if (!list.length) { M.out = null; paintMatches(); return say(all.length ? `Every sentence here is under ${MIN_WORDS} words, which is too short to match. Paste a full sentence or more.` : 'Paste or type some text first.', true); }
  M.busy = true; $('find').disabled = true; $('mstate').setAttribute('aria-busy', 'true');
  try {
    progress('Loading the list of fact-checked claims', 0.02);
    const idx = await loadIndex(), test = typeof window.__PL_TEST_EMBED === 'function';
    if (!test && !M.extractor && !confirmed && !agreed()) { askDownload(idx); return; }
    const keep = older && M.out, vecs = keep ? M.out.vecs : await embed(list, progress);
    if (!Array.isArray(vecs) || vecs.length !== list.length || vecs.some(v => !v || v.length !== idx.dim)) throw new Plain(`The language model returned vectors of a different size from the stored index (${idx.dim} expected), so the two cannot be compared.`);
    const parts = keep ? idx.parts.filter(p => !M.out.used.includes(p)) : idx.parts.slice(0, FIRST_YEARS);
    for (let k = 0; k < parts.length; k++) { progress('Loading the stored claims' + (parts[k].year ? ' for ' + parts[k].year : ''), k / parts.length); await loadPart(idx, parts[k]); }
    const label = `Comparing with ${plural(parts.reduce((t, p) => t + p.rows.length, 0), 'fact-checked claim')}`; progress(label, 0);
    const tops = keep ? M.out.tops : vecs.map(() => []);
    await score(vecs, idx.dim, parts, tops, f => progress(label, f));
    M.out = keep ? { ...M.out, used: M.out.used.concat(parts) } : { list, vecs, tops, used: parts, short: all.length - fit.length, over: fit.length > list.length };
    say(''); paintMatches();
  } catch (e) {
    if (!older) { M.out = null; paintMatches(); }
    say(e instanceof Plain ? e.message : 'Matching stopped because of an unexpected error (' + (e && e.message ? e.message : 'no details') + '). Nothing you typed was sent.', true);
  } finally { M.busy = false; $('find').disabled = false; $('mstate').removeAttribute('aria-busy'); }
}

/* ---------- wiring ---------- */
$('cards').addEventListener('click', e => { const b = e.target.closest('button[data-id]'); if (b && b.dataset.id !== S.id) openInterview(b.dataset.id); });
$('q').addEventListener('input', e => { S.q = e.target.value; paintPicker(); });
$('more').onclick = () => { S.shown = Infinity; paintPicker(); };
$('prev').onclick = () => { const s = step(-1); if (s) select(s._i); };
$('next').onclick = () => { const s = step(1); if (s) select(s._i); };
$('walk').onclick = () => (S.walk ? walkStop() : walkStart());
$('loadvid').onclick = loadVideo;
$('stage').tabIndex = -1;
/* Any key, press, touch or scroll stops the walk-through. Presses of its own button are left to the button, which toggles it. */
['pointerdown', 'keydown', 'wheel', 'touchstart'].forEach(ev => addEventListener(ev, e => {
  if (!S.walk) return;
  const own = e.target && e.target.closest && e.target.closest('#walk');
  if (!own || (ev === 'keydown' && e.key !== 'Enter' && e.key !== ' ')) walkStop();
}, { passive: true, capture: true }));
document.addEventListener('visibilitychange', () => { if (document.hidden) walkStop(); });
matchMedia('(prefers-reduced-motion: reduce)').addEventListener('change', () => { walkStop(); paintWalk(); });
const pickLine = e => { const l = e.target.closest('.line.checked'); if (l && !e.target.closest('a')) select(+l.dataset.i, { by: 'script' }); };
$('script').addEventListener('click', pickLine);
$('script').addEventListener('keydown', e => { if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('.line.checked')) { e.preventDefault(); pickLine(e); } });
PL.seg(S, () => { if (S.iv) { paintScript(); markScript(); } });
$('find').onclick = () => findMatches(false);
$('thr').addEventListener('input', e => { M.thr = +e.target.value; $('thrv').textContent = M.thr.toFixed(2); paintMatches(); });
paintWalk();
/* The charts resize themselves; their axis labels are re-spaced when the width crosses into a different number that fit. */
let fitted = ticksFor('pStrip'), resizing = 0;
addEventListener('resize', () => { clearTimeout(resizing); resizing = setTimeout(() => { const now = ticksFor('pStrip'); if (S.iv && now !== fitted) { fitted = now; drawStrip(); drawTone(); } }, 200); });

(async () => {
  const [meta, idx] = await Promise.all([PL.load('meta.json'), PL.load('interviews/index.json')]);
  $('asof').innerHTML = PL.asOf(meta) || 'The data files have not been built yet.';
  if (meta && meta.preview) $('preview').hidden = false;
  S.list = ((idx && Array.isArray(idx.interviews) && idx.interviews) || []).filter(v => v && v.id).sort((a, b) => String(b.date || '').localeCompare(String(a.date || '')));
  paintPicker();
  if (!S.list.length) return;                      // the console stays hidden; the matcher and the method note still work
  const want = param('id'), found = S.list.find(v => v.id === want);
  if (want && !found) { $('pickernote').hidden = false; $('pickernote').textContent = 'The interview in that link is not in the ledger. The newest one is shown instead.'; }
  if (found && S.list.indexOf(found) >= S.shown) S.shown = Infinity;
  openInterview((found || S.list[0]).id, found ? param('s') : null);
})();
}
