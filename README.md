# Promise ledger

What UK and US politicians promised and claimed since 2016, set against what the record shows:
published fact-checks, official statistics, and the documents the promises were made in.

**Live page:** https://wownicko123.github.io/promise-ledger/

The page is static. Everything in `docs/` is served by GitHub Pages; scheduled GitHub Actions jobs
rebuild the data files in `docs/data/` from a permanent record kept in `ledger/`.
`docs/*.html` load their stylesheets and scripts with a `?v=` tag; change the tag when you change those
files so browsers fetch the new ones.

## Three rules the whole thing is built on

1. **Nothing without a source.** Every promise, claim and rating links to where it came from. A record with no
   source link cannot be published: `pipeline/validate.py` stops the run.
2. **Ratings belong to whoever gave them.** A fact-check's rating is the fact-checker's, shown in their own words
   beside a common scale. Where an AI model made the assessment, the record says "AI-assessed, not reviewed",
   names the model, and links the evidence. The site never calls anyone a liar and never scores voice, face or body language.
3. **The same rules for every party and both countries.**

## What is on the site

| Page | What it shows |
| --- | --- |
| **Ledger** (`index.html`) | Promises government by government and over time, each coloured by how it turned out; promises set against the official figures; fact-checked claims over time, by fact-checker and by topic; who gets checked most; a map; a searchable table of every record. A player draws every dated chart through time. |
| **Places** (`places.html`) | The United States by state and county, the United Kingdom by nation, region and constituency: who represents each place and what is on their record. |
| **People** (`people.html`) | A directory of more than 22,000 office-holders since 2016 and a profile for each: roles, fact-checked claims, promises, an AI summary, public reaction. |
| **Interviews** (`interviews.html`) | An interview checked statement by statement against published fact-checks and official figures, and a tool that matches any pasted transcript against the stored fact-checks in your browser. |

## Where the data comes from

| Data | Source | Terms |
| --- | --- | --- |
| Members of Congress, presidents, vice presidents | [unitedstates/congress-legislators](https://github.com/unitedstates/congress-legislators) | Public domain (CC0) |
| US state legislators, governors, big-city mayors | [openstates/people](https://github.com/openstates/people) | Public domain (CC0) |
| US Cabinet members; governors the source above lacks | Kept by hand in `pipeline/config/cabinet.yml` and `governors.yml`: chiefly Wikipedia's pages on each Cabinet and FiveThirtyEight's [table of Cabinet turnover](https://raw.githubusercontent.com/fivethirtyeight/data/master/cabinet-turnover/cabinet-turnover.csv), checked against senate.gov and whitehouse.gov. Every row carries the address it was read on. | Facts only: names, offices and dates |
| MPs, peers, MSPs, Senedd members, MLAs, ministers | [mySociety parlparse](https://github.com/mysociety/parlparse) | See the repository |
| UK constituencies (2024 boundaries) | [mySociety 2025-constituencies](https://github.com/mysociety/2025-constituencies) | See the repository |
| Map shapes | US counties and states from [us-atlas](https://github.com/topojson/us-atlas) (US Census Bureau); UK constituency hex layout from Open Innovations | See `docs/topojson/README.md` |
| County presidential results 2016 to 2024 | [tonmcg/US_County_Level_Election_Results_08-24](https://github.com/tonmcg/US_County_Level_Election_Results_08-24) | See the repository |
| Fact-checks | ClaimReview records that fact-checkers publish for reuse: the [Data Commons feed](https://datacommons.org/factcheck/download) and, with a key, Google's Fact Check Tools API | Feed compilation CC BY; each record is its publisher's |
| Official statistics | ONS, Bank of England, GOV.UK; BLS, BEA, US Treasury and other publishing agencies (see `pipeline/config/series.yml`) | Open Government Licence (UK); public domain (US federal) |
| Promises | The documents they were made in: manifestos, platforms, official speeches (see `pipeline/config/promises.yml` and `documents.yml`) | Quoted briefly, linked |
| Public reaction | Totals of post tone from Bluesky's public search, for people and for the two days around an interview; optional YouTube comments; Wikipedia pageviews | Counts only: no post text or usernames are stored |

**Corrections to the official record.** When something said in the House of Commons was inaccurate, the member corrects it and
Hansard prints both versions. The ledger reads that list from Parliament's Hansard data service and ties each correction to the
member by their Parliament id. It is an official record, not a rating, and covers the Commons only. Until 2024 it was for
ministers' corrections, so it cannot be used to compare people or parties. Contains Parliamentary information licensed under the
[Open Parliament Licence v3.0](https://www.parliament.uk/Site-Information/Copyright).

**What is deliberately not used.** PolitiFact's terms say that creating a database from its content is prohibited, and
Full Fact's content is all rights reserved. So neither their fact-check records (which do appear in the ClaimReview
feed) nor their promise trackers are stored: the site links to them instead. If either gives written permission,
`pipeline/config/checkers.yml` says how to switch its records on. FRED's terms forbid storing its data, so US figures
come from the agencies that publish them.

**Whose fact-checks are kept.** Only those of people the linker can tie to an office-holder in the roster, and of the
parties, governments and listed public figures in `pipeline/config/claimants.yml`. Fact-checks of viral posts, social
media accounts and private people are left out before they reach the ledger (`pipeline/scope.py`), and so are people who
only share a name with a state legislator or with a politician in the other country.

## How it keeps itself up to date

```
sources ──► scheduled fetchers ──► ledger/ ──► AI pass ──► checks ──► docs/data ──► the site
            (GitHub Actions)       (git)       (Claude)    (validate.py)
```

| Job | When | What it does |
| --- | --- | --- |
| `.github/workflows/prepare.yml` | Daily, 01:47 UTC, and when a document or interview is added to its list | Looks for new sessions, reads the official documents and transcripts on the lists, finds sentences that may be commitments, splits transcripts into numbered statements with candidate evidence. Judges nothing. |
| `.github/workflows/refresh.yml` | Daily, 03:17 UTC | Fetches fact-checks, statistics, corrections and reaction; updates the promise register; queues work for the AI pass; rebuilds and publishes. |
| `.github/workflows/rosters.yml` | Mondays, 04:41 UTC | Rebuilds who holds which office and the places they represent. |
| Scheduled Claude session | Daily, after the refresh | Reads the work files, checks interview statements and promises against evidence, writes summaries. Follows `AGENT.md`. Commits only its findings, to `ledger/ai/inbox/`. |
| `.github/workflows/publish.yml` | When the ledger changes | Checks every finding the AI pass left in its inbox (`pipeline/ai_apply.py`), refuses any that breaks a rule, then rebuilds and publishes. |

All four workflows can also be started by hand from the Actions tab.

Each source is fetched on its own. If one fails, the others carry on, the failed one keeps the data it had, and the
table at the foot of the Ledger page says which source failed and when it last worked (from `docs/data/status.json`, copied into `meta.json`). The run in the Actions tab also turns red.
A fetch that returns far fewer records than last time is treated as a broken source and ignored. A build that would
drop more than a tenth of the promises or claims refuses to publish.

### The ledger

`ledger/` is the permanent record, one JSON record per line so git shows exactly what changed:

- `claims/<year>.jsonl`: fact-checked claims. `claim_history.jsonl`: every change of rating.
- `promises.jsonl` and `promise_history.jsonl`: promises and every change of status.
- `people/`, `places/`: rosters and geography.
- `series/`: official statistics. `pairs.json`: promises set against a series.
- `interviews/`, `transcripts/`: checked interviews.
- `corrections/`: corrections MPs asked to have printed in Hansard.
- `ai/`: what the AI pass was asked (`work/`), what it wrote and was accepted (`summaries.json`, `promise_assessments.json`), what was refused and why (`rejected.jsonl`), and a log of runs.
- `reaction.json`: tone totals.

Records are kept for good: if a source stops listing something it stays, with the date it was last seen. The one exception is a
record that should never have been stored (a translation of a fact-check already held, a claimant who is not a politician):
it is taken out, and git keeps the history.

### The AI pass

Code does everything mechanical: reading the documents and picking out the sentences that commit their maker to something
(`pipeline/documents.py`), splitting transcripts and refusing any in which it is not certain who is speaking (`pipeline/interviews.py`),
finding candidate fact-checks, looking up official figures, all arithmetic, all validation. A scheduled Claude session does the reading and judging and writes its findings to an
inbox, which is all it commits. GitHub Actions then runs `pipeline/ai_apply.py` on every item (evidence present and
on an official or fact-checker domain, no finding that goes against a matched fact-check or a figure, figures compared
in code, every cited page opened, every number in a reason found on a cited page or in the stored figures, a proposed
promise's quote found word for word in the fetched document, no accusation words, lengths, labels) and refuses anything that fails. `validate.py` repeats the checks on what is stored.
The contract is in `pipeline/AI.md` and the agent's instructions are in `AGENT.md`.

## Things you can do

- **Check an interview.** Add an entry to `pipeline/config/interviews.yml` (the file explains how). The transcript
  must be under an open licence, such as an official government transcript: broadcast interviews wait until there is
  somewhere private to keep their transcripts.
- **Add a promise by hand.** Add it to `pipeline/config/promises.yml` with the exact quote and a link to where it was made.
- **Add a document for the AI pass to read** (a manifesto, a King's Speech, a State of the State address). Add it to `pipeline/config/documents.yml`: the next run reads it,
  and the table at the foot of the Ledger page says whether it could be read and whether its date is on the page.
- **Keep a found session off the site.** `pipeline/discover.py` finds Prime Minister's Questions and presidential news conferences by itself, at most one a week for each country.
  To stop one, take it out of `sessions` in `ledger/ai/sessions.json` and put its address under `passed_over`; the next run removes what was prepared. If it is already published, delete `ledger/interviews/<id>.json` too.
- **Fix a wrong link between a name and a person.** Add the name to `pipeline/config/aliases.yml` with the right id, or with no id to stop it being linked at all. For one single record, use `claim_links.yml`.
- **Record a change in the US Cabinet**: edit `pipeline/config/cabinet.yml` (the file explains how), then run the "Weekly rosters" workflow. No downloaded roster lists the Cabinet, so nothing else will notice the change.
- **Keep fact-checks of a public figure who has held no office since 2016** (a candidate): add the name to `pipeline/config/claimants.yml`.
- **Map a fact-checker's label** that shows as "No rating given": add it to `pipeline/config/labels.yml`.
- **When a Parliament is dissolved**, fill in the date in `pipeline/config/parliaments.yml` and add the new one: promises with no date fall due then. When a government changes, add it to `governments.yml`.
- **Raise the AI pass's daily limits**: `pipeline/config/ai.yml`, or for a while the repository variable `PL_AI_LIMITS` (for example `promises=40`).
- **Mark an AI finding as reviewed**: edit the record in `ledger/` and commit; the history stays in git.
- **Withdraw a wrong record**: add its id to `pipeline/config/withdrawn.yml` with the reason. The ledger keeps it; the site drops it.

## Optional keys

None is needed. Each unlocks more. Add them in the repository under Settings, Secrets and variables, Actions.

| Secret | What it unlocks |
| --- | --- |
| `PL_CONTACT` | A name and email sent in the user agent, so a site can reach you instead of blocking the fetcher. |
| `GOOGLE_FACTCHECK_KEY` | Google's Fact Check Tools API: wider and fresher fact-check coverage than the open feed. |
| `BLS_API_KEY`, `BEA_API_KEY`, `EIA_API_KEY` | Higher limits and more series from the US statistical agencies. |
| `BLUESKY_HANDLE`, `BLUESKY_APP_PASSWORD` | Deeper Bluesky search for the reaction charts. |
| `YOUTUBE_API_KEY` | Comment tone for interviews on YouTube (also needs the variable `YOUTUBE_DERIVED_METRICS_ACCEPTED` set to `yes` once YouTube has approved that use). |

## Running it yourself

```bash
pip install -r pipeline/requirements.txt
python pipeline/build.py                 # ledger -> docs/data
python pipeline/validate.py --strict     # the publishing gate
python -m http.server --directory docs 8000
python -m pytest tests -q                # the tests
python tests/make_preview.py             # an invented data set for trying the pages (never published)
```

## Limits

- Fact-checkers and trackers choose what to look at. Counts reflect attention as well as conduct, and people cannot be ranked by them.
- Different fact-checkers use different scales. They are mapped to a common one in `pipeline/config/labels.yml`: five steps from true to false, and two places for findings that are not a point between them, "Misleading or missing context" and "Unsupported or disputed", which are never counted as false. A label that does not fit is shown as "No rating given" with the fact-checker's own wording.
- A name is linked to a person only when the roster leaves no doubt who is meant, so some records are not attached to a profile. A House member who shares a full name with a legislator in another state is not linked by name alone; a sitting senator is.
- A fact-check of a state legislator is stored only once it has been tied to them by hand in `claim_links.yml`, because so many share names with other people. Some state-level fact-checks are therefore missing.
- The linker cannot see a candidate or commentator who is not in the roster and shares a full name with someone who is. If one turns up on the wrong page, give the name no id in `aliases.yml` and it is never linked again.
- The ledger's own assessments began on 24 December 2026. For the months before that, the time player shows each promise with the status it was first given: how it turned out, not how it stood then.
- AI assessments are written by a model from the evidence linked on each record. They are labelled, they can be wrong, and nobody has reviewed one unless it says so.
- A promise the AI pass finds in a document is published only after code has fetched that document and found the quote in it word for word. If the document cannot be read on a run, the promise waits.
- Only interviews whose transcript is under an open licence (official government transcripts, for example) are checked, because the transcript has to be kept in this public repository to be checked.
- Official figures are revised, and definitions differ (CPI is not CPIH; England is not the UK; a fiscal year is not a calendar year). The caveats are shown with each series.
- Only some promises can be set against a number: 10 are joined to an official series so far. The rest are judged from documents, or wait for a series that can be downloaded automatically.
- County office-holders and UK councillors are not covered: no open, maintained data set exists. County pages show who represents the county in Congress and the state legislature.
- Tone of social media posts is reaction, drawn from small and unrepresentative samples. It plays no part in any rating.
- Coverage starts on 1 January 2016 and depends on what each source has published.
