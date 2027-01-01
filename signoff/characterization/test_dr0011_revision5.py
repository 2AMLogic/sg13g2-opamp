"""Offline checks for the DR-0011 market comparison and review request."""

import csv
import json
import unittest
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NOTE = HERE / "notes/2026-11-22-dr-0011-revision-5.md"
DR = ROOT / "spec/decision-records/0011-fresh-ratification-request-dr0002-requirements.md"
CARRIER = ROOT / "ratification/requests/dr-0011.md"


class Revision5(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = json.loads((HERE / "selection.json").read_text())["records"]
        cls.note = NOTE.read_text()
        cls.dr = DR.read_text()

    def selected_rows(self, bench):
        path = self.records[bench]["csv"]
        for name, document in (("note", self.note), ("DR-0011", self.dr)):
            self.assertTrue(path in document, f"{name} must cite the selected {path}")
        with (ROOT / path).open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 45)
        return rows

    def test_common_tracking_intervals_and_swing_comparison(self):
        swing = self.selected_rows("output-swing")
        comparison = self.note.partition("### Output swing")[2].partition("\n## ")[0]
        precision = Decimal("0.0001")
        for supply in (Decimal("1.08"), Decimal("1.20"), Decimal("1.32")):
            with self.subTest(supply=supply):
                rows = [r for r in swing if Decimal(r["vdd_v"]) == supply]
                self.assertEqual(len(rows), 15)
                low = max(Decimal(r["vout_min_track_v"]) for r in rows)
                high = min(Decimal(r["vout_max_track_v"]) for r in rows)
                low = low.quantize(precision, rounding=ROUND_CEILING)
                high = high.quantize(precision, rounding=ROUND_FLOOR)
                interval = f"{low}–{high} V"
                row = f"| {supply} V | {interval} | {high - low} V |"
                self.assertIn(row, self.note.splitlines())
                self.assertIn(row, self.dr.splitlines())
                if supply == Decimal("1.08"):
                    self.assertIn(interval, comparison)
                    self.assertIn(f"{(high - low) / supply:.1%}", comparison)

    def test_largest_distances_from_the_rails(self):
        swing = self.selected_rows("output-swing")
        for column, rail in (("headroom_hi_v", "VDD"), ("headroom_lo_v", "VSS")):
            worst = max(swing, key=lambda r: Decimal(r[column]))
            distance = Decimal(worst[column]) * 1000
            reading = f"{distance:.6f} mV from {rail} at `{worst['point_id']}`"
            for document in (self.note, self.dr):
                self.assertIn(reading, document.replace("**", ""))

    def test_selected_gain_and_systematic_cmrr(self):
        gain = min(self.selected_rows("open-loop-ac"), key=lambda r: float(r["av0_db"]))
        cmrr = min(self.selected_rows("cmrr-psrr"), key=lambda r: float(r["cmrr_db"]))
        floor = float(cmrr["cmrr_db"])
        ratio = 10 ** ((50 - floor) / 20)
        for document in (self.note, self.dr):
            self.assertIn(f"{gain['av0_db']} dB", document)
            self.assertIn(gain["point_id"], document)
            self.assertIn(f"{floor:.4f} dB at `{cmrr['point_id']}`", document.replace("**", ""))
            self.assertIn(f"{ratio:.3f}×", document)

    def test_withdrawn_rows_match_the_characterization_report(self):
        evidence = json.loads((HERE.parent / "evidence/characterization.json").read_text())
        report = ROOT / evidence["provenance"]["input"]["path"]["path"]
        rows = {r["id"]: r for r in json.loads(report.read_text())["content"]["rows"]}
        self.assertIn(report.stem, self.dr)
        for key, label in (
            ("dc_gain", "Open-loop DC gain"),
            ("cmrr_mismatch", "CMRR, mismatch-inclusive"),
            ("swing_headroom_vdd", "Headroom from VDD"),
            ("swing_headroom_vss", "Headroom from VSS"),
            ("input_noise", "Input-referred noise"),
            ("offset_systematic", "Input offset, systematic"),
            ("swing_span", "Tracking span"),
        ):
            with self.subTest(row=key):
                row = rows[key]
                line = next((s for s in self.dr.splitlines() if s.startswith(f"| {label}")), "")
                self.assertTrue(line, f"Missing DR-0011 row for {label}")
                self.assertIn(row["verdict"], line)
                worst = row["measured_worst"]
                if row.get("historical"):
                    self.assertNotIn(worst["value"], line)
                else:
                    self.assertIn(f"{worst['value']} {row['unit']}", line)
                    self.assertIn(worst["point"], line)

    def test_swing_comparison_identifies_the_datasheet_limit_and_conditions(self):
        rows = self.note.splitlines()
        row = next((line for line in rows if line.startswith("| TI TLV9001 |")), "")
        self.assertTrue(row, "TLV9001 output-swing comparison is missing")
        for item in ("20 mV maximum", "5.5 V", "10 kΩ to midsupply", "25 °C", "SBOS833R"):
            with self.subTest(item=item):
                self.assertIn(item, row)

    def test_carrier_requests_both_reviews_on_the_evidence_pr(self):
        process = CARRIER.read_text().split("## Process", 1)[1]
        self.assertIn("`loom-daemon ratification-lane request 303`", process)
