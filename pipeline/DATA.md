# Data contract

The pipeline writes the files below under `docs/data/`. The pages read only these files.
Anything marked *optional* may be missing or `null`; a page must cope and say plainly what is not there yet.
Dates are `YYYY-MM-DD` strings (or `""`), timestamps are ISO 8601 UTC, every URL is http(s).
One date may be less exact: a fact-check's `reviewed_on` is `YYYY-MM` when only the month it was published in is known (see `claims/`).
So may the dates taken from it: a claimant's `first` and `last`, a fact-checker's `from` and `to`, and `coverage.claims_from` and `claims_to`. A month sorts before its days.

Scales (see `pipeline/schema.py`, mirrored in `docs/js/common.js`):

- promise `status`: `kept`, `partly-kept`, `in-progress`, `stalled`, `broken`, `not-rated`
- claim `rating`: `true`, `mostly-true`, `mixed`, `misleading`, `unsupported`, `mostly-false`, `false`, `unrated`, always in this order
- AI `verdict`: `supported`, `mixed`, `contradicted`, `no-evidence`
- `country`: `US`, `UK`
- party group keys: `D R I` (US); `Con Lab LD SNP Grn Ref PC DUP SF SDLP APNI UUP XB` (UK); `Oth`

`status_label` and `rating_label` always carry the source's own wording and are shown beside the common scale.

Five of the ratings run from true to false. Two are findings that are not a point between the two: `misleading`, shown as "Misleading or missing context",
and `unsupported`, shown as "Unsupported or disputed" (no evidence, not shown to be so, doubtful, or in dispute). Neither is ever counted as false.
`unrated`, shown as "No rating given", means that no finding could be read from the fact-checker's label (`config/labels.yml` says which can).
A share "rated false or mostly false" is always `false` plus `mostly-false`, out of every fact-check that carries a finding: all but `unrated`.

## meta.json

```json
{
  "generated": "2026-12-24T06:17:00Z",
  "preview": false,
  "first_year": 2016,
  "counts": {"promises": 0, "claims": 0, "people": 0, "people_current": 0, "interviews": 0, "pairs": 0},
  "coverage": {"claims_from": "", "claims_to": "", "promises_updated_to": ""},
  "trackers": [{"name": "…", "country": "US", "url": "https://…", "gov": "us-trump-2", "n": 75, "updated": "2026-12-20", "statuses": {"kept": 1}}],
  "checkers": [{"name": "…", "site": "example.org", "country": "US", "n": 0, "from": "", "to": "", "ratings": {"false": 1}}],
  "governments": [{"key": "us-trump-1", "country": "US", "label": "Trump 2017 to 2021", "leader": "Donald Trump", "leader_id": "us:…", "party": "R", "start": "2017-01-20", "end": "2021-01-20", "note": ""}],
  "topics": ["Economy", "Health"],
  "sources": {"<source name>": {"ok": true, "ran": "…", "last_success": "…", "error": ""}}
}
```

`preview: true` means the data was invented for testing; every page then shows a banner saying so.
`governments[].end` is `""` for the one in office.

## promises.json

```json
{"promises": [{
  "id": "p_0123456789ab", "title": "…", "quote": "…", "made_by": "…", "person_id": "us:T000000", "party": "R",
  "gov": "us-trump-2", "government": "Trump 2025 to now", "country": "US", "area": "", "level": "national",
  "made_on": "", "source_made": "", "status": "stalled", "status_label": "Stalled", "tracker": "…", "url": "https://…",
  "updated_on": "2026-11-02", "topic": "Economy", "first_seen": "2026-12-24", "rated_by": "tracker", "tracker_url": "",
  "deadline": "", "deadline_note": "",
  "history": [{"date": "2025-01-27", "status": "in-progress", "status_label": "In the Works", "title": "…", "url": "https://…", "kind": "tracker-update"}],
  "summary": "…"
}]}
```

`person_id`, `summary`, `quote`, `made_on`, `source_made`, `topic` are optional. `history[].kind` is `first-seen`, `tracker-update`, `change` or `ai-assessment`.

Who gave the rating is always explicit:

- `rated_by: "tracker"`: `status` and `status_label` are a named tracker's (`tracker`, `url`).
- `rated_by: "ai"`: the promise comes from the ledger's own register (`tracker` is `Promise ledger register`, `url` is the document the promise was made in) and its `status` is an AI assessment. The record then carries
  `"ai": {"status": "broken", "why": "…", "evidence": [{"title": "…", "url": "https://…", "kind": "official", "opened": "2026-12-24"}], "model": "…", "run": "2026-12-24", "reviewed": false}`
  and pages must show the `AI-assessed, not reviewed` label, the reason and the evidence links wherever the status is shown in full.
- `rated_by: "none"`: in the register but not yet assessed; `status` is `not-rated`.

`tracker_url` (optional) is a plain link to an independent tracker's own page about the same promise.
`said_in` (optional) names the speech or document in words, for example "Conservative and Unionist Party manifesto 2019, page 10".
`deadline` (optional, a date or `""`) is the day the promise itself falls due. `deadline_note` says in words what that rests on, or what the promise hangs on when it gives no date, for example "end of the term".
A promise in the ledger's own register that gives no date gets one once its term is over: the last day of the presidential term (US, `config/governments.yml`) or the day the Parliament it was made for was dissolved (UK, `config/parliaments.yml`),
whoever led that party's government by then, or, if the Prime Minister who made it won the next election and stayed, the day the next one was. The rule is the same for every party. `deadline_note` is then "end of the term" or "end of the Parliament".
`date_note` (optional) is there when only the month or the year of the document is known. `made_on` is then the first day of it, and the note says so.
`area` is a US state postal code or a UK nation name when the promise is not national.
A promise by a governor, a devolved government or a mayor has `level` `state`, `devolved` or `local`, its `area`, `gov: ""`, and the office and name in `government` ("Governor of Texas, Greg Abbott").
Pages list it under its place and keep it out of the national governments' walls and charts.

`opened` on an evidence item, here and in the interview files, is the day code itself fetched the linked page, or `""` when it could not (closed to robots, blocked or down).
Items stored before 24 December 2026 have no such field. The text of a cited page is never stored.

## claims/index.json and claims/<year>.json

`claims/index.json` holds everything the charts need, so pages load a year file only for the table.

```json
{
  "years": [2016, 2017],
  "files": {"2016": {"n": 1200}},
  "by_month": [{"m": "2016-01", "country": "US", "rating": "false", "n": 12}],
  "by_checker_year": [{"checker": "…", "year": 2016, "rating": "false", "n": 3}],
  "by_topic_year": [{"topic": "Economy", "year": 2016, "country": "US", "rating": "false", "n": 3}],
  "by_area": [{"country": "US", "area": "TX", "rating": "false", "n": 3}],
  "speakers": [{"speaker": "…", "person_id": "us:…", "kind": "person", "country": "US", "party": "R", "n": 40, "ratings": {"false": 10}, "first": "2016-02-01", "last": "2026-12-01"}]
}
```

`by_month[].m` is the month the fact-check was published. Lists of counts by rating keep the order of the scale. `speakers` lists the 400 most-checked claimants; `kind` is `person` when linked to someone in the people files, else `other` (a party, a government, or an office-holder's name the linker could not tie to one person). Fact-checks of anyone else (viral posts, accounts, private people) are never stored: see `pipeline/scope.py`. `by_area` is filled where a claim could be tied to a US state or UK nation.

```json
{"year": 2016, "claims": [{
  "id": "c_0123456789ab", "text": "…", "speaker": "…", "person_id": null, "said_on": "", "context": "",
  "rating": "false", "rating_label": "Pants on Fire", "checker": "…", "checker_site": "example.org", "url": "https://…",
  "title": "…", "reviewed_on": "2016-03-01", "country": "US", "area": "", "topics": ["Economy"], "summary": "…"
}]}
```

`reviewed_on` is the date in the fact-checker's own metadata. Many reviews have none there. It is then read from the review's address, where the
fact-checker prints it: The Washington Post's addresses give the day (`/politics/2021/07/16/`), FactCheck.org's only the month (`/2021/10/`), and then
`reviewed_on` is `2021-10`. A day is never made up, and `validate.py` refuses a month that is not the one in the address. Where neither gives a date it is `""`.
A claim is filed under the year of `reviewed_on`, else of `said_on`. FactCheck.org's Spanish pages (`/es/`) translate its English checks and are not stored.

## people/index.json, people/<shard>.json, people/records/<safe-id>.json

`people/index.json` is the list used for search and counts:

```json
{"cols": ["id", "name", "country", "level", "body", "party", "area", "district", "current", "claims", "promises", "shard"],
 "rows": [["us:T000000", "…", "US", "national", "US Senate", "R", "TX", "", 1, 12, 0, "us-federal"]]}
```

Ids: `us:<bioguide>` (US federal), `us:cab-<name>` (US Cabinet members who have no other record), `usst:<openstates uuid>` (US state;
`usst:gov-<name>` for a governor the source lacks), `uk:<parlparse person number>` (UK).
Shards: `us-federal`, `us-cabinet`, `us-state-<ST>` (two-letter code), `uk-commons`, `uk-lords`, `uk-devolved`.
`level`: `national`, `state`, `devolved`, `local`. `body` examples: `President`, `Vice President`, `US Cabinet`, `US Senate`, `US House`, `Governor`,
`Texas Senate`, `Texas House`, `House of Commons`, `House of Lords`, `Scottish Parliament`, `Senedd`, `Northern Ireland Assembly`.
`area`: US state postal code, or UK nation (`England`, `Scotland`, `Wales`, `Northern Ireland`). `district`: e.g. `TX-21`, a state district label, or a constituency name.

Each shard is `{"shard": "us-federal", "people": [ … ]}` with full records:

```json
{"id": "us:T000000", "name": "…", "sort": "Surname, Given", "country": "US", "level": "national", "body": "US Senate",
 "party": "R", "party_name": "Republican", "area": "TX", "area_name": "Texas", "district": "", "current": true,
 "start": "2013-01-03", "end": "",
 "roles": [{"body": "US Senate", "party": "R", "area": "TX", "district": "", "start": "2013-01-03", "end": "", "title": ""}],
 "ids": {"bioguide": "…", "wikidata": "…"}, "links": [{"label": "Official site", "url": "https://…"}],
 "claims": {"n": 12, "ratings": {"false": 3}}, "promises": {"n": 0, "statuses": {}}}
```

`body`, `party`, `area`, `district` are the latest role's. `roles` lists every role held on or after 1 January 2016, oldest first; `title` is used for offices such as `Prime Minister`.
`US Cabinet` is the body of everyone who has headed an executive department or held another post with Cabinet rank since 2016. Its `level` is `national`, its `area` and `district` are always empty
(it is no seat, and it is on no map) and every such role has a `title`: `Secretary of State`, `Acting Secretary of Labor`. No downloaded roster lists these offices, so they are kept by hand in
`pipeline/config/cabinet.yml`, with the address each date was read on; those addresses are among the person's `links`. A Cabinet member who has also sat in Congress or been a governor or mayor has
one record, under the id and in the shard they already had, with the Cabinet role added to it. `party` is empty when no source read states one.
`also` (optional) points to another record that is probably the same person in an earlier or later office, because the sources keep federal and state office-holders apart:
`[{"id": "usst:…", "body": "Governor", "area": "FL", "area_name": "Florida", "start": "2019-01-08", "end": "", "current": true}]`. It is given only when the name, the state and the party agree,
the terms do not overlap, one follows the other within two years, and one of the two is a national office or a governorship. The records are never merged: father and son can share all of that.
`people/records/<safe-id>.json` exists only for people with at least one linked claim or promise (`safe-id` is the id with `:` replaced by `-`):

```json
{"id": "us:T000000", "claims": [ …claim records, newest first… ], "promises": ["p_…"]}
```

## places/us.json, places/us/<ST>.json, places/uk.json

```json
{"states": [{"code": "TX", "fips": "48", "name": "Texas",
  "governor": {"id": "usst:…", "name": "…", "party": "R"},
  "people": {"federal": 40, "state": 181, "by_party": {"R": 120, "D": 100}},
  "claims": {"n": 0, "ratings": {}}, "promises": {"n": 0, "statuses": {}}, "counties": 254}]}
```

`governor` is optional. `places/us/<ST>.json`:

```json
{"state": { …same object as above… },
 "people": {"cols": [ …same as people/index.json… ], "rows": [ … ]},
 "counties": [{"fips": "48453", "name": "Travis County", "cds": ["TX-10", "TX-21"], "sldu": ["14"], "sldl": ["46"],
               "pres": {"2016": {"D": 0, "R": 0, "total": 0}, "2020": {…}, "2024": {…}}}],
 "claims": [ …up to 50 newest claim records tied to the state… ],
 "promises": ["p_…"]}
```

`cds`, `sldu`, `sldl` (districts that overlap the county) and `pres` are optional per county.
County shapes come from `docs/topojson/us-counties-10m.json` (object `counties`, feature id = five-digit FIPS) and state shapes from the same file's `states` object.

```json
{"nations": [{"name": "Scotland", "people": {"commons": 57, "lords": 0, "devolved": 129, "by_party": {"SNP": 9}},
              "claims": {"n": 0, "ratings": {}}, "promises": {"n": 0, "statuses": {}}, "promise_ids": ["p_…"]}],
 "regions": [{"name": "London", "nation": "England", "constituencies": 75}],
 "constituencies": [{"gss": "E14001063", "name": "…", "nation": "England", "region": "London",
                     "mp": {"id": "uk:12345", "name": "…", "party": "Lab"}, "claims": 0}]}
```

`promise_ids` is there when promises are tied to the nation, in the order of `promises.json`. `mp` is optional (a seat can be vacant). The hex layout is `docs/topojson/uk-constituencies.hexjson` (keys are GSS codes; each hex has `q`, `r`).

## pairs.json (promise against the numbers)

```json
{"pairs": [{"id": "…", "country": "UK", "gov": "uk-sunak", "government": "…", "party": "Con", "title": "…", "quote": "…",
  "speaker": "…", "date_made": "2023-01-04", "source_url": "https://…",
  "target_value": 5.4, "target_unit": "%", "target_direction": "at_or_below", "deadline": "2023-12-31", "baseline_date": "2023-01-01",
  "series": {"source": "ONS", "id": "D7G7", "url": "https://…", "units": "%", "frequency": "monthly", "name": "…"},
  "points": [["2022-12", 10.5], ["2023-01", 10.1]],
  "note": "…", "caveats": "…", "tracker_url": ""}]}
```

`points` are `[period, value]` where period is `YYYY-MM-DD`, `YYYY-MM`, `YYYY-Qn` or `YYYY`. A pair whose series could not be downloaded is left out.
Optional extras: `said_in` (the speech or document in words), `deadline_note` (for example "end of the term" when there is no date), `target_label` (the measure in full),
and for promises such as "debt will be lower" `target_from: "baseline"` with `target_basis: [period, value]`: the target is then the series' own figure for the baseline date, filled in as `target_value` from the same download.
`id` is the promise's id in promises.json.
The page states the figures; it never writes a verdict.

## interviews/index.json and interviews/<id>.json

```json
{"interviews": [{"id": "iv_…", "title": "…", "date": "2026-11-30", "outlet": "…", "source_url": "https://…",
  "speakers": [{"name": "…", "person_id": "uk:…"}], "statements": 120, "checked": 14,
  "verdicts": {"supported": 5, "mixed": 2, "contradicted": 3, "no-evidence": 4}, "matched": 6, "model": "…", "generated": "…"}]}
```

```json
{"id": "iv_…", "title": "…", "date": "…", "outlet": "…", "source_url": "https://…", "licence": "open",
 "speakers": [{"name": "…", "person_id": "uk:…"}], "summary": "…", "model": "…", "generated": "…",
 "statements": [{"i": 0, "t": 12.5, "speaker": "…", "person_id": "uk:…", "text": "…", "checkworthy": true,
   "matches": [{"claim_id": "c_…", "sim": 0.87, "text": "…", "rating": "false", "rating_label": "…", "checker": "…", "url": "https://…", "reviewed_on": "…"}],
   "ai": {"verdict": "contradicted", "confidence": 0.7, "why": "…",
          "evidence": [{"title": "…", "url": "https://…", "kind": "fact-check"}],
          "model": "…", "run": "2026-12-24", "reviewed": false}}]}
```

`t` (seconds from the start) is optional. Statements that are not checkable claims have `checkworthy: false`, no `matches` and `ai: null`.
`licence` is `open` (an official transcript under an open licence: every statement is included) or `excerpts` (anything else: only the checked statements are included, and the page says the full text is at the source).
`evidence[].kind` is `fact-check`, `official-data`, `official` (a vote, a law, a government document) or `earlier-statement`. An `ai` block always carries its model name and `reviewed`.
An `official-data` item also carries the comparison the code made, so the page can show claimed against published:

```json
{"kind": "official-data", "title": "CPI annual rate (ONS)", "url": "https://…",
 "data": {"series": "uk-cpi-annual-rate", "claimed": 2.0, "published": 2.3, "unit": "%", "period": "2026-10", "tolerance": 0.1, "agrees": false}}
```
Statement text is the speaker's own words, at most 400 characters.

## search/index.json, search/<year>.json, search/<year>.bin (in-browser matcher)

Split by year so that old years never change (the repository stays small) and the browser can load only recent years.

```json
{"model": "Xenova/bge-small-en-v1.5", "revision": "…", "pooling": "cls", "dim": 384, "quant": "int8",
 "years": [{"year": 2026, "n": 2100}, {"year": 2025, "n": 2400}]}
```

```json
{"year": 2026, "rows": [["c_…", "claim text", "false", "Four Pinocchios", "The Washington Post Fact Checker", "https://…", "Speaker", "2026-01-01"]]}
```

`rows` columns: id, text, rating, rating_label, checker, url, speaker, reviewed_on. `search/<year>.bin` is `n × dim` signed bytes in the same
row order; each vector was L2-normalised and multiplied by 127 before rounding. Rows are only ever appended.
`model`, `revision` and `pooling` tell the browser exactly how the vectors were made, so it embeds pasted text the same way.
`years` is newest first. The page loads the three newest years by default and offers the rest.

## summaries.json (AI summaries)

Always present; the three sections are empty until the AI pass has written some.

```json
{"people": {"us:T000000": {"text": "…", "model": "…", "generated": "…", "basis": {"claims": 12, "promises": 0}}},
 "places": {"US-TX": {…}, "UK-Scotland": {…}}, "governments": {"us-trump-1": {…}}}
```

Shown with the "AI summary" label and the counts it was written from.

## series.json (official figures used to check statements)

Always present; `{"series": []}` until the first download.

```json
{"series": [{"key": "uk-cpi-annual-rate", "country": "UK", "geography": "United Kingdom", "name": "…", "topic": "Prices",
  "publisher": "ONS", "page_url": "https://…", "units": "%", "frequency": "monthly", "caveats": "…",
  "latest": ["2026-11", 2.6], "points": [["2016-01", 0.3]]}]}
```

`points` start in 2015 at the earliest. A series that failed to download keeps its last good copy and is listed in `status.json`.

## reaction.json (tone of public posts)

Always present; `{"people": {}, "interviews": {}}` until something has been collected.

```json
{"model": "…", "updated": "…", "min_sample": 30, "caveat": "…",
 "people": {"us:T000000": [{"source": "Bluesky", "query": "…", "n": 1234, "from": "2026-12-01", "to": "2026-12-23",
                           "days": [["2026-12-01", 40, 30, 55]]},
                          {"source": "Bluesky", "query": "…", "n": 12, "from": "…", "to": "…", "days": [], "too_few": true}]},
 "interviews": {"iv_…": [{"source": "Bluesky", "query": "…", "n": 380, "from": "2026-12-09", "to": "2026-12-10", "days": [["2026-12-09", 20, 80, 100], ["2026-12-10", 10, 70, 100]]},
                         {"source": "YouTube comments", "n": 300, "from": "…", "to": "…", "days": [["2026-12-01", 10, 5, 20]]}]},
 "attention": {"us:T000000": {"source": "Wikipedia pageviews", "article": "…", "days": [["2026-12-01", 51234]]}}}
```

Each `days` row is `[date, positive, neutral, negative]` counts. Only totals are stored: no post text, no usernames.
`n` is how many posts were read, not how many there were: a day is a sample of at most 200 for one name, one per author.
An interview's `Bluesky` entry holds the posts that mention its speaker (`query`) on the day of the interview and the day after, so not all of them are about the interview. `YouTube comments` are the comments under its video and carry no `query`.
A source with fewer than `min_sample` posts for a person keeps its total `n`, has `days` emptied and carries `too_few: true`: pages say "too few posts to chart".
`attention` (optional) is how often the person's Wikipedia article was read, as `[date, views]`: interest, not tone.
Reaction is shown on its own and never changes a rating or an AI verdict.

## corrections.json and corrections/<safe-id>.json (the House of Commons' own record of corrections)

When something said in the House of Commons was inaccurate, the member corrects it and Hansard prints the words as said and as corrected.
`pipeline/corrections.py` reads these from the Hansard API. They are an official record, not a rating, and cover the House of Commons only.
`corrections.json` is always present; until the first run its dates are `""`, its counts 0 and its lists empty.

```json
{"source": {"name": "Hansard, House of Commons", "url": "https://hansard.parliament.uk/", "licence": "Open Parliament Licence v3.0", "licence_url": "https://…"},
 "read_from": "2023-08-22", "read_to": "2026-12-24", "n": 0, "people": 0, "unread": 0,
 "years": [{"year": 2026, "n": 0, "complete": true}], "by_month": [{"m": "2026-12", "n": 0}],
 "newest": [{"id": "cor_0123456789ab", "date": "2026-12-01", "said_on": "2026-11-23", "member_name": "…", "member_id": 1234, "person_id": "uk:12345",
   "office": "Minister for …", "department": "…", "said": "…", "corrected": "…", "subject": "…", "url": "https://hansard.parliament.uk/…",
   "marks": {"said": [[12, 16]], "corrected": [[12, 16]]}}]}
```

`date` is the day the correction was printed, `said_on` the day of the original statement. `said` and `corrected` are the part of each text around the change, at most 400 characters; `…` marks a cut.
`marks` gives the words that differ, as `[start, end]` places in each text counted in characters (Python's, so take the text apart by code point). Empty when the texts have little in common.
`member_id` is the UK Parliament's id for the member, and the only thing a link rests on: `person_id` is `null` when no one in the roster carries it. `office`, `department`, `subject`, `said_on` may be `""`.
`read_from` to `read_to` is the latest unbroken run of days that has been read. A year is `complete` when every day of it (or, for the latest year, up to `read_to`) has been read: only then is its count comparable.
`unread` counts corrections that were printed but could not be read with confidence. They are not stored. `newest` holds the ten newest.

`corrections/<safe-id>.json` exists only for people who have any: `{"id": "uk:12345", "corrections": [ …the same records, newest first… ]}`. Their record in `people/<shard>.json` then also carries `"corrections": {"n": 3}`.

The ledger holds the same records, without `marks` and with `retrieved`, in `ledger/corrections/<year>.jsonl`, and in `ledger/corrections/state.json` the days already read.
Counts follow who held office, how much was said and the rules of the time (until 2024 the section was for ministers' corrections), so pages must not compare people or parties by them.

## status.json

The run report: `{"generated": "…", "sources": {"<name>": {"ok": true, "ran": "…", "last_success": "…", "error": "", …}}}`.
