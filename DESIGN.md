# How the pages are put together

The look is the night-drive style shared with wownicko123.github.io, the Hire/Fire index and the chip supply chain page:
one dark theme, Michroma for headings, Instrument Sans for everything else, gold for things you can act on, blue for the data.
No build step: plain HTML, one stylesheet, Plotly for charts.

## Page skeleton

Every page is the same shell. `PL.chrome()` fills the header and footer so they cannot drift apart.

```html
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>… · Promise ledger</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="…">
<meta name="theme-color" content="#04050b">
<link rel="icon" href="data:image/svg+xml,…">
<link rel="stylesheet" href="css/site.css?v=20261224-1">
</head>
<body>
<canvas id="sky" aria-hidden="true"></canvas><div class="shade"></div>
<header class="top"></header>
<main id="top"><div class="wrap">
  <section class="head"><h1>…</h1><p class="lede">…</p><p class="asof" id="asof"></p></section>
  <div id="preview" class="note" hidden>These records were invented to test the page. None of them is real.</div>
  <div class="stack"> …panels… </div>
</div></main>
<footer></footer>
<script src="plotly.min.js"></script>
<script src="js/common.js?v=20261224-1"></script>
<script src="js/background.js?v=20261224-1"></script>
<script src="js/<page>.js?v=20261224-1"></script>
</body>
</html>
```

Change the `?v=` tag on every file reference when you change a stylesheet or script.
Each page script starts with `PL.chrome('<page key>', [['#id', 'Label'], …])`, loads `meta.json`, fills `#asof` with `PL.asOf(meta)` and un-hides `#preview` when `meta.preview` is true.
Wrap each page script in a block `{ … }` as the other sites do; the only global is `PL`.

## Building blocks in `css/site.css`

| Class | Use |
| --- | --- |
| `.panel` with `h2`, `p`, `.note`, `.msg` | One section. `.msg` is the "Key message" line under a chart; `.note` is a gold-edged caveat. |
| `.stack`, `.two`, `.three`, `.split` | Layout grids. They collapse to one column on small screens. |
| `.bar` > `.row` and `.player` | The sticky filter bar and the play-through-time controls. |
| `.seg[data-k]` with `button[data-v]` | A segmented choice. Wire all of them with `PL.seg(state, onChange)`. |
| `.mini` | A small gold button. |
| `.stats` > `.stat` with `b` | Number tiles. |
| `.plot` | A chart container (380px tall unless a `style` height is given). |
| `.chip`, `.legend`, `.ai`, `.src` | A status or rating as a coloured square beside plain text; the "AI-assessed" label; a source line. |
| `.share` | One whole split into parts (build it with `PL.share`). |
| `.wall`, `.wallrow` | One square per promise, grouped in rows. |
| `.people` > `a.who` | Cards for people. |
| `.cards` > `button.card` | Clickable cards. |
| `.crumbs` | Breadcrumbs. |
| `.script` > `.line` (`.checked`) | A transcript. |
| `.drawer` | Opened with `PL.drawer(html)`. |
| `.tview` | The table twin of a chart, made by `PL.tableView`. |
| `.empty` | "Nothing here yet" box: use `PL.empty(el, message)`. |
| `.scroll` + `table` | Tables. `td.n`/`th.n` right-align numbers. |

## What `PL` gives you (`js/common.js`)

`$`, `esc`, `fmt`, `pct`, `day`, `param`, `short`, `link`, `host`, `safeUrl`;
`STATUS`, `RATING`, `AIV` (ordered lists with `k`, `label`, `color`, `ink`) and `ST`, `RT`, `AV` (the same by key), `meta(kind, key)`;
`findings(counts)` (how many fact-checks carry any finding), `falseShare(counts)` (the share of those rated false or mostly false, or `null` under `MIN_FINDINGS`);
`CAT` (six series colours in fixed order), `OTHER`, `COUNTRY`, `SEQ`, `DIVERGE`, `PARTY`, `party(key)`, `dot(key)`;
`chip`, `legend`, `plotLegend(plotId, kind, keys)` (gives `showlegend`, and writes the legend above the chart on a phone), `share`; `LAY`, `AX`, `CFG`, `refline`, `draw(id, traces, layout)`;
`load(path)` (JSON under `data/`, resolves to `null` if missing), `empty`;
`chrome`, `asOf`, `drawer`, `closeDrawer`, `promiseHtml`, `claimHtml`, `tableView`, `seg`, `reduced`.

Everything that comes from the data goes through `PL.esc` before it touches `innerHTML`, and links through `PL.link` or `PL.safeUrl`.

## Chart rules

These are fixed so every chart reads the same way.

1. **Colour has one job per chart.** Promise status uses `PL.STATUS` colours, fact-check ratings use `PL.RATING`, AI findings use `PL.AIV`. Those colours are never used for anything else. Other series take `PL.CAT` in order and never cycle past six: fold the rest into "Other" (`PL.OTHER`). "How much" uses the one-hue `PL.SEQ` scale. Party colours appear only beside a party's name. The US and the UK are `PL.COUNTRY`.
2. **Stacks keep one order**: the order of `PL.STATUS` or `PL.RATING`. A filter never changes a colour. Two ratings are findings but not points between true and false (`misleading`, `unsupported`): they are the violet pair, stacked between the two sides of the scale, and are never added to "false".
3. **One y-axis.** Never two scales on one plot. Two measures means two charts or an index.
4. **Quiet marks.** Lines 2px. Bars thin, with `marker: {line: {color: '#0a0e1d', width: 2}}` on stacked segments so the surface shows between them. Grid and axes from `PL.AX`. No borders drawn around marks, no dashed grid.
5. **Targets and limits** are dashed reference lines with their name and number at the end (`PL.refline`).
6. **Text is never in a series colour.** Labels, values and legends use the text colours; a coloured square or dot beside them carries identity.
7. **A legend for two or more series**, and direct labels only where they help (an end point, an extreme). Never a number on every point.
8. **Hover tells you the exact value**, and every chart has a table twin (`PL.tableView`) so nothing can only be read by hovering.
9. **Under each chart, one key message** (`<p class="msg">`) worked out from the data in view. It states figures. It never says whether a politician is honest.
10. **Empty is said plainly.** If a file is missing or a filter leaves nothing, show `PL.empty` with what is missing; never a blank chart or an error.
11. Motion stops for visitors who ask for reduced motion (`PL.reduced()`): nothing plays by itself.

## Wording rules

- Ratings belong to whoever gave them: "rated False by PolitiFact", never "lied" or "liar". The page never calls anyone dishonest.
- AI findings are always shown with the `AI-assessed, not reviewed` label, the evidence links, and the model name.
- Wherever people are compared by their fact-check ratings, say that fact-checkers choose what to check, so the mix is not a sample of everything a person says.
- Public reaction (the tone of posts) is shown on its own and described as reaction. It never sits inside an accuracy finding.
- "Share rated false or mostly false" is always a share of the fact-checks that carry any finding (`PL.falseShare`), and the text beside it says so.
- Same words, same rules, same order for every party and both countries.
- Plain sentences, sentence case, no exclamation marks.
