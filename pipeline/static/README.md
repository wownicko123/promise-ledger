# Small source files kept with the pipeline

These three files change rarely and are awkward to fetch in a scheduled job, so a copy is kept here.
The weekly roster job copies them into its `sources/` folder before it runs.

| File | What it is | From | Licence |
| --- | --- | --- | --- |
| `parl_constituencies_2025_nogeom.csv` | The 650 UK Parliament constituencies used since July 2024: name, GSS code, nation, region. Exported without the boundary shapes. | [mySociety 2025-constituencies](https://github.com/mysociety/2025-constituencies) | See that repository (code MIT; the data builds on ONS and Ordnance Survey open data under the Open Government Licence) |
| `uk-constituencies-2023.hexjson` | One hexagon per 2024 constituency. | [odileeds/hexmaps](https://github.com/odileeds/hexmaps), Open Innovations | MIT |
| `constituencies.hexjson` | The same for the 2010 to 2024 constituencies. Used only to tell which nation an older seat was in. | [odileeds/hexmaps](https://github.com/odileeds/hexmaps), Open Innovations | MIT |

To refresh one, replace the file with a newer copy from its source and run `python pipeline/people.py --sources <folder>` and `python pipeline/places.py --sources <folder>` with the sources laid out as the weekly job lays them out (`.github/workflows/rosters.yml`).
