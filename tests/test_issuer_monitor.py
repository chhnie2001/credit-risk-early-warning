"""Regression tests for the issuer-quarter CSV monitoring baseline."""
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Inexact, localcontext
from io import StringIO

from src.issuer_monitor import load_observations, main, monitor

HEADER = "issuer_id,period,debt_to_ebitda,interest_coverage\n"


def monitor_csv(body: str) -> list[dict]:
    """Run the same load and monitoring functions as the CLI."""
    return monitor(load_observations(StringIO(HEADER + body)))


class IssuerMonitorTests(unittest.TestCase):
    """Verify validation, score rules, and the CLI contract."""

    def test_adjacent_quarters_include_exact_thresholds_and_year_rollover(self) -> None:
        """Unsorted year-boundary observations reconcile and trigger both rules."""
        q4, q1 = monitor_csv("DEMO,2025-Q1,3.5,4.5\nDEMO,2024-Q4,3.0,5.0\n")
        assert q4["status"] == "incomplete"
        assert q1["comparison_period"] == "2024-Q4"
        assert q1["warnings"] == ["leverage_increased", "coverage_declined"]
        assert q1["status"] == "review"


    def test_below_threshold_is_not_flagged(self) -> None:
        """Both comparable indicators fall just short of the alert boundary."""
        result = monitor_csv("DEMO,2025-Q1,3,5\nDEMO,2025-Q2,3.49,4.51\n")[1]
        assert result["status"] == "no_warning"

    def test_caller_precision_cannot_round_change_into_a_warning(self) -> None:
        """An embedded caller's decimal context must not change warning decisions."""
        with localcontext() as context:
            context.prec = 5
            _, below, exact = monitor_csv(
                "A,2025-Q1,3,5\nA,2025-Q2,3.499999,4.500001\n"
                "A,2025-Q3,3.999999,4.000001\n"
            )
            self.assertEqual(context.prec, 5)
        self.assertEqual(below["warning_score"], 0)
        self.assertEqual(below["drivers"]["debt_to_ebitda"]["change"], "0.499999")
        self.assertEqual(below["drivers"]["interest_coverage"]["change"], "-0.499999")
        self.assertEqual(exact["warning_score"], 2)

    def test_largest_supported_change_is_exact_with_caller_traps(self) -> None:
        """Subtracting opposite signed values requires 13 integer and 6 decimal digits."""
        largest = "999999999999.999999"
        with localcontext() as context:
            context.prec = 6
            context.traps[Inexact] = True
            result = monitor_csv(
                f"A,2025-Q1,-{largest},{largest}\nA,2025-Q2,{largest},-{largest}\n"
            )[1]
            self.assertTrue(context.traps[Inexact])
            self.assertFalse(context.flags[Inexact])
        self.assertEqual(result["drivers"]["debt_to_ebitda"]["change"], "1999999999999.999998")
        self.assertEqual(result["drivers"]["interest_coverage"]["change"], "-1999999999999.999998")
        self.assertEqual(result["warning_score"], 2)


    def test_never_compares_across_gaps_or_issuers(self) -> None:
        """A prior quarter for a different issuer cannot fill a gap."""
        results = monitor_csv(
            "A,2025-Q1,1,5\nB,2025-Q2,1,5\nA,2025-Q3,3,3\n"
        )
        assert results[1]["comparison_period"] is None
        assert not any(result["warnings"] for result in results)


    def test_missing_ratio_cannot_suppress_an_independent_warning(self) -> None:
        """Missing coverage leaves evidence incomplete but preserves leverage review."""
        result = monitor_csv("A,2025-Q1,3,5\nA,2025-Q2,3.5,\n")[1]
        assert result["unavailable_comparisons"] == ["interest_coverage"]
        assert result["warnings"] == ["leverage_increased"]
        assert result["status"] == "review"


    def test_missing_ratio_without_alert_is_incomplete(self) -> None:
        """Missing evidence must not be reported as a clean review."""
        result = monitor_csv("A,2025-Q1,3,\nA,2025-Q2,3.1,5\n")[1]
        assert result["status"] == "incomplete"



    def test_rejects_invalid_input(self) -> None:
        """Ambiguous or malformed records stop report generation."""
        for body, error in [
            ("", "no observations"),
            ("A,2025-Q5,1,3\n", "period"),
            ("A,2025-Q1,1\n", "column count"),
            ("A,2025-Q1,1,3,extra\n", "column count"),
            ("A,2025-Q1,NaN,3\n", "nonfinite"),
            ("A,2025-Q1,abc,3\n", "invalid"),
            ("A,2025-Q1,1_2,3\n", "invalid"),
            ("A,2025-Q1,1,3\nA ,2025-Q1,1,3\n", "duplicate"),
        ]:
            with self.subTest(body=body):
                with self.assertRaisesRegex(ValueError, error):
                    monitor_csv(body)

    def test_cli_reports_reconciled_counts(self) -> None:
        """Run the entry point against the checked-in synthetic fixture."""
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["data/synthetic_issuers.csv"]), 0)
        result = json.loads(out.getvalue())
        assert result["observations_read"] == result["observations_reported"] == 5
        assert len(result["results"]) == 5
        assert [row["status"] for row in result["results"]] == [
            "incomplete", "review", "incomplete", "incomplete", "no_warning"
        ]

    def test_cli_issuer_history_and_driver_details(self) -> None:
        """Filter issuer history without obscuring reconciliation or drivers."""
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["data/synthetic_issuers.csv", "--issuer", "DEMO-A"]), 0)
        report = json.loads(out.getvalue())
        assert report["observations_read"] == 5
        assert report["observations_selected"] == report["observations_reported"] == 3
        review = report["results"][1]
        assert review["warning_score"] == 2
        assert review["drivers"]["debt_to_ebitda"] == {
            "current": "3.5", "previous": "3", "change": "0.5", "warning_threshold": "0.5",
        }
        assert report["results"][2]["warning_score"] is None

    def test_cli_unknown_issuer_fails_without_report(self) -> None:
        """Avoid an apparently successful empty result for a mistyped issuer."""
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            with self.assertRaises(SystemExit) as exc:
                main(["data/synthetic_issuers.csv", "--issuer", "UNKNOWN"])
        assert exc.exception.code == 2
        assert out.getvalue() == ""
        assert "unknown issuer" in err.getvalue()

    def test_html_report_has_issuer_filters_and_history(self) -> None:
        """Render both issuers, the selector, score details, and reconciliation."""
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(main(["data/synthetic_issuers.csv", "--format", "html"]), 0)
        output = out.getvalue()
        self.assertIn('<option value="1">DEMO-A</option>', output)
        self.assertIn('<option value="2">DEMO-B</option>', output)
        self.assertLess(output.index("2025-Q4"), output.index("2025-Q2"))
        self.assertIn("Warning score: 2", output)
        self.assertIn("Read 5 rows; selected 5; reported 5.", output)

    def test_html_escapes_issuer_before_rendering(self) -> None:
        """An identifier from a CSV must never be interpreted as HTML."""
        from src.issuer_history import render_history

        rows = monitor_csv("<b>Example</b>,2025-Q1,3,5\n")
        output = render_history({
            "observations_read": 1, "observations_selected": 1,
            "observations_reported": 1, "results": rows,
        })
        self.assertIn("&lt;b&gt;Example&lt;/b&gt;", output)
        self.assertNotIn("<b>Example</b>", output)
