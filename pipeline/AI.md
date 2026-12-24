# The AI pass: who does what

The live site's AI work is split so that every number, link and stored record is handled by code,
and only reading and judgement is handled by a model.

| Step | Where it runs | What it does |
| --- | --- | --- |
| Prepare | GitHub Actions (`pipeline/ai_queue.py`, `pipeline/discover.py`, `pipeline/interviews.py`, `pipeline/documents.py`) | Reads the documents listed in `config/documents.yml` and picks out the sentences in which the maker commits to something. Splits transcripts into statements, finds candidate fact-checks by embedding similarity, finds candidate official series for statements with a figure, gathers the records each summary must be written from, and works out what the stored figures say about each promise that named a number. Writes **work files**. |
| Judge | A scheduled Claude session, following `AGENT.md` | Reads the work files, checks evidence (with web search where needed), writes **inbox files**, runs the dry run `python pipeline/ai_apply.py --check`, and commits **only `ledger/ai/inbox/**`**. It edits nothing else. |
| Apply | GitHub Actions (`python pipeline/ai_apply.py`, in `publish.yml` and `refresh.yml`) | Validates every inbox item, fills in the published figures from the stored series, opens every evidence link, reads each document again to confirm a proposed promise's quote, stamps the model name and date, and moves accepted items into the ledger. Anything that fails is noted in `ledger/ai/rejected.jsonl` with the reason and is not published. |
| Publish | GitHub Actions (`pipeline/build.py`, `pipeline/validate.py --strict`) | The build leaves out any AI text whose records have changed since it was written. The validator re-checks every AI-written string and link in the ledger with Apply's own rules, so a file edited by hand into something Apply would have refused cannot be published. |

Nothing the model writes reaches the site without passing Apply, then the build's freshness check, then `pipeline/validate.py --strict`.

The dry run (`--check`) applies exactly the same checks as Apply, prints one line per item (`[accepted]`, `[refused]` with the reason, or `[pending]`), writes nothing, deletes nothing, and exits 0 unless it crashed. Two checks need the network: reading a document to confirm a quote, and opening an evidence link. Where it cannot make one, it says `[pending]` and "will be checked when published". `--offline` makes no request at all, so every item that needs one is `[pending]`.

## Work files (written by code, read by the agent)

`ledger/ai/work/index.json`

```json
{"generated": "…", "limits": {"interviews": 3, "summaries": 60, "promises": 20, "new_promises": 15, "candidates": 300},
 "interviews": ["iv_…"], "summaries": 42, "promises": 20, "candidates": 300,
 "waiting": {"interviews": 1, "summaries": 42, "promises": 15}}
```

`candidates` is how many sentences `documents.json` holds. `waiting` counts everything due, including what is over this run's limits.

`ledger/ai/work/interviews/<id>.json`

```json
{"id": "iv_…", "title": "…", "date": "2026-11-30", "outlet": "…", "source_url": "https://…", "licence": "open",
 "speakers": [{"name": "…", "person_id": "uk:…"}],
 "statements": [{"i": 0, "t": 12.5, "speaker": "…", "text": "…",
   "has_figure": true,
   "candidates": [{"claim_id": "c_…", "sim": 0.87, "text": "…", "speaker": "…", "rating": "false", "rating_label": "…",
                   "checker": "…", "url": "https://…", "reviewed_on": "…"}],
   "series": [{"key": "uk-cpi-annual-rate", "name": "…", "units": "%", "page_url": "https://…",
               "at_date": ["2026-10", 2.3], "year_earlier": ["2025-10", 3.1], "latest": ["2026-11", 2.6], "caveats": "…"}]}]}
```

`candidates` are stored fact-checks whose wording is close to the statement (similarity 0 to 1, best first, at most 5).
`context`, on the first statement of an answer, is `{"label", "text"}`: what was said just before, under the label of whoever said it. It is never the speaker's words, never checked and never published.
`order` is the session's place in the two lists, read one after the other: `config/interviews.yml`, then `ledger/ai/sessions.json`, where `pipeline/discover.py` puts the sessions it finds (same shape, plus `added`).
`series` are official series whose everyday names appear in the statement, with the published values nearest the interview date.

`ledger/ai/work/summaries.json`

```json
{"items": [{"kind": "person", "id": "us:T000000", "name": "…", "digest": "sha1…", "basis": {"claims": 12, "promises": 2},
  "claims": [{"date": "…", "text": "…", "rating_label": "…", "checker": "…", "url": "https://…"}],
  "promises": [{"title": "…", "status_label": "…", "tracker": "…", "url": "https://…"}]}]}
```

`kind` is `person`, `place` (id like `US-TX` or `UK-Scotland`) or `government` (id is the government key). Only items whose `digest` differs from the stored summary's are listed.

`ledger/ai/work/promises.json`

```json
{"items": [{"id": "p_…", "title": "…", "quote": "…", "made_by": "…", "made_on": "…", "gov": "…", "source_made": "https://…",
  "deadline": "2023-12-31", "deadline_note": "", "deadline_passed": true,
  "pair": {"target_value": 5.4, "target_unit": "%", "target_direction": "at_or_below", "deadline": "2023-12-31",
           "series": {"key": "…", "name": "…", "units": "%", "page_url": "https://…", "at_made": ["2023-01", 10.1], "at_deadline": ["2023-12", 4.0], "latest": ["2026-11", 2.6]}},
  "tracker_url": "https://…", "digest": "sha1…"}]}
```

`pair` is present only when the promise named a measurable target and the series is stored. It also carries
`"outcome": {"deadline_passed": true, "figure": ["2023-12", 4.0], "met": true}`: worked out in code from the stored series
(`figure` is the figure for the period the deadline falls in, or the latest one if that period is not published; `met` is null
before the deadline or when the target cannot be read against the series). `target_value` is the number promised; for a
promise of the form "lower than when we came in" it is the series' own figure on the baseline date.

- A daily or weekly series may have no figure for the very day. The last one before it is then used if it is at most ten days older, and `figure_note` says which day it is for.
- `deadline`, `deadline_note` and `deadline_passed` are on every item, with or without a `pair`. A promise with no date of its own, whose words say nothing else, falls due at the end
  of the presidential term it was made in (US) or of the Parliament it was made for (UK, `config/parliaments.yml`), whoever led that party's government by then: a manifesto does not lapse when a party changes its leader. If the Prime Minister who made it won the next election and stayed, it runs to the end of that next Parliament.
  `deadline` is then that day and `deadline_note` is "end of the term" or "end of the Parliament". The figure is the one for the last period inside that term (nine tenths of it are enough), and `figure_note` says which.
- A promise by a governor, a devolved government or a mayor has `gov: ""` and carries `level`, `area` and `government` ("Governor of Texas, Greg Abbott").
- `last_assessed` (`{"status": "…", "run": "…"}`) is there when the promise was assessed before: its facts have changed since, its deadline has passed, or the assessment is old.

`ledger/ai/work/documents.json` (written by `pipeline/documents.py`; the index counts its candidates)

```json
{"documents": [{"url": "https://…", "title": "…", "country": "US", "gov": "", "level": "state", "area": "TX", "office": "Governor of Texas",
  "made_by": "Greg Abbott", "party": "R", "date": "2025-02-02", "licence": "open", "read": true, "why_not": "",
  "sentences": 512, "found": 74,
  "candidates": [{"id": "d_0123456789ab", "quote": "…", "where": "page 4 of the PDF"}]}]}
```

One entry for each document in `config/documents.yml`, in that order. `candidates` are sentences that commit the maker to something, in the document's own words and order,
12 to 400 characters each. `id` is made from the document's address and the quote. `where` is the page of a PDF, or the heading the words stand under. `found` is how many such sentences the whole document has.

- Code picks the sentences by their wording and puts first those a later reader could test: a figure, a date, a named law, programme or body, a concrete verb. They are spread over the whole document. It does not judge them, so some will not be promises.
- Left out: thanks, praise, questions, conditions that hang on somebody else, forecasts, and anything said by somebody other than the maker (an audience, another speaker, a person quoted in a press release).
- Not offered: words already in the register for the same government or place, and ids in `ledger/ai/considered.jsonl`.
- A document under an open licence offers at most `candidates_per_document.open` at a time and goes on to its next best. A party's own document never offers more than `candidates_per_document.party` in all, whatever becomes of them: it is only ever quoted briefly.
- When there are more than `limits.candidates`, they are shared out one at a time, first to the governments, states and nations that have had the fewest dealt with.
- A document that could not be read has `read: false` and the reason in `why_not`, and keeps the candidates of the last run that read it.
- The text of a document is never stored in the repository. It is kept only under `pipeline/cache/`, which git ignores.
- The run report (`docs/data/status.json`, source "official documents") says for each document whether it was read, the HTTP status or the reason, how many characters, sentences and commitments it holds, and whether the date in the list is on the page. A date that is not found is a warning to look at the entry; it stops nothing.

## Inbox files (written by the agent, checked by code)

`ledger/ai/inbox/interviews/<id>.json`

```json
{"id": "iv_…", "model": "…", "digest": "sha1… (copied from the work file)", "summary": "…",
 "statements": [{"i": 3, "checkworthy": true, "verdict": "contradicted", "confidence": 0.8, "why": "…",
   "matches": ["c_…"],
   "data": [{"series": "uk-cpi-annual-rate", "claimed": 2.0, "period": "2026-10"}],
   "evidence": [{"title": "…", "url": "https://…", "kind": "official"}]}]}
```

Only statements the agent judged checkable are listed. `matches` may only name `claim_id`s from that statement's `candidates`.
`data` names a series from that statement's `series`, the figure the speaker gave and the period they meant; Apply looks up the published value and works out whether they agree.
`evidence` is for other sources the agent opened itself; each URL must be on an official or fact-checker domain listed in `config/evidence_domains.yml`. A few reference sites that are not government are on that list too, each with a note of what it may be cited for: the Institute for Fiscal Studies, the Institute for Government, the American Presidency Project (`presidency.ucsb.edu`) and the public archive of US federal court filings (`courtlistener.com`: a court's own opinion or order only).

`ledger/ai/inbox/summaries.json`

```json
{"model": "…", "items": [{"kind": "person", "id": "us:T000000", "digest": "sha1…", "text": "…"}]}
```

`ledger/ai/inbox/promises.json`

```json
{"model": "…", "items": [{"id": "p_…", "digest": "sha1…", "status": "broken", "why": "…",
  "evidence": [{"title": "…", "url": "https://…", "kind": "official"}]}],
 "new": [{"candidate": "d_0123456789ab", "title": "…", "topic": "Health", "deadline": "2028-12-31", "deadline_note": "…"},
         {"title": "…", "quote": "…", "source_made": "https://…", "topic": "Health", "where": "page 95"}],
 "considered": ["d_0123456789ac", "d_0123456789ad"]}
```

`new` proposes promises, in either of two forms:

- With `candidate`, an id from `documents.json`. The quote, the document and the place in it come from that file. Give only `title` and, where they apply, `topic`, `deadline` and `deadline_note`.
- With `quote` and `source_made`: words the reader found in a listed document that code did not offer. `source_made` must be the document's address as `config/documents.yml` gives it, `quote` its own words, `where` the page or section.

Nothing else is read. Who made the promise, for which government or place, and when, are taken from `documents.yml`, never from the model.
`deadline` (a whole date) and `deadline_note` (a few words, at most 80 characters) are optional.

`considered` lists the candidates the reader looked at and passed over. Apply adds them to `ledger/ai/considered.jsonl` (the id and the date, nothing else) and they are not offered again.
A candidate in neither list is offered again next time.

## What Apply enforces

**Scales.** Verdicts and statuses are on the scales in `schema.py`.

**Evidence, and which way it points (interview statements).**
- A link the work file itself supplied is never evidence of the model's own. The interview being checked (`source_url`) may not be cited at all. A candidate fact-check cited as a link is treated exactly as if it were in `matches`.
- If any matched fact-check or any code comparison points the other way, only `mixed` or `no-evidence` is accepted, whatever else is cited. (A match rated true or mostly-true points to `supported`, one rated false or mostly-false to `contradicted`, as does a figure that agrees or disagrees; a match rated mixed points both ways.)
- A match rated `misleading` or `unsupported` points neither to `supported` nor to `contradicted`: the fact-checker found the claim neither true nor false. With such a match only `mixed` (which it can back by itself) or `no-evidence` is accepted.
- `supported` and `contradicted` need at least one thing pointing their way: a same-direction match, a code comparison, or an allowed-domain link the model opened that the work file did not supply.
- `mixed` cannot rest only on evidence that all points one way. It needs evidence pointing both ways, a fact-check itself rated mixed, or an allowed link of the model's own.
- `no-evidence` lists no matches.
- Each matched fact-check is read again from the ledger when Apply runs, so its rating is the current one.
- A `data` comparison is computed in code: `claimed` must be a figure that is in the statement, code converts it to the series' units, and `agrees` is true when the claimed and published figures differ by no more than the series' tolerance. The model's arithmetic is never trusted.

**Evidence (promise assessments).**
- The document the promise was made in (`source_made`) may not be cited: it says what was promised, not what happened. The tracker's page and the series page do not count as evidence of the model's own.
- Where the promise named a number and the deadline has passed, the stored figures decide: `kept` is refused when the figure misses the target and `broken` when it meets it.
- Before the deadline, or when the figures cannot settle it, `kept` and `broken` need an allowed-domain link that is not the promise's own document.
- Any status other than `not-rated` needs either the stored comparison (a pair with figures) or such a link.
- An assessment is checked against the promise and figures as the ledger holds them on the day Apply runs; its `digest` must be the current one.

**Links.** Every URL is http(s), plainly formed (no backslash, space or control character, no user name, a host of letters, digits, dots and hyphens only) and on an allowed domain in `config/evidence_domains.yml` or a fact-checker's site in `checkers.yml`. A fact-checker's page cannot be labelled `official`, nor another site's `fact-check`.

**Links are opened by code.** When Apply runs with a network it fetches every evidence link: once an address and run, one polite request, robots.txt obeyed, at most 3 MB (8 MB for a PDF).
- A page that is gone (404, 410, a page that says it was not found) or a site that does not exist refuses the item. So does a link that leads on to a site that is not allowed.
- A page that answers 401, 403, 429 or a server error, times out, is closed to robots or is a PDF over the limit is accepted but marked as not read.
- Each stored evidence item gets `opened`: the date when code read the page, else `""`. The text of the page is used for the number check below and thrown away.
- When nothing answers at all, the links are treated as unchecked and not as dead. The number of links read, not read and gone is in the run line in `runs.jsonl`.

**Wording.** `why` is at most 60 words and summaries at most 90. Every string the model writes (`why`, summaries, the interview summary, a proposed promise's `title` and `where`, evidence titles, the `model` name) is screened for the words in `config/ai.yml: banned_words`, after folding case, look-alike characters and invisible characters. With that list empty or unreadable, Apply and `validate.py --strict` refuse to run.

**Numbers.**
- In a summary, a number must be (a) a count derivable from the item: the basis counts, the number of records per checker, rating label, rating, status, tracker or year, or a sum of those; (b) a year that appears in the records' dates (not a day or month number); or (c) a figure written in a record's text or title. Spelled-out numbers from "two" upward are checked too; ordinals are not numbers. A quotation of at least three words that is word for word in the records is skipped.
- In a `why`, every number and date must appear in the statement, the matched fact-checks' text, or the code's comparison (claimed, published, tolerance, their difference, the period); for a promise, in its quote or title, its target, the stored figures, or the days it was made and fell due; or, for either, on a cited page that code read. The refusal names the number it could not find.
- Form does not matter, value does. 208,820, 208 820 and 208820 are one number, as are 4% and "4 per cent", 1.5 million and 1,500,000, £130,691 million and 130,691 in a table in millions, and "5 July 2024" and 2024-07-05. "Fell by 0.3%" matches −0.3%, but "rose by 0.3%" does not. A rounded or worked-out figure is a different number: write the one that is on the page. Spelled-out numbers count too.
- The title of a proposed promise and its `deadline_note` may only use numbers that are in the quote, the accepted deadline or the document's date.
- An interview summary's numbers must be counts of what is actually published, the interview's date, or figures in a published statement. One that fails is dropped and the findings are kept.

**Freshness.** An inbox item must carry the `digest` of the work it was written from (interviews: the work file's top-level `digest`; summaries and promises: the item's). A stale item is dropped.

**Stamps.** Every accepted item is stamped `model`, `run` (date) and `reviewed: false`. A promise status from the AI is stored in an `ai` block beside the promise; it never overwrites a tracker's rating, and only promises in the ledger's own register are assessed.

**Proposed promises (`new`).**
- `source_made` must be the address of a document in `config/documents.yml`.
- The quote (12 to 400 characters) is verified in code against the document's own text, which Apply fetches from that address when it runs (robots.txt applies; HTML or PDF). Quotation marks and dashes are normalised, and spaces are ignored, because text taken off a PDF page often has one inside a word; every letter, figure and mark must be there, in order. Some PDFs keep their space under a number that the file does not explain; the reader recognises it by the words around it (`own_spaces` in `reading.py`), or whole paragraphs would be one long word that nothing can be found in. Without an ellipsis the whole quote must appear in one piece. With ellipses every fragment must be at least five words, the fragments must appear in document order, and from the first fragment's start to the last one's end may be at most 1,500 characters.
- A `candidate` must be in the current `documents.json`, and its id must be the one its words give. The quote is then checked against the document like any other.
- If the document cannot be read on that run the proposal is refused ("document could not be read on this run") and can be made again.
- Only the quote, a fingerprint of the document text and the date checked are stored (`added_by.quote_checked` is always true). The document itself is cached only under `pipeline/cache/`, which git ignores.
- `title` is at most 60 characters. At most `limits.new_promises` are accepted per run.
- The same words are taken once for each government, state or nation. Proposed from two of its documents, the first stands and the second is refused as already held.
- `deadline` is kept only when the quote itself gives it: its year is written there ("by 2028"), or a period that code can count from the document's date ("within five years", "in the first 100 days", which for a document from before taking office runs from the first day in office). Otherwise the deadline is dropped, the promise is kept, and the run notes why.
- For a document of which only the month or the year is known, `made_on` is the first day of it and `date_note` says so.

**Robustness.** Any value of the wrong type refuses that item, not the run. An inbox file that cannot be processed at all is moved to `ledger/ai/inbox/malformed/`, the rest is applied, and the step exits 1.

`ledger/ai/rejected.jsonl` keeps, for each refusal (and for each deadline that was dropped), the reason, the item's id or index, and at most 80 characters of the refused text (none when it was refused for a banned word).

## After Apply

- `pipeline/build.py` recomputes the digest of every stored summary and promise assessment with the functions in `ai_queue.py` and leaves out any that no longer match (the build notes say how many); `ai_queue.py` lists them again.
- `pipeline/build.py` rebuilds each interview match's text, rating, label and link from the current ledger claim. If a stored finding no longer agrees with what it rested on, the statement is published as `no-evidence` with the note "evidence changed since this was assessed", and `ai_queue.py` queues the interview again with the candidates' ratings brought up to date.
- `pipeline/validate.py --strict` re-checks the ledger's AI-written files (`ledger/interviews/*.json`, `ledger/ai/summaries.json`, `ledger/ai/promise_assessments.json`, and promises added with `via: "ai-pass"`) with the same rules object: allowed evidence links, their `opened` dates, banned words in every model-written string, the scales, and the direction rule. It makes no request.
- `pipeline/ai_queue.py` asks for a promise again when time alone may have changed the answer: when its deadline passes (which changes its digest, so the old assessment is no longer published), and when a status of `in-progress`, `stalled` or `not-rated` is more than `reassess_after_days` old (its digest is the same, so the assessment stays published until a new one replaces it). For a promise measured by an official series whose deadline is still ahead, a new figure does not unpublish the assessment, whose own figure is dated: the promise is asked for again after `reassess_figures_after_days`.

## Other details

- Only `licence: open` entries are prepared, from either list (`config/interviews.yml`, and `ledger/ai/sessions.json` for the sessions code finds). Anything else waits ("needs a transcript under an open licence") and nothing from it is stored, because the repository is public. Video captions are not fetched.
- An interview whose every listed statement is refused is not published and stays queued.
- New promises proposed by the agent are stored with `via: "ai-pass"`.
- `series[].at_date` in a work file is the last complete period before the interview.
- Queue entries in `config/interviews.yml` also accept `country`, `labels`, `sole_speaker` and `format: html`.
- A promise's digest covers its quote, its tracker link, the target, the figure at the baseline and the figure for the deadline. Before the deadline it also covers the latest figure, so each new figure reopens the assessment; after it, later figures do not. Once the deadline has passed the digest covers that too, whether or not there are figures.
- Limits are in `config/ai.yml`. The environment variable `PL_AI_LIMITS` raises them for one run, for example `PL_AI_LIMITS="new_promises=500,promises=400,candidates=3000"`. It cannot lower one. The dry run, Apply, the queue and `documents.py` all read it, so set it for each of them.
- An entry in `config/documents.yml` names a national government (`gov`), or a `level` (`state`, `devolved` or `local`), an `area` and an `office`. `journal: true` marks a legislature's journal that prints a governor's address among other business: only the address is read, and nothing at all when it cannot be told apart. `date` may be a month or a year when no more is known.
- To try one document without writing anything: `python pipeline/documents.py --only "Texas"`.

## Where accepted items go

- `ledger/interviews/<id>.json` (the shape in `DATA.md`).
- `ledger/ai/summaries.json`.
- `ledger/ai/promise_assessments.json` (`{"p_…": {"status", "why", "evidence", "model", "run", "reviewed", "digest"}}`) and, for accepted `new` promises, `ledger/promises.jsonl` via the register (tracker name "Promise ledger register").
- `ledger/ai/runs.jsonl`: one line per run with counts accepted and rejected.
