# Map files in this folder

These two files are copied, unchanged, from other people's work by `pipeline/places.py`.
They are rewritten only when the source file changes.

| File | What it is | Source | Licence |
|---|---|---|---|
| `us-counties-10m.json` | TopoJSON of US counties, states and the national outline (objects `counties`, `states`, `nation`). County ids are five-digit FIPS codes, state ids two-digit FIPS codes. | `counties-10m.json` from the npm package [us-atlas](https://github.com/topojson/us-atlas) version 3.0.1, which redistributes the US Census Bureau's 2017 cartographic boundary files. | ISC, copyright 2013-2019 Michael Bostock. The Census Bureau shapes themselves are in the public domain. |
| `uk-constituencies.hexjson` | One hexagon for each of the 650 UK Parliament constituencies used since the July 2024 general election, keyed by GSS code, with `q` and `r` grid positions (layout `odd-r`). | `maps/uk-constituencies-2023.hexjson` from [odileeds/hexmaps](https://github.com/odileeds/hexmaps) by Open Innovations. The layout follows the 2023 design by Philip Brown and Alasdair Rae (Automatic Knowledge). | MIT, copyright 2017- Open Innovations. |

The county shapes are the 2017 set: Connecticut is drawn as its eight former counties, not the
planning regions used since 2022, and Alaska has the Valdez-Cordova Census Area, which was split in 2019.
