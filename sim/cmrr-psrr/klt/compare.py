#!/usr/bin/env python3
"""Compare the PSRR supply-gain `klt sim` envelope against the harness record.

Usage:

    compare.py validate <envelope.json>
    compare.py compare --envelope <psrr.sim.json> --harness-csv <cmrr-psrr record.csv> \
        (--openloop-envelope <open-loop-ac ac.sim.json> | --openloop-csv <open-loop-ac record.csv>) \
        [--openloop-csv <open-loop-ac record.csv>  (cross-check when an envelope is the source)] \
        [--json-out <report.json>] [--provenance key=value ...]

Offline and stdlib-only: it reads committed files and runs no simulator.

What the envelope is, and is not. psrr.request.json measures ONE excitation: the
supply-to-output gain Avs (Vdd carries `ac 1`). PSRR = Av0 - Avs0 (dB) also
needs the differential gain Av0 of the same point, a different excitation that
one AC solve cannot carry. `compare` therefore joins the same-point Av0 on the
full (process, temperature, VDD) key and applies the ratified bound offline.
Av0 comes from the committed open-loop `klt sim` AC envelope
(--openloop-envelope, measurement `av0_db`; issue #99), so both operands are
`klt sim` outputs; --openloop-csv (the open-loop harness record) is the legacy
source and, when given beside an envelope, a cross-check: the per-point
envelope-joined vs CSV-joined PSRR is reported in `av0_join`. The PSRR verdict
is this script's, not `klt sim`'s: the only limit the tool grades is the
harness's flat-shelf plateau guard.

`validate` is the gate a supply-gain envelope must pass before it may enter
records/ (applied by hand: the two-envelope runner that applied it, run.sh, is
retired, #727): exactly the 45-point ratified grid, one corner per (process,
temperature, VDD), Vcm = VDD/2 at every corner, every declared measurement
present and finite once, no corner `error` / `inconclusive`, and
`coverage.nothing_checked` false with nothing skipped. A bound miss is NOT a
validation failure: a miss is a result.

`compare` refuses anything but the same 45 unique points on all three inputs,
fails closed if the same-point Av0 or Avs is absent or non-finite, and reports
per point and metric the difference against a stated tolerance (TOLERANCES).
Exit status:

    0  every comparison within tolerance and every verdict agrees
    1  at least one comparison outside tolerance, or a verdict that disagrees
       without being explained by the tolerance (report still written)
    2  inputs unusable: missing/duplicate/extra points, missing or non-finite
       values, malformed envelope
"""

from __future__ import annotations

import functools
import math
import os
import sys
from typing import Dict, Iterable, List, Optional

# The grid, the key helpers, InputError and the envelope gate are shared by
# every sim/*/klt/compare.py: sim/tools/klt_envelope.py (issue #142).
_TOOLS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)
import klt_envelope as E  # noqa: E402
from klt_envelope import (  # noqa: E402,F401  (re-exported: tests and callers use C.<name>)
    PROCESSES, TEMPERATURES, SUPPLIES, Key, InputError, expected_keys, make_key, key_str,
)


# Everything psrr.request.json reports.
MEASUREMENTS = ("avs0_db", "avs_plateau_db", "avs_plateau_delta_db", "avs_1khz_db")

# Ratified row (spec/target-spec.md section 2, [DR-2]): PSRR+ >= 1.87 dB
# worst-case, DC shelf. Copied only so this script can apply it to the joined
# value; the spec is the source of truth.
PSRR_BOUND_DB = 1.87
# The harness's flat-shelf guard, which the request carries as its one limit.
PLATEAU_LIMIT_DB = 0.05

# Per-metric tolerance: |tool - harness| <= abs + rel * |harness|.
#
# Basis (README.md "The `klt sim` path" has the argument):
# * Same circuit, same sweep, same ngspice default tolerance (DR-0005). DR-0005
#   measured a 9.9e-4 relative drain-current difference between the harness
#   host (macOS/aarch64 ngspice-46) and Linux/x86_64. A gain moves at most about
#   2x that relative amount: 20*log10(1 + 2e-3) = 0.017 dB, rounded up to 0.02 dB.
# * Measurement method: both paths read vdb(out) at 10 mHz / 0.1 Hz / 1 kHz of the
#   same `ac dec 20 10m 1g` sweep (ngspice `.meas find ... at=` interpolates in
#   the swept grid; the harness reads the wrdata sample). The one-corner
#   prototype on this host agreed with the CSV to its 6 significant digits.
#   MEASURED (records/20261010-094256-469573d.compare.json, real 45-point
#   fleet envelope): the largest |tool - harness| is 4.96e-5 dB on avs0_db/psrr_db,
#   4.93e-5 dB on avs_1khz_db and 8.8e-8 dB on the plateau delta, i.e. the harness
#   CSV's own print precision. The tolerances below are kept at their argued,
#   conservative values (about 400x the measured spread); they never touch a
#   pass/fail limit.
# * The plateau delta is a difference of two nearly equal numbers: 0.005 dB abs.
# * psrr_db = av0 - avs0 where av0 is the SAME committed number on both sides, so
#   it carries the avs0 tolerance exactly.
TOLERANCES = {
    "avs0_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
    "avs_1khz_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
    "avs_plateau_delta_db": {"abs": 0.005, "rel": 0.0, "unit": "dB"},
    "psrr_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
    "psrr_1khz_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
    # Av0 from the open-loop envelope vs the open-loop harness CSV: the same
    # bench on two hosts (DR-0005), the same 0.02 dB argument as avs0_db.
    # MEASURED (sim/open-loop-ac/klt/records/20261016-161057-8caa272.compare.json):
    # largest |envelope - CSV| 4.95e-5 dB, the CSV's print precision. PSRR is
    # Av0 - Avs0 with Avs0 common to both joins, so its envelope-vs-CSV
    # difference IS the Av0 difference and carries the same tolerance.
    "av0_db": {"abs": 0.02, "rel": 0.0, "unit": "dB"},
}


# --------------------------------------------------------------- envelopes
# Measurement statuses whose value is unusable whatever its number.
REJECT_STATUSES = ("skipped", "error", "inconclusive", "not_checked")


def index_envelope(env: dict, label: str = "envelope") -> Dict[Key, Dict[str, object]]:
    """The shared envelope gate (klt_envelope.index_envelope), additionally
    refusing a measurement whose status is in REJECT_STATUSES."""
    return E.index_envelope(env, label, MEASUREMENTS, reject_statuses=REJECT_STATUSES)


def index_openloop_envelope(env: dict, label: str = "open-loop envelope") -> Dict[Key, Dict[str, object]]:
    """The open-loop `klt sim` AC envelope as an Av0 source: the shared gate with
    `av0_db` required once, finite and not skipped/errored/inconclusive per
    corner. The measurement's own pass/fail status is not a defect here (a
    verdict on Av0 is the open-loop bench's, not this join's)."""
    return E.index_envelope(env, label, ("av0_db",), reject_statuses=REJECT_STATUSES)


# ------------------------------------------------------------- CSV records
def _load_csv(path: str, columns: Iterable[str], label: str) -> Dict[Key, Dict[str, float]]:
    return E.load_harness_csv_rows(path, columns, label)  # type: ignore[return-value]


def load_harness_csv(path: str) -> Dict[Key, Dict[str, float]]:
    """sim/cmrr-psrr/records/<id>.csv (the PSRR columns)."""
    return _load_csv(path, ("av0_db", "avs0_db", "avs_1khz_db", "psrr_db", "psrr_1khz_db",
                            "psrr_plateau_delta_db"), "harness CSV")


def load_openloop_csv(path: str) -> Dict[Key, Dict[str, float]]:
    """sim/open-loop-ac/records/<id>.csv (the same-point Av0)."""
    return _load_csv(path, ("av0_db",), "open-loop CSV")


# ----------------------------------------------------------------- compare
_AV0_DESC = {"open-loop-envelope": "the open-loop `klt sim` AC envelope's Av0 (av0_db)",
             "open-loop-csv": "the open-loop harness record's Av0"}
_AV0_LABEL = {"open-loop-envelope": "open-loop envelope", "open-loop-csv": "open-loop CSV"}
_VERDICT_SOURCE = {"open-loop-envelope": "offline join with the open-loop klt sim envelope (not a klt verdict)",
                   "open-loop-csv": "offline join with the open-loop harness record (not a klt verdict)"}
_tol = functools.partial(E.tol, TOLERANCES)


def compare(tool: Dict[Key, Dict[str, object]], harness: Dict[Key, Dict[str, float]],
            openloop: Dict[Key, Dict[str, object]], env: Optional[dict] = None, *,
            av0_source: str = "open-loop-csv",
            av0_crosscheck: Optional[Dict[Key, Dict[str, float]]] = None) -> dict:
    """`openloop` is the same-point Av0 source ({key: {"av0_db": ...}}): the open-loop
    `klt sim` envelope (av0_source "open-loop-envelope") or the open-loop harness CSV
    ("open-loop-csv"). `av0_crosscheck`, the CSV records when an envelope is the
    source, adds the envelope-joined vs CSV-joined PSRR comparison."""
    if av0_source not in ("open-loop-envelope", "open-loop-csv"):
        raise InputError(f"unknown Av0 source {av0_source!r}")
    problems: List[str] = []
    for label, d in (("envelope", tool), ("harness CSV", harness), (_AV0_LABEL[av0_source], openloop)) + (
            (("open-loop CSV cross-check", av0_crosscheck),) if av0_crosscheck is not None else ()):
        E.check_grid(d.keys(), label, problems)
    for k in expected_keys():
        if k in tool:
            for n in ("avs0_db", "avs_1khz_db", "avs_plateau_delta_db"):
                if not E.finite(tool[k].get(n)):
                    problems.append(f"{key_str(k)}: tool {n} absent or non-finite")
        if k in openloop and not E.finite(openloop[k].get("av0_db")):
            problems.append(f"{key_str(k)}: same-point Av0 absent or non-finite")
    if problems:
        raise InputError("; ".join(problems))

    points = []
    out_of_tol: List[str] = []
    verdict_disagreements: List[dict] = []
    joins_inconsistent: List[str] = []
    for k in expected_keys():
        h, t, ol = harness[k], tool[k], openloop[k]
        av0 = float(ol["av0_db"])
        # The harness divided this very Av0 out; a different value would mean the
        # two records are not from the same open-loop run.
        if not math.isclose(av0, h["av0_db"], rel_tol=0, abs_tol=1e-9):
            joins_inconsistent.append(f"{key_str(k)}: {av0_source} av0_db {av0} != harness-recorded av0_db {h['av0_db']}")
        tv_all = {
            "avs0_db": t["avs0_db"],
            "avs_1khz_db": t["avs_1khz_db"],
            "avs_plateau_delta_db": t["avs_plateau_delta_db"],
            "psrr_db": av0 - float(t["avs0_db"]),
            "psrr_1khz_db": av0 - float(t["avs_1khz_db"]),
        }
        hv_all = {
            "avs0_db": h["avs0_db"], "avs_1khz_db": h["avs_1khz_db"],
            "avs_plateau_delta_db": h["psrr_plateau_delta_db"],
            "psrr_db": h["psrr_db"], "psrr_1khz_db": h["psrr_1khz_db"],
        }
        metrics = {}
        for m, tv in tv_all.items():
            hv = float(hv_all[m])
            tol = _tol(m, hv)
            delta = float(tv) - hv
            within = abs(delta) <= tol
            metrics[m] = {"harness": hv, "tool": float(tv), "delta": delta, "tolerance": tol,
                          "unit": TOLERANCES[m]["unit"], "within": within}
            if not within:
                out_of_tol.append(f"{key_str(k)} {m}: tool {float(tv):.9g} vs harness {hv:.9g} "
                                  f"(delta {delta:.3g} dB, tolerance {tol:.3g})")

        # Ratified row, offline: PSRR(DC shelf) >= 1.87 dB at this point.
        tool_psrr = tv_all["psrr_db"]
        harness_psrr = float(h["psrr_db"])
        tool_pass = tool_psrr >= PSRR_BOUND_DB
        harness_pass = harness_psrr >= PSRR_BOUND_DB
        near = abs(harness_psrr - PSRR_BOUND_DB) <= _tol("psrr_db", harness_psrr)
        row = {"tool_psrr_db": tool_psrr, "harness_psrr_db": harness_psrr, "tool_pass": tool_pass,
               "harness_pass": harness_pass, "agree": tool_pass == harness_pass,
               "harness_within_tolerance_of_bound": near,
               "verdict_source": _VERDICT_SOURCE[av0_source]}
        if tool_pass != harness_pass:
            verdict_disagreements.append({"point": key_str(k), "row": "psrr_dc_shelf", "harness": harness_psrr,
                                          "tool": tool_psrr, "bound": PSRR_BOUND_DB,
                                          "explained_by_tolerance": near})

        # Plateau guard: the tool's graded limit vs the harness's own delta.
        harness_plateau_ok = float(h["psrr_plateau_delta_db"]) <= PLATEAU_LIMIT_DB
        tool_plateau_ok = t.get("avs_plateau_delta_db__status") == "pass"
        plateau = {"harness_pass": harness_plateau_ok, "tool_pass": tool_plateau_ok,
                   "agree": harness_plateau_ok == tool_plateau_ok}
        if not plateau["agree"]:
            out_of_tol.append(f"{key_str(k)} plateau_guard: harness pass={harness_plateau_ok} vs tool pass={tool_plateau_ok}")
        points.append({"point_id": key_str(k), "process": k[0], "temperature_c": k[1], "vdd_v": k[2],
                       "av0_db_joined": av0, "metrics": metrics, "plateau_guard": plateau, "row": row})

    unexplained = [d for d in verdict_disagreements if not d["explained_by_tolerance"]]
    worst_tool = min(((p["row"]["tool_psrr_db"], p["point_id"]) for p in points))
    worst_harness = min(((p["row"]["harness_psrr_db"], p["point_id"]) for p in points))
    summary = {
        "bound": {"min": PSRR_BOUND_DB, "unit": "dB"},
        "tool_worst": {"point": worst_tool[1], "value": worst_tool[0],
                       "verdict": "pass" if worst_tool[0] >= PSRR_BOUND_DB else "fail"},
        "harness_worst": {"point": worst_harness[1], "value": worst_harness[0],
                          "verdict": "pass" if worst_harness[0] >= PSRR_BOUND_DB else "fail"},
        "verdict_source": f"offline join of the tool's Avs with {_AV0_DESC[av0_source]}; not a klt verdict",
    }
    if env is not None:
        summary["tool_plateau_guard"] = {}
        for m in env.get("measurements") or []:
            if m.get("name") == "avs_plateau_delta_db":
                summary["tool_plateau_guard"] = {"status": m.get("status"), "limits": m.get("limits"),
                                                 "worst_case": m.get("worst_case")}
    av0_join = {"source": av0_source, "source_description": _AV0_DESC[av0_source]}
    join_oot: List[str] = []
    if av0_crosscheck is not None:
        join_points = []
        for p in points:
            k = make_key(p["process"], p["temperature_c"], p["vdd_v"])
            csv_av0 = float(av0_crosscheck[k]["av0_db"])
            d_av0 = p["av0_db_joined"] - csv_av0
            avs0 = float(tool[k]["avs0_db"])
            psrr_env, psrr_csv = p["av0_db_joined"] - avs0, csv_av0 - avs0
            tol = _tol("av0_db", csv_av0)
            within = abs(d_av0) <= tol
            agree = (psrr_env >= PSRR_BOUND_DB) == (psrr_csv >= PSRR_BOUND_DB)
            join_points.append({"point_id": p["point_id"], "av0_envelope_db": p["av0_db_joined"],
                                "av0_csv_db": csv_av0, "av0_delta_db": d_av0, "tolerance_db": tol,
                                "psrr_envelope_join_db": psrr_env, "psrr_csv_join_db": psrr_csv,
                                "psrr_delta_db": psrr_env - psrr_csv, "within": within, "verdicts_agree": agree})
            if not within:
                join_oot.append(f"{p['point_id']} av0_db: envelope {p['av0_db_joined']:.9g} vs open-loop CSV "
                                f"{csv_av0:.9g} (delta {d_av0:.3g} dB, tolerance {tol:.3g})")
            if not agree:
                join_oot.append(f"{p['point_id']} PSRR bound verdict: envelope join {psrr_env:.6g} vs CSV join {psrr_csv:.6g}")
        worst = max(join_points, key=lambda q: abs(q["av0_delta_db"]))
        av0_join.update({
            "tolerance": TOLERANCES["av0_db"], "max_abs_av0_delta_db": abs(worst["av0_delta_db"]),
            "max_abs_av0_delta_point": worst["point_id"],
            "worst_psrr_envelope_join": min(((q["psrr_envelope_join_db"], q["point_id"]) for q in join_points)),
            "worst_psrr_csv_join": min(((q["psrr_csv_join_db"], q["point_id"]) for q in join_points)),
            "out_of_tolerance": join_oot, "points": join_points,
            "status": "agree" if not join_oot else "disagree"})
    return {
        "schema": "sg13g2-opamp/cmrr-psrr/klt-compare/1",
        "av0_join": av0_join,
        "points_compared": len(points),
        "tolerances": TOLERANCES,
        "out_of_tolerance": out_of_tol,
        "join_inconsistencies": joins_inconsistent,
        "bound_verdict_disagreements": verdict_disagreements,
        "unexplained_bound_verdict_disagreements": len(unexplained),
        "row": summary,
        "points": points,
        "status": "agree" if not (out_of_tol or unexplained or joins_inconsistent or join_oot) else "disagree",
    }


def _text_summary(rep: dict) -> str:
    r = rep["row"]
    lines = [f"compare: {rep['points_compared']} points, status {rep['status']}",
             f"  PSRR bound >= {r['bound']['min']} dB (offline join): tool worst {r['tool_worst']['point']} = "
             f"{r['tool_worst']['value']:.6g} ({r['tool_worst']['verdict']}); harness worst "
             f"{r['harness_worst']['point']} = {r['harness_worst']['value']:.6g} ({r['harness_worst']['verdict']})"]
    j = rep["av0_join"]
    lines.append(f"  Av0 source: {j['source']}")
    if "points" in j:
        lines.append(f"  Av0 envelope vs open-loop CSV: max |delta| {j['max_abs_av0_delta_db']:.3g} dB at "
                     f"{j['max_abs_av0_delta_point']} (tolerance {j['tolerance']['abs']} dB); worst PSRR envelope join "
                     f"{j['worst_psrr_envelope_join'][1]} = {j['worst_psrr_envelope_join'][0]:.6g}, CSV join "
                     f"{j['worst_psrr_csv_join'][1]} = {j['worst_psrr_csv_join'][0]:.6g}; status {j['status']}")
        for line in j["out_of_tolerance"]:
            lines.append(f"  AV0 JOIN OUT OF TOLERANCE: {line}")
    for line in rep["join_inconsistencies"]:
        lines.append(f"  JOIN INCONSISTENT: {line}")
    return "\n".join(E.summary_tail(lines, rep))


def _run(a, tool: Dict[Key, Dict[str, object]], env: dict) -> dict:
    if not (a.openloop_envelope or a.openloop_csv):
        raise InputError("an Av0 source is required: --openloop-envelope and/or --openloop-csv")
    harness = load_harness_csv(a.harness_csv)
    if a.openloop_envelope:
        src = index_openloop_envelope(E.read_envelope(a.openloop_envelope), a.openloop_envelope)
        cross = load_openloop_csv(a.openloop_csv) if a.openloop_csv else None
        return compare(tool, harness, src, env, av0_source="open-loop-envelope", av0_crosscheck=cross)
    return compare(tool, harness, load_openloop_csv(a.openloop_csv), env)


def main(argv: Optional[List[str]] = None) -> int:
    return E.run_cli(
        argv, description=__doc__.split("\n\n")[0], compare_help="join the envelope with the harness records",
        harness_args=(("--harness-csv", {"required": True}), ("--openloop-envelope", {"default": None}),
                      ("--openloop-csv", {"default": None})),
        index_fn=index_envelope,
        run=_run,
        inputs=(("harness_csv", "harness_csv", True), ("openloop_envelope", "openloop_envelope", True),
                ("openloop_csv", "openloop_csv", True)),
        summary=_text_summary)


if __name__ == "__main__":
    sys.exit(main())
