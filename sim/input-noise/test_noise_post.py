#!/usr/bin/env python3
"""Controls for the noise_post.py CLI contract (issue #703, stdlib unittest).

  python3 -m unittest discover -s sim/input-noise -p 'test_*.py' -v

run_noise_sweep.sh appends the CLI's one output line to its CSV row as a
group (spaces turned into commas) and takes the exit status as the
per-point verdict. These controls pin what that relies on: the line is the
SPECTRUM_FIELDS group, space-delimited, in the committed record's order and
numeric format; a rejected spectrum exits non-zero and prints nothing; and a
value count that no longer matches SPECTRUM_FIELDS is refused the same way
instead of shifting the row's columns. Needs no ngspice, no PDK, no network.
"""

from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import noise_post  # noqa: E402

RECORD = "20260918-203850-90844d2"
POINT = "mos_tt_27C_1.20V"
SPECTRUM = HERE / "corners" / RECORD / f"{POINT}_noise.csv"

# Runs the real module's main() with SPECTRUM_FIELDS replaced, as the script
# would be after an edit that changed one side of the contract only.
PATCHED_FIELDS_DRIVER = """\
import sys
sys.path.insert(0, sys.argv.pop(1))
import noise_post
noise_post.SPECTRUM_FIELDS = tuple(sys.argv.pop(1).split(","))
sys.exit(noise_post.main(sys.argv))
"""


def committed_row() -> dict:
    with (HERE / "records" / f"{RECORD}.csv").open(newline="", encoding="utf-8") as fh:
        return next(row for row in csv.DictReader(fh) if row["point_id"] == POINT)


def run_cli(spectrum: Path, vni_int: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HERE / "noise_post.py"), str(spectrum), vni_int],
                          capture_output=True, text=True, timeout=60)


class CliContract(unittest.TestCase):
    def test_prints_the_committed_field_group_space_delimited(self):
        row = committed_row()
        r = run_cli(SPECTRUM, row["vni_int_vrms"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertEqual(r.stdout, " ".join(row[f] for f in noise_post.SPECTRUM_FIELDS) + "\n")

    def test_rejected_spectrum_exits_nonzero_and_prints_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            truncated = Path(tmp) / "truncated_noise.csv"
            lines = SPECTRUM.read_text(encoding="utf-8").splitlines(keepends=True)
            truncated.write_text("".join(lines[:-1]), encoding="utf-8")
            r = run_cli(truncated, committed_row()["vni_int_vrms"])
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        self.assertIn("expected 81 swept points, got 80", r.stderr)

    def test_value_count_is_checked_against_spectrum_fields(self):
        fields = noise_post.SPECTRUM_FIELDS
        for name, patched in (("one field more", fields + ("extra_field",)),
                              ("one field fewer", fields[:-1])):
            with self.subTest(name):
                r = subprocess.run(
                    [sys.executable, "-c", PATCHED_FIELDS_DRIVER, str(HERE), ",".join(patched),
                     str(SPECTRUM), committed_row()["vni_int_vrms"]],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertEqual(r.stdout, "")
                self.assertIn(f"derived {len(fields)} values for {len(patched)} SPECTRUM_FIELDS",
                              r.stderr)


if __name__ == "__main__":
    unittest.main()
