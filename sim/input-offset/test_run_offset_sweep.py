"""Exercise the deterministic coarse-to-fine loop with offline sweep files."""

import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


class CoarseSweep(unittest.TestCase):
    def test_bad_points_are_recorded_and_later_crossings_reach_fine_pass(self):
        cases = {
            "zero": "-0.01 0.2\n0.01 0.4\n",
            "multiple": "-0.01 0.2\n0 1.0\n0.01 0.2\n",
            "nonfinite": "-0.03 nan\n-0.02 0.2\n0.02 1.0\n",
            "malformed": "-0.03 bad\n-0.02 0.2\n0.02 1.0\n",
            "overflow": "-1e308 -1e308\n1e308 1e308\n",
            "valid": "0 0.6\n0.01 1.0\n",
            "outside": "0.091 0.6\n0.092 1.0\n",
        }
        # Use the runner's grid loop through the fine solver call. The coarse
        # outputs already exist, so the netlist renderer and solver are stubs.
        runner = (HERE / "run_offset_sweep.sh").read_text()
        loop = runner[runner.index("COARSE_START=") : runner.index("# --- pass 3:")]
        harness = (
            r"""
set -euo pipefail
SCRIPT_DIR=$1
shift
EXPERIMENT_DIR=$SCRIPT_DIR
CORNERS_OUT=$PWD
SNAPSHOTS_OUT=$PWD
CSV_OUT=$PWD/offset.csv
CORNERS=("$@")
TEMPS=(27)
VDDS=(1.20)
sg13g2_render_netlist() { :; }
ngspice() { echo "$point_id ${vos_coarse:-}"; }
sg13g2_sim_broken() { return 1; }
"""
            + loop
            + r"""
    done
  done
done
printf '%s\n' "${sim_fail_points[@]}"
"""
        )
        with tempfile.TemporaryDirectory() as tmp:
            for corner, data in cases.items():
                (Path(tmp) / f"{corner}_27C_1.20V_null_coarse.csv").write_text(data)
            run = subprocess.run(
                ["bash", "-c", harness, "coarse-test", str(HERE), *cases],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            fine_logs = sorted(Path(tmp).glob("*_null_fine.log"))
            self.assertEqual(
                [log.read_text().strip() for log in fine_logs],
                [
                    "outside_27C_1.20V 0.091",
                    "valid_27C_1.20V 0",
                ],
            )
        self.assertEqual(
            run.stdout.splitlines(),
            [
                "zero_27C_1.20V:coarse_crossings=0",
                "multiple_27C_1.20V:coarse_crossings=2",
                "nonfinite_27C_1.20V:coarse_nonfinite_sweep_data",
                "malformed_27C_1.20V:coarse_malformed_sweep_token",
                "overflow_27C_1.20V:coarse_nonfinite_offset",
            ],
        )


if __name__ == "__main__":
    unittest.main()
