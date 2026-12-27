# Issuer Credit-Risk Early-Warning and Scorecard

## Business problem

Credit analysts need a consistent way to organize issuer information, identify signs of deteriorating credit quality, and explain why an issuer may require closer review. This project will develop an educational early-warning and scorecard workflow that combines financial, market, and qualitative indicators into a transparent monitoring process. It is intended to support analyst judgment—not replace it—and will be built incrementally so that every business rule, transformation, and output can be understood and tested.

## Planned capabilities

- Ingest and validate synthetic or publicly available issuer data.
- Reconcile source data to processed datasets and flag data-quality issues.
- Calculate transparent financial and market-based credit indicators.
- Apply documented scorecard rules and early-warning thresholds.
- Track indicator changes over time and surface issuers for review.
- Explain score drivers, warning signals, and data limitations.
- Present results in a simple Streamlit dashboard.
- Test important business rules and data transformations.

## Planned technology stack

- **Python** for data processing and application logic
- **pandas** for tabular analysis
- **pytest** for automated tests
- **Streamlit** for an interactive dashboard
- **Plotly** or another lightweight charting library for visualization
- **Git and GitHub** for version control and portfolio presentation

The exact dependencies will be selected and documented only when each capability is implemented.

## Data disclaimer

This portfolio project will use **synthetic data or data from documented public sources only**. It must not use, request, or expose confidential, proprietary, personally identifiable, or material non-public information. Synthetic examples will be labeled clearly. Outputs must not be presented as real credit opinions, investment recommendations, or evidence of actual issuer performance.

## Current project status

A first runnable baseline validates a CSV of synthetic or documented public issuer-quarter
observations and emits a JSON monitoring report. Use the CLI's issuer filter for an issuer history with each ratio's current level, prior level,
change and warning threshold. The uncalibrated warning score counts triggered rules (0–2)
only when both indicators are comparable; otherwise it is null, even if a partial alert
triggers review. This is not a predictive model, real credit opinion or empirical claim.
A standalone HTML dashboard is included; a hosted app and market/qualitative
indicators remain outside this baseline.

```sh
python -m src.issuer_monitor data/synthetic_issuers.csv
python -m src.issuer_monitor data/synthetic_issuers.csv --issuer DEMO-A
python -m src.issuer_monitor data/synthetic_issuers.csv --format html --output issuer_history.html
python -m src.issuer_monitor data/synthetic_issuers.csv --as-of 2025-Q4 --format html --output quarter_coverage.html
python -m unittest discover -s tests -v
```

Open `issuer_history.html` in a browser. The issuer selector shows the latest available
quarter first, with history and warning drivers below it. The file works offline.

Use `--output PATH` to save either JSON or HTML as UTF-8. The CLI validates the
input and renders the report before staging it in the output directory, then
replaces the destination only after the staged file has been written and closed.
For normal local filesystem use this preserves an existing last-good report if
validation or writing fails. The output directory must already exist; the target
must be a new path or a regular file distinct from the source CSV (including
hard-link aliases). Symlink targets are rejected. This is not a backup or a
crash-durability guarantee. Without `--output`, the report is printed to stdout
as before. A shell `> report.html` redirect opens and truncates that file before
Python can validate the input, so prefer `--output` when refreshing a saved report.

Use `--as-of YYYY-Qn` to limit the history to a reporting quarter and add coverage to
JSON or HTML. Coverage includes issuers observed by that quarter and respects `--issuer`.
It measures **reporting-period lag**, not whether a filing was available on a specific
date, and can't show issuers absent from the source entirely. The CLI still validates
the full source first. The selected row count is before the cutoff; the reported count
is after it. An empty period shows no observations rather than using future data.

In the synthetic 2025-Q4 example, DEMO-A is current but its result is incomplete.
DEMO-B has no Q4 observation: its Q2 no-warning result is historical, two quarters
behind, and its current result is not assessed (`null` in JSON). Without `--as-of`,
the CLI and dashboards keep their original format and behavior.

The CLI uses Python 3.10+; it and its monitoring tests have no external dependencies. The repository's existing
standalone smoke test can also be run as part of `python -m pytest -q` after installing
`requirements-dev.txt`. A generated example is available in
[`outputs/synthetic_monitoring.json`](outputs/synthetic_monitoring.json) and
[`outputs/synthetic_monitoring.html`](outputs/synthetic_monitoring.html).

- Required columns: `issuer_id`, `period` (e.g. `2025-Q1`),
  `debt_to_ebitda` and `interest_coverage` (ratios entered as multiples, not percentages).
- It rejects malformed rows, non-finite or nonnumeric ratios, duplicate issuer-quarter keys,
  and empty inputs. A blank ratio is missing, not zero. Use blank when a ratio is economically
  undefined (for example, leverage with nonpositive EBITDA). Enter plain decimal numerals
  with up to 12 integer and 6 fractional digits.
- An increase in debt/EBITDA of at least 0.5x or a decrease in interest coverage of at least
  0.5x versus the immediately preceding quarter for the same issuer triggers review. The
  comparison preserves the full precision of supported inputs, including when imported
  into another Python program that changes decimal precision or traps. These rules are
  illustrative, not real ratings or calibrated thresholds.
- Without an adjacent quarter or sufficient data, the affected comparison is unavailable.
  `incomplete` means no triggered rule but at least one unavailable comparison;
  `no_warning` requires both comparisons. A warning always returns `review`.
- The demo's five input rows produce five result rows. DEMO-A triggers both warnings in
  2025-Q2, and has no comparable quarter in 2025-Q4. All issuer IDs and ratios are synthetic.
