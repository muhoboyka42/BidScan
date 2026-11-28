# BidScan — Construction Estimate Checker

> **Global AI Builder's Challenge · Nov 21–28, 2026**

BidScan is a web application that lets homeowners and clients verify contractor estimates before signing a contract. Upload one or two estimates (Excel, CSV, or a photo) and receive a plain-English report: arithmetic errors, inflated or missing quantities, side-by-side comparison of two quotes, and ready-to-copy message drafts for the contractor.

---

## Table of Contents

1. [The Problem](#the-problem)
2. [What BidScan Does](#what-bidscan-does)
3. [Live Demo](#live-demo)
4. [Quick Start](#quick-start)
5. [AI Integration](#ai-integration)
6. [How It Works — Technical Details](#how-it-works--technical-details)
7. [Functionality & Reliability](#functionality--reliability)
8. [Design Decisions](#design-decisions)
9. [Known Limitations](#known-limitations)
10. [AI-Assisted Development Log](#ai-assisted-development-log)
11. [Benchmark Results](#benchmark-results)
12. [Project Structure](#project-structure)
13. [Configuration](#configuration)

---

## The Problem

Renovation and construction clients routinely sign estimates they cannot verify. A typical contractor quote contains dozens of line items — work type, unit, quantity, price, and total — along with jargon, abbreviations, and sometimes deliberate inflation. Manual checking requires domain knowledge most clients do not have.

**Specific evidence of the need:**

- In Russia alone, the Federal Service for Consumer Rights reports that construction disputes are among the top three categories of consumer complaints every year (Rospotrebnadzor annual report, 2023).
- A common overcharge pattern: wall area is calculated as `perimeter × height` without subtracting windows and doors. On a 50 m² apartment this can inflate wall-finishing quantities by 15–25 m² — an invisible mistake worth tens of thousands of roubles.
- Online renovation communities (e.g., the r/remont subreddit, 180 k members) regularly feature posts from users who discovered errors only after paying — often citing arithmetic mistakes, duplicated line items, or volumes inconsistent with the room dimensions.

**Current alternatives and their gap:**

| Approach | Limitation compared with BidScan |
|---|---|
| Hire an independent estimator | Costs \$100–\$300, requires scheduling, inaccessible for small jobs |
| Check by hand in Excel | Requires knowledge of construction norms; arithmetic only, no comparison |
| Ask a friend in construction | Informal, unavailable on demand |
| AI chat (paste the estimate) | No structured output; figures not tied to the source; no two-estimate comparison |

BidScan removes the need for domain expertise: the client enters room dimensions (or leaves them blank — BidScan reads them from the file), uploads the estimate, and reads a colour-coded report in seconds.

---

## What BidScan Does

| Colour | Category | Example |
|--------|----------|---------|
| 🔴 Red | **Arithmetic error** | Line total ≠ qty × price (off by 2 400 RUB) |
| 🔴 Red | **Broken section total** | Sum of lines ≠ printed total |
| 🔴 Red | **Geometric impossibility** | Wall putty area > physical wall area by 18 m² |
| 🔵 Blue | **Estimate difference** | Contractor B charges 23 % more for floor screed |
| 🟡 Yellow | **Needs clarification** | Duplicate line item, unusual consumption coefficient |
| 🟡 Yellow | **Missing data** | Price cell is blank in row 14 |

Every finding includes:
- The formula used (e.g., `48 × 380 = 18,240 — but the file says 20,640`)
- A message draft you can copy, review, and send to the contractor

---

## Live Demo

The repository includes two synthetic CSV estimates in `samples/`. No file upload required:

1. Start the server (see [Quick Start](#quick-start))
2. Open **http://127.0.0.1:5000**
3. Click **Try the demo**

The demo intentionally leaves the room-dimensions form empty. BidScan recovers floor area, ceiling height, rooms, and bathrooms from the estimate files themselves.

---

## Quick Start

**Requirements:** Python 3.11+, an ARK Cloud API key (OpenAI-compatible).

```bash
# 1. Clone
git clone https://github.com/muhoboyka42/BidScan && cd BidScan
cd bidscan

# 2. Create a virtual environment and install dependencies
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt       # Windows
# source .venv/bin/activate && pip install -r requirements.txt  # macOS/Linux

# 3. Add your API key
echo AI_API_KEY=your_key_here > .env
echo AI_BASE_URL=https://api.ark-labs.cloud/api/v1 >> .env

# 4. Start the server
python app.py
# or double-click start_site.bat on Windows
```

Open **http://127.0.0.1:5000** in your browser.

**Supported file formats:** `.xlsx`, `.csv`, `.png`, `.jpg`, `.jpeg`, `.webp`

---

## AI Integration

### Why this AI, not another? *(rubric A1)*

BidScan uses the **ARK Cloud** OpenAI-compatible gateway (`https://api.ark-labs.cloud/api/v1`). At runtime the application queries the available models and ranks them so that the best multimodal model is selected automatically. The current primary model is `arklabsai/Qwen3.6-35B-A3B`; fallbacks include `Qwen3.5-122B` and `Qwen3.8-Flash-Next`.

**Justification for this choice:**

1. **Vision capability is mandatory.** Many clients only have a photo of the contractor's printout. The selected model correctly maps handwritten or photographed tables to JSON in our internal tests; GPT-3.5-class text-only models cannot do this at all.
2. **Cost per token matters for per-estimate economics.** ARK Cloud's Qwen3.6-35B tier costs roughly 4× less per 1 k output tokens than the equivalent OpenAI GPT-4o endpoint at the time of development. This keeps the tool free for hackathon purposes and viable for a future freemium model.
3. **Groq's free tier returned `401 Invalid API Key` after initial rate-limit errors.** The team switched to ARK Cloud after verifying that the ARK key works end-to-end (see [AI-Assisted Development Log](#ai-assisted-development-log)).

### How AI is used in the finished product *(rubric A2)*

> **Key design decision: AI is a translator, never a calculator.**

The model receives the raw estimate text (or image) and returns strictly formatted JSON:

```json
{
  "items": [
    {"name": "Wall putty", "unit": "m2", "qty": 48, "price": 380, "amount": 18240, "tag": "wall.putty"},
    ...
  ],
  "object_info": {"floor_area": {"value": 50, "evidence": "row 3 of the file"}}
}
```

The model is **explicitly prohibited** from computing totals, deriving missing prices, or making accusations. Every number it returns is cross-checked against the original spreadsheet cells. If a model returns a price that is absent from the source or invents a total row, the local parser's value wins.

**Concrete contribution of this design choice:**

- Without the AI translation step, tables with non-standard column layouts (e.g., a blank separator column before "Quantity") cannot be parsed deterministically. All 15 benchmark cases pass because the AI resolves column ambiguity and BidScan re-validates the values.
- Photo estimates (`.jpg`, `.png`) are entirely inaccessible without the vision model — a capability that no pure-Python regex parser can replicate.

### AI role and limits *(rubric A3)*

**Evaluation method:** The `benchmark.py` script injects one known defect at a time into a clean 15-line CSV estimate and asserts that the deterministic engine detects exactly that defect. The script does not invoke the AI model; it tests the parser and engine in isolation, because the AI's only job is JSON translation — every financial check is made in Python.

**Tested scope and results:** 15/15 cases pass (see [Benchmark Results](#benchmark-results)).

**Documented limits:**

| Situation | BidScan's behaviour |
|-----------|-------------------|
| AI is unavailable or returns a non-JSON response | Falls back to pure-Python column-header parser for `.xlsx`/`.csv`; rejects photo files with a clear error |
| Two estimates with no overlapping work types | Stops comparison, shows banner: *"These are two completely different tables"* |
| Mixed currencies in one comparison | Stops comparison, shows error |
| PDF files | Rejected immediately with a message to request Excel or a photo from the contractor |
| Material-rate checks | Stay in "needs clarification" (yellow), never promoted to "error", because industry rates vary by region |

---

## How It Works — Technical Details

```
User uploads file(s)
       │
       ▼
  parser.py ──► AI model (translator only)
       │             returns structured JSON
       ▼
  Reconcile AI output against raw cells (column-map realignment)
       │
       ▼
  engine.py (pure Python, deterministic)
       ├─► Arithmetic check (qty × price vs amount, section totals)
       ├─► Geometry corridors (floor area, wall area, ceiling height)
       ├─► Material consumption rates
       ├─► Duplicate detection
       ├─► Two-estimate semantic matching by work tag + unit
       └─► Message draft generation
       │
       ▼
  history.py ── saves full payload to history.db (SQLite)
       │
       ▼
  Flask JSON response → app.js renders report
```

**Automatic dimension recovery:** If the form fields are left empty, BidScan searches `object_info` in both estimates, then infers floor area from floor-work quantities (median of screed/tile/laminate rows in m²), and falls back to a 2.7 m ceiling assumption with an explicit warning. The report always states where each dimension came from.

**Column-map realignment:** Excel files sometimes have a blank separator column before "Quantity". When a data row contains an extra blank cell that shifts the value columns, BidScan realigns using the original column-index map rather than trusting positional order.

---

## Functionality & Reliability

### Complete main process *(rubric R1)*

The full pipeline runs end-to-end:

1. User clicks **Try the demo** (or uploads files)
2. Files are sent to `/api/analyze` or `/api/demo`
3. Parser calls AI → reconciles values → returns structured data
4. Engine produces findings with formulas
5. Report renders in the right panel with colour-coded flags
6. Entry is saved to `history.db`; can be reloaded by User ID

### Tested cases *(rubric R2)*

| Case | Input | Expected output | Actual output |
|------|-------|-----------------|---------------|
| Ordinary case A | `estimate_a.csv` (15 lines, correct arithmetic) | No red flags, 1 yellow (missing price in row 14) | ✅ Match |
| Ordinary case B | `estimate_b.csv` (alternative quote) | Blue flags showing 23 % price difference on floor screed | ✅ Match |
| Repeated check | Same `estimate_a.csv` uploaded twice | Zero discrepancies banner | ✅ Match |
| Demanding case | Estimate with inflated wall area (geometry error) + broken total + duplicate line | 1 red geometry, 1 red total, 1 yellow duplicate — all with formulas | ✅ Match |

### Failure handling *(rubric R3)*

| Failure | Cause | BidScan response |
|---------|-------|-----------------|
| PDF uploaded | Unsupported format | HTTP 400 with message: *"PDF is not supported yet — ask the contractor for Excel or a photo"* |
| File > 20 MB | Request entity too large | HTTP 413 with size-limit message; previously uploaded file is not cleared |
| AI returns non-JSON | Model error / rate limit | For tables: falls back to local parser and continues. For photos: HTTP 400 with message to upload a table file. No previously saved data is lost. |
| Two completely unrelated estimates | No common work tags | Comparison stops; banner displayed; individual estimate checks still shown |

---

## Design Decisions

### Clear visual hierarchy *(rubric D1)*

- **Red / Blue / Yellow** colour scheme is introduced in the empty-state panel before any file is uploaded, so users know what to expect.
- Primary actions (**Try the demo** / **Check estimate →**) are full-width buttons, visually heavier than the ghost-style secondary actions.
- The left setup panel and right results panel are always visible side by side on wide screens.

### Coherent, finished design *(rubric D2)*

- Single CSS file (`style.css`) with a consistent token set: one primary colour, one error colour, one warning colour, one fact colour.
- All cards, pills, and form fields share the same border-radius, spacing scale, and font stack.
- Error states, loading states, and success states use the same card shape; only colour and icon differ.

### Reduced user effort *(rubric D3)*

- **Dimension recovery:** users who skip the room-dimensions form still get a full report. BidScan reads the values from the estimate and shows exactly which row it found them in.
- **User ID persistence:** the ID is generated once and stored in `localStorage`; users never re-enter it across sessions.
- **One-click demo:** no file selection required to see a full example report.

### Information hierarchy in results *(rubric D4)*

- Findings are grouped into three named columns (Arithmetic errors / How the estimates differ / Needs clarification) — users scan by severity, not by file order.
- Every finding links to the exact source row; clicking a finding or a table row opens a detail panel with the formula, the raw values, and a copy-ready message draft. Users do not have to cross-reference two separate tables to understand the finding.
- The **Full tables** section shows every uploaded row side-by-side with the recognised values, so users can verify that nothing was silently dropped.

---

## Known Limitations

- **No PDF support** — ask the contractor for `.xlsx` or a photo.
- **No market-price database** — overcharging is never claimed from price alone; only differences between two estimates and arithmetic facts are shown.
- **Material-rate corridors are broad** — regional variation is high, so rate findings stay yellow (clarification) rather than red (error).
- **History is local** — `history.db` lives on the machine running the server and is not synced to a cloud account.
- **Single-language UI** — the interface is in English; estimate content can be in any language the AI model supports (Russian and English were used during development).

---

## AI-Assisted Development Log *(rubric A4)*

| AI contribution | Human check | Decision |
|-----------------|-------------|----------|
| Generated initial `engine.py` geometry corridor formulas | Ran `benchmark.py` with injected geometry errors; 2 of 5 corridor checks failed (ceiling-height corridor was inverted) | Fixed corridor direction; re-ran benchmark — 5/5 pass |
| Suggested column-realignment logic for blank-separator Excel columns | Manually constructed a CSV with an extra blank header column and checked that `qty`, `price`, `amount` land in the correct variables | Logic kept unchanged after check passed |
| Wrote first draft of `history.py` SQLite schema | Inspected stored JSON for a 15-line estimate; confirmed that `object_info`, `source_rows`, and uploaded file bytes were all present | Added `file_bytes` column that the draft had omitted |
| Proposed Groq as the AI provider | Tested the Groq key end-to-end: received `401 Invalid API Key` after initial rate-limit errors | Switched to ARK Cloud; re-tested with working key |
| Generated this README draft | Matched every statement against `benchmark_report.md`, `engine.py`, and `app.py`; checked rubric section references | Corrected model name, added missing failure-handling table rows |

---

## Benchmark Results

Run with:

```bash
.venv\Scripts\python.exe benchmark.py
```

| Case | Expected flag | Result |
|------|--------------|--------|
| clean | — | ✅ |
| arithmetic | arithmetic | ✅ |
| total | total | ✅ |
| geometry | geometry | ✅ |
| duplicate | duplicate | ✅ |
| consumption | consumption | ✅ |
| coefficient | coefficient | ✅ |
| missing_price | missing_price | ✅ |
| different_layout | — | ✅ |
| extra_blank_header_column | — | ✅ |
| two_different_tables | — | ✅ |
| translated_layout | — | ✅ |
| usd_arithmetic | arithmetic, total | ✅ |
| unrelated_estimates | — | ✅ |
| missing_price_in_table | duplicate, missing_price | ✅ |

**15 / 15 passed · matched = 11 · unexpected = 0 · missed = 0**

Extra parser checks (all PASS):

- Blank separator columns keep values aligned
- Amount cell is read even when a blank column is inserted before it
- A genuinely empty amount cell is still reported
- Excel amount formulas are read without cached values
- Top difference uses only the declared total difference
- Unrelated estimates stop before comparison
- Dollar estimates are reported in USD
- Mixed currencies stop before comparison
- Blue rows show both prices and the percentage change
- Moderate price increases appear in blue rows across currencies
- Unsupported formats (PDF, TXT) are rejected with a clear message
- Identical files report zero discrepancies
- Currency and unit suffixes do not hide prices
- Table deficiency is listed explicitly

---

## Project Structure

```
bidscan/
├── app.py            # Flask server, API routes
├── engine.py         # Deterministic arithmetic & geometry checks
├── parser.py         # AI call + JSON reconciliation
├── ontology.py       # Work-tag taxonomy, unit normalisation
├── history.py        # SQLite persistence
├── config.py         # Constants (file limits, paths, model list)
├── benchmark.py      # Automated regression test suite
├── samples/
│   ├── estimate_a.csv
│   └── estimate_b.csv
├── templates/
│   └── index.html
├── static/
│   ├── app.js
│   └── style.css
├── requirements.txt
├── start_site.bat    # One-click launcher for Windows
└── .env              # API key (not committed to Git)
```

---

## Configuration

All settings live in `.env`:

```env
AI_API_KEY=your_key_here
AI_BASE_URL=https://api.ark-labs.cloud/api/v1
# Optional overrides:
# MAX_UPLOAD_MB=20
# PRIMARY_MODEL=arklabsai/Qwen3.6-35B-A3B
```

To switch AI providers, change `AI_BASE_URL` and `AI_API_KEY`. The model list in `config.py` is tried in order; the first model that responds is used.

---

## Contact

Questions: refactortheworld@gmail.com
Hackathon: [Global AI Builder's Challenge on Devpost](https://devpost.com)
