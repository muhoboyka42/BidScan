# BidScan

BidScan is a construction-estimate checker. Upload one or two estimates
(`.xlsx`, `.csv` or a photo) and get a report with proven arithmetic errors,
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
`https://api.ark-labs.cloud/api/v1`, model **arklabsai/Qwen3.6-35B-A3B**
(multimodal: reads both tables and photos). Fallback models are listed in `.env`.

The key from https://shop.ark-labs.cloud/dashboard is stored in `.env` and is
excluded from Git. The old Groq key returned `401 Invalid API Key`, so it was
replaced with a working ARK key. To switch providers, only change
`AI_BASE_URL`, `AI_API_KEY` and the model lists in `.env`.

## How it works (why the figures are trustworthy)

1. **AI is a translator only.** The model turns messy rows (including photos)
   into strict JSON with work tags. It is explicitly forbidden from calculating
   money or making accusations. It is also told to preserve empty cells and to
   identify columns by header meaning, not by fixed position.
2. **Python is the only source of figures.** `engine.py` checks line arithmetic,
   totals, geometry corridors, material rates, package duplicates, and
   missing fields.
3. **Different table layouts can be compared.** Lines are grouped by work
   meaning and compatible unit, then matched greedily across estimates. A
   turnkey package can therefore be compared with a table split into separate
   works. Blank or shifted columns do not shift the values.
4. **Four states are shown separately:**
   - *Proven errors* (red) — arithmetic, broken totals, geometric impossibility;
   - *Estimate differences* (blue) — price, quantity or grouped-total changes,
     with the cause not assumed;
   - *Needs clarification* (yellow) — duplicates, unusual consumption,
     coefficients, incompatible units, renamed lines;
   - *Missing data* (also yellow) — empty price, quantity, amount, unit or name
     cells are reported explicitly instead of being silently skipped.
5. **Confidence Score is explained:** parser type, exact/recovered dimensions,
   API notices and incomplete lines all affect it.
6. **Forgot to enter dimensions?** BidScan extracts floor area, ceiling height,
   rooms, bathrooms, perimeter and wall area from the estimates. If nothing is
   found, it infers the floor area from floor-work quantities, assumes a 2.7 m
   ceiling height with an explicit warning, and still checks arithmetic and
   comparison.

## History

Every analysis is saved locally in `history.db` under the **User ID** shown in
the left panel. The same ID can be entered later to load all reports. A report
stores the form values, recovered parameters and their evidence, full parsed
estimates (including raw table rows), the report and notices, plus the original
uploaded files. Open a saved report to inspect the full comparison context,
download the original files or export the entire JSON. The User ID is an
identifier, not authentication; do not use a secret as the ID.

## Why bathrooms matter

The number of bathrooms determines realistic quantities of tile, pipework and
sanitaryware. Without it the engine cannot tell a real volume from an inflated
one. Floor area and ceiling height are needed for wall and floor corridors.

## Benchmark

```powershell
.\.venv\Scripts\python.exe benchmark.py
```

The script breaks a clean estimate with typical defects and computes
Precision / Recall / F1. It also checks detection of a missing price and a
different table layout in a second estimate.

## MVP limitations

- PDF and "acts of completed work" are not supported — only two estimates.
- There is no invented market-price database: overpayment is never "proven"
  from prices alone, only differences and arithmetic facts are shown.
- Material rates are broad guidelines, so they always stay in "needs clarification".
- History is local to this installation; it is not synced to a server account.
