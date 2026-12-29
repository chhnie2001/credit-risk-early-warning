"""Validate issuer observations and flag quarter-over-quarter changes."""
import argparse
import csv
import json
import os
import re
import stat
from dataclasses import dataclass
from decimal import Context, Decimal, Inexact, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TextIO

QUARTER_PATTERN = re.compile(r"([1-9][0-9]{3})-Q([1-4])")
FIELDS = {"issuer_id", "period", "debt_to_ebitda", "interest_coverage"}
LEVERAGE_INCREASE = Decimal("0.5")
COVERAGE_CHANGE_BOUND = Decimal("-0.5")


@dataclass(frozen=True)
class Observation:
    """One issuer's reported ratios for a completed quarter."""

    issuer_id: str
    period: str
    quarter: int
    debt_to_ebitda: Decimal | None
    interest_coverage: Decimal | None


def quarter_index(period: str) -> int:
    """Convert a canonical YYYY-Qn label to a year-spanning quarter index."""
    match = QUARTER_PATTERN.fullmatch(period)
    if not match:
        raise ValueError("require period YYYY-Q1 through YYYY-Q4")
    return int(match[1]) * 4 + int(match[2]) - 1


def parse_ratio(raw: str, field: str, line: int) -> Decimal | None:
    """Preserve a missing ratio and reject invalid or nonfinite numbers."""
    if not raw.strip():
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError(f"line {line}: invalid {field}") from None
    if not value.is_finite():
        raise ValueError(f"line {line}: nonfinite {field}")
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,12}(?:\.[0-9]{1,6})?|\.[0-9]{1,6})", raw.strip()):
        raise ValueError(f"line {line}: invalid {field} decimal format")
    return value


def load_observations(source: TextIO) -> list[Observation]:
    """Validate record shape and one observation per issuer-quarter."""
    reader = csv.DictReader(source, strict=True)
    header = reader.fieldnames or []
    if len(header) != len(FIELDS) or set(header) != FIELDS:
        raise ValueError("CSV must contain each of these fields exactly once: "
                         + ", ".join(sorted(FIELDS)))
    rows = []
    seen = set()
    for row in reader:
        line = reader.line_num
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"line {line}: wrong column count")
        issuer_id = row["issuer_id"].strip()
        period = row["period"].strip()
        error = f"line {line}: require issuer_id and period YYYY-Q1 through YYYY-Q4"
        if not issuer_id:
            raise ValueError(error)
        try:
            quarter = quarter_index(period)
        except ValueError:
            raise ValueError(error) from None
        key = (issuer_id, period)
        if key in seen:
            raise ValueError(f"line {line}: duplicate issuer-quarter {issuer_id} {period}")
        seen.add(key)
        rows.append(Observation(
            issuer_id, period, quarter,
            parse_ratio(row["debt_to_ebitda"], "debt_to_ebitda", line),
            parse_ratio(row["interest_coverage"], "interest_coverage", line),
        ))
    if not rows:
        raise ValueError("CSV contains no observations")
    return rows


def monitor(observations: list[Observation]) -> list[dict]:
    """Emit one result per observation, comparing only adjacent quarters."""
    # Opposite-sign inputs can need 13 integer digits plus 6 fractional digits.
    # Use an explicit context so a host app's rounding cannot cross an alert bound.
    ratio_math = Context(prec=19, traps=[Inexact])
    index = {(row.issuer_id, row.quarter): row for row in observations}
    results = []
    for row in sorted(observations, key=lambda item: (item.issuer_id, item.quarter)):
        prior = index.get((row.issuer_id, row.quarter - 1))
        warnings = []
        unavailable = []
        drivers = {}
        for field, threshold, direction, alert in (
            ("debt_to_ebitda", LEVERAGE_INCREASE, 1, "leverage_increased"),
            ("interest_coverage", COVERAGE_CHANGE_BOUND, -1, "coverage_declined"),
        ):
            current = getattr(row, field)
            previous = getattr(prior, field) if prior else None
            change = (ratio_math.subtract(current, previous)
                      if current is not None and previous is not None else None)
            drivers[field] = {
                "current": str(current) if current is not None else None,
                "previous": str(previous) if previous is not None else None,
                "change": str(change) if change is not None else None,
                "warning_threshold": str(threshold),
            }
            if change is None:
                unavailable.append(field)
            elif (change >= threshold if direction > 0 else change <= threshold):
                warnings.append(alert)
        results.append({
            "issuer_id": row.issuer_id,
            "period": row.period,
            "comparison_period": prior.period if prior else None,
            "warnings": warnings,
            "drivers": drivers,
            "warning_score": len(warnings) if not unavailable else None,
            "unavailable_comparisons": unavailable,
            "status": ("review" if warnings else
                       "incomplete" if unavailable else "no_warning"),
        })
    return results


def summarize_coverage(results: list[dict], cutoff: int) -> list[dict]:
    """Summarize the latest in-scope result per issuer, without inventing rows."""
    latest: dict[str, tuple[int, dict]] = {}
    for row in results:
        key = row["issuer_id"]
        quarter = quarter_index(row["period"])
        if quarter <= cutoff and (key not in latest or quarter > latest[key][0]):
            latest[key] = (quarter, row)

    coverage = []
    for issuer, (quarter, row) in sorted(latest.items()):
        lag = cutoff - quarter
        coverage.append({
            "issuer_id": issuer,
            "coverage": "stale" if lag else "current",
            "quarters_behind": lag,
            "latest_observed_period": row["period"],
            "latest_observed_status": row["status"],
            "current_status": None if lag else row["status"],
        })
    return coverage


def write_report_file(output: Path, source: Path, report: str) -> None:
    """Replace a regular report file only after its UTF-8 contents are complete."""
    try:
        existing = output.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(existing.st_mode):
            raise ValueError("output path must be a regular file, not a directory or symlink")
        if os.path.samestat(existing, source.stat()):
            raise ValueError("output path must differ from the input CSV")

    # Stage in the destination directory so the final rename is on the same
    # filesystem. A closed, fully written file is published in one operation.
    staged = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                dir=output.parent, prefix=".issuer-report-",
                                suffix=".tmp", delete=False) as stream:
            staged = Path(stream.name)
            stream.write(report + "\n")
        os.replace(staged, output)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    """Read an issuer CSV and write a reproducible JSON monitoring report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--issuer", help="Show history for this exact issuer ID")
    parser.add_argument("--format", choices=("json", "html"), default="json",
                        help="Choose a machine-readable or standalone browser report")
    parser.add_argument("--as-of", metavar="YYYY-Qn",
                        help="Limit history to this reporting quarter and show coverage")
    parser.add_argument("--output", type=Path, metavar="PATH",
                        help="Save the report safely to a file instead of stdout")
    args = parser.parse_args(argv)
    try:
        with args.csv_path.open(encoding="utf-8-sig", newline="") as source:
            rows = load_observations(source)
        selected = [row for row in rows if args.issuer is None or row.issuer_id == args.issuer]
        if not selected:
            raise ValueError(f"unknown issuer: {args.issuer}")
        cutoff = quarter_index(args.as_of) if args.as_of is not None else None
        in_scope = selected if cutoff is None else [row for row in selected if row.quarter <= cutoff]
        results = monitor(in_scope)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(2, f"error: {exc}\n")
    report = {
        "observations_read": len(rows),
        "observations_selected": len(selected),
        "observations_reported": len(results),
        "results": results,
    }
    if cutoff is not None:
        report["reporting_period"] = args.as_of
        report["coverage"] = summarize_coverage(results, cutoff)
    if args.format == "html":
        from src.issuer_history import render_history

        content = render_history(report)
    else:
        content = json.dumps(report, indent=2)
    if args.output is None:
        print(content)
    else:
        try:
            write_report_file(args.output, args.csv_path, content)
        except (OSError, ValueError) as exc:
            parser.exit(2, f"error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
