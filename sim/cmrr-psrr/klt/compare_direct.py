#!/usr/bin/env python3
"""Cross-check the direct PSRR `klt sim` envelope against the two-envelope join (issue #307).

Usage:

    compare_direct.py validate <direct.sim.json>
    compare_direct.py compare --envelope <direct.sim.json> --join-record <records/*.compare.json> \
        [--json-out <report.json>] [--provenance key=value ...]
    compare_direct.py applies --envelope <direct.sim.json> --join-record <records/*.compare.json>

Offline and stdlib-only. psrr_direct.request.json measures PSRR = Av0 - Avs0
as ONE derived measurement (two DUT copies in one deck) and grades the
ratified bound itself. `compare` checks it, at all 45 points, against the
committed join of the two single-excitation envelopes (compare.py's
`.compare.json`: `points[].row.tool_psrr_db`, the joined Av0 and the Avs0 tool
value), and checks that both agree on the bound verdict. A disagreement is
reported (exit 1, report still written), never hidden.

The join record is a control for its own circuit only (issue #716). The harness
CSV it names (`inputs.harness_csv.path`, repo-relative) identifies that circuit
through its netlist snapshot, and the envelope's DUT must be an identified
netlist (compare_cmrr_direct.simulated_netlist). For another circuit no point
is compared with the join: the report says so under `not_compared` with status
`not_compared` (exit 0) and carries the bound as klt sim graded it in the
envelope. `applies` answers the same question for the runner's exit-0 note:
0 the join is a control, 1 it is not, 2 the inputs cannot tell.

Exit status: 0 agree, or not compared; 1 outside tolerance / verdict disagrees;
2 inputs unusable.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.normpath(os.path.join(HERE, "..", "..", "tools"))
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
if HERE not in sys.path:
    sys.path.append(HERE)
import klt_envelope as E  # noqa: E402
from klt_envelope import InputError, Key, make_key, key_str  # noqa: E402
from compare_cmrr_direct import REPO, _shown, baseline_control, dut_sha256  # noqa: E402

MEASUREMENTS = ("av0_db", "avs0_db", "psrr_db", "psrr_plateau_delta_db")
PSRR_BOUND_DB = 1.87
REJECT_STATUSES = ("skipped", "error", "inconclusive", "not_checked")

# |direct - join| <= abs, in dB. Basis: the same two circuits and the same
# ngspice default tolerance (DR-0005) solved in one deck instead of two, so the
# only difference is solver-host noise (DR-0005's 9.9e-4 relative current
# difference moves a gain by under 0.017 dB; rounded to 0.02 dB, the tolerance
# every other cross-check in this directory uses). A one-corner local probe
# agreed with the join to 5e-8 dB.
TOLERANCES = {
    "psrr_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
    "av0_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
    "avs0_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
}


def index_envelope(env: dict, label: str = "envelope") -> Dict[Key, Dict[str, object]]:
    return E.index_envelope(env, label, MEASUREMENTS, reject_statuses=REJECT_STATUSES)


def load_join(path: str) -> Dict[Key, Dict[str, float]]:
    with open(path) as f:
        rec = json.load(f)
    out: Dict[Key, Dict[str, float]] = {}
    for p in rec.get("points") or []:
        k = make_key(p["process"], p["temperature_c"], p["vdd_v"])
        if k in out:
            raise InputError(f"{path}: duplicate point {key_str(k)}")
        try:
            out[k] = {"psrr_db": float(p["row"]["tool_psrr_db"]), "av0_db": float(p["av0_db_joined"]),
                      "avs0_db": float(p["metrics"]["avs0_db"]["tool"])}
        except (KeyError, TypeError, ValueError) as e:
            raise InputError(f"{path}: point {key_str(k)} lacks a joined value ({e!r})")
    missing = set(E.expected_keys()) - set(out)
    if missing or len(out) != 45:
        raise InputError(f"{path}: join record is not the 45-point grid ({len(out)} points, {len(missing)} missing)")
    return out


def compare(tool: Dict[Key, Dict[str, object]], join: Dict[Key, Dict[str, float]]) -> dict:
    points: List[dict] = []
    oot: List[str] = []
    disagree: List[str] = []
    for k in E.expected_keys():
        t, j = tool[k], join[k]
        metrics = {}
        for m, tb in TOLERANCES.items():
            d = float(t[m]) - j[m]
            ok = abs(d) <= E.tol(TOLERANCES, m, j[m])
            metrics[m] = {"join": j[m], "direct": t[m], "delta": d, "tolerance": tb["abs"], "unit": "dB", "within": ok}
            if not ok:
                oot.append(f"{key_str(k)} {m}: direct {t[m]:.6g} vs join {j[m]:.6g} (delta {d:.3g} dB)")
        dp, jp = float(t["psrr_db"]) >= PSRR_BOUND_DB, j["psrr_db"] >= PSRR_BOUND_DB
        near = abs(j["psrr_db"] - PSRR_BOUND_DB) <= TOLERANCES["psrr_db"]["abs"]
        if dp != jp and not near:
            disagree.append(f"{key_str(k)}: direct {'pass' if dp else 'fail'} vs join {'pass' if jp else 'fail'}")
        points.append({"point_id": key_str(k), "process": k[0], "temperature_c": k[1], "vdd_v": k[2],
                       "metrics": metrics, "direct_pass": dp, "join_pass": jp})

    def worst(src):
        pt = min(points, key=lambda p: p["metrics"]["psrr_db"][src])
        return {"point": pt["point_id"], "value": pt["metrics"]["psrr_db"][src], "verdict": "pass" if pt["metrics"]["psrr_db"][src] >= PSRR_BOUND_DB else "fail"}

    maxd = max(points, key=lambda p: abs(p["metrics"]["psrr_db"]["delta"]))
    return {"points_compared": len(points), "tolerances": TOLERANCES,
            "out_of_tolerance": oot, "bound_verdict_disagreements": disagree,
            "row": {"bound": {"min": PSRR_BOUND_DB, "unit": "dB"}, "direct_worst": worst("direct"), "join_worst": worst("join"),
                    "max_abs_psrr_delta_db": abs(maxd["metrics"]["psrr_db"]["delta"]), "max_abs_psrr_delta_point": maxd["point_id"],
                    "plateau_delta_worst_db": max(float(tool[k]["psrr_plateau_delta_db"]) for k in tool),
                    "verdict_source": "klt sim limits.min on the derived psrr_db measurement"},
            "points": points, "status": "agree" if not (oot or disagree) else "disagree"}


def join_control(path: str, envelope: dict, label: str) -> dict:
    """The join record as a fixed baseline. The harness CSV it names
    (`inputs.harness_csv.path`, as a runner recorded it: repo-relative) identifies the
    circuit the join belongs to through that record's netlist snapshot."""
    try:
        with open(path) as f:
            rec = json.load(f)
    except (OSError, ValueError) as exc:
        raise InputError(f"{label}: unreadable join record {path} ({exc})") from exc
    inputs = rec.get("inputs") if isinstance(rec, dict) else None
    named = inputs.get("harness_csv") if isinstance(inputs, dict) else None
    csv = named.get("path") if isinstance(named, dict) else None
    if not isinstance(csv, str) or not csv:
        raise InputError(f"{label}: join record {path} does not name its harness CSV "
                         "(inputs.harness_csv.path) -- its circuit cannot be identified")
    csv = Path(csv)
    return baseline_control(dut_sha256(envelope, label), csv if csv.is_absolute() else REPO / csv, label)


def not_compared(tool: Dict[Key, Dict[str, object]], control: dict, join_record: str) -> dict:
    """The report for an envelope the join record's circuit does not cover: no point is
    compared with the join, and the bound stands on klt sim's grading of the envelope."""
    low = min(tool, key=lambda k: float(tool[k]["psrr_db"]))
    return {"points_compared": 0,
            "not_compared": [{
                "check": "psrr_db, av0_db and avs0_db against the two-envelope join",
                "baseline": join_record, "baseline_circuit": _shown(control["circuit"]),
                "identified_by": control["record"], "simulated_circuit": _shown(control["simulated"]),
                "tolerance_db": TOLERANCES["psrr_db"]["abs"],
                "reason": "the baseline simulated another circuit, so its gains are not this DUT's",
                "stands_on": "klt sim limits.min on the derived psrr_db measurement, graded in the envelope"}],
            "row": {"bound": {"min": PSRR_BOUND_DB, "unit": "dB"},
                    "direct_worst": {"point": key_str(low), "value": float(tool[low]["psrr_db"]),
                                     "verdict": "pass" if float(tool[low]["psrr_db"]) >= PSRR_BOUND_DB else "fail"},
                    "plateau_delta_worst_db": max(float(tool[k]["psrr_plateau_delta_db"]) for k in tool),
                    "verdict_source": "klt sim limits.min on the derived psrr_db measurement"},
            "status": "not_compared"}


def _summary(rep: dict) -> str:
    r = rep["row"]
    if rep["points_compared"]:
        lines = [f"compare: {rep['points_compared']} points, status {rep['status']}",
                 f"  PSRR >= {r['bound']['min']} dB: direct worst {r['direct_worst']['point']} = {r['direct_worst']['value']:.6g} "
                 f"({r['direct_worst']['verdict']}); join worst {r['join_worst']['point']} = {r['join_worst']['value']:.6g} ({r['join_worst']['verdict']})",
                 f"  max |direct - join| {r['max_abs_psrr_delta_db']:.3g} dB at {r['max_abs_psrr_delta_point']}; worst plateau delta {r['plateau_delta_worst_db']:.3g} dB"]
    else:
        direct = r["direct_worst"]
        lines = [f"compare: no point compared, status {rep['status']}",
                 f"  PSRR >= {r['bound']['min']} dB, graded by klt sim in the envelope: direct worst "
                 f"{direct['point']} = {direct['value']:.6g} ({direct['verdict']}); "
                 f"worst plateau delta {r['plateau_delta_worst_db']:.3g} dB"]
    lines.extend(f"  NOT COMPARED: {n['check']}: {n['reason']} "
                 f"({n['baseline_circuit']}; tolerance {n['tolerance_db']:g} dB not applied)"
                 for n in rep.get("not_compared", ()))
    return "\n".join(E.summary_tail(lines, rep) if rep["points_compared"] else lines)


def _run(a, tool, env) -> dict:
    control = join_control(a.join_record, env, "direct envelope")
    if not control["same_circuit"]:
        return not_compared(tool, control, a.join_record)
    return compare(tool, load_join(a.join_record))


def applies(argv: List[str]) -> int:
    """Tell a runner whether the join record is a control for its envelope's circuit."""
    ap = argparse.ArgumentParser(
        description="say whether the join record is a control for the envelope's circuit: 0 it is, 1 it is not, 2 unusable")
    ap.add_argument("--envelope", required=True)
    ap.add_argument("--join-record", required=True)
    a = ap.parse_args(argv)
    try:
        control = join_control(a.join_record, E.read_envelope(a.envelope), "direct envelope")
    except InputError as exc:
        print(f"compare.py: {exc}", file=sys.stderr)
        return 2
    print(f"{'compared' if control['same_circuit'] else 'not compared'}: the join record {a.join_record} is a record of "
          f"the circuit of {_shown(control['circuit'])}; this envelope simulated {_shown(control['simulated'])}")
    return 0 if control["same_circuit"] else 1


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "applies":
        return applies(argv[1:])
    return E.run_cli(argv, description=__doc__.split("\n\n")[0], compare_help="cross-check against the two-envelope join",
                     harness_args=(("--join-record", {"required": True}),), index_fn=index_envelope, run=_run,
                     inputs=(("join_record", "join_record", True),), summary=_summary,
                     ok_statuses=("agree", "not_compared"))


if __name__ == "__main__":
    sys.exit(main())
