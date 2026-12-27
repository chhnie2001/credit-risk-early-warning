"""Regression tests for safe file output using the issuer CLI."""
import os
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from unittest.mock import patch

from src.issuer_monitor import main

FIXTURE = "data/synthetic_issuers.csv"
OLD_REPORT = b"last good monitoring report\n"


class ReportOutputTests(unittest.TestCase):
    """Keep the old file until a complete report is ready to publish."""

    def assert_cli_error(self, args: list[str], message: str) -> None:
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            with self.assertRaises(SystemExit) as exc:
                main(args)
        self.assertEqual(exc.exception.code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn(message, err.getvalue())

    def test_new_and_existing_report_matches_stdout(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for fmt in ("json", "html"):
                for extra in ([], ["--issuer", "DEMO-A"], ["--as-of", "2025-Q4"],
                              ["--as-of", "2024-Q4", "--issuer", "DEMO-A"]):
                    with self.subTest(fmt=fmt, extra=extra):
                        args = [FIXTURE, "--format", fmt, *extra]
                        with redirect_stdout(StringIO()) as expected:
                            self.assertEqual(main(args), 0)
                        report = root / f"report.{fmt}"
                        report.unlink(missing_ok=True)
                        for existing in (False, True):
                            if existing:
                                report.write_bytes(OLD_REPORT)
                            with redirect_stdout(StringIO()) as out:
                                self.assertEqual(main([*args, "--output", str(report)]), 0)
                            self.assertEqual(out.getvalue(), "")
                            self.assertEqual(report.read_bytes(),
                                             expected.getvalue().encode("utf-8"))
                        self.assertEqual(list(root.glob(".issuer-report-*.tmp")), [])

    def test_html_output_preserves_unicode_issuer_id(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.csv"
            source.write_text("issuer_id,period,debt_to_ebitda,interest_coverage\n"
                              "演示,2025-Q1,1,4\n", encoding="utf-8")
            output = root / "report.html"
            args = [str(source), "--format", "html"]
            with redirect_stdout(StringIO()) as expected:
                self.assertEqual(main(args), 0)
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(main([*args, "--output", str(output)]), 0)
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(output.read_bytes(), expected.getvalue().encode("utf-8"))
            self.assertIn("演示", output.read_text(encoding="utf-8"))

    def test_unknown_issuer_and_invalid_cutoff_preserve_existing_report(self) -> None:
        with TemporaryDirectory() as directory:
            output = Path(directory) / "report.html"
            output.write_bytes(OLD_REPORT)
            for args, error in ((["--issuer", "UNKNOWN"], "unknown issuer"),
                                (["--as-of", "2025-Q5"], "require period")):
                with self.subTest(args=args):
                    self.assert_cli_error([FIXTURE, "--format", "html", *args,
                                           "--output", str(output)], error)
                    self.assertEqual(output.read_bytes(), OLD_REPORT)
            self.assertEqual(list(Path(directory).iterdir()), [output])

    def test_bad_input_preserves_existing_and_does_not_create_new_report(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.csv"
            source.write_text("issuer_id,period,debt_to_ebitda,interest_coverage\n"
                              "DEMO,2025-Q1,invalid,4\n", encoding="utf-8")
            output = root / "report.json"
            output.write_bytes(OLD_REPORT)
            for target in (output, root / "missing.json"):
                self.assert_cli_error([str(source), "--output", str(target)], "invalid debt_to_ebitda")
            self.assertEqual(output.read_bytes(), OLD_REPORT)
            self.assertFalse((root / "missing.json").exists())
            self.assertEqual(set(root.iterdir()), {source, output})

    def test_direct_and_hard_link_input_aliases_are_rejected(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.csv"
            original = Path(FIXTURE).read_bytes()
            source.write_bytes(original)
            self.assert_cli_error([str(source), "--output", str(source)], "differ from the input CSV")
            link = root / "alias.csv"
            try:
                os.link(source, link)
            except OSError as exc:
                self.skipTest(f"hard links unavailable: {exc}")
            self.assert_cli_error([str(source), "--output", str(link)], "differ from the input CSV")
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(link.read_bytes(), original)
            self.assertEqual(set(root.iterdir()), {source, link})

    def test_directory_and_symbolic_link_destinations_are_rejected(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "report.json"
            output.write_bytes(OLD_REPORT)
            self.assert_cli_error([FIXTURE, "--output", str(root)], "regular file")
            link = root / "alias.json"
            try:
                link.symlink_to(output)
            except OSError as exc:
                self.skipTest(f"symbolic links unavailable: {exc}")
            self.assert_cli_error([FIXTURE, "--output", str(link)], "regular file")
            self.assertEqual(output.read_bytes(), OLD_REPORT)
            self.assertTrue(link.is_symlink())
            self.assertEqual(set(root.iterdir()), {output, link})

    def test_write_failure_preserves_old_report_and_cleans_staging_file(self) -> None:
        @contextmanager
        def failing_writer(*args, **kwargs):
            with NamedTemporaryFile(*args, **kwargs) as stream:
                original_write = stream.write

                def fail_after_partial_write(content: str) -> None:
                    original_write(content[:10])
                    raise OSError("simulated write failure")

                with patch.object(stream, "write", side_effect=fail_after_partial_write):
                    yield stream

        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "report.html"
            output.write_bytes(OLD_REPORT)
            with patch("src.issuer_monitor.NamedTemporaryFile", side_effect=failing_writer):
                self.assert_cli_error([FIXTURE, "--format", "html", "--output", str(output)],
                                      "simulated write failure")
            self.assertEqual(output.read_bytes(), OLD_REPORT)
            self.assertEqual(list(root.iterdir()), [output])

    def test_replace_failure_preserves_old_report_and_cleans_staging_file(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "report.json"
            output.write_bytes(OLD_REPORT)

            def fail_replace(staged: Path, destination: Path) -> None:
                self.assertEqual(staged.parent, output.parent)
                self.assertEqual(destination, output)
                self.assertEqual(output.read_bytes(), OLD_REPORT)
                self.assertEqual(staged.read_bytes(),
                                 Path("outputs/synthetic_monitoring.json").read_bytes())
                raise OSError("simulated replace failure")

            with patch("src.issuer_monitor.os.replace", side_effect=fail_replace):
                self.assert_cli_error([FIXTURE, "--output", str(output)],
                                      "simulated replace failure")
            self.assertEqual(output.read_bytes(), OLD_REPORT)
            self.assertEqual(list(root.iterdir()), [output])

    def test_missing_output_directory_is_not_created(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "missing" / "report.json"
            self.assert_cli_error([FIXTURE, "--output", str(output)], "No such file")
            self.assertEqual(list(root.iterdir()), [])
