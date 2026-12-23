"""Regression tests for the opt-in issuer reporting-period coverage view."""
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from src.issuer_monitor import main

FIXTURE = "data/synthetic_issuers.csv"


def run_monitor(*args: str, path: str = FIXTURE) -> str:
    """Capture the public CLI entry point's report output."""
    with redirect_stdout(StringIO()) as out:
        assert main([path, *args]) == 0
    return out.getvalue()


class ReportingCoverageTests(unittest.TestCase):
    """Distinguish reporting lag from observed warning status."""

    def test_q4_separates_incomplete_data_from_stale_clean_history(self) -> None:
        report = json.loads(run_monitor("--as-of", "2025-Q4"))
        self.assertEqual(report["reporting_period"], "2025-Q4")
        self.assertEqual(report["observations_reported"], 5)
        self.assertEqual(report["coverage"], [
            {"issuer_id": "DEMO-A", "coverage": "current", "quarters_behind": 0,
             "latest_observed_period": "2025-Q4", "latest_observed_status": "incomplete",
             "current_status": "incomplete"},
            {"issuer_id": "DEMO-B", "coverage": "stale", "quarters_behind": 2,
             "latest_observed_period": "2025-Q2", "latest_observed_status": "no_warning",
             "current_status": None},
        ])

    def test_earlier_cutoff_excludes_future_periods(self) -> None:
        report = json.loads(run_monitor("--as-of", "2025-Q2"))
        self.assertEqual(report["observations_selected"], 5)
        self.assertEqual(report["observations_reported"], 4)
        self.assertEqual([row["coverage"] for row in report["coverage"]], ["current", "current"])
        self.assertEqual([row["current_status"] for row in report["coverage"]],
                         ["review", "no_warning"])
        self.assertTrue(all(row["period"] <= "2025-Q2" for row in report["results"]))

    def test_year_rollover_and_exact_issuer_filter(self) -> None:
        report = json.loads(run_monitor("--as-of", "2026-Q1", "--issuer", "DEMO-A"))
        self.assertEqual(report["observations_selected"], 3)
        self.assertEqual(len(report["coverage"]), 1)
        row = report["coverage"][0]
        self.assertEqual((row["issuer_id"], row["quarters_behind"]), ("DEMO-A", 1))
        self.assertIsNone(row["current_status"])

    def test_cutoff_before_first_period_has_no_history(self) -> None:
        args = ("--as-of", "2024-Q4", "--issuer", "DEMO-A")
        report = json.loads(run_monitor(*args))
        self.assertEqual(report["observations_reported"], 0)
        self.assertEqual(report["results"], [])
        self.assertEqual(report["coverage"], [])
        self.assertIn("No issuer observations", run_monitor(*args, "--format", "html"))

    def test_invalid_cutoff_fails_without_output(self) -> None:
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            with self.assertRaises(SystemExit) as exc:
                main([FIXTURE, "--as-of", "2025-Q5"])
        self.assertEqual(exc.exception.code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("YYYY-Q1 through YYYY-Q4", err.getvalue())

    def test_cutoff_does_not_bypass_source_validation(self) -> None:
        """A malformed observation outside the cutoff and selected issuer still fails."""
        with TemporaryDirectory() as directory:
            file = Path(directory) / "input.csv"
            file.write_text("issuer_id,period,debt_to_ebitda,interest_coverage\n"
                            "EARLY,2025-Q1,1,4\nFUTURE,2025-Q3,invalid,4\n",
                            encoding="utf-8")
            for fmt in ("json", "html"):
                with self.subTest(fmt=fmt), redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                    with self.assertRaises(SystemExit) as exc:
                        main([str(file), "--as-of", "2025-Q2", "--issuer", "EARLY", "--format", fmt])
                    self.assertEqual(exc.exception.code, 2)
                    self.assertEqual(out.getvalue(), "")
                    self.assertIn("line 3: invalid debt_to_ebitda", err.getvalue())

    def test_html_marks_stale_comparison_as_historical(self) -> None:
        html = run_monitor("--as-of", "2025-Q4", "--format", "html")
        self.assertIn("Period cutoff only, not filing-date availability.", html)
        self.assertIn('<th scope="col">Current quarter result</th>', html)
        self.assertIn('<th scope="row">DEMO-B</th><td>Stale</td><td>2</td>'
                      '<td>2025-Q2</td><td>No warning</td><td>Not assessed</td>', html)

    def test_future_only_issuer_is_not_in_coverage_and_ids_are_escaped(self) -> None:
        with TemporaryDirectory() as directory:
            file = Path(directory) / "input.csv"
            file.write_text("issuer_id,period,debt_to_ebitda,interest_coverage\n"
                            "FUTURE,2025-Q3,1,4\n<b>EARLIER</b>,2025-Q1,1,4\n",
                            encoding="utf-8")
            html = run_monitor("--as-of", "2025-Q2", "--format", "html", path=str(file))
        self.assertNotIn("FUTURE", html)
        self.assertNotIn("<b>EARLIER</b>", html)
        self.assertIn('<th scope="row">&lt;b&gt;EARLIER&lt;/b&gt;</th>', html)

    def test_default_outputs_match_published_fixtures_byte_for_byte(self) -> None:
        for fmt in ("json", "html"):
            with self.subTest(fmt=fmt):
                expected = Path(f"outputs/synthetic_monitoring.{fmt}").read_bytes()
                self.assertEqual(run_monitor("--format", fmt).encode("utf-8"), expected)
