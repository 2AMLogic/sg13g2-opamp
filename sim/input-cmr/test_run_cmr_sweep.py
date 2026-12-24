#!/usr/bin/env python3
"""Offline controls for the replica-geometry guard in run_cmr_sweep.sh, the local input-CMR runner (issue #691).

    python3 -m unittest discover -s sim/input-cmr -p 'test_run_cmr_sweep.py'

The real runner is driven in a throwaway repo tree with no PDK, OSDI build
or ngspice. design/netlist/opamp_core.spice, the replica template,
cmr_analysis.py, the guard (replica_geometry.py) and the runner itself are
the checked-out files; sim/preflight.sh is a stand-in for everything a PDK
install otherwise gates (a one-point grid, the record paths, the
sibling-record lookups, the deck render); and `ngspice` is a stub that
records the deck it was handed and fails (or reaches the first replica
probe). What is under test is admission through the first solver calls:

  * the committed geometry passes the guard, and the solver is reached;
  * XM2 m=2 -> m=1 on the DUT alone, or ng=1 -> ng=2 on the tail replica
    alone, stops the runner with exit 3 before any solver call, names the
    DUT device and the parameter, and reserves no record;
  * a matching drawn geometry (DR-0008's w x m form) on both sides passes,
    and the pair replica's constant-current threshold -- read from the same
    cards -- follows the DUT's pair instead of a second hand-written copy.

None of this is evidence about the circuit; the guard's own reading rules
are test_replica_geometry.py's subject.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
RECORD = "20260101-000000-abc1234"

COPIES = (
    "sim/input-cmr/run_cmr_sweep.sh",
    "sim/input-cmr/cmr_analysis.py",
    "sim/input-cmr/replica_geometry.py",
    "sim/input-cmr/testbench/tb_cmr_mech.spice.tmpl",
    "sim/input-cmr/testbench/tb_cmr.spice.tmpl",
    "design/netlist/opamp_core.spice",
)

# The cards, as committed: DR-0008's drawn form (test_replica_geometry.py
# spells the set out).
XM1 = "XM1 d1 inn tail vss sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
XM2 = "XM2 d2 inp tail vss sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
XM5 = "XM5 tail ibias vss vss sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
XMBIAS = "XMbias ibias ibias vss vss sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
R_PAIR = "XMpairr pdn gpv psn 0 sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
R_TAIL = "XM5r p5 rbx 0 0 sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
R_BIAS = "XMbiasr rbx rbx 0 0 sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"

# The lumped form DR-0008's drawn cards replaced: the same totals in one
# unit. A fixture.
LUMPED = {XM1: XM1.replace("w=1.6u l=0.13u ng=1 m=2", "w=3.2u l=0.13u ng=1 m=1"),
          XM2: XM2.replace("w=1.6u l=0.13u ng=1 m=2", "w=3.2u l=0.13u ng=1 m=1"),
          XM5: XM5.replace("w=1.1u l=0.52u ng=1 m=2", "w=2.2u l=0.52u ng=1 m=1"),
          XMBIAS: XMBIAS.replace("w=1.1u l=0.52u ng=1 m=2", "w=2.2u l=0.52u ng=1 m=1"),
          R_PAIR: R_PAIR.replace("w=1.6u l=0.13u ng=1 m=2", "w=3.2u l=0.13u ng=1 m=1"),
          R_TAIL: R_TAIL.replace("w=1.1u l=0.52u ng=1 m=2", "w=2.2u l=0.52u ng=1 m=1"),
          R_BIAS: R_BIAS.replace("w=1.1u l=0.52u ng=1 m=2", "w=2.2u l=0.52u ng=1 m=1")}

# 100 nA * m*W/L at the committed pair (two 1.6 um units).
COMMITTED_CC = 100e-9 * (2 * 1.6 / 0.13)

# Stand-in for sim/preflight.sh (the real one needs a PDK install and the
# OSDI build): no checks; the functions the runner reaches before its first
# solver call, over a one-point grid; and the variables they and the runner
# read. The record paths are the real function's names (sim/record-paths.sh)
# without its reservation or lock.
STUB_PREFLIGHT = r"""#!/usr/bin/env bash
sg13g2_preflight_require_netlist() { DUT_NETLIST_SRC="${REPO_ROOT}/design/netlist/opamp_core.spice"; }
sg13g2_latest_record_csv() { printf '%s' "${STUB_SIBLING_CSV}"; }
sg13g2_preflight_record_paths() {
  RECORD_ID="20260101-000000-abc1234"
  EXPERIMENT_DIR="${SCRIPT_DIR}"
  SNAPSHOTS_OUT="${EXPERIMENT_DIR}/netlist-snapshots/${RECORD_ID}"
  CORNERS_OUT="${EXPERIMENT_DIR}/corners/${RECORD_ID}"
  RECORDS_DIR="${EXPERIMENT_DIR}/records"
  CSV_OUT="${RECORDS_DIR}/${RECORD_ID}.csv"
  MD_OUT="${RECORDS_DIR}/${RECORD_ID}.md"
  mkdir -p "${SNAPSHOTS_OUT}" "${CORNERS_OUT}" "${RECORDS_DIR}"
  if [[ -n "${STUB_REGENERATED_DUT:-}" ]]; then
    cp "${STUB_REGENERATED_DUT}" "${DUT_NETLIST_SRC}"
  fi
  if [[ -n "${STUB_REGENERATED_SWEEP:-}" ]]; then
    cp "${STUB_REGENERATED_SWEEP}" "${SCRIPT_DIR}/testbench/tb_cmr.spice.tmpl"
  fi
  if [[ -n "${STUB_REGENERATED_REPLICA:-}" ]]; then
    cp "${STUB_REGENERATED_REPLICA}" "${SCRIPT_DIR}/testbench/tb_cmr_mech.spice.tmpl"
  fi
}
sg13g2_render_netlist() {
  if [[ "$1" == "--vcm" ]]; then shift 2; fi
  sed -e "s|@@DUT_NETLIST@@|${DUT_NETLIST_SNAPSHOT}|g" "$1" > "$2"
}
sg13g2_sim_broken() { shift 2; [[ "$1" -ne 0 ]]; }
SG13G2_OSDI_DIR="/stub/osdi"
SG13G2_MOS_CORNERS=(mos_tt)
SG13G2_TEMPS=(27)
SG13G2_VDDS=(1.2)
SG13G2_CL_F="2e-12"
PDK="ihp-sg13g2"
PDK_ROOT="/stub/pdk"
NGSPICE_VERSION="stub-ngspice"
"""

# Record the deck and fail the point. In the template regeneration test,
# return one coarse sample so the solver also reaches its first mech probe.
STUB_NGSPICE = r"""#!/usr/bin/env bash
echo "$2" >> "${STUB_NGSPICE_LOG}"
if [[ -n "${STUB_REGENERATED_REPLICA:-}" && "$2" == *_coarse.spice ]]; then
  csv="${2/netlist-snapshots/corners}"
  printf '0.6 0.6 0.6 0.1 0.6 0.7 0.6 0.7 0.6 0.4 0.6 1e-5\n' > "${csv%.spice}.csv"
  printf '%s\n' 'OP_VOUT 0.6' 'OP_TAIL 0.1' 'OP_VD1 0.7' 'OP_VD2 0.7' 'OP_VIBIAS 0.4' 'OP_IVDD 1e-5'
  exit 0
fi
exit 1
"""

THRESHOLD = re.compile(r"^run_cmr_sweep\.sh: pair-replica constant-current threshold (\S+) A ", re.M)


def _rewrite(path, *swaps):
    """Replace whole cards in a staged file; each (old, new) must match once."""
    text = Path(path).read_text(encoding="utf-8")
    for old, new in swaps:
        if text.count(old) != 1:
            raise AssertionError(f"{text.count(old)} occurrences of {old!r} in {path}")
        text = text.replace(old, new)
    Path(path).write_text(text, encoding="utf-8")


class LocalRunner(unittest.TestCase):
    """The real sim/input-cmr/run_cmr_sweep.sh over a stubbed preamble."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for rel in COPIES:
            dst = self.root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(os.path.join(REPO, rel), dst)
        (self.root / "sim" / "preflight.sh").write_text(STUB_PREFLIGHT, encoding="utf-8")
        self.dut = self.root / "design/netlist/opamp_core.spice"
        self.template = self.root / "sim/input-cmr/testbench/tb_cmr_mech.spice.tmpl"
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        (bin_dir / "ngspice").write_text(STUB_NGSPICE, encoding="utf-8")
        (bin_dir / "ngspice").chmod(0o755)
        self.tmpdir = self.root / "tmp"
        self.tmpdir.mkdir()
        self.solver_log = self.root / "ngspice.log"
        self.sibling = self.root / "sibling.csv"
        self.sibling.write_text("point_id,vtail_dc_v\n", encoding="utf-8")

    def run_sweep(self, **overrides):
        env = {"PATH": f"{self.root / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}",
               "STUB_NGSPICE_LOG": str(self.solver_log), "STUB_SIBLING_CSV": str(self.sibling),
               "TMPDIR": str(self.tmpdir)}
        env.update(overrides)
        r = subprocess.run(["bash", str(self.root / "sim/input-cmr/run_cmr_sweep.sh")], check=False,
                           cwd=str(self.root), env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(list(self.tmpdir.iterdir()), [], r.stderr)
        return r

    def solver_decks(self):
        if not self.solver_log.exists():
            return []
        return [Path(ln).relative_to(self.root).as_posix() for ln in self.solver_log.read_text().splitlines()]

    def reserved(self):
        """Every path a run of this record id created under the bench."""
        bench = self.root / "sim/input-cmr"
        return sorted(p.relative_to(bench).as_posix()
                      for d in ("corners", "netlist-snapshots", "records") for p in (bench / d).rglob(f"{RECORD}*"))

    def threshold(self, r):
        m = THRESHOLD.search(r.stdout)
        self.assertIsNotNone(m, r.stdout)
        return float(m.group(1))

    def assertReached(self, r):
        """The guard passed: the first coarse deck was handed to the solver,
        which the stub fails, so the runner ends with no point passed."""
        coarse = f"sim/input-cmr/netlist-snapshots/{RECORD}/mos_tt_27C_1.2V_coarse.spice"
        self.assertEqual(self.solver_decks(), [coarse], r.stderr)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("no points passed", r.stderr)

    def assertStopped(self, r, *differences):
        """The guard refused: exit 3, each (message, replica card) located
        at that card's line, no solver call and no record reserved."""
        self.assertEqual(r.returncode, 3, r.stderr)
        lines = self.template.read_text(encoding="utf-8").splitlines()
        for needle, card in differences:
            line = next(n for n, ln in enumerate(lines, 1) if ln.startswith(card.split()[0] + " "))
            self.assertRegex(r.stderr, rf"replica_geometry.py: {re.escape(needle)} "
                             rf"\({re.escape(str(self.tmpdir))}/icmr-geometry\.[^/]+/"
                             rf"tb_cmr_mech\.spice\.tmpl:{line}\)")
        self.assertIn("run_cmr_sweep.sh: check the reported differences", r.stderr)
        self.assertIn(str(self.template), r.stderr)
        self.assertIn("Nothing was simulated.", r.stderr)
        self.assertEqual(self.solver_decks(), [], r.stderr)
        self.assertEqual(self.reserved(), [], r.stderr)

    def test_committed_geometry_reaches_the_solver(self):
        r = self.run_sweep()
        self.assertReached(r)
        self.assertEqual(self.threshold(r), COMMITTED_CC)

    def test_changed_dut_terminal_stops_before_reservation_or_solver(self):
        for card, old, new in (
            (XM2, "tail vss", "tail tail"),       # bulk tied to source
            (XM1, "d1 inn", "d2 inn"),            # drain on the other leg
            (XM5, "ibias vss", "ibias tail"),     # source off the rail
            (XMBIAS, "ibias ibias", "ibias inp"),  # gate off the bias node
        ):
            with self.subTest(device=card.split()[0]):
                changed = card.replace(old, new)
                _rewrite(self.dut, (card, changed))
                r = self.run_sweep()
                _rewrite(self.dut, (changed, card))
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn(f"{card.split()[0]} terminals", r.stderr)
                self.assertIn(" ".join(changed.split()[1:5]), r.stderr)
                self.assertIn(" ".join(card.split()[1:5]), r.stderr)
                self.assertEqual(self.solver_decks(), [])
                self.assertEqual(self.reserved(), [])

    def test_dut_multiplicity_alone_stops_before_the_solver(self):
        # One multiplicity changed on the DUT alone: XM2 m=2 -> m=1, the
        # probes left as shipped.
        _rewrite(self.dut, (XM2, XM2.replace("m=2", "m=1")))
        self.assertStopped(self.run_sweep(), ("XM2 m: DUT m=1, replica XMpairr m=2", R_PAIR))

    def test_spaced_multiplicity_stops_before_the_solver(self):
        _rewrite(self.dut, (XM2, XM2.replace("m=2", "m = 1")))
        self.assertStopped(self.run_sweep(), ("XM2 m: DUT m=1, replica XMpairr m=2", R_PAIR))

    def test_commented_multiplicity_stops_before_the_solver(self):
        _rewrite(self.dut, (XM2, XM2.replace("m=2", "m=1 ; was m=2")))
        self.assertStopped(self.run_sweep(), ("XM2 m: DUT m=1, replica XMpairr m=2", R_PAIR))

    def test_params_marker_does_not_hide_a_model_change(self):
        _rewrite(self.dut, (XM1, XM1.replace(" w=", " PARAMS: w=")),
                 (XM2, XM2.replace("nmos w=", "pmos params: w=")))
        _rewrite(self.template, (R_PAIR, R_PAIR.replace(" w=", " params: w=")))
        self.assertStopped(self.run_sweep(),
                           ("XM2 model: DUT sg13_lv_pmos, replica XMpairr sg13_lv_nmos", R_PAIR))

    def test_sweep_template_must_include_the_snapshot(self):
        sweep = self.template.with_name("tb_cmr.spice.tmpl")
        sibling = self.dut.with_name("other.spice")
        shutil.copyfile(self.dut, sibling)
        _rewrite(sibling, (XM2, XM2.replace("m=2", "m=1")))
        _rewrite(sweep, ('.include "@@DUT_NETLIST@@"', f'.include "{sibling}"'))

        r = self.run_sweep()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("@@DUT_NETLIST@@", r.stderr)
        self.assertEqual(self.solver_decks(), [])
        self.assertEqual(self.reserved(), [])

    def test_sweep_template_edit_during_reservation_uses_the_checked_include(self):
        sweep = self.template.with_name("tb_cmr.spice.tmpl")
        updated = self.root / "replacement.tmpl"
        shutil.copyfile(sweep, updated)
        _rewrite(updated, ('.include "@@DUT_NETLIST@@"', f'.include "{self.dut}"'))
        self.assertReached(self.run_sweep(STUB_REGENERATED_SWEEP=str(updated)))
        snapshot = self.root / f"sim/input-cmr/netlist-snapshots/{RECORD}/opamp_core.spice"
        coarse = (self.root / self.solver_decks()[0]).read_text()
        self.assertIn(f'.include "{snapshot}"', coarse)
        self.assertEqual(sweep.read_bytes(), updated.read_bytes())

    def test_regeneration_during_reservation_uses_the_validated_dut(self):
        original = self.dut.read_bytes()
        regenerated = self.root / "regenerated.spice"
        regenerated.write_bytes(original)
        _rewrite(regenerated, (XM1, XM1.replace("w=1.6u", "w=4u")),
                 (XM2, XM2.replace("m=2", "m=1")))

        r = self.run_sweep(STUB_REGENERATED_DUT=str(regenerated))

        self.assertReached(r)
        self.assertEqual(self.dut.read_bytes(), regenerated.read_bytes())
        snapshot = self.root / f"sim/input-cmr/netlist-snapshots/{RECORD}/opamp_core.spice"
        self.assertEqual(snapshot.read_bytes(), original)
        self.assertIn(f'.include "{snapshot}"',
                      (self.root / self.solver_decks()[0]).read_text(encoding="utf-8"))
        self.assertEqual(self.threshold(r), COMMITTED_CC)

    def test_template_edit_during_reservation_uses_the_validated_replica(self):
        original = self.template.read_bytes()
        regenerated = self.root / "regenerated.tmpl"
        regenerated.write_bytes(original)
        _rewrite(regenerated, (R_TAIL, R_TAIL.replace("ng=1", "ng=2")))

        r = self.run_sweep(STUB_REGENERATED_REPLICA=str(regenerated))

        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.template.read_bytes(), regenerated.read_bytes())
        snap = f"sim/input-cmr/netlist-snapshots/{RECORD}/mos_tt_27C_1.2V"
        self.assertEqual(self.solver_decks(), [f"{snap}_coarse.spice", f"{snap}_mech1.spice"], r.stderr)
        self.assertEqual((self.root / f"{snap}_mech1.spice").read_bytes(), original)

    def test_tail_replica_finger_count_alone_stops_before_the_solver(self):
        _rewrite(self.template, (R_TAIL, R_TAIL.replace("ng=1", "ng=2")))
        self.assertStopped(self.run_sweep(), ("XM5 ng: DUT ng=1, replica XM5r ng=2", R_TAIL))

    def test_bias_replica_model_alone_stops_before_the_solver(self):
        _rewrite(self.template, (R_BIAS, R_BIAS.replace("sg13_lv_nmos", "sg13_lv_pmos")))
        self.assertStopped(self.run_sweep(), ("XMbias model: DUT sg13_lv_nmos, replica XMbiasr sg13_lv_pmos", R_BIAS))

    def test_a_card_the_guard_cannot_find_stops_before_the_solver(self):
        # Not a match, and not a geometry difference either: stopped with
        # the reason, without the geometry mismatch message.
        _rewrite(self.template, (R_TAIL, "* " + R_TAIL))
        r = self.run_sweep()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertRegex(r.stderr, rf"replica_geometry.py: XM5r: no card in {re.escape(str(self.tmpdir))}"
                         r"/icmr-geometry\.[^/]+/tb_cmr_mech\.spice\.tmpl")
        self.assertIn(str(self.template), r.stderr)
        self.assertIn("could not be compared", r.stderr)
        self.assertNotIn("check the reported differences", r.stderr)
        self.assertEqual(self.solver_decks(), [], r.stderr)
        self.assertEqual(self.reserved(), [], r.stderr)

    def test_a_pair_resize_on_both_sides_passes_and_moves_the_threshold(self):
        # The guard passes once the replica follows the DUT; the threshold
        # is read from the same cards, so it follows too.
        _rewrite(self.dut, *((c, c.replace("w=1.6u", "w=4u")) for c in (XM1, XM2)))
        _rewrite(self.template, (R_PAIR, R_PAIR.replace("w=1.6u", "w=4u")))
        r = self.run_sweep()
        self.assertReached(r)
        self.assertEqual(self.threshold(r), 100e-9 * (2 * 4 / 0.13))

    def test_matching_lumped_geometry_reaches_the_solver_at_the_same_threshold(self):
        # The lumped form the drawn cards replaced, on both sides: one 3.2 um
        # unit is the 2 x 1.6 um of the committed cards, so the threshold
        # stays where it is (to an ulp).
        _rewrite(self.dut, *((c, LUMPED[c]) for c in (XM1, XM2, XM5, XMBIAS)))
        _rewrite(self.template, *((c, LUMPED[c]) for c in (R_PAIR, R_TAIL, R_BIAS)))
        r = self.run_sweep()
        self.assertReached(r)
        self.assertTrue(math.isclose(self.threshold(r), COMMITTED_CC, rel_tol=1e-15), r.stdout)

    def test_one_side_left_lumped_stops_before_the_solver(self):
        # A DUT still on the lumped cards against the committed (drawn) probes.
        _rewrite(self.dut, *((c, LUMPED[c]) for c in (XM1, XM2, XM5, XMBIAS)))
        self.assertStopped(self.run_sweep(),
                           ("XM1 w: DUT w=3.2u, replica XMpairr w=1.6u", R_PAIR),
                           ("XM2 m: DUT m=1, replica XMpairr m=2", R_PAIR),
                           ("XM5 w: DUT w=2.2u, replica XM5r w=1.1u", R_TAIL),
                           ("XMbias m: DUT m=1, replica XMbiasr m=2", R_BIAS))


if __name__ == "__main__":
    unittest.main()
