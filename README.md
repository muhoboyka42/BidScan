# BidScan

BidScan is a construction-estimate checker. Upload one or two estimates
(`.xlsx`, `.csv` or a photo) and get a report with arithmetic errors,
differences between estimates, missing data, and ready-to-send messages to the
contractor. The interface is entirely in English.

## Run

```powershell
cd C:\projects\hakaton
.\.venv\Scripts\python.exe app.py
```

Or double-click `start_site.bat`, then open http://127.0.0.1:5000 and press
**Try the demo**. The demo loads two synthetic estimates from `samples/`.
Room dimensions are left empty on purpose: the demo estimates contain them,
so BidScan recovers the object data from the files themselves.

## Connected AI model

BidScan uses the OpenAI-compatible **ARK Cloud** gateway:
`https://api.ark-labs.cloud/api/v1`. The model is discovered from the key at
runtime and ranked so that **Claude 4.6 is selected automatically if the key
ever exposes it**; today the best available multimodal model is
`arklabsai/Qwen3.6-35B-A3B`. Other working models (`Qwen3.5-122B`,
`Qwen3.8-Flash-Next`) are tried in order if the first one fails. Photos are
read by a vision-capable model; tables can still be checked locally if AI is
unavailable.

The key from https://shop.ark-labs.cloud/dashboard is stored in `.env` and is
excluded from Git. The old Groq key returned `401 Invalid API Key`, so it was
replaced with a working ARK key. To switch providers, only change
`AI_BASE_URL`, `AI_API_KEY` and the model lists in `.env`.

## How it works

1. **AI is a translator only.** The model turns messy rows (including photos)
   into strict JSON with work tags. It is explicitly forbidden from calculating
   money, deriving missing prices or making accusations. For tables, every
   number it returns is reconciled against the original cells: if a model
   swaps row numbers, invents a price or adds a `Total` row as work, the local
   parser wins. Blank separator columns are mapped by header name; if a data
   row inserts an extra blank cell before Quantity, Price or Amount, the column
   map realigns from the original cells. Excel Amount formulas are evaluated
   deterministically even when the file has no cached result, so a visible
   Amount is never mistaken for a missing field.
2. **Python is the only source of figures.** `engine.py` checks line arithmetic,
   totals, geometry corridors, material rates, possible overlaps and missing
   fields. Every arithmetic finding carries the formula and the difference in
   its explanation and in the message draft you can copy and adapt. An incomplete line never
   becomes a total error.
3. **Different table layouts can be compared.** Lines are grouped by work
   meaning and compatible unit, then matched greedily across estimates. A
   turnkey package can therefore be compared with a table split into separate
   works. Blank or shifted columns do not shift the values. If two estimates
   share no recognisable work meaning, the comparison stops safely and a large
   notice says: "These are two completely different tables." The report also
   says that the estimates are incorrectly prepared or not suitable for
   comparison. The currency shown in the source (RUB, USD or EUR) is used
   in every figure and message; values are never converted, and mixed
   currencies stop the comparison.
4. **Four states are shown separately:**
   - *Calculation errors* (red) — arithmetic, broken totals, geometric impossibility;
   - *Estimate differences* (blue) — price, quantity or grouped-total changes,
     with the cause not assumed;
   - *Needs clarification* (yellow) — duplicates, unusual consumption,
     coefficients, incompatible units, renamed lines;
   - *Missing data* (also yellow) — empty price, quantity, amount, unit or name
     cells and absent columns are reported explicitly in the **Table
     deficiencies** section; these notices are never truncated. Blank cells
     that separate columns are layout, not deficiencies, and are never listed
     as problems.
5. **Every source row stays visible.** The report includes a **Full tables**
   section: each uploaded file is shown row by row, from the first line to the
   total, next to the recognised work, quantity, price and amount. Empty
   separator cells are kept as they appear in the file. Saved reports show the
   same full view.
6. **Forgot to enter dimensions?** BidScan extracts floor area, ceiling height,
   rooms, bathrooms, perimeter and wall area from the estimates. If nothing is
   found, it infers the floor area from floor-work quantities, assumes a 2.7 m
   ceiling height with an explicit warning, and still checks arithmetic and
   comparison.

## History

Every analysis is saved locally in `history.db` under the **User ID** shown in
the left panel. The same ID can be entered later to load all reports. A report
stores the form values, recovered parameters and their evidence, full parsed
estimates (including every source row), the report and notices, plus the
original uploaded files. Open a saved report to inspect the full comparison
context, download the original files or export the entire JSON. The User ID is
an identifier, not authentication; do not use a secret as the ID.

## Why bathrooms matter

The number of bathrooms determines realistic quantities of tile, pipework and
sanitaryware. Without it the engine cannot tell a real volume from an inflated
one. Floor area and ceiling height are needed for wall and floor corridors.

## Benchmark

```powershell
.\.venv\Scripts\python.exe benchmark.py
```

The script breaks a clean estimate with one typical defect at a time and checks
that the deterministic engine finds that defect. It also parses real
CSV strings to verify extra blank header columns, two completely different
table layouts, Cyrillic work names, an explicitly listed missing price,
suffix-bearing prices, recovery of object dimensions when the top form fields
are empty, a visible formula for every arithmetic finding, and that full source
rows are present with no blank-column deficiency notices.

## MVP limitations

- PDF and "acts of completed work" are not supported — only two estimates.
- There is no invented market-price database: an overpayment claim is never
  made from prices alone, only differences and arithmetic facts are shown.
- Material rates are broad guidelines, so they always stay in "needs clarification".
- History is local to this installation; it is not synced to a server account.
