# The AI pass: who does what

The live site's AI work is split so that every number, link and stored record is handled by code,
and only reading and judgement is handled by a model.

| Step | Where it runs | What it does |
| --- | --- | --- |
| Prepare | GitHub Actions (`pipeline/ai_queue.py`, `pipeline/interviews.py`) | Splits transcripts into statements, finds candidate fact-checks by embedding similarity, finds candidate official series for statements with a figure, gathers the records each summary must be written from, and works out what the stored figures say about each promise that named a number. Writes **work files**. |
| Judge | A scheduled Claude session, following `AGENT.md` | Reads the work files, checks evidence (with web search where needed), writes **inbox files**, runs the dry run `python pipeline/ai_apply.py --check`, and commits **only `ledger/ai/inbox/**`**. It edits nothing else. |
| Apply | GitHub Actions (`python pipeline/ai_apply.py`, in `publish.yml` and `refresh.yml`) | Validates every inbox item, fills in the published figures from the stored series, reads each cited document to confirm a proposed promise's quote, stamps the model name and date, and moves accepted items into the ledger. Anything that fails is noted in `ledger/ai/rejected.jsonl` with the reason and is not published. |
| Publish | GitHub Actions (`pipeline/build.py`, `pipeline/validate.py --strict`) | The build leaves out any AI text whose records have changed since it was written. The validator re-checks every AI-written string and link in the ledger with Apply's own rules, so a file edited by hand into something Apply would have refused cannot be published. |

Nothing the model writes reaches the site without passing Apply, then the build's freshness check, then `pipeline/validate.py --strict`.

The dry run (`--check`) applies exactly the same checks as Apply, prints one line per item (`[accepted]`, `[refused]` with the reason, or `[pending]`), writes nothing, deletes nothing, and exits 0 unless it crashed. The one check it may not be able to make is reading a document from the network: it then says the quote "will be checked when published".

## Work files (written by code, read by the agent)

`ledger/ai/work/index.json`

```json
{"generated": "…", "limits": {"interviews": 3, "summaries": 60, "promises": 15},
 "interviews": ["iv_…"], "summaries": 42, "promises": 15}
```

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
  "pair": {"target_value": 5.4, "target_unit": "%", "target_direction": "at_or_below", "deadline": "2023-12-31",
           "series": {"key": "…", "name": "…", "units": "%", "page_url": "https://…", "at_made": ["2023-01", 10.1], "at_deadline": ["2023-12", 4.0], "latest": ["2026-11", 2.6]}},
  "tracker_url": "https://…", "digest": "sha1…"}]}
```

`pair` is present only when the promise named a measurable target and the series is stored. It also carries
`"outcome": {"deadline_passed": true, "figure": ["2023-12", 4.0], "met": true}`: worked out in code from the stored series
(`figure` is the figure for the period the deadline falls in, or the latest one if that period is not published; `met` is null
before the deadline or when the target cannot be read against the series). `target_value` is the number promised; for a
promise of the form "lower than when we came in" it is the series' own figure on the baseline date.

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
`evidence` is for other sources the agent opened itself; each URL must be on an official or fact-checker domain listed in `config/evidence_domains.yml`.

`ledger/ai/inbox/summaries.json`

```json
{"model": "…", "items": [{"kind": "person", "id": "us:T000000", "digest": "sha1…", "text": "…"}]}
```

`ledger/ai/inbox/promises.json`

```json
{"model": "…", "items": [{"id": "p_…", "digest": "sha1…", "status": "broken", "why": "…",
  "evidence": [{"title": "…", "url": "https://…", "kind": "official"}]}],
 "new": [{"title": "…", "quote": "…", "made_by": "…", "made_on": "2024-06-13", "gov": "uk-labour-2024", "country": "UK",
          "source_made": "https://…", "topic": "Health", "where": "page 95"}]}
```

`new` proposes promises found in a document listed in `config/documents.yml`; `source_made` must be that document's URL and `quote` must be the document's own words.
Only `title`, `quote`, `source_made`, `topic` and `where` are used. Who made the promise, for which government and country, and when, are taken from `documents.yml`, never from the model.

## What Apply enforces

**Scales.** Verdicts and statuses are on the scales in `schema.py`.

**Evidence, and which way it points (interview statements).**
- A link the work file itself supplied is never evidence of the model's own. The interview being checked (`source_url`) may not be cited at all. A candidate fact-check cited as a link is treated exactly as if it were in `matches`.
- If any matched fact-check or any code comparison points the other way, only `mixed` or `no-evidence` is accepted, whatever else is cited. (A match rated true or mostly-true points to `supported`, one rated false or mostly-false to `contradicted`, as does a figure that agrees or disagrees; a match rated mixed points both ways.)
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

**Wording.** `why` is at most 60 words and summaries at most 90. Every string the model writes (`why`, summaries, the interview summary, a proposed promise's `title` and `where`, evidence titles, the `model` name) is screened for the words in `config/ai.yml: banned_words`, after folding case, look-alike characters and invisible characters. With that list empty or unreadable, Apply and `validate.py --strict` refuse to run.

**Numbers.**
- In a summary, a number must be (a) a count derivable from the item: the basis counts, the number of records per checker, rating label, rating, status, tracker or year, or a sum of those; (b) a year that appears in the records' dates (not a day or month number); or (c) a figure written in a record's text or title. Spelled-out numbers from "two" upward are checked too; ordinals are not numbers. A quotation of at least three words that is word for word in the records is skipped.
- In a `why`, every number must appear in the statement, the matched fact-checks' text, or the code's comparison (claimed, published, tolerance, their difference, the period); for a promise, in its quote or title, its target, the stored figures or the deadline year.
- An interview summary's numbers must be counts of what is actually published, the interview's date, or figures in a published statement. One that fails is dropped and the findings are kept.

**Freshness.** An inbox item must carry the `digest` of the work it was written from (interviews: the work file's top-level `digest`; summaries and promises: the item's). A stale item is dropped.

**Stamps.** Every accepted item is stamped `model`, `run` (date) and `reviewed: false`. A promise status from the AI is stored in an `ai` block beside the promise; it never overwrites a tracker's rating, and only promises in the ledger's own register are assessed.

**Proposed promises (`new`).**
- `source_made` must be the address of a document in `config/documents.yml`.
- The quote (12 to 400 characters) is verified in code against the document's own text, which Apply fetches from that address when it runs (robots.txt applies; HTML or PDF). Whitespace, quotation marks and dashes are normalised. Without an ellipsis the whole quote must appear in one piece. With ellipses every fragment must be at least five words, the fragments must appear in document order, and from the first fragment's start to the last one's end may be at most 1,500 characters.
- If the document cannot be read on that run the proposal is refused ("document could not be read on this run") and can be made again.
- Only the quote, a fingerprint of the document text and the date checked are stored (`added_by.quote_checked` is always true). The document itself is cached only under `pipeline/cache/`, which git ignores.
- `title` is at most 60 characters; at most `limits.new_promises` are accepted per run; a quote already in the ledger is refused.

**Robustness.** Any value of the wrong type refuses that item, not the run. An inbox file that cannot be processed at all is moved to `ledger/ai/inbox/malformed/`, the rest is applied, and the step exits 1.

`ledger/ai/rejected.jsonl` keeps, for each refusal, the reason, the item's id or index, and at most 80 characters of the refused text (none when it was refused for a banned word).

## After Apply

- `pipeline/build.py` recomputes the digest of every stored summary and promise assessment with the functions in `ai_queue.py` and leaves out any that no longer match (the build notes say how many); `ai_queue.py` lists them again.
- `pipeline/build.py` rebuilds each interview match's text, rating, label and link from the current ledger claim. If a stored finding no longer agrees with what it rested on, the statement is published as `no-evidence` with the note "evidence changed since this was assessed", and `ai_queue.py` queues the interview again with the candidates' ratings brought up to date.
- `pipeline/validate.py --strict` re-checks the ledger's AI-written files (`ledger/interviews/*.json`, `ledger/ai/summaries.json`, `ledger/ai/promise_assessments.json`, and promises added with `via: "ai-pass"`) with the same rules object: allowed evidence links, banned words in every model-written string, the scales, and the direction rule.

## Other details

- Only `licence: open` entries in `config/interviews.yml` are prepared. Anything else waits ("needs a transcript under an open licence") and nothing from it is stored, because the repository is public. Video captions are not fetched.
- An interview whose every listed statement is refused is not published and stays queued.
- New promises proposed by the agent are stored with `via: "ai-pass"`.
- `series[].at_date` in a work file is the last complete period before the interview.
- Queue entries in `config/interviews.yml` also accept `country`, `labels`, `sole_speaker` and `format: html`.
- A promise's digest covers its quote, its tracker link, the target, the figure at the baseline and the figure for the deadline. Before the deadline it also covers the latest figure, so each new figure reopens the assessment; after it, later figures do not.

## Where accepted items go

- `ledger/interviews/<id>.json` (the shape in `DATA.md`).
- `ledger/ai/summaries.json`.
- `ledger/ai/promise_assessments.json` (`{"p_…": {"status", "why", "evidence", "model", "run", "reviewed", "digest"}}`) and, for accepted `new` promises, `ledger/promises.jsonl` via the register (tracker name "Promise ledger register").
- `ledger/ai/runs.jsonl`: one line per run with counts accepted and rejected.
