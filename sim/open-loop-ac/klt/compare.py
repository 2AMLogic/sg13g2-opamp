#!/usr/bin/env python3
"""Compare the open-loop AC bench's `klt sim` envelopes against the harness record.

Usage:

    compare.py validate --kind {ac,op} <envelope.json>
    compare.py compare --ac <ac.sim.json> --op <op.sim.json> \
        --harness-csv <records/<id>.csv> --harness-ac-dir <corners/<id>/> \
        [--json-out <report.json>] [--provenance key=value ...]
    compare.py note <report.json>

Offline and stdlib-only: it reads committed files and runs no simulator.

`validate` is the gate sim/open-loop-ac/klt/run.sh applies to each envelope
before it is allowed into records/: exactly the 45-point ratified grid, one
corner per (process, temperature, VDD) point, Vcm = VDD/2 at every corner,
every declared measurement present and finite at every corner, no corner
`error`/`inconclusive`, and `coverage.nothing_checked` false with nothing
skipped. An envelope that fails any of these is an incomplete run, not
evidence.

`compare` joins the AC envelope, the OP envelope and the harness record
(sim/open-loop-ac/records/20260910-221601-22feaba.csv) on the full
(process, temperature, VDD) key, refuses anything but the same 45 unique
points on all three sides, and reports per corner and per metric the
difference against a stated tolerance (TOLERANCES below).

The baseline record is a control for its own design netlist only (issue
#761). The netlist each side simulated is identified by the SHA-256 of
design/netlist/opamp_core.spice: as the envelopes' `netlist_closure` record
it, and as the baseline's snapshot holds it
(sim/open-loop-ac/netlist-snapshots/<record id>/opamp_core.spice). For
another netlist no point is joined: the report says so under `not_compared`
with status `not_compared`, naming both netlist identities, and carries the
four rows as klt sim graded them in the envelopes. A side whose identity
cannot be read -- a missing snapshot, an envelope whose closure does not
hash the DUT, or a worker that disagrees with it -- is never reported as
another circuit: it is an input error.

Where an envelope carries batch workers' own netlist digests
(`runner_netlist_closure`), every executing worker's one include must be the
hash the client closure records for the DUT by name.

A `not_compared` report rests on klt sim's grading alone, so each of the four
rows must carry a pass/fail grade against this bench's own limits
(ROW_LIMITS) and a readable worst case.

`note` prints the runner's exit-0 message from a completed report's status.

Exit status:

    0  every comparison within tolerance and every bound verdict agrees,
       or the baseline is a record of another netlist (not compared)
    1  at least one comparison outside tolerance, or a bound verdict that
       disagrees without being explained by the tolerance (report still
       written -- an out-of-tolerance point is reported, never hidden)
    2  inputs unusable: missing/duplicate/extra points, missing or
       non-finite measurements, malformed envelope, a netlist identity
       that cannot be established, or (not compared) a row without a usable
       grade

Comparison tolerances never touch a pass/fail limit. The ratified bounds
(BOUNDS) are graded by `klt sim` itself; this script only reports whether
the two measurement paths agree, and whether they agree about each bound.
"""

from __future__ import annotations

import argparse
import csv
import functools
import json
import math
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional

# The grid, the key helpers, InputError and the envelope gate are shared by
# every sim/*/klt/compare.py: sim/tools/klt_envelope.py (issue #142).
_TOOLS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
import klt_envelope as E  # noqa: E402
from klt_envelope import (  # noqa: E402,F401  (re-exported: tests and callers use C.<name>)
    PROCESSES, TEMPERATURES, SUPPLIES, Key, InputError, expected_keys, make_key, key_str,
)


# ----------------------------------------------------------- measurements
AC_MEASUREMENTS = ("av0_db", "gbw_hz", "phase_at_ugf_rad")
OP_MEASUREMENTS = (
    "ivdd_total_a",
    "vout_dc_v",
    "vd1_dc_v",
    "vd2_dc_v",
    "vtail_dc_v",
    "vibias_dc_v",
    "op_vcm_frac",
    "op_vout_offset_frac",
    "op_vout_rail_frac",
    "op_vd1_rail_frac",
    "op_vd2_rail_frac",
    "op_vtail_rail_frac",
)
OP_SANITY = tuple(m for m in OP_MEASUREMENTS if m.startswith("op_"))
KIND_MEASUREMENTS = {"ac": AC_MEASUREMENTS, "op": OP_MEASUREMENTS}

# The four ratified rows this bench carries (spec/target-spec.md section 2,
# [DR-2]). Copied here only to check that the two paths AGREE about each
# bound; the verdict of record is the envelope's own.
#   row name -> (harness CSV column, comparison metric, "min"/"max", bound)
BOUNDS = {
    "open_loop_dc_gain": ("av0_db", "av0_db", "min", 37.8),
    "gbw": ("gbw_hz", "gbw_hz", "min", 4.74e6),
    "phase_margin": ("pm_deg", "pm_deg", "min", 60.0),
    "quiescent_current": ("ivdd_total_a", "ivdd_total_a", "max", 119.7e-6),
}

# Envelope measurement that carries each row's tool verdict.
ROW_TOOL_MEASUREMENT = {
    "open_loop_dc_gain": ("ac", "av0_db"),
    "gbw": ("ac", "gbw_hz"),
    "phase_margin": ("ac", "phase_at_ugf_rad"),
    "quiescent_current": ("op", "ivdd_total_a"),
}

# The `limits` klt sim must have graded each row's measurement against for that
# grade to speak for the row's bound: the BOUNDS values, with phase margin in
# the envelope's terms (radians of phase = PM - 180 deg; max 0 fails a wrapped
# reading safe, see openloop_ac.request.json).
ROW_LIMITS = {
    "open_loop_dc_gain": {"min": BOUNDS["open_loop_dc_gain"][3]},
    "gbw": {"min": BOUNDS["gbw"][3]},
    "phase_margin": {"min": math.radians(BOUNDS["phase_margin"][3] - 180.0), "max": 0.0},
    "quiescent_current": {"max": BOUNDS["quiescent_current"][3]},
}

# ------------------------------------------------------------- tolerances
# Per-metric comparison tolerance: |tool - harness| <= abs + rel * |harness|.
#
# Basis (README.md "Comparison tolerance" carries the full argument):
#
# * Both paths solve the same circuit at ngspice's DEFAULT solver tolerance
#   (DR-0005: no reltol/abstol/vntol override anywhere in sim/). The solver
#   accepts a DC solution once successive iterates agree to reltol = 1e-3
#   relative (vntol = 1 uV absolute on node voltages), so two hosts' default
#   solves of one circuit may legitimately differ by up to ~1e-3 relative in
#   any DC quantity. DR-0005 measured exactly that magnitude cross-host on
#   this PDK: drain current 9.9e-04 relative between the macOS/aarch64 and
#   Linux/x86_64 default-tolerance gm/ID records. The harness record was
#   produced on macOS/aarch64 ngspice-46; the envelope is produced wherever
#   `klt sim` runs it.
# * The harness CSV prints 6 significant figures (%.6g); ngspice prints the
#   DC node voltages it echoes to 6-7. Quantisation is <= 5e-6 relative, two
#   decades below the solver term, so it is absorbed by it.
# * Propagation to the small-signal rows: Av0 is a product of two stage
#   gains, each a gm/gds ratio of DC-biased devices, so a 1e-3 relative
#   current error moves it by at most ~2e-3 relative -> 20*log10(1.002) =
#   0.017 dB, rounded up to 0.02 dB. GBW (~gm1/Cc) moves ~1e-3; 2e-3 is
#   allowed. Phase margin is set by the ratio of the second pole to GBW; a
#   2e-3 relative shift in that ratio moves PM by ~0.03 deg at this design's
#   ~77 deg; 0.1 deg is allowed.
# * GBW ALSO differs by measurement method, and that part is not a
#   tolerance: ngspice's `.meas ... WHEN vdb(out)=0` interpolates the
#   crossing linearly in FREQUENCY between the two bracketing sweep points;
#   run_pvt_sweep.sh interpolates linearly in log10(frequency) with the same
#   bracketing fraction. The tool value is therefore larger by a one-signed
#   factor that depends only on that fraction (0 <= bias <= 1.657e-3 at 20
#   points/decade). compare.py recomputes that factor per corner from the
#   harness's own committed raw AC sweep (corners/<id>/<point>_ac.csv) and
#   compares against the method-corrected harness value, so the 2e-3 GBW
#   tolerance covers only the solver term. The uncorrected difference is
#   reported alongside it.
# * Phase at the crossing uses the same bracketing fraction in both paths
#   (linear interpolation in the sweep index), so PM has no method term.
TOLERANCES = {
    "av0_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
    "gbw_hz": {"abs": 0.0, "rel": 2e-3, "unit": "Hz"},
    "pm_deg": {"abs": 0.1, "rel": 0.0, "unit": "deg"},
    "ivdd_total_a": {"abs": 0.0, "rel": 1e-3, "unit": "A"},
    "vout_dc_v": {"abs": 1e-6, "rel": 1e-3, "unit": "V"},
    "vd1_dc_v": {"abs": 1e-6, "rel": 1e-3, "unit": "V"},
    "vd2_dc_v": {"abs": 1e-6, "rel": 1e-3, "unit": "V"},
    "vtail_dc_v": {"abs": 1e-6, "rel": 1e-3, "unit": "V"},
    "vibias_dc_v": {"abs": 1e-6, "rel": 1e-3, "unit": "V"},
}
_tol = functools.partial(E.tol, TOLERANCES)

GBW_METHOD_BIAS_MAX = (1 + 10 ** (1 / 20)) / 2 / math.sqrt(10 ** (1 / 20)) - 1


# --------------------------------------------------------------- envelopes
def index_envelope(env: dict, label: str = "envelope", *,
                   kind: str) -> Dict[Key, Dict[str, float]]:
    """Gate one `klt sim` envelope and index its corners by grid key.

    `kind` is keyword-only so the signature matches E.load_envelope's
    `index_fn(env, path, **kw)` call, which is how run_cli forwards --kind.
    """
    return E.index_envelope(env, label, KIND_MEASUREMENTS[kind])


# ----------------------------------------------------------------- harness
#
# Two baseline shapes are accepted. The harness record (run_pvt_sweep.sh) also
# carries the per-point DC node voltages and op_pass; a klt-measured record
# (run_klt_record.sh, summarize_klt.py) carries only the four ratified rows.
# The REQUIRED columns are the four rows; the OPTIONAL ones are compared only
# when the baseline has them in its header.
HARNESS_REQUIRED_COLUMNS = ("av0_db", "gbw_hz", "pm_deg", "ivdd_total_a")
HARNESS_OPTIONAL_COLUMNS = ("vout_dc_v", "vd1_dc_v", "vd2_dc_v", "vtail_dc_v",
                            "vibias_dc_v", "op_pass")


def load_harness_csv(path: str) -> Dict[Key, Dict[str, object]]:
    try:
        with open(path, newline="") as f:
            header = next(csv.reader(f), [])
    except (OSError, csv.Error, UnicodeDecodeError):
        header = []  # the shared loader reports the unreadable file
    # klt-measured records spell ivdd_total_a as iq_a.
    iq = "iq_a" if "ivdd_total_a" not in header and "iq_a" in header else "ivdd_total_a"
    columns = tuple(iq if c == "ivdd_total_a" else c for c in HARNESS_REQUIRED_COLUMNS) + tuple(
        c for c in HARNESS_OPTIONAL_COLUMNS if c in header and c != "op_pass")
    flags = ("op_pass",) if "op_pass" in header else ()
    rows = E.load_harness_csv_rows(path, columns, "harness CSV", flag_columns=flags)
    if iq != "ivdd_total_a":
        for row in rows.values():
            row["ivdd_total_a"] = row.pop(iq)
    return rows


def gbw_method_bias(ac_csv: str) -> float:
    """tool/harness GBW ratio minus 1 for one point, from the raw AC sweep.

    Reproduces run_pvt_sweep.sh's bracketing exactly (first point pair with
    dB[i-1] >= 0 > dB[i]); returns f_lin/f_log - 1 at that fraction.
    """
    freqs: List[float] = []
    dbs: List[float] = []
    with open(ac_csv) as f:
        for line in f:
            parts = line.split()
            if len(parts) < 4:
                continue
            freqs.append(float(parts[0]))
            dbs.append(float(parts[1]))
    for i in range(1, len(dbs)):
        if dbs[i - 1] >= 0.0 > dbs[i]:
            frac = dbs[i - 1] / (dbs[i - 1] - dbs[i])
            f0, f1 = freqs[i - 1], freqs[i]
            f_lin = f0 + frac * (f1 - f0)
            f_log = 10 ** (math.log10(f0) + frac * (math.log10(f1) - math.log10(f0)))
            return f_lin / f_log - 1.0
    raise InputError(f"{ac_csv}: no 0 dB crossing in the raw sweep")


# ------------------------------------------------------- netlist identity
# The design netlist as klt names it in an envelope's netlist closure, and
# the flat snapshot a record under sim/open-loop-ac/records/ was measured
# from (sim/record-paths.sh: <experiment>/netlist-snapshots/<record id>/).
DUT = "design/netlist/opamp_core.spice"
SNAPSHOT_NAME = "opamp_core.spice"


def dut_sha256(env: dict, label: str) -> str:
    """The raw DUT netlist hash an envelope's closure records, held against
    what each executing batch worker reports it simulated."""
    if not isinstance(env, dict) or not isinstance(env.get("environment"), dict):
        raise InputError(f"{label}: no environment block, so no netlist closure")
    closure = E.netlist_closure(env, label)
    if DUT not in closure:
        raise InputError(f"{label}: simulated DUT {DUT} is not in the netlist closure")
    # The bench includes one netlist, the DUT: bind the workers' include digest
    # to the hash recorded under that name, not to a position in the closure.
    check_worker_netlists(env, label, [closure[DUT]])
    return closure[DUT]


def check_worker_netlists(env: dict, label: str, includes: List[str]) -> None:
    """Refuse a batch worker whose include digests are not the client's.

    Envelopes from a local run, or from a runner that predates
    `runner_netlist_closure`, carry no worker evidence and replay on the
    client closure alone. Once any job supplies it, every executing job must.
    """
    remote = env["environment"].get("remote")
    if remote is None:
        return
    if not isinstance(remote, dict):
        raise InputError(f"{label}: malformed batch job metadata")
    fleet = remote.get("fleet")
    jobs = [remote, *fleet] if isinstance(fleet, list) else [remote]
    if any(isinstance(j, dict) and ("runner_netlist_closure" in j
                                    or j.get("netlist_closure_verified_by") == "worker") for j in jobs):
        E.check_runner_netlist_includes(env, label, includes)


def baseline_snapshot(harness_csv: str) -> Path:
    """The DUT snapshot the baseline record was measured from."""
    record = Path(harness_csv)
    return record.parent.parent / "netlist-snapshots" / record.stem / SNAPSHOT_NAME


def baseline_control(ac_env: dict, op_env: dict, harness_csv: str) -> dict:
    """Whether the baseline record is a control for the circuit the two
    envelopes simulated (issue #761): the DUT hash each side records.

    One record, one DUT: the AC and OP envelopes must hash it alike. A side
    whose identity cannot be read is refused, never taken for another circuit.
    """
    ac_hash = dut_sha256(ac_env, "AC envelope")
    op_hash = dut_sha256(op_env, "OP envelope")
    if ac_hash != op_hash:
        raise InputError(f"AC and OP envelopes simulated different DUT netlists: "
                         f"{DUT} hashes to {ac_hash} and {op_hash}")
    snapshot = baseline_snapshot(harness_csv)
    if not snapshot.is_file():
        raise InputError(f"netlist snapshot {snapshot} is missing -- the netlist the baseline "
                         f"{harness_csv} was measured on cannot be identified")
    try:
        baseline_hash = E.sha256_file(snapshot)
    except OSError as e:
        raise InputError(f"netlist snapshot {snapshot} is unreadable ({e})") from e
    return {"baseline": {"record": harness_csv, "netlist": str(snapshot), "sha256": baseline_hash},
            "simulated": {"netlist": DUT, "sha256": ac_hash},
            "same_dut": ac_hash == baseline_hash}


def not_compared(control: dict, ac_env: dict, op_env: dict) -> dict:
    """The report for a run the baseline record's netlist does not cover: no
    point is joined, and the four rows stand on klt sim's grading of the
    envelopes."""
    rows = {}
    for row, (_hcol, _metric, kind, bound) in BOUNDS.items():
        env_kind, env_name = ROW_TOOL_MEASUREMENT[row]
        entry = {"bound": {kind: bound}}
        label = f"{env_kind.upper()} envelope"
        tool = _tool_stanza(ac_env if env_kind == "ac" else op_env, env_name)
        if tool is None or tool["status"] not in ("pass", "fail"):
            raise InputError(f"{label}: no pass/fail grade for {env_name}, "
                             f"so row {row} has no verdict to report")
        _check_row_grade(tool, row, label)
        entry["tool"] = tool
        rows[row] = entry
    return {
        "schema": "sg13g2-opamp/open-loop-ac/klt-compare/1",
        "points_compared": 0,
        "not_compared": [{
            "check": "av0_db, gbw_hz, pm_deg, ivdd_total_a and the DC node voltages, point by point, against the baseline record",
            "baseline": control["baseline"],
            "simulated": control["simulated"],
            "reason": "the baseline record was measured on another design netlist, so its numbers are not this DUT's",
            "stands_on": "klt sim limits on the envelope measurements, graded in the envelopes",
        }],
        "out_of_tolerance": [],
        "bound_verdict_disagreements": [],
        "unexplained_bound_verdict_disagreements": 0,
        "rows": rows,
        "points": [],
        "status": "not_compared",
    }


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_row_grade(tool: dict, row: str, label: str) -> None:
    """Refuse a grade that does not stand for the bound reported beside it."""
    limits, expected = tool["limits"], ROW_LIMITS[row]
    if not (isinstance(limits, dict) and limits.keys() == expected.keys()
            and all(_finite(limits[k]) and math.isclose(limits[k], v, rel_tol=1e-12)
                    for k, v in expected.items())):
        raise InputError(f"{label}: {tool['measurement']} was graded against limits {limits!r}, "
                         f"not row {row}'s {expected}")
    worst = tool["worst_case"]
    if not (isinstance(worst, dict) and isinstance(worst.get("corner_id"), str)
            and _finite(worst.get("value")) and _finite(worst.get("margin"))):
        raise InputError(f"{label}: unusable worst_case for row {row} ({tool['measurement']}): {worst!r}")


# ----------------------------------------------------------------- compare
def _passes(value: float, kind: str, bound: float) -> bool:
    return value >= bound if kind == "min" else value <= bound


def _tool_stanza(env: Optional[dict], env_name: str) -> Optional[dict]:
    """The row.tool stanza an envelope's measurement carries; None without
    an envelope or without that measurement."""
    if env is None:
        return None
    measurements = env.get("measurements")
    for m in measurements if isinstance(measurements, list) else []:
        if isinstance(m, dict) and m.get("name") == env_name:
            return {"measurement": env_name, "status": m.get("status"),
                    "limits": m.get("limits"), "worst_case": m.get("worst_case")}
    return None


def compare(ac: Dict[Key, Dict[str, float]], op: Dict[Key, Dict[str, float]],
            harness: Dict[Key, Dict[str, object]],
            gbw_bias: Optional[Dict[Key, float]] = None,
            ac_env: Optional[dict] = None, op_env: Optional[dict] = None) -> dict:
    problems: List[str] = []
    for label, d in (("ac envelope", ac), ("op envelope", op), ("harness CSV", harness)):
        E.check_grid(d.keys(), label, problems)
    if problems:
        raise InputError("; ".join(problems))

    points = []
    out_of_tol: List[str] = []
    verdict_disagreements: List[dict] = []
    for k in expected_keys():
        h = harness[k]
        tool = {
            "av0_db": ac[k]["av0_db"],
            "gbw_hz": ac[k]["gbw_hz"],
            "pm_deg": 180.0 + math.degrees(ac[k]["phase_at_ugf_rad"]),
            "ivdd_total_a": op[k]["ivdd_total_a"],
            "vout_dc_v": op[k]["vout_dc_v"],
            "vd1_dc_v": op[k]["vd1_dc_v"],
            "vd2_dc_v": op[k]["vd2_dc_v"],
            "vtail_dc_v": op[k]["vtail_dc_v"],
            "vibias_dc_v": op[k]["vibias_dc_v"],
        }
        metrics = {}
        for m, tv in tool.items():
            if m not in h:
                continue  # baseline without this column (klt-measured record)
            hv = float(h[m])
            ref = hv
            entry = {"harness": hv, "tool": tv}
            if m == "gbw_hz" and gbw_bias is not None:
                b = gbw_bias[k]
                ref = hv * (1.0 + b)
                entry["method_bias"] = b
                entry["harness_method_corrected"] = ref
                entry["delta_uncorrected"] = tv - hv
                entry["rel_delta_uncorrected"] = (tv - hv) / hv
            tol = _tol(m, ref)
            delta = tv - ref
            entry.update({
                "delta": delta,
                "rel_delta": delta / ref if ref else None,
                "tolerance": tol,
                "unit": TOLERANCES[m]["unit"],
                "within": abs(delta) <= tol,
            })
            if not entry["within"]:
                out_of_tol.append(f"{key_str(k)} {m}: tool {tv:.9g} vs harness {ref:.9g} "
                                  f"(delta {delta:.3g} {TOLERANCES[m]['unit']}, tolerance {tol:.3g})")
            metrics[m] = entry

        tool_op_pass = all(op[k].get(n + "__status") == "pass" for n in OP_SANITY)
        op_sanity = {"tool_op_sanity_pass": tool_op_pass}
        if "op_pass" in h:
            harness_op_pass = h["op_pass"]
            op_sanity.update({"harness_op_pass": harness_op_pass,
                              "agree": harness_op_pass == tool_op_pass})
        if not tool_op_pass and "op_pass" not in h:
            out_of_tol.append(f"{key_str(k)} op sanity: tool sanity checks fail "
                              "(baseline carries no op_pass to compare against)")
        elif "op_pass" in h and not op_sanity["agree"]:
            out_of_tol.append(f"{key_str(k)} op sanity: harness op_pass={int(h['op_pass'])} vs tool sanity "
                              f"{'pass' if tool_op_pass else 'fail'}")

        rows = {}
        for row, (hcol, metric, kind, bound) in BOUNDS.items():
            env_kind, env_name = ROW_TOOL_MEASUREMENT[row]
            src = ac if env_kind == "ac" else op
            tool_status = src[k].get(env_name + "__status")
            hv = float(h[hcol])
            harness_pass = _passes(hv, kind, bound)
            tool_pass = tool_status == "pass"
            near = abs(hv - bound) <= _tol(metric, hv) + (abs(hv) * GBW_METHOD_BIAS_MAX if metric == "gbw_hz" else 0)
            rows[row] = {"tool_status": tool_status, "harness_pass": harness_pass,
                         "agree": harness_pass == tool_pass, "harness_within_tolerance_of_bound": near}
            if harness_pass != tool_pass:
                verdict_disagreements.append({"point": key_str(k), "row": row, "harness": hv,
                                              "tool_status": tool_status, "bound": bound,
                                              "explained_by_tolerance": near})
        points.append({"point_id": key_str(k), "process": k[0], "temperature_c": k[1], "vdd_v": k[2],
                       "metrics": metrics, "op_sanity": op_sanity, "rows": rows})

    unexplained = [d for d in verdict_disagreements if not d["explained_by_tolerance"]]
    summary_rows = {}
    for row, (hcol, metric, kind, bound) in BOUNDS.items():
        env_kind, env_name = ROW_TOOL_MEASUREMENT[row]
        hvals = [(float(harness[k][hcol]), k) for k in expected_keys()]
        hw = min(hvals) if kind == "min" else max(hvals)
        entry = {"bound": {kind: bound}, "harness_worst": {"point": key_str(hw[1]), "value": hw[0],
                                                           "verdict": "pass" if _passes(hw[0], kind, bound) else "fail"}}
        env = ac_env if env_kind == "ac" else op_env
        tool = _tool_stanza(env, env_name)
        if tool is not None:
            # The text summary reads into worst_case after the report is written.
            if not isinstance(tool["worst_case"], (dict, type(None))):
                raise InputError(f"{env_kind.upper()} envelope: unusable worst_case for row {row} "
                                 f"({env_name}): {tool['worst_case']!r}")
            entry["tool"] = tool
        summary_rows[row] = entry

    return {
        "schema": "sg13g2-opamp/open-loop-ac/klt-compare/1",
        "points_compared": len(points),
        "tolerances": TOLERANCES,
        "gbw_method_bias_bound": GBW_METHOD_BIAS_MAX,
        "out_of_tolerance": out_of_tol,
        "bound_verdict_disagreements": verdict_disagreements,
        "unexplained_bound_verdict_disagreements": len(unexplained),
        "rows": summary_rows,
        "points": points,
        "status": "agree" if not out_of_tol and not unexplained else "disagree",
    }


def _text_summary(rep: dict) -> str:
    compared = rep["points_compared"] > 0
    lines = [f"compare: {rep['points_compared']} points, status {rep['status']}" if compared
             else f"compare: no point compared, status {rep['status']}"]
    for row, e in rep["rows"].items():
        t = e.get("tool", {})
        wc = t.get("worst_case") or {}
        line = (f"  {row:18s} bound {e['bound']}: tool {t.get('status')} "
                f"(worst {wc.get('corner_id')} = {wc.get('value')}, margin {wc.get('margin')})")
        if compared:
            hw = e["harness_worst"]
            line += f"; harness worst {hw['point']} = {hw['value']:.6g} ({hw['verdict']})"
        lines.append(line)
    for n in rep.get("not_compared", ()):
        lines.append(f"  NOT COMPARED: {n['check']}: {n['reason']} (baseline {n['baseline']['netlist']} "
                     f"sha256 {n['baseline']['sha256']}; simulated {n['simulated']['netlist']} "
                     f"sha256 {n['simulated']['sha256']}; no tolerance applied -- the bounds stand on "
                     f"klt sim's grading of the envelopes)")
    return "\n".join(E.summary_tail(lines, rep))


def _run(a, ac: Dict[Key, Dict[str, float]], ac_env: dict) -> dict:
    """compare's body: the AC envelope is already gated; the baseline must be
    a control for the envelopes' netlist before anything is joined. The record
    itself must be usable either way: the report names and hashes it."""
    op_env, op = E.load_envelope(a.op, index_envelope, kind="op")
    control = baseline_control(ac_env, op_env, a.harness_csv)
    harness = load_harness_csv(a.harness_csv)
    if not control["same_dut"]:
        return not_compared(control, ac_env, op_env)
    bias = None if not a.harness_ac_dir else {
        k: gbw_method_bias(os.path.join(a.harness_ac_dir, f"{key_str(k)}_ac.csv"))
        for k in expected_keys()}
    return compare(ac, op, harness, bias, ac_env, op_env)


def note(argv: List[str]) -> int:
    """Print the runner's exit-0 note for a completed comparison, read off the
    report's own status: 0 printed, 2 the report gives no exit-0 note."""
    ap = argparse.ArgumentParser(description="print the runner's closing note for a compare report")
    ap.add_argument("report")
    a = ap.parse_args(argv)
    try:
        with open(a.report) as f:
            rep = json.load(f)
        if rep["status"] == "agree":
            print("all points within tolerance")
        elif rep["status"] == "not_compared":
            print(f"NOT compared with baseline {rep['provenance']['baseline_record']}, a record of another "
                  "design netlist; the bounds stand on klt sim's grading of the envelopes")
        else:
            raise ValueError(f"status {rep['status']!r}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"compare.py: {a.report}: no closing note ({exc})", file=sys.stderr)
        return 2
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "note":
        return note(argv[1:])
    return E.run_cli(
        argv, description=__doc__.split("\n\n")[0],
        compare_help="join both envelopes with the harness record",
        envelope_flag="--ac", envelope_key="ac_envelope",
        harness_args=(("--op", {"required": True}), ("--harness-csv", {"required": True}),
                      ("--harness-ac-dir", {"default": None, "help":
                       "the harness record's corners/<id>/ directory (raw *_ac.csv sweeps); "
                       "omit when the baseline is itself a klt-measured record (same .meas "
                       "interpolation, so no GBW method bias to correct)"})),
        validate_args=(("--kind", {"choices": ("ac", "op"), "required": True, "help":
                      "which measurement set `validate` gates"}),),
        compare_index_kw={"kind": "ac"},
        index_fn=index_envelope,
        run=_run,
        inputs=(("op_envelope", "op", True), ("harness_csv", "harness_csv", True),
                ("harness_ac_dir", "harness_ac_dir", False)),
        summary=_text_summary, ok_statuses=("agree", "not_compared"))


if __name__ == "__main__":
    sys.exit(main())
