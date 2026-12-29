"""Negative controls for lvs_reference.py's freshness check.

Run: python3 -m unittest discover -s layout/opamp_core -p 'test_lvs_reference.py' -v
Needs only the `klayout` python module (generate.py imports it); no PDK, klt
or simulator. Never writes to the repo.
"""
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate as gen  # noqa: E402
import lvs_reference as lr  # noqa: E402


class ReferenceFreshnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def mutated_netlist(self, pattern: str, repl: str) -> Path:
        text = gen.NETLIST_PATH.read_text(encoding="utf-8")
        new, n = re.subn(pattern, repl, text, count=1, flags=re.M)
        self.assertEqual(n, 1, f"mutation {pattern!r} did not apply")
        path = self.tmp / "opamp_core.spice"
        path.write_text(new, encoding="utf-8")
        return path

    def build_against(self, path: Path) -> str:
        real = lr.verify_against_netlist
        with mock.patch.object(lr, "verify_against_netlist", lambda: real(path)):
            return lr.build_reference()

    def test_committed_reference_is_current(self):
        self.assertEqual(
            lr.build_reference(), lr.REFERENCE_PATH.read_text(encoding="utf-8")
        )

    def test_unchanged_netlist_copy_builds(self):
        path = self.tmp / "copy.spice"
        shutil.copy2(gen.NETLIST_PATH, path)
        self.assertEqual(self.build_against(path), lr.build_reference())

    def test_reference_lists_no_dummy_cards(self):
        """klt (>= 0.9.0) drops devices under the deck's dummy marker layer at
        extraction, so a card for a matched array's dummy column has no layout
        partner and would turn the compare into a mismatch."""
        cards = [
            line
            for line in lr.build_reference().splitlines()
            if line and not line.startswith(("*", "."))
        ]
        self.assertEqual([c for c in cards if "_dummy" in c], [])
        expected = (
            sum(gen.UNITS_PER_DEVICE * 2 for _pair in gen.PAIRS)
            + sum(dev.fingers for dev in gen.FOLDED)
            + 2  # the Miller cap and the nulling resistor
        )
        self.assertEqual(len(cards), expected)

    def test_changed_device_width_is_refused(self):
        # XM5's first `W=` value is scaled; tables/reference are untouched.
        path = self.mutated_netlist(
            r"^(XM5\b[^\n]*?\bw=)([0-9.]+)", r"\g<1>9"
        )
        with self.assertRaises(SystemExit) as cm:
            self.build_against(path)
        self.assertIn("disagree", str(cm.exception))

    def test_changed_device_net_is_refused(self):
        path = self.mutated_netlist(r"^(XM1\s+\S+\s+\S+)\s+\S+", r"\g<1> vdd")
        with self.assertRaises(SystemExit) as cm:
            self.build_against(path)
        self.assertIn("disagree", str(cm.exception))

    # --- unit geometry (DR 0008: the schematic carries the drawn fingering) ---

    def test_every_mos_card_is_the_drawn_unit(self):
        for pair in gen.PAIRS:
            for inst in (pair.inst_a, pair.inst_b):
                self.assertEqual(gen.unit_geometry(inst), gen.drawn_form(inst), inst)
        for dev in gen.FOLDED:
            self.assertEqual(gen.unit_geometry(dev.inst), gen.drawn_form(dev.inst), dev.inst)

    def test_lumped_card_of_the_right_total_width_is_refused(self):
        path = self.mutated_netlist(
            r"^(XM7\b[^\n]*?)w=11\.9u l=0\.52u ng=7 m=1", r"\g<1>w=11.9u l=0.52u ng=1 m=1"
        )
        self.assertEqual(
            gen.verify_against_netlist(path),
            ["XM7: netlist sets ng=1, but this layout draws XM7 as w=11.9 um ng=7 m=1"],
        )

    def test_parallel_multiplier_is_held_to_the_drawn_unit_count(self):
        path = self.mutated_netlist(r"^(XM5\b[^\n]*?\bm=)2$", r"\g<1>3")
        self.assertEqual(
            gen.verify_against_netlist(path),
            ["XM5: netlist sets m=3, but this layout draws XM5 as w=1.1 um ng=1 m=2"],
        )

    def test_finger_count_is_held_to_the_drawn_split(self):
        path = self.mutated_netlist(r"^(XM6\b[^\n]*?\bng=)12( m=1)$", r"\g<1>6\g<2>")
        self.assertEqual(
            gen.verify_against_netlist(path),
            ["XM6: netlist sets ng=6, but this layout draws XM6 as w=33 um ng=12 m=1"],
        )

    def test_unparseable_geometry_is_refused(self):
        path = self.mutated_netlist(r"^(XM1\b[^\n]*?\bw=)1\.6u", r"\g<1>x")
        problems = gen.verify_against_netlist(path)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("XM1: netlist w=x", problems[0])

    def test_reference_expands_each_card_s_own_ng_and_m(self):
        text = lr.build_reference()
        cards = [ln for ln in text.splitlines() if ln.startswith("M")]
        # 33 devices = 31 MOS cards (12 pair units, 19 fingers) + Cc + Rz; the
        # arrays' dummy columns are not listed (klt drops them at extraction)
        passives = sum(ln.startswith(("Cc ", "Rz ")) for ln in text.splitlines())
        self.assertEqual(len(cards) + passives, 33)
        self.assertEqual([c for c in cards if "_dummy" in c], [])
        for inst, length, width, count in (
            ("M5", "0.52", "1.1", 2), ("Mb", "0.52", "1.1", 2),
            ("M7", "0.52", "1.7", 7), ("M6", "1.04", "2.75", 12),
        ):
            own = [ln for ln in cards if ln.startswith(inst)]
            self.assertEqual(len(own), count, inst)
            for ln in own:
                self.assertTrue(ln.endswith(f"L={length}U W={width}U"), (inst, ln))


if __name__ == "__main__":
    unittest.main()
