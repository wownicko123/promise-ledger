/* Promise ledger: what every page shares. Colours and labels for statuses, ratings and parties,
   the chart theme, data loading, the header and footer, the record drawer and the table twin
   that every chart gets. Pages add their own script after this one and read everything from PL. */
window.PL = (() => {
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
  const fmt = n => n == null || isNaN(n) ? '' : Math.round(n).toLocaleString('en-GB');
  const pct = (a, b) => b ? Math.round(100 * a / b) + '%' : '';
  const MON = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');
  /* "2024-07-05" -> "5 Jul 2024"; "2024-07" -> "Jul 2024"; "2024" -> "2024" */
  /* Anything that is not one of those three shapes comes back escaped, so the result is always safe to put in HTML. */
  const day = s => { s = String(s == null ? '' : s); const m = /^(\d{4})(?:-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?)?(?:[T ].*)?$/.exec(s);
    return !m ? esc(s) : m[3] ? +m[3] + ' ' + MON[+m[2] - 1] + ' ' + m[1] : m[2] ? MON[+m[2] - 1] + ' ' + m[1] : m[1]; };
  const param = k => new URLSearchParams(location.search).get(k);
  const short = (s, n = 60) => s && s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : (s || '');
  /* Only http(s) links from the data are ever put in an href. */
  const safeUrl = u => /^https?:\/\//i.test(u || '') ? u : '';
  const link = (u, text) => safeUrl(u) ? `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(text)}</a>` : esc(text);
  const host = u => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch (e) { return ''; } };

  /* Promise outcomes, in the order they are always stacked. `ink` is the text colour that sits inside a fill. */
  const STATUS = [
    { k: 'kept', label: 'Kept', color: '#0dadb4', ink: '#0b0b0b' },
    { k: 'partly-kept', label: 'Partly kept', color: '#b69d3a', ink: '#0b0b0b' },
    { k: 'in-progress', label: 'In progress', color: '#6f81ec', ink: '#0b0b0b' },
    { k: 'stalled', label: 'Stalled', color: '#a64ba0', ink: '#ffffff' },
    { k: 'broken', label: 'Broken', color: '#c34517', ink: '#ffffff' },
    { k: 'not-rated', label: 'Not yet rated', color: '#3d4157', ink: '#ffffff' },
  ];
  /* Fact-check ratings: a two-sided scale, teal for true and orange for false, with a neutral middle. The two violet
     ones are findings that are not a point on it. They sit in the stack between the two sides and never count as false.
     The list and its order are those of pipeline/schema.py; a test keeps the two the same. */
  const RATING = [
    { k: 'true', label: 'True', color: '#0fafbd', ink: '#0b0b0b' },
    { k: 'mostly-true', label: 'Mostly true', color: '#1c7d86', ink: '#ffffff' },
    { k: 'mixed', label: 'Mixed', color: '#a7aab8', ink: '#0b0b0b' },
    { k: 'misleading', label: 'Misleading or missing context', color: '#744fb2', ink: '#ffffff' },
    { k: 'unsupported', label: 'Unsupported or disputed', color: '#a97cef', ink: '#0b0b0b' },
    { k: 'mostly-false', label: 'Mostly false', color: '#9d5037', ink: '#ffffff' },
    { k: 'false', label: 'False', color: '#ed6b42', ink: '#0b0b0b' },
    { k: 'unrated', label: 'No rating given', color: '#3d4157', ink: '#ffffff' },
  ];
  /* What the AI interview checker can say about a statement. */
  const AIV = [
    { k: 'supported', label: 'Supported by the evidence found', color: '#0fafbd', ink: '#0b0b0b' },
    { k: 'mixed', label: 'Partly supported', color: '#a7aab8', ink: '#0b0b0b' },
    { k: 'contradicted', label: 'Contradicted by the evidence found', color: '#ed6b42', ink: '#0b0b0b' },
    { k: 'no-evidence', label: 'Not enough evidence found', color: '#3d4157', ink: '#ffffff' },
  ];
  const byKey = list => Object.fromEntries(list.map(x => [x.k, x]));
  const ST = byKey(STATUS), RT = byKey(RATING), AV = byKey(AIV);
  /* "Share rated false or mostly false" is worked out here and nowhere else, so every page gives the same figure. It is a
     share of the fact-checks that carry any finding, which is all of them but "No rating given", and it is null when there
     are fewer than MIN_FINDINGS of those. Both functions take counts by rating: {false: 12, misleading: 3, …}. */
  const MIN_FINDINGS = 20;
  const findings = by => RATING.reduce((t, m) => t + (m.k === 'unrated' ? 0 : +(by || {})[m.k] || 0), 0);
  const falseShare = by => { const n = findings(by); return n < MIN_FINDINGS ? null : 100 * ((+by.false || 0) + (+by['mostly-false'] || 0)) / n; };
  const meta = (kind, k) => (kind === 'status' ? ST[k] || ST['not-rated'] : kind === 'ai' ? AV[k] || AV['no-evidence'] : RT[k] || RT.unrated);

  /* Series colours in their fixed order. Never cycle past six: fold the rest into "Other" (OTHER). */
  const CAT = ['#8194fe', '#b78f2f', '#3fb596', '#ba73d8', '#e97c48', '#c25485'];
  const OTHER = '#59618a';
  /* Tone of public reaction. Blue and magenta, never the teal-to-orange of the rating scale: tone is not a rating. */
  const TONE = [['positive', '#8194fe'], ['neutral', OTHER], ['negative', '#a64ba0']];
  const COUNTRY = { UK: '#8194fe', US: '#b78f2f' };
  /* One-hue scale for "how much", dark to light on the dark surface, and a two-sided one with a neutral middle. */
  const SEQ = [[0, '#141a3a'], [0.25, '#2a3470'], [0.5, '#4654a8'], [0.75, '#7d92ff'], [1, '#dfe4ff']];
  const DIVERGE = [[0, '#ed6b42'], [0.25, '#9d5037'], [0.5, '#30344a'], [0.75, '#1c7d86'], [1, '#0fafbd']];

  /* Party colours follow each country's convention and are only ever used beside the party's name. */
  const PARTY = {
    D: ['Democratic', '#4f86e8'], R: ['Republican', '#d9534f'], I: ['Independent', '#8a90ad'],
    Con: ['Conservative', '#2f8fe0'], Lab: ['Labour', '#e0484d'], LD: ['Liberal Democrat', '#f0a030'], SNP: ['SNP', '#e8d94a'],
    Grn: ['Green', '#5cb85c'], Ref: ['Reform UK', '#12b6cf'], PC: ['Plaid Cymru', '#3f8f5f'], DUP: ['DUP', '#c0504d'],
    SF: ['Sinn Féin', '#2e8b57'], SDLP: ['SDLP', '#4caf7a'], APNI: ['Alliance', '#e6c300'], UUP: ['UUP', '#6ea8dc'],
    XB: ['Crossbench', '#8a90ad'], Oth: ['Other', '#8a90ad'],
  };
  const party = g => PARTY[g] || PARTY.Oth;
  const dot = g => `<i class="dot" style="background:${party(g)[1]}" title="${esc(party(g)[0])}"></i>`;

  /* A status or rating as a coloured square beside plain text. */
  /* An AI finding is drawn as a ring, so it is never mistaken for the filled square of a fact-checker's rating. */
  const chip = (kind, k, text) => { const m = meta(kind, k); return `<span class="chip"><i style="${kind === 'ai' ? `background:transparent;border:2px solid ${m.color};border-radius:50%;box-sizing:border-box` : `background:${m.color}`}"></i>${esc(text || m.label)}</span>`; };
  const legend = (kind, keys) => `<div class="legend">${(kind === 'status' ? STATUS : kind === 'ai' ? AIV : RATING).filter(m => !keys || keys.includes(m.k)).map(m => chip(kind, m.k)).join('')}</div>`;
  /* A chart's legend on a narrow screen. Plotly gives every entry the width of the longest label, so on a phone the ratings run one
     to a line and leave the bars no room. There the legend is written above the chart as text that wraps, and Plotly's own is
     switched off. Returns what to give Plotly as `showlegend`. */
  function plotLegend(plotId, kind, keys) {
    const plot = $(plotId), narrow = (plot.clientWidth || innerWidth) < 560; let box = $(plotId + '-lg');
    if (!box) { box = document.createElement('div'); box.id = plotId + '-lg'; plot.before(box); }
    box.hidden = !narrow; box.innerHTML = narrow ? legend(kind, keys) : '';
    return !narrow;
  }
  /* One whole split into parts: [{k, n}] in fixed order. Parts too narrow for their number print none. */
  function share(kind, parts, thin) {
    const total = parts.reduce((t, p) => t + p.n, 0); if (!total) return '';
    const name = parts.filter(p => p.n).map(p => `${meta(kind, p.k).label} ${p.n} (${pct(p.n, total)})`).join(', ');
    return `<div class="share${thin ? ' thin' : ''}" role="img" aria-label="${esc(name)}" title="${esc(name)}">` + parts.filter(p => p.n).map(p => { const m = meta(kind, p.k), w = 100 * p.n / total;
      return `<span class="${m.ink === '#0b0b0b' ? 'dark' : ''}" style="flex:${p.n} 0 0;background:${m.color}">${!thin && w >= 9 ? pct(p.n, total) : ''}</span>`; }).join('') + '</div>';
  }

  /* ---------- Plotly theme (same as the Hire/Fire index) ---------- */
  const FONT = 'Instrument Sans, sans-serif';
  const LAY = (x = {}) => ({ paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)', font: { family: FONT, size: 13, color: '#969fc4' }, margin: { l: 54, r: 14, t: 14, b: 36 },
    hoverlabel: { bgcolor: '#11162c', bordercolor: 'rgba(160,175,255,.3)', font: { family: FONT, color: '#e4e8ff', size: 13 } },
    legend: { orientation: 'h', x: 0, y: 1.02, yanchor: 'bottom', font: { color: '#c3c9e6' } }, barcornerradius: 4, ...x });
  const AX = (x = {}) => ({ gridcolor: '#171d36', linecolor: '#2f3759', zerolinecolor: '#2f3759', automargin: true, ...x });
  const CFG = { responsive: true, displaylogo: false, topojsonURL: new URL('topojson/', location.href).href, modeBarButtonsToRemove: ['lasso2d', 'select2d', 'autoScale2d', 'toImage'],
    displayModeBar: matchMedia('(max-width:640px)').matches ? false : 'hover' };      /* on a phone there is no hover: the toolbar would always sit on the legend */
  /* A dashed reference line (a target or a limit) with its name and number at the end. */
  const refline = (y, text) => ({ shape: { type: 'line', xref: 'paper', x0: 0, x1: 1, yref: 'y', y0: y, y1: y, line: { color: '#969fc4', width: 1.5, dash: '6px,4px' } },
    note: { xref: 'paper', x: 1, xanchor: 'right', yref: 'y', y, yanchor: 'bottom', text, showarrow: false, font: { color: '#c3c9e6', size: 12 } } });
  const draw = (id, traces, layout, cfg) => { const el = typeof id === 'string' ? $(id) : id; if (el && window.Plotly) return Plotly.react(el, traces, layout, { ...CFG, ...(cfg || {}) }); };

  /* ---------- data ---------- */
  const cache = new Map();
  /* Fetch a JSON file under data/. Resolves to null when the file is missing or broken, so a page can say so plainly. */
  function load(path) {
    if (!cache.has(path)) cache.set(path, fetch('data/' + path, { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).catch(() => null));
    return cache.get(path);
  }
  const empty = (el, msg) => { const e = typeof el === 'string' ? $(el) : el; if (e) e.innerHTML = `<div class="empty">${esc(msg)}</div>`; };

  /* ---------- header and footer, the same on every page ---------- */
  const PAGES = [['index.html', 'Ledger', 'index'], ['places.html', 'Places', 'places'], ['people.html', 'People', 'people'], ['interviews.html', 'Interviews', 'interviews']];
  const MARK = '<svg viewBox="0 0 28 28" width="28" height="28" aria-hidden="true"><path d="M6 5h16v18H6z" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M10 10h8M10 14h8M10 18h5" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="20.5" cy="19" r="2.2"/></svg>';
  /* chrome('index', [['#promises','Promises'], ...]) fills <header class="top"> and <footer>. */
  function chrome(active, sections) {
    const h = document.querySelector('header.top'), f = document.querySelector('footer');
    if (h) h.innerHTML = `<div class="wrap"><a class="home" href="https://wownicko123.github.io/#projects" title="Back to Nick Gardner's projects"><span aria-hidden="true">←</span><b>Projects</b></a>
      <a class="brand" href="index.html">${MARK}Promise ledger</a>
      <div class="tabs" role="navigation" aria-label="Pages">${PAGES.map(([u, t, k]) => `<a href="${u}"${k === active ? ' aria-current="page"' : ''}>${t}</a>`).join('')}</div>
      <nav aria-label="Sections">${(sections || []).map(([u, t]) => `<a href="${esc(u)}">${esc(t)}</a>`).join('')}</nav></div>`;
    if (f) f.innerHTML = `<div class="wrap"><span id="foot">Promise ledger. Every record links to its source: check the source before relying on any one entry.</span> <a href="index.html#method">How this works and what it misses</a> · <a href="https://github.com/wownicko123/promise-ledger">Code and data</a> · <a href="https://wownicko123.github.io/#projects">More projects by Nick Gardner</a></div>`;
  }
  const asOf = m => m && m.generated ? `Data as of <b>${day(m.generated.slice(0, 10))}</b>` : '';

  /* ---------- drawer: one record in full ---------- */
  let dr = null, lastFocus = null;
  function drawer(html) {
    if (!dr) { dr = document.createElement('aside'); dr.className = 'drawer'; dr.setAttribute('role', 'dialog'); dr.setAttribute('aria-label', 'Record'); dr.tabIndex = -1; document.body.appendChild(dr);
      addEventListener('keydown', e => { if (e.key === 'Escape') closeDrawer(); });
      document.addEventListener('click', e => { if (dr.classList.contains('open') && !dr.contains(e.target) && !e.target.closest('[data-open]')) closeDrawer(); }); }
    lastFocus = document.activeElement;
    dr.innerHTML = '<button class="mini x" type="button">Close</button>' + html; dr.querySelector('.x').onclick = closeDrawer;
    dr.classList.add('open'); dr.scrollTop = 0; dr.focus();
  }
  function closeDrawer() { if (dr && dr.classList.contains('open')) { dr.classList.remove('open'); if (lastFocus && lastFocus.focus) lastFocus.focus(); } }

  /* The standard drawer body for a promise and for a fact-checked claim. */
  /* The label every AI finding wears. */
  const aiTag = a => `<span class="ai${a && a.reviewed ? ' soft' : ''}">${a && a.reviewed ? 'AI-assessed, reviewed' : 'AI-assessed, not reviewed'}</span>`;
  /* `opened` is the day the pipeline itself fetched the page. Where it could not, nothing is said beside the link. */
  const evidenceHtml = list => (list || []).length ? `<ul class="plain">${list.map(e => `<li>${link(e.url, e.title || host(e.url))} <span class="src">${esc(host(e.url))}${e.opened ? ', link opened by code on ' + day(e.opened) : ''}</span></li>`).join('')}</ul>` : '';
  /* Who gave a promise its status: a named tracker, the AI pass, or nobody yet. */
  const ratedBy = p => p.rated_by === 'tracker' || p.rated_by === 'ai' || p.rated_by === 'none' ? p.rated_by : p.status_label ? 'tracker' : 'none';
  /* A promise's status as a table cell. A tracker's rating is in the tracker's words with its name; an AI assessment
     wears its label; a promise nobody has assessed says so. Never a bare status. */
  function statusCell(p) {
    const by = ratedBy(p), k = ST[p.status] ? p.status : 'not-rated';
    if (by === 'ai') return chip('status', k, ST[k].label) + ' ' + aiTag(p.ai);
    if (by === 'tracker') return chip('status', k, p.status_label || ST[k].label) + `<small>${esc(p.tracker || host(p.url) || 'Tracker not named')}</small>`;
    return chip('status', 'not-rated', 'Awaiting assessment');
  }
  const statusSource = p => ratedBy(p) === 'tracker' ? link(p.url, p.tracker || host(p.url) || 'Source') : link(p.source_made || p.url, 'Where it was promised');
  /* "2 kept and 1 broken (AI-assessed), 1 awaiting assessment": counts that always say who gave the statuses. */
  function statusSummary(list) {
    const said = by => { const c = STATUS.filter(m => m.k !== 'not-rated').map(m => [list.filter(x => ratedBy(x) === by && x.status === m.k).length, m.label.toLowerCase()]).filter(x => x[0]);
      const open = list.filter(x => ratedBy(x) === by && (!ST[x.status] || x.status === 'not-rated')).length;
      if (open) c.push([open, 'not rated']);
      return c.map(x => fmt(x[0]) + ' ' + x[1]).join(', '); };
    const t = said('tracker'), a = said('ai'), none = list.filter(x => ratedBy(x) === 'none').length, out = [];
    if (t) out.push(`named trackers rate ${t}`);
    if (a) out.push(`${a} by AI assessment`);
    if (none) out.push(`${fmt(none)} ${none === 1 ? 'is' : 'are'} awaiting assessment`);
    return out.join('; ');
  }
  /* Who rated a promise is always said in words: a named tracker, the AI pass, or nobody yet. */
  function promiseRating(p) {
    const label = ST[p.status] ? ST[p.status].label : 'Not yet rated';
    if (p.rated_by === 'ai' && p.ai) return `<div class="row">${chip('status', p.status, label)}${aiTag(p.ai)}</div>
      <p>${esc(p.ai.why || '')}</p>${evidenceHtml(p.ai.evidence)}
      <p class="src">Assessed ${day(p.ai.run)} by ${esc(p.ai.model || 'an AI model')} from the evidence linked above. ${p.ai.reviewed ? 'A person has reviewed it.' : 'No person has reviewed it.'}</p>`;
    if (p.rated_by === 'none' || (!p.status_label && p.status === 'not-rated')) return `<div class="row">${chip('status', 'not-rated', 'Awaiting assessment')}<span class="src">On the register. Nobody has assessed it yet.</span></div>`;
    return `<div class="row">${chip('status', p.status, label)}<span class="src">rated “${esc(p.status_label || '')}” by ${link(p.url, p.tracker || host(p.url))}${p.updated_on ? ', ' + day(p.updated_on) : ''}</span></div>`;
  }
  function promiseHtml(p) {
    const turn = h => h.kind === 'first-seen' ? 0 : 1, steps = (p.history || []).slice().sort((a, b) => (b.date || '').localeCompare(a.date || '') || turn(b) - turn(a));      /* newest first; on one day, assessed after recorded */
    const src = p.source_made || p.url, due = [p.deadline ? day(p.deadline) : '', p.deadline && p.deadline_note ? `(${esc(p.deadline_note)})` : esc(p.deadline_note || '')].filter(Boolean).join(' ');
    return `<h2>${esc(p.title)}</h2>
      ${promiseRating(p)}
      ${p.quote ? `<blockquote>${esc(p.quote)}</blockquote>` : ''}
      <p>${esc(p.made_by || '')}${p.government ? ' · ' + esc(p.government) : ''}${p.made_on ? ' · made ' + day(p.made_on) + (p.date_note ? ` (${esc(p.date_note)})` : '') : ''}${p.topic ? ' · ' + esc(p.topic) : ''}</p>
      ${due ? `<p>Deadline: ${due}</p>` : ''}
      ${p.summary ? `<h3>Summary <span class="ai soft">AI summary</span></h3><p>${esc(p.summary)}</p>` : ''}
      ${steps.length ? `<h3>How the status has moved</h3><ul class="steps">${steps.map(s => `<li><time>${day(s.date)}</time><span>${chip('status', s.status, s.status_label || (ST[s.status] || {}).label)}${s.kind === 'ai-assessment' ? ' ' + aiTag(null) : ''}${s.title ? '<br>' + link(s.url, s.title) : ''}</span></li>`).join('')}</ul>` : ''}
      <p class="src">Where it was promised: ${p.said_in ? esc(p.said_in) + ' (' + link(src, host(src) || 'source') + ')' : link(src, host(src) || 'source')}.${safeUrl(p.tracker_url) ? ' An independent tracker follows this promise: ' + link(p.tracker_url, host(p.tracker_url)) + '.' : ''} ${p.person_id ? `<a href="people.html?id=${encodeURIComponent(p.person_id)}">Everything on ${esc(p.made_by)}</a>` : ''}</p>`;
  }
  function claimHtml(c) {
    return `<h2>${esc(c.speaker || 'Unattributed')}${c.said_on ? ', ' + day(c.said_on) : ''}</h2>
      <blockquote>${esc(c.text)}</blockquote>
      <div class="row">${chip('rating', c.rating, RT[c.rating] ? RT[c.rating].label : '')}<span class="src">rated “${esc(c.rating_label || '')}” by ${link(c.url, c.checker || host(c.url))}${c.reviewed_on ? ', ' + day(c.reviewed_on) : ''}</span></div>
      ${c.title ? `<p>${link(c.url, c.title)}</p>` : ''}
      ${c.summary ? `<h3>Summary <span class="ai soft">AI summary</span></h3><p>${esc(c.summary)}</p>` : ''}
      <p class="src">The rating is the fact-checker's, not this site's. ${c.person_id ? `<a href="people.html?id=${encodeURIComponent(c.person_id)}">Everything on ${esc(c.speaker)}</a>` : ''}</p>`;
  }

  /* ---------- table twin: every chart can be read as a table ---------- */
  /* tableView('pTime', ['Year','Kept','Broken'], rows) adds a "Show as table" button after the chart. Call again to refresh. */
  function tableView(plotId, cols, rows, numeric) {
    const plot = $(plotId); if (!plot) return;
    let wrap = $(plotId + '-tv');
    if (!wrap) { wrap = document.createElement('div'); wrap.id = plotId + '-tv'; wrap.style.display = 'grid'; wrap.style.gap = '8px';
      wrap.innerHTML = `<button class="mini tv" type="button" aria-expanded="false">Show as table</button><div class="tview" hidden></div>`; plot.after(wrap);
      const b = wrap.firstChild, t = wrap.lastChild; b.onclick = () => { t.hidden = !t.hidden; b.setAttribute('aria-expanded', String(!t.hidden)); b.textContent = t.hidden ? 'Show as table' : 'Hide table'; }; }
    const num = numeric || cols.map((c, i) => i > 0);
    wrap.lastChild.innerHTML = `<table><thead><tr>${cols.map((c, i) => `<th${num[i] ? ' class="n"' : ''}>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rows.slice(0, 500).map(r => `<tr>${r.map((v, i) => `<td${num[i] ? ' class="n"' : ''}>${typeof v === 'number' ? fmt(v) : esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
  }

  /* On a phone each row of a wide table of records stands as a small block (site.css, table.rows): what the record says first, then its
     rating or status, then the rest with the column's name in front. The roles keep it a table for a screen reader. */
  function rows(root) {
    const el = typeof root === 'string' ? $(root) : root; if (!el) return;
    el.querySelectorAll('.scroll>table').forEach(t => {
      const heads = [...t.querySelectorAll('thead th')], plain = /^(date|checked|published|status|rating|claim|promise|fact-checker|$)/i;
      t.classList.add('rows'); t.setAttribute('role', 'table');
      t.querySelectorAll('thead,tbody').forEach(x => x.setAttribute('role', 'rowgroup')); t.querySelectorAll('tr').forEach(x => x.setAttribute('role', 'row')); heads.forEach(x => x.setAttribute('role', 'columnheader'));
      t.querySelectorAll('tbody tr').forEach(r => [...r.children].forEach((c, i) => { const h = heads[i] ? heads[i].textContent.trim() : ''; c.setAttribute('role', 'cell');
        if (/^(claim|promise)$/i.test(h)) c.classList.add('says'); if (h && !plain.test(h) && c.textContent.trim()) c.dataset.l = h; }));
    });
  }

  /* Wire a .seg group: buttons carry data-v, the group carries data-k. */
  function seg(state, onChange) {
    document.querySelectorAll('.seg[data-k]').forEach(g => { const k = g.dataset.k;
      const paint = () => g.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(String(state[k]) === b.dataset.v)));
      g.addEventListener('click', e => { const b = e.target.closest('button[data-v]'); if (!b) return; state[k] = b.dataset.v; paint(); onChange(k); }); paint(); });
  }
  const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

  return { $, esc, fmt, pct, day, param, short, safeUrl, link, host, STATUS, RATING, AIV, ST, RT, AV, meta, MIN_FINDINGS, findings, falseShare, CAT, OTHER, TONE, COUNTRY, SEQ, DIVERGE, PARTY, party, dot,
    chip, legend, plotLegend, share, FONT, LAY, AX, CFG, refline, draw, load, empty, chrome, asOf, drawer, closeDrawer, aiTag, evidenceHtml, ratedBy, statusCell, statusSource, statusSummary, promiseRating, promiseHtml, claimHtml, tableView, rows, seg, reduced };
})();
