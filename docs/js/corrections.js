/* Promise ledger: the House of Commons' own record of corrections. Loaded after common.js on two pages:
   the Ledger page shows how many were printed each year and the newest ten, a person's page shows all of theirs.
   The records come from pipeline/corrections.py; their shape is in pipeline/DATA.md. Adds PL.corrections. */
{
const { $, esc, fmt, day, link } = PL;
const arr = x => Array.isArray(x) ? x : [];
const SNIP = 170, FIRST = 10;

/* Where the two texts first differ. Up to there they are the same, so one number serves both. */
const change = r => Math.min(...['said', 'corrected'].map(k => (arr(r.marks && r.marks[k])[0] || [Infinity])[0]));
/* One of the two texts, with the words that changed in bold. With a limit, only the part around the first change.
   The marks count characters as Python does, so the text is taken apart the same way. */
function words(r, side, limit) {
  const ch = [...String(r[side] || '')], at = change(r); let a = 0, b = ch.length;
  if (limit && b > limit * 1.2) {
    a = Math.max(0, Math.min((isFinite(at) ? at : 0) - Math.round(limit * .4), b - limit)); b = a + limit;
    while (a > 0 && ch[a - 1] !== ' ') a--;
    while (b < ch.length && ch[b] !== ' ') b++;
  }
  let out = '', from = a;
  for (const m of arr(r.marks && r.marks[side])) { if (!Array.isArray(m) || m[1] <= from || m[0] >= b) continue;
    const s = Math.max(m[0], from), e = Math.min(m[1], b); out += esc(ch.slice(from, s).join('')) + '<b>' + esc(ch.slice(s, e).join('')) + '</b>'; from = e; }
  return (a ? '…' : '') + out + esc(ch.slice(from, b).join('')) + (b < ch.length ? '…' : '');
}
const who = r => r.person_id ? `<a href="people.html?id=${encodeURIComponent(r.person_id)}">${esc(r.member_name)}</a>` : esc(r.member_name || 'Member not named');
const post = r => r.office || r.department || '';

/* The list on both pages: who and what about on the left, the two texts side by side, all of it stacked on a phone.
   On the Ledger page (`all`) it names the member and shortens the texts; the subject opens the record in full. */
function rows(list, all) {
  return `<div role="list">${list.map((r, i) => `<div class="wallrow" role="listitem"><div style="font-size:15px;line-height:1.45">${all
    ? `${who(r)}${post(r) ? `<small>${esc(post(r))}</small>` : ''}<small><button type="button" class="linkish" data-open data-i="${i}">${esc(r.subject || 'Read more of it')}</button></small>`
    : `<b>${esc(r.subject || post(r) || 'Subject not given')}</b>${r.subject && post(r) ? `<small>${esc(post(r))}</small>` : ''}`}<small>${link(r.url, 'Read it in Hansard')}</small></div>
    <div class="two" style="gap:12px 24px"><div><small>What was said${r.said_on ? ', ' + day(r.said_on) : ''}</small><p>${words(r, 'said', all && SNIP)}</p></div>
    <div><small>What it was corrected to, ${day(r.date)}</small><p>${words(r, 'corrected', all && SNIP)}</p></div></div></div>`).join('')}</div>`;
}
function html(r) {
  return `<h2>${esc(r.member_name || 'Member not named')}: correction printed ${day(r.date)}</h2>
    <p>${esc([r.subject, post(r)].filter(Boolean).join(' · '))}</p>
    <h3>What was said${r.said_on ? ', ' + day(r.said_on) : ''}</h3><blockquote>${words(r, 'said')}</blockquote>
    <h3>What it was corrected to</h3><blockquote>${words(r, 'corrected')}</blockquote>
    <p class="src">This is the part around the change, with the words that differ in bold. ${link(r.url, 'Read the whole correction in Hansard')}. ${r.person_id ? `<a href="people.html?id=${encodeURIComponent(r.person_id)}">Everything on ${esc(r.member_name)}</a>` : ''}</p>`;
}

/* The Ledger page's panel. `v` holds the filters in force and that page's own drawing helpers (js/app.js). */
async function panel(v) {
  const d = await PL.load('corrections.json') || {}, any = +d.n > 0, uk = v.country !== 'US';
  $('corrnew').hidden = !any || !uk;
  v.note('corrscope', [any && uk && v.other ? 'These are counts for the whole House, so the party, government and topic filters are not applied in this panel.' : '',
    any && uk && d.read_from > '2016-01-01' ? `Earlier years are still being read. So far the record is complete from ${day(d.read_from)}, and a year appears here once all of it has been read.` : '',
    any && uk && +d.unread ? `${fmt(+d.unread)} more ${+d.unread === 1 ? 'correction was' : 'corrections were'} printed that could not be read automatically and ${+d.unread === 1 ? 'is' : 'are'} not counted.` : '']);
  if (!any) return v.blank('pCorr', 'No corrections have been read yet. The first refresh fills this in.');
  if (!uk) return v.blank('pCorr', 'This is the House of Commons’ own list, so there is nothing to show with only the United States chosen.');
  const list = arr(d.newest);
  if (!$('corrlist').onclick) {       /* no filter changes this list, so it is drawn once */
    $('corrlist').innerHTML = rows(list, true);
    $('corrlist').onclick = e => { const b = e.target.closest('button[data-i]'); if (b && list[+b.dataset.i]) PL.drawer(html(list[+b.dataset.i])); };
  }

  /* Whole years only, and the year still running. The player and the year filters cut the months counted. */
  const month = m => +m.slice(0, 4) * 12 + +m.slice(5, 7) - 1, y0 = v.from, y1 = Math.floor(v.to / 12), last = +String(d.read_to).slice(0, 4);
  const years = arr(d.years).filter(y => y && y.complete && y.year >= y0 && y.year <= y1).map(y => y.year);
  const n = new Map(years.map(y => [y, 0]));
  for (const x of arr(d.by_month)) { const m = month(String(x.m)), y = Math.floor(m / 12); if (n.has(y) && m <= v.to) n.set(y, n.get(y) + x.n); }
  const total = years.reduce((t, y) => t + n.get(y), 0);
  if (!years.length || !total) return v.blank('pCorr', years.length ? 'No correction was printed in the months in view.' : 'No whole year in view has been read yet, so there is nothing to chart.');
  /* The last year in view can stop short: at the month the player has reached, or at the last day read. */
  const early = v.to < v.end && v.to % 12 < 11 ? day(`${y1}-${String(v.to % 12 + 1).padStart(2, '0')}`) : '', stop = y => y === y1 && early ? early : y === last && v.to >= v.end && !/-12-31$/.test(d.read_to) ? day(d.read_to) : '';
  const name = y => stop(y) ? `${y} (to ${stop(y).replace(/ \d{4}$/, '')})` : String(y), max = Math.max(...n.values()), pad = Math.max(0, (6 - years.length) / 2);
  v.plot('pCorr', [{ type: 'bar', x: years, y: years.map(y => n.get(y)), customdata: years.map(name), width: .55, marker: { color: PL.CAT[0] }, hovertemplate: '%{customdata}: %{y:,} printed<extra></extra>' }],
    PL.LAY({ showlegend: false, margin: { l: 48, r: 10, t: 10, b: 30 }, xaxis: PL.AX({ dtick: 1, tickformat: 'd', showgrid: false, range: [years[0] - .6 - pad, years[years.length - 1] + .6 + pad] }),
      yaxis: PL.AX({ rangemode: 'tozero', tickformat: ',d', ...(max < 6 ? { dtick: 1 } : {}), title: { text: 'Corrections printed' } }) }), 'corr');
  v.twin('pCorr', ['Year', 'Corrections printed'], years.map(y => [name(y), n.get(y)]).reverse());
  const tops = years.filter(y => n.get(y) === max), end = years[years.length - 1], whole = years.filter(y => !stop(y)).pop();
  const most = tops.length === 1 ? ` The year with the most was ${tops[0]}, with ${fmt(max)}.` : ` The most in one year was ${fmt(max)}${tops.length === 2 ? `, in ${tops[0]} and in ${tops[1]}` : ''}.`;
  v.say('pCorr', `Hansard printed ${fmt(total)} ${total === 1 ? 'correction' : 'corrections'} ${years.length > 1 ? `from ${years[0]} to ${stop(end) || end}.${most}` : `in ${end}${stop(end) ? `, counted to ${stop(end)}` : ''}.`}${years.length > 1 && whole && !tops.includes(whole) ? ` In ${whole}, the latest whole year in view, there were ${fmt(n.get(whole)) || 0}.` : ''}`);
}

/* A person's page: every correction linked to them, newest first. */
async function person(id) {
  const d = await PL.load(`corrections/${id.replace(/:/g, '-')}.json`), list = arr(d && d.corrections), el = $('corrlist');
  if (!list.length) return PL.empty(el, 'The corrections linked to this person could not be loaded.');
  const paint = k => { el.innerHTML = rows(list.slice(0, k)) + (k < list.length ? `<p style="margin-top:14px"><button type="button" class="mini">Show all ${fmt(list.length)}</button></p>` : '');
    const b = el.querySelector('button.mini'); if (b) b.onclick = () => { paint(list.length); el.querySelector('a').focus({ preventScroll: true }); }; };
  paint(FIRST);
}

PL.corrections = { panel, person };
}
