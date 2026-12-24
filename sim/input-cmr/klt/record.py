#!/usr/bin/env python3
"""The input-cmr batch record: the summary the signoff report can select (issue #237).

    python3 sim/input-cmr/klt/record.py write-record --rid <id> --repo-root <repo> \\
        --envelope <klt/records/<id>.sim.json> --request <icmr.request.json> \\
        --body <tb_cmr.body.spice> --harness-id <id> --out-dir <new directory>

`klt/run.sh grid` publishes the envelope; derive its record with `write-record`
(as the slew-rate and input-noise runners do inline), then publish what it
stages, no-clobber, at the paths the entry names:

    records/<id>.csv, records/<id>.md            (sim/input-cmr/records/)
    netlist-snapshots/<id>/opamp_core.spice      the DUT the run simulated
    klt/records/<id>.record.json                 the record's selection entry

Every cell is either an envelope measurement copied verbatim (the two bounds
and the state read at them and at the centre bias) or derived here from
envelope measurements: `vcm_v`, the `icmr_span_v` cross-check and the three
validity flags. signoff/characterization's `icmr_klt_audit` re-applies the
same functions to the pinned envelope, so bench and audit share one
definition of every published cell.

The definition is DR-0006's and does not change: the row is the input-stage
common-mode range over which M5 and the input pair stay saturated, with the
differential input pinned at zero. The lower bound is the `v(tail)` crossing
of the replica-measured `Vdsat(M5)`; the upper bound is the pair-saturation
crossing with `Vth` taken at that sample's own body bias (README.md "The `klt
sim` form"). The batch deck's agreement with the harness that defined those
bounds is PR #680's same-DUT comparison, `klt/records/20261215-040944-10113ba8.
compare.json`; the selection entry pins it as the regression reference.

Offline and stdlib-only: it reads committed files and runs no simulator.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.normpath(os.path.join(_HERE, "..", "..", "tools"))
for _p in (_TOOLS, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import klt_envelope  # noqa: E402
from klt_envelope import InputError, expected_keys, key_str  # noqa: E402


def _load_compare():
    """This bench's compare.py by location: many benches ship a `compare.py`,
    and signoff/characterization loads this module by file path, where the
    name `compare` on sys.path may be another bench's."""
    spec = importlib.util.spec_from_file_location("icmr_compare", os.path.join(_HERE, "compare.py"))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


compare = _load_compare()

# The batch record's columns. The three ICMR row columns come first; the rest
# are the envelope's integrity quantities and the state at the bounds.
VERBATIM = (
    "lo_crossings", "hi_crossings", "probe_bias_err_v", "vibias_spread_v",
    "vdsat5_v", "vdsat5_frac", "vth_pair_cc_v",
    "vtail_lo_v", "vds1_lo_v", "vds2_lo_v", "ivdd_lo_a",
    "vtail_hi_v", "vgs1_hi_v", "vds1_hi_v", "vds2_hi_v", "ivdd_hi_a",
    "op_vout_v", "op_vtail_v", "op_vd1_v", "op_vd2_v", "op_vibias_v", "op_ivdd_a",
)
BOUNDS = ("icmr_lo_v", "icmr_hi_v", "icmr_span_v")
# Every envelope measurement the record reads.
MEASUREMENTS = (*BOUNDS, *VERBATIM)
FLAGS = ("op_pass", "lo_located", "hi_converged")
KLT_COLUMNS = (
    "point_id", "corner", "temp_c", "vdd_v", "vcm_v", *FLAGS, *BOUNDS, "contains_vcm", *VERBATIM,
)
# The flags a point must carry to be evidence for a row: the harness record's
# own pair (`op_pass`, `hi_converged`) and the lower bound located once.
KLT_VALID_WHEN = [[flag, "==", "1"] for flag in FLAGS]
KLT_DEFINITION_CHECKS = ["icmr_klt_audit"]
# The limits the two bound-location flags are read against, by the request's
# own measurement names; a request without them yields no derivable flag.
KLT_FLAG_LIMITS = {"lo_located": "lo_crossings", "hi_converged": "hi_crossings"}
# The envelope reports `icmr_span_v`; it must be the difference of the two
# bounds it reports (the 12-digit serialization klt writes).
SPAN_REL = 1e-9
REGRESSION_REFERENCE = "sim/input-cmr/klt/records/20261215-040944-10113ba8.compare.json"
RECORD_SCHEMA = "sg13g2-opamp/input-cmr/klt-icmr-record/1"
BENCH_REL = "sim/input-cmr"
KLT_REL = f"{BENCH_REL}/klt"
RID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-z]{4,40}$")


class KltRecordError(Exception):
    """The envelope cannot be minted into a summary record (the message names the cause)."""


def op_pass(values: dict, vdd: float) -> int:
    """The harness's per-point `op_point_implausible` rule (run_cmr_sweep.sh,
    check 6): the centre operating point's front-end nodes sit in their
    plausible bands. The output is expected to be railed -- this bench drives
    the op-amp open loop -- so it is deliberately not part of the rule."""
    return int(
        0.0 < values["op_vtail_v"] < 0.45 * vdd
        and 0.0 < values["op_vd1_v"] < vdd
        and 0.0 < values["op_vd2_v"] < vdd
        and 0.2 < values["op_vibias_v"] < 0.8
        and values["op_ivdd_a"] > 0
    )


def klt_point(values: dict, vdd: float, vcm: float, limits: dict) -> dict:
    """Every derived cell of one point of the batch record (flags 0/1 ints).

    `limits` is `{measurement: {min, max}}` as the request declares them. A
    bound crossed exactly once is a 1; a count outside its limits is a 0,
    never a refusal."""
    span = values["icmr_hi_v"] - values["icmr_lo_v"]
    reported = values["icmr_span_v"]
    if not math.isfinite(reported) or abs(reported - span) > SPAN_REL * max(1.0, abs(span)):
        raise KltRecordError(
            f"icmr_span_v: the envelope reports {reported!r} but icmr_hi_v - icmr_lo_v is {span:.12g}"
        )
    if vdd <= 0 or vcm != vdd / 2:
        raise KltRecordError(f"supplies put Vcm at {vcm!r} with VDD {vdd!r}, not VDD/2")
    flags = {}
    for flag, name in KLT_FLAG_LIMITS.items():
        if name not in limits:
            raise KltRecordError(f"the request declares no limits for {name}, so {flag} cannot be derived")
        bound = limits[name]
        flags[flag] = int(bound.get("min", -math.inf) <= values[name] <= bound.get("max", math.inf))
    # The harness's `contains_vcm` (run_cmr_sweep.sh): 1 when the nominal
    # Vcm = VDD/2 lies inside the measured range. Recorded, never a gate
    # (README.md "The low-rail finding").
    contains = int(values["icmr_lo_v"] <= vcm <= values["icmr_hi_v"])
    return {"vcm_v": vcm, "contains_vcm": contains, "op_pass": op_pass(values, vdd), **flags}


def _serialize(x: float) -> str:
    return "nan" if x != x else f"{x:.9g}"


def klt_csv_text(points: dict) -> str:
    """The record's CSV: one row per grid point in point_id order, every cell
    the printf %.9g serialization of its value (flags 0/1)."""
    out = [",".join(KLT_COLUMNS)]
    for pid in sorted(points):
        p = points[pid]
        cells = {
            "point_id": pid, "corner": p["corner"], "temp_c": str(p["temp_c"]),
            "vdd_v": f"{p['vdd']:.2f}", "vcm_v": _serialize(p["vcm_v"]),
            **{f: str(p[f]) for f in FLAGS}, **{b: _serialize(p[b]) for b in BOUNDS},
            "contains_vcm": str(p["contains_vcm"]), **{c: _serialize(p[c]) for c in VERBATIM},
        }
        out.append(",".join(cells[c] for c in KLT_COLUMNS))
    return "\n".join(out) + "\n"


def klt_md_text(rid: str, points: dict, identity: dict, harness_id: str, reference: str, paths: dict) -> str:
    def extreme(name: str, high: bool) -> tuple:
        pairs = [(points[pid][name], pid) for pid in points]
        return max(pairs) if high else min(pairs)

    lo, hi, span = extreme("icmr_lo_v", True), extreme("icmr_hi_v", False), extreme("icmr_span_v", False)
    failing = [pid for pid in sorted(points) if not all(points[pid][f] for f in FLAGS)]
    return f"""# input-cmr batch record {rid}

Generated by `sim/input-cmr/klt/record.py` (issue #237) from the `klt sim` envelope
`{paths['envelope']}` against `design/netlist/opamp_core.spice` (snapshot:
`{paths['snapshot']}`, sha256 `{identity['dut_sha256']}`) through `klt sim`
(batch job `{identity['job_id'] or 'n/a'}`, runner klt {identity['runner_klt_version'] or 'n/a'}).
Request `{paths['request']}` (sha256 `{identity['request_sha256']}`);
bench body `{paths['body']}` (sha256 `{identity['bench_body_sha256']}`).

Engine: the envelope's environment block names the simulator and its version -- that is
the pin the selection audits (against the sim/pdk.json toolchain floor), not this prose.

Configuration: open-loop input common-mode sweep with the differential input pinned at
zero, 10 uA external `ibias`, into `CL = 2e-12 F` [DR-1]. The lower bound is the
`v(tail) = Vdsat(M5)` crossing with Vdsat5 read off a replica of the DUT's own tail
device; the upper bound is the pair-saturation crossing `v(d1) - Vcm + Vth` with Vth
taken by a replica of the DUT's own input device at each sample's body bias per the
gm/ID constant-current convention. This is DR-0006's input-stage range, unchanged; the
ICMR row stays Measured (not yet ratified).

Grid: cornerMOSlv.lib `mos_tt/ss/ff/sf/fs` [DR-1] x temperature `{{-40, 27, 125}} C` x supply
`{{1.08, 1.20, 1.32}} V` = 45 points. {len(points)} of 45 corners decided.

Every cell of this record is derived through `record.py` from the envelope's own
measurements: the bounds and the state at them copied verbatim, and the validity flags
(`op_pass`, `lo_located`, `hi_converged`) from the reported quantities and the request's
limits -- the same derivation signoff/characterization's `icmr_klt_audit` re-applies to
the pinned envelope. `{paths['entry']}` is its selection entry.

Regression reference: `{reference}` is the same-DUT comparison of this bench's `klt
sim` form against the local harness (`run_cmr_sweep.sh`) that defined the bounds
(PR #680): 45 of 45 points agree. The harness record {harness_id} is not a control for
a different DUT; this run's own comparison with it (`{paths['compare']}`) is reported,
never hidden.

## Worst-corner summary

```
max_icmr_lo_v: {lo[0]:.6g} at {lo[1]}
min_icmr_hi_v: {hi[0]:.6g} at {hi[1]}
min_icmr_span_v: {span[0]:.6g} at {span[1]}
op_pass failures: {sum(1 for p in points.values() if not p['op_pass'])} of {len(points)}
lo_located failures: {sum(1 for p in points.values() if not p['lo_located'])} of {len(points)}
hi_converged failures: {sum(1 for p in points.values() if not p['hi_converged'])} of {len(points)}
```

Points failing a validity flag (excluded from any row extremum): {"; ".join(failing) or "none"}.

Per-point data: `{paths['csv']}`.
"""


def _digest(path: Path) -> str:
    return "sha256:" + compare.E.sha256_file(path)


def _request_limits(req: dict, label: str) -> dict:
    if not isinstance(req, dict) or not isinstance(req.get("measurements"), list):
        raise KltRecordError(f"{label}: not a request object with a measurements[] array")
    return {m["name"]: m["limits"] for m in req["measurements"] if isinstance(m, dict) and m.get("name") and m.get("limits") is not None}


def check_identity(env: dict, repo: Path, envelope: Path, request: Path, body: Path, out: Path,
                   rid: str, paths: dict, label: str) -> tuple:
    """The run identity the record states, and the DUT snapshot staged for it.

    The envelope's netlist_closure must name the bench body and exactly one
    DUT; the committed copies must still hash to what the run simulated (a
    file edited during the run stages nothing). Returns (identity, snapshot path)."""
    e = env.get("environment")
    e = e if isinstance(e, dict) else {}
    closure = [x for x in e.get("netlist_closure") or [] if isinstance(x, dict)]
    body_sha = _digest(body)
    if "sha256:" + str(e.get("netlist_sha256")) != body_sha or [x.get("sha256") for x in closure if x.get("path") == paths["body"]] != [body_sha[7:]]:
        raise KltRecordError(f"{label}: the bench body {body} ({body_sha}) is not the netlist the run simulated")
    dut = [x for x in closure if x.get("path") != paths["body"]]
    if len(dut) != 1 or not isinstance(dut[0].get("path"), str) or not dut[0]["path"]:
        raise KltRecordError(f"{label}: netlist_closure does not name exactly one DUT beside the bench body ({dut})")
    source = repo / dut[0]["path"]
    source_sha = _digest(source) if source.is_file() else None
    if "sha256:" + str(dut[0].get("sha256")) != source_sha:
        raise KltRecordError(
            f"{label}: the committed DUT {dut[0]['path']} hashes to {source_sha}, but the run simulated "
            f"sha256:{dut[0].get('sha256')} -- the netlist changed during the run; nothing is staged"
        )
    engine, version = e.get("engine"), str(e.get("engine_version") or "")
    if engine != "ngspice" or not re.fullmatch(r"\d+", version):
        raise KltRecordError(f"{label}: engine {engine!r} {e.get('engine_version')!r} is not an identified ngspice")
    (out / source.name).write_bytes(source.read_bytes())
    remote = e.get("remote") if isinstance(e.get("remote"), dict) else {}
    identity = {
        "simulator": f"ngspice-{version}",
        "job_id": remote.get("job_id"),
        "runner_klt_version": remote.get("runner_klt_version"),
        "dut_sha256": source_sha,
        "request_sha256": _digest(request),
        "bench_body_sha256": body_sha,
        "envelope_sha256": _digest(envelope),
    }
    return identity, f"{BENCH_REL}/netlist-snapshots/{rid}/{source.name}"


def record_points(env: dict, req: dict, label: str = "envelope") -> dict:
    """{point_id: {corner, temp_c, vdd, every cell}} of a gated envelope, or
    KltRecordError naming the first problem. The gate is the bench's own
    (compare.py: every corner decided exactly once on the grid, every
    measurement present, finite and within the request's pinned integrity
    limits, no diagnostic other than `info` narration)."""
    E = compare.E
    try:
        E.check_nominal_pvt_summary(env, len(expected_keys()), info_ok=True)
        indexed = compare.index_envelope(env, label)
    except InputError as exc:
        raise KltRecordError(str(exc)) from exc
    supplies = {}
    for corner in env.get("corners") or []:
        sup = corner.get("supply_v") or {}
        supplies[f"{corner['process']}_{int(corner['temperature_c'])}C_{float(sup['vdd']):.2f}V"] = sup
    limits = _request_limits(req, "request")
    points = {}
    for key in expected_keys():
        pid = key_str(key)
        corner = indexed[key]
        try:
            derived = klt_point({n: corner[n] for n in MEASUREMENTS}, key[2], float(supplies[pid]["vcm"]), limits)
        except KltRecordError as exc:
            raise KltRecordError(f"point {pid}: {exc}") from exc
        points[pid] = {"corner": key[0], "temp_c": key[1], "vdd": key[2],
                       **{c: corner[c] for c in MEASUREMENTS}, **derived}
    return points


def write_record(a) -> Path:
    """Stage the DUT snapshot, the summary record and its selection entry for
    run `a.rid`; returns the out-dir."""
    repo = Path(a.repo_root).resolve()
    rid = a.rid
    if not RID_RE.fullmatch(rid):
        raise KltRecordError(f"bad record id {rid!r}")
    request, body = Path(a.request), Path(a.body)
    paths = {
        "envelope": f"{KLT_REL}/records/{rid}.sim.json",
        "entry": f"{KLT_REL}/records/{rid}.record.json",
        "compare": f"{KLT_REL}/records/{rid}.compare.json",
        "csv": f"{BENCH_REL}/records/{rid}.csv",
        "md": f"{BENCH_REL}/records/{rid}.md",
        "request": os.path.relpath(request.resolve(), repo).replace(os.sep, "/"),
        "body": os.path.relpath(body.resolve(), repo).replace(os.sep, "/"),
    }
    for what in ("request", "body"):
        if paths[what].startswith(".."):
            raise KltRecordError(f"the {what} {getattr(a, what)} is outside the repository {repo}")
    reference = repo / REGRESSION_REFERENCE
    if not reference.is_file():
        raise KltRecordError(f"the regression reference {REGRESSION_REFERENCE} is missing")
    out = Path(a.out_dir)
    if out.exists():
        raise KltRecordError(f"{out} already exists; staging starts from an empty directory")
    try:
        env = json.loads(Path(a.envelope).read_text(encoding="utf-8"))
        req = json.loads(request.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KltRecordError(f"unreadable envelope or request ({exc})") from exc
    label = f"envelope {paths['envelope']}"
    out.mkdir(parents=True)
    try:
        identity, paths["snapshot"] = check_identity(env, repo, Path(a.envelope), request, body, out, rid, paths, label)
        points = record_points(env, req, label)
    except KltRecordError:
        shutil.rmtree(out, ignore_errors=True)
        raise
    csv_path, md_path = out / f"{rid}.csv", out / f"{rid}.md"
    csv_path.write_text(klt_csv_text(points), encoding="utf-8")
    md_path.write_text(klt_md_text(rid, points, identity, a.harness_id, REGRESSION_REFERENCE, paths), encoding="utf-8")
    entry = {
        "csv": paths["csv"],
        "csv_sha256": _digest(csv_path),
        "md": paths["md"],
        "md_sha256": _digest(md_path),
        "netlist_snapshot": paths["snapshot"],
        "grid": "pvt45",
        "valid_when": KLT_VALID_WHEN,
        "definition_checks": KLT_DEFINITION_CHECKS,
        "icmr_klt": {
            "files": {
                "envelope": {"path": paths["envelope"], "sha256": identity["envelope_sha256"]},
                "request": {"path": paths["request"], "sha256": identity["request_sha256"]},
                "bench_body": {"path": paths["body"], "sha256": identity["bench_body_sha256"]},
            },
            "regression_reference": {"path": REGRESSION_REFERENCE, "sha256": _digest(reference)},
        },
    }
    doc = {
        "schema": RECORD_SCHEMA,
        "record_id": rid,
        "_comment": [
            f"The selection entry of batch input-cmr record {rid} (issue #237), written by "
            "sim/input-cmr/klt/record.py from the run's own envelope: paste `record` under `records` in "
            "signoff/characterization/selection.json to select it. Every cell is re-derived from the pinned "
            "envelope by icmr_klt_audit. The harness record stays the regression reference of the bench's "
            "definition (PR #680's same-DUT comparison), not a control for a different DUT.",
        ],
        "provenance": identity,
        "record": entry,
    }
    (out / f"{rid}.record.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write-record", help="stage the summary record of one batch run")
    for name in ("rid", "repo-root", "envelope", "request", "body", "harness-id", "out-dir"):
        w.add_argument(f"--{name}", required=True)
    a = ap.parse_args(argv)
    try:
        out = write_record(a)
    except KltRecordError as exc:
        print(f"record.py: {exc}", file=sys.stderr)
        return 1
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
