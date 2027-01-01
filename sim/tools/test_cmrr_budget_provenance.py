"""Regression control for the CMRR-budget figures in the DR-0011 revision 5
characterization report (PR #333 review finding).

The mismatch record `sim/cmrr-mismatch/records/20260921-172304-65f5fb4.csv`
does NOT measure `av0_db`: it *joins* that column from the pre-#241
floating-`inn` open-loop record `20260910-221601-22feaba.csv`. The corrected
AC-grounded-`inn` record `20261015-103057-895d555.csv` (#241) reads a higher
Av0 at every one of the 45 points, so any "ratio to the 50 dB common-mode
gain budget" has two possible values. The report once published the joined
ones while calling both bases "the recorded Av0", with no statement of which
record each came from.

The joined basis stays the basis of record -- DR-0014 Finding 4 places the
re-join out of scope, DR-0015 Decision 1 pins the record with nothing
"recomputed against a new `Av0`", and `signoff/characterization/README.md`
keeps the old record selected so the CMRR result "is **not** presented as
recomputed against the corrected Av0". So the defect is never a wrong number;
it is an undisclosed join. This test therefore pins both halves:

  1. every published ratio re-derives from the committed CSVs on the basis
     the report labels it with (joined vs corrected #241), and
  2. the report and DR-0011 name the join source and the records that own it,
     so the disclosure cannot be dropped while the figures stay.

Stdlib only; pure functions of committed files. No PDK, simulator or network:

  python3 -m unittest discover -s sim/tools -p 'test_cmrr_budget_provenance.py' -v
"""

from __future__ import annotations

import csv
import math
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MISMATCH_CSV = REPO / "sim/cmrr-mismatch/records/20260921-172304-65f5fb4.csv"
JOINED_AC_CSV = REPO / "sim/open-loop-ac/records/20260910-221601-22feaba.csv"
CORRECTED_AC_CSV = REPO / "sim/open-loop-ac/records/20261015-103057-895d555.csv"
SYSTEMATIC_CSV = REPO / "sim/cmrr-psrr/records/20261125-103814-7fb5ff0.csv"
REPORT = REPO / "signoff/characterization/reports/20261122-215711-d825300.md"
DR0011 = REPO / (
    "spec/decision-records/"
    "0011-fresh-ratification-request-dr0002-requirements.md"
)

CMRR_TARGET_DB = 50.0
BINDING_MISMATCH_POINT = "mos_ss_-40C_1.08V"
BINDING_SYSTEMATIC_POINT = "mos_fs_125C_1.08V"


def _rows(path: Path) -> list[dict]:
    with path.open(newline="") as fh:
        return list(csv.DictReader(fh))


def _av0_by_point(path: Path) -> dict[str, float]:
    return {r["point_id"]: float(r["av0_db"]) for r in _rows(path)}


def _budget_ratios(mismatch, av0):
    """Max over the grid of each numerator / the 50 dB budget, with its point."""
    best: dict[str, tuple[float, str]] = {}
    worst_cmrr = (math.inf, "")
    for r in mismatch:
        pid = r["point_id"]
        budget = 10 ** ((av0[pid] - CMRR_TARGET_DB) / 20)
        mean = float(r["acm_lin_mean"])
        sigma = float(r["acm_lin_sigma"])
        numerators = {
            "mean_plus_3sigma": mean + 3 * sigma,
            "3sigma": 3 * sigma,
            "systematic": 10 ** (float(r["sys_acm0_db"]) / 20),
        }
        for key, num in numerators.items():
            cand = (num / budget, pid)
            if key not in best or cand[0] > best[key][0]:
                best[key] = cand
        cmrr = av0[pid] - 20 * math.log10(mean + 3 * sigma)
        if cmrr < worst_cmrr[0]:
            worst_cmrr = (cmrr, pid)
    return best, worst_cmrr


class CmrrBudgetArithmetic(unittest.TestCase):
    """The published ratios re-derive on the basis each is labelled with."""

    @classmethod
    def setUpClass(cls):
        cls.mismatch = _rows(MISMATCH_CSV)
        cls.joined = _av0_by_point(JOINED_AC_CSV)
        cls.corrected = _av0_by_point(CORRECTED_AC_CSV)

    def test_mismatch_record_av0_is_the_joined_record_not_the_corrected_one(self):
        """The join this whole test exists for: av0_db == the OLD record."""
        carried = {r["point_id"]: float(r["av0_db"]) for r in self.mismatch}
        self.assertEqual(len(carried), 45)
        self.assertEqual(set(carried), set(self.joined))
        for pid, value in carried.items():
            self.assertAlmostEqual(value, self.joined[pid], places=9, msg=pid)
        # ... and the corrected record genuinely disagrees, everywhere, upward.
        deltas = [self.corrected[p] - carried[p] for p in carried]
        self.assertGreater(min(deltas), 0.0)
        self.assertAlmostEqual(min(deltas), 0.2199, places=4)
        self.assertAlmostEqual(max(deltas), 1.7850, places=4)

    def test_published_ratios_on_the_joined_basis_of_record(self):
        best, worst_cmrr = _budget_ratios(self.mismatch, self.joined)
        self.assertAlmostEqual(best["mean_plus_3sigma"][0], 14.651, places=3)
        self.assertAlmostEqual(best["3sigma"][0], 6.374, places=3)
        self.assertAlmostEqual(best["systematic"][0], 9.172, places=3)
        self.assertEqual(best["mean_plus_3sigma"][1], BINDING_MISMATCH_POINT)
        self.assertEqual(best["3sigma"][1], BINDING_MISMATCH_POINT)
        self.assertEqual(best["systematic"][1], BINDING_SYSTEMATIC_POINT)
        self.assertAlmostEqual(worst_cmrr[0], 26.6826, places=4)
        self.assertEqual(worst_cmrr[1], BINDING_MISMATCH_POINT)
        # Pelgrom area multiple quoted as "about 41 times".
        self.assertAlmostEqual(best["3sigma"][0] ** 2, 41, delta=0.5)

    def test_disclosed_ratios_on_the_corrected_241_basis(self):
        best, worst_cmrr = _budget_ratios(self.mismatch, self.corrected)
        self.assertAlmostEqual(best["mean_plus_3sigma"][0], 14.285, places=3)
        self.assertAlmostEqual(best["3sigma"][0], 6.214, places=3)
        self.assertAlmostEqual(best["systematic"][0], 8.711, places=3)
        self.assertAlmostEqual(worst_cmrr[0], 26.9025, places=4)
        self.assertEqual(worst_cmrr[1], BINDING_MISMATCH_POINT)
        # "about 39x" on this basis.
        self.assertAlmostEqual(best["3sigma"][0] ** 2, 39, delta=0.5)

    def test_corrected_systematic_record_corroborates_8_711(self):
        """The independent same-circuit systematic record DR-0014 selects."""
        floor = min(float(r["cmrr_db"]) for r in _rows(SYSTEMATIC_CSV))
        self.assertAlmostEqual(floor, 31.1986386, places=6)
        self.assertAlmostEqual(
            10 ** ((CMRR_TARGET_DB - floor) / 20), 8.711, places=3
        )


class CmrrBudgetProvenanceDisclosure(unittest.TestCase):
    """The join cannot be un-stated while the figures stay."""

    @classmethod
    def setUpClass(cls):
        cls.report = REPORT.read_text()
        cls.dr0011 = DR0011.read_text()

    def test_report_names_both_open_loop_records_and_the_owning_records(self):
        section = self.report.split("## CMRR at the recorded sizing", 1)[1]
        section = section.split("\n## ", 1)[0]
        for needle in (
            "20260910-221601-22feaba",  # the join source
            "20261015-103057-895d555",  # the corrected record
            "joined",
            "0014-psrr-cmrr-evidence-reconciliation",
            "0015-mc-rows-superseded-evidence-across-netlist-change",
            "20261125-103814-7fb5ff0",  # corroborating systematic record
        ):
            self.assertIn(needle, section, msg=f"CMRR section must cite {needle}")

    def test_report_no_longer_calls_the_budget_basis_unqualified_recorded_av0(self):
        self.assertNotIn("At each point's recorded Av0", self.report)

    def test_report_states_both_bases_for_every_published_ratio(self):
        for joined_fig, corrected_fig in (
            ("14.651", "14.285"),
            ("6.374", "6.214"),
            ("9.172", "8.711"),
        ):
            self.assertIn(joined_fig, self.report)
            self.assertIn(
                corrected_fig,
                self.report,
                msg=f"{joined_fig} is published without its corrected-basis value",
            )

    def test_dr0011_carries_the_same_disclosure_as_the_report(self):
        self.assertIn("9.172", self.dr0011)
        for needle in (
            "20260910-221601-22feaba",
            "20261015-103057-895d555",
            "8.711",
            "0014-psrr-cmrr-evidence-reconciliation",
        ):
            self.assertIn(needle, self.dr0011, msg=f"DR-0011 must cite {needle}")
        self.assertNotIn(
            "at the recorded Av0 by a factor of 9.172", self.dr0011
        )


if __name__ == "__main__":
    unittest.main()
