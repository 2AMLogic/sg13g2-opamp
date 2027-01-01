"""Offline checks for the DR-0011 market comparison and review request."""

import csv
import unittest
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NOTE = HERE / "notes/2026-11-22-dr-0011-revision-5.md"
SWING = ROOT / "sim/output-swing/records/20260921-151759-707b34c.csv"
CARRIER = ROOT / "ratification/requests/dr-0011.md"


class Revision5(unittest.TestCase):
    def test_swing_comparison_uses_the_common_tracking_interval(self):
        supply = Decimal("1.08")
        with SWING.open(newline="") as stream:
            rows = [r for r in csv.DictReader(stream) if Decimal(r["vdd_v"]) == supply]
        self.assertEqual(len(rows), 15)
        precision = Decimal("0.0001")
        low = max(Decimal(r["vout_min_track_v"]) for r in rows)
        high = min(Decimal(r["vout_max_track_v"]) for r in rows)
        low = low.quantize(precision, rounding=ROUND_CEILING)
        high = high.quantize(precision, rounding=ROUND_FLOOR)

        comparison = NOTE.read_text().partition("### Output swing")[2].partition("\n## ")[0]
        self.assertIn(f"{low}–{high} V", comparison)
        self.assertIn(f"{(high - low) / supply:.1%}", comparison)

    def test_swing_comparison_identifies_the_datasheet_limit_and_conditions(self):
        rows = NOTE.read_text().splitlines()
        row = next((line for line in rows if line.startswith("| TI TLV9001 |")), "")
        self.assertTrue(row, "TLV9001 output-swing comparison is missing")
        for item in ("20 mV maximum", "5.5 V", "10 kΩ to midsupply", "25 °C", "SBOS833R"):
            with self.subTest(item=item):
                self.assertIn(item, row)

    def test_carrier_requests_both_reviews_on_the_evidence_pr(self):
        process = CARRIER.read_text().split("## Process", 1)[1]
        self.assertIn("`loom-daemon ratification-lane request 303`", process)
