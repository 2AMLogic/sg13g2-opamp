#!/usr/bin/env python3
"""Pure, stdlib-only slew-rate post-processing shared by run_slew_sweep.sh and
the offline raw-evidence audit in signoff/characterization/generate.py
(issue #227).

One definition of every waveform-derived number, so the bench and the audit
cannot diverge. Nothing here touches ngspice, the PDK or the network.

Input per PVT point: the testbench's `wrdata` of v(out), whose columns are a
(scale, value) pair: col1 = time [s], col2 = v(out) [V].

Definitions (moved verbatim from the runner's former embedded script):
  * slew over a +/-half window centred on mid-rail (vcm), V/us, from the FIRST
    interpolated crossing of each window edge inside the edge's time interval
    (rising: [t2, t3]; falling: [t3, tstop]);
  * linearity: inner and outer window rates agree to 2% on both edges;
  * traverse: v(out) at t2-1ns is below vcm-w_out and at t3-1ns above vcm+w_out.

Serialization the producer applies: `f"{x:.6g}"` (printf %.6g), "nan" for NaN;
the two flags are 0/1 integers.

CLI (what the runner runs):
  slew_post.py <tran.csv> <vcm> <win_outer> <win_inner> <t2_ns> <t3_ns> <tstop_ns>
prints: sr_rise sr_fall sr_rise_in sr_fall_in lin_pass trav_pass vout_min vout_max win_lo win_hi

Batch record (issue #497): the `klt sim` envelope of sim/slew-rate/klt/ returns the
window-crossing intervals and the integrity quantities, not a waveform, so
klt_rates / klt_flags below are the one definition of every cell of the
summary record `klt/run.sh` mints from that envelope -- the same derivation
signoff/characterization's `slew_klt_audit` re-applies to the pinned envelope:

  slew_post.py write-record --rid <id> --repo-root <dir> --envelope <slew.sim.json> \
      --request <slew.request.json> --body <tb_slew.body.spice> --harness-id <id> \
      --out-dir <dir>
"""
import argparse
import json
import math
import os
import re
import sys
from pathlib import Path

# Measurement configuration of the committed bench (run_slew_sweep.sh WIN_OUTER,
# WIN_INNER, T2_NS, T3_NS, TSTOP_NS). The audit refuses any other configuration.
CONFIG = {
    "t2_ns": "300",
    "t3_ns": "550",
    "tstop_ns": "800",
    "win_outer_v": "0.15",
    "win_inner_v": "0.075",
}

# Order of the derived fields, as the runner writes them to the CSV.
FIELDS = (
    "sr_rise_v_per_us", "sr_fall_v_per_us", "sr_rise_inner_v_per_us",
    "sr_fall_inner_v_per_us", "linearity_pass", "traverse_pass",
    "vout_min_v", "vout_max_v", "window_lo_v", "window_hi_v",
)

_NUM = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


class SlewError(Exception):
    """Malformed waveform or measurement that cannot be made (names the cause)."""


def _number(tok, where):
    if not _NUM.match(tok):
        raise SlewError(f"{where}: {'non-finite' if tok.lstrip('+-').lower() in ('nan', 'inf', 'infinity') else 'non-numeric'} value {tok!r}")
    x = float(tok)
    if not math.isfinite(x):
        raise SlewError(f"{where}: non-finite value {tok!r}")
    return x


def parse_waveform(text, name="waveform"):
    """Strictly parse a wrdata v(out) file into (t, v).

    Every non-blank line needs at least the (time, value) pair of finite
    numbers; time must be strictly increasing; at least two samples."""
    t, v = [], []
    for n, line in enumerate(text.splitlines(), 1):
        parts = line.split()
        if not parts:
            continue
        where = f"{name}:{n}"
        if len(parts) < 2:
            raise SlewError(f"{where}: expected a (time, value) pair, got {line!r}")
        ti, vi = _number(parts[0], where), _number(parts[1], where)
        if t and not ti > t[-1]:
            raise SlewError(f"{where}: time {parts[0]} does not increase (previous {t[-1]!r})")
        t.append(ti)
        v.append(vi)
    if len(t) < 2:
        raise SlewError(f"{name}: {len(t)} sample(s); need at least 2")
    return t, v


def _cross(t, v, t_lo, t_hi, level, rising):
    """First interpolated crossing of `level` inside [t_lo, t_hi]."""
    for i in range(1, len(t)):
        if not (t_lo <= t[i] <= t_hi):
            continue
        a, b = v[i - 1], v[i]
        if (rising and a <= level < b) or ((not rising) and a >= level > b):
            return t[i - 1] + (level - a) / (b - a) * (t[i] - t[i - 1])
    return None


def _slew(t, v, vcm, t_lo, t_hi, half, rising):
    """V/us over the +/-half window centred on mid-rail (nan: no crossing)."""
    first = vcm - half if rising else vcm + half
    second = vcm + half if rising else vcm - half
    ta = _cross(t, v, t_lo, t_hi, first, rising)
    tb = _cross(t, v, t_lo, t_hi, second, rising)
    if ta is None or tb is None or tb == ta:
        return float("nan")
    return 2 * half / abs(tb - ta) / 1e6


def _value_at(t, v, ts):
    for i in range(len(t)):
        if t[i] >= ts:
            return v[i]
    return v[-1]


def _close(a, b):
    return a == a and b == b and abs(a - b) <= 0.02 * abs(b)


def measure(t, v, vcm, w_out, w_in, t2, t3, tstop):
    """Waveform-derived measurement; all times in seconds, voltages in volts.

    Returns a dict keyed by FIELDS with raw floats / 0-1 ints (rates are nan
    where a window edge is never crossed inside its interval)."""
    sr_rise = _slew(t, v, vcm, t2, t3, w_out, True)
    sr_fall = _slew(t, v, vcm, t3, tstop, w_out, False)
    sr_rise_in = _slew(t, v, vcm, t2, t3, w_in, True)
    sr_fall_in = _slew(t, v, vcm, t3, tstop, w_in, False)
    lin = 1 if (_close(sr_rise_in, sr_rise) and _close(sr_fall_in, sr_fall)) else 0
    trav = 1 if (_value_at(t, v, t2 - 1e-9) < vcm - w_out and _value_at(t, v, t3 - 1e-9) > vcm + w_out) else 0
    return {
        "sr_rise_v_per_us": sr_rise, "sr_fall_v_per_us": sr_fall,
        "sr_rise_inner_v_per_us": sr_rise_in, "sr_fall_inner_v_per_us": sr_fall_in,
        "linearity_pass": lin, "traverse_pass": trav,
        "vout_min_v": min(v), "vout_max_v": max(v),
        "window_lo_v": vcm - w_out, "window_hi_v": vcm + w_out,
    }


def worst_edge(rise, fall):
    """The slower of the two edges; nan only when both are undefined."""
    vals = [x for x in (rise, fall) if x == x]
    return float("nan") if not vals else min(vals)


def serialize(x):
    """The runner's number format: printf %.6g, `nan` for NaN."""
    return "nan" if x != x else f"{x:.6g}"


def format_fields(m):
    """Serialized cells for FIELDS, exactly as the runner writes them."""
    return [str(m[k]) if k in ("linearity_pass", "traverse_pass") else serialize(m[k]) for k in FIELDS]


# --------------------------------------------------------------------------
# the batch `klt sim` record (issue #497)

# The four edge rates, each `span / interval`: the request's own `.meas ... param`
# definitions (sim/slew-rate/klt/slew.request.json), applied to the measured
# window-crossing intervals instead of by the simulator. V / s -> V / us.
KLT_RATE_SPANS = {
    "sr_rise_v_per_us": (0.3, "t_rise_outer_s"),
    "sr_fall_v_per_us": (0.3, "t_fall_outer_s"),
    "sr_rise_inner_v_per_us": (0.15, "t_rise_inner_s"),
    "sr_fall_inner_v_per_us": (0.15, "t_fall_inner_s"),
}
# A reported `param` measurement must be its crossings' derivation to this
# relative tolerance (the 12-digit serialization klt writes).
KLT_DERIVE_REL = 1e-6
KLT_DC_CELLS = ("vout_dc_v", "vd1_dc_v", "vd2_dc_v", "vtail_dc_v", "vibias_dc_v")
KLT_INTEGRITY = (
    "lin_rise_ratio", "lin_fall_ratio", "pre_rise_orel_v", "pre_fall_orel_v",
    "vinn_max_v", "vinn_min_v", "drive_pp_v", "drive_centre_err_v",
    "op_vout_offset_frac", "op_vout_rail_frac", "op_vd1_rail_frac", "op_vd2_rail_frac",
    "op_vtail_rail_frac",
)
# Every measurement the record reads: the crossings, the reported rates (so the
# writer can hold them to their own crossings), the DC node voltages and the
# integrity quantities the validity flags are derived from.
KLT_MEASUREMENTS = (
    *(t for _, t in KLT_RATE_SPANS.values()), *KLT_RATE_SPANS, *KLT_DC_CELLS, *KLT_INTEGRITY,
)
KLT_FLAGS = ("op_pass", "linearity_pass", "traverse_pass", "drive_pass")
# The summary record's columns: the harness header minus what the envelope
# cannot derive (the waveform extrema and window limits only slew_raw audits,
# the supply currents the request does not measure) plus nothing it does not.
KLT_COLUMNS = (
    "point_id", "corner", "temp_c", "vdd_v", "vcm_v", *KLT_FLAGS, *KLT_DC_CELLS,
    "sr_rise_v_per_us", "sr_fall_v_per_us", "sr_worst_v_per_us",
    "sr_rise_inner_v_per_us", "sr_fall_inner_v_per_us",
)
# The limits the four flags are derived from, by the names the request gives
# them; a request that does not carry every one of them cannot yield a record
# whose validity the audit could re-derive.
KLT_FLAG_LIMITS = {
    "linearity_pass": ("lin_rise_ratio", "lin_fall_ratio"),
    "traverse_pass": ("pre_rise_orel_v", "pre_fall_orel_v"),
    "drive_pass": ("drive_pp_v", "drive_centre_err_v"),
    "op_pass": tuple(n for n in KLT_INTEGRITY if n.startswith("op_")),
}
KLT_VALID_WHEN = [[flag, "==", "1"] for flag in KLT_FLAGS]
KLT_DEFINITION_CHECKS = ["slew_worse_edge", "slew_klt_audit"]
RECORD_SCHEMA = "sg13g2-opamp/slew-rate/klt-slew-record/1"
BENCH_REL = "sim/slew-rate"
KLT_REL = f"{BENCH_REL}/klt"
RID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-z]{4,40}$")


class KltRecordError(Exception):
    """The envelope cannot be minted into a summary record (the message names the cause)."""


def klt_rates(values: dict) -> dict:
    """The four edge rates (V/us) from the measured window-crossing intervals,
    and the worse of rise and fall; nan where an interval is not positive."""
    out = {}
    for name, (span, interval) in KLT_RATE_SPANS.items():
        t = values[interval]
        out[name] = span / t * 1e-6 if t > 0 else float("nan")
    out["sr_worst_v_per_us"] = min(out["sr_rise_v_per_us"], out["sr_fall_v_per_us"])
    return out


def _within(limits, value: float) -> bool:
    return limits.get("min", -math.inf) <= value <= limits.get("max", math.inf)


def klt_flags(values: dict, vdd: float, limits: dict) -> dict:
    """The four validity flags from the reported integrity quantities and the
    request's own limits (`{measurement: {min, max}}`, the names in
    KLT_FLAG_LIMITS) -- the harness's per-point sanity checks, re-expressed on
    what the envelope reports. A limit miss is a 0, never a refusal."""
    if vdd <= 0:
        raise KltRecordError(f"supply {vdd!r} is not a positive VDD")
    out = {}
    for flag, names in KLT_FLAG_LIMITS.items():
        missing = [n for n in names if n not in limits]
        if missing:
            raise KltRecordError(f"the request declares no limits for {missing}, so {flag} cannot be derived")
        out[flag] = int(all(_within(limits[n], values[n]) for n in names))
    return out


def klt_point(values: dict, vdd: float, vinp: float, limits: dict) -> dict:
    """Every derived cell of one point of the batch record (flags 0/1 ints)."""
    rates = klt_rates(values)
    for name in KLT_RATE_SPANS:
        if not math.isfinite(rates[name]):
            raise KltRecordError(f"{KLT_RATE_SPANS[name][1]} {values[KLT_RATE_SPANS[name][1]]!r} is not a positive crossing interval")
        if not math.isfinite(values[name]) or abs(values[name] - rates[name]) > KLT_DERIVE_REL * abs(rates[name]):
            raise KltRecordError(
                f"{name}: the envelope reports {values[name]!r} but its crossings give {rates[name]:.9g}"
            )
    return {**rates, **klt_flags(values, vdd, limits)}


def _serialize(x: float) -> str:
    return "nan" if x != x else f"{x:.9g}"


def klt_csv_text(points: dict) -> str:
    """The record's CSV: one row per grid point in point_id order, every cell
    the printf %.9g serialization of its value (flags 0/1)."""
    out = [",".join(KLT_COLUMNS)]
    for pid in sorted(points):
        p = points[pid]
        cells = {
            "point_id": pid, "corner": p["corner"], "temp_c": str(p["temp_c"]), "vdd_v": f"{p['vdd']:.2f}",
            "vcm_v": _serialize(p["vcm_v"]), **{f: str(p[f]) for f in KLT_FLAGS},
            **{c: _serialize(p[c]) for c in KLT_DC_CELLS},
            **{r: _serialize(p[r]) for r in ("sr_rise_v_per_us", "sr_fall_v_per_us", "sr_worst_v_per_us",
                                              "sr_rise_inner_v_per_us", "sr_fall_inner_v_per_us")},
        }
        out.append(",".join(cells[c] for c in KLT_COLUMNS))
    return "\n".join(out) + "\n"


def _extreme(points: dict, name: str, high: bool) -> tuple:
    pairs = [(points[pid][name], pid) for pid in points]
    return max(pairs) if high else min(pairs)


def klt_md_text(rid: str, points: dict, identity: dict, harness_id: str, paths: dict) -> str:
    worst = _extreme(points, "sr_worst_v_per_us", False)
    best = _extreme(points, "sr_worst_v_per_us", True)
    counts = {f: sum(1 for p in points.values() if not p[f]) for f in KLT_FLAGS}
    failing = [pid for pid in sorted(points) if not all(points[pid][f] for f in KLT_FLAGS)]
    return f"""# slew-rate batch record {rid}

Generated by `sim/slew-rate/klt/run.sh` (issue #497) from the `klt sim` envelope
`{paths['envelope']}` against `design/netlist/opamp_core.spice` (snapshot:
`{paths['snapshot']}`, sha256 `{identity['dut_sha256']}`) through `klt sim` (job
`{identity['job_id'] or 'n/a'}`, runner klt {identity['runner_klt_version'] or 'n/a'}).
Request `{paths['request']}` (sha256 `{identity['request_sha256']}`); bench body
`{paths['body']}` (sha256 `{identity['bench_body_sha256']}`).

Engine: the envelope's environment block names the simulator and its version -- that is
the pin the selection audits (against the sim/pdk.json toolchain floor), not this prose.

Configuration: unity-gain closed loop through `Lbreak = 1e18 H`, antiphase `+/-0.3 V` per
input (differential `+/-0.6 V`) at a fixed input common mode `Vcm = VDD/2`, into
`CL = 2e-12 F` [DR-1], 10 uA external `ibias`; slew read over the `Vcm +/- 0.15 V` window
(`Vcm +/- 0.075 V` as the ramp-linearity cross-check) -- the same circuit and windows as
`testbench/tb_slew.spice.tmpl`.

Grid: cornerMOSlv.lib `mos_tt/ss/ff/sf/fs` [DR-1] x temperature `{{-40, 27, 125}} C` x supply
`{{1.08, 1.20, 1.32}} V` = 45 points. {len(points)} of 45 corners decided; the
`sr_worst_v_per_us` column is the worse of the two edges, graded against the ratified
7.51 V/us bound [DR-2] by the signoff report -- a bound miss is a result, recorded as such.

Every cell of this record is derived through `slew_post.py` from the envelope's own
measurements: both edge rates and the inner rates from the four measured window-crossing
intervals, and the four validity flags (`op_pass`, `linearity_pass`, `traverse_pass`,
`drive_pass`) from the reported integrity quantities and the request's limits -- the same
derivation signoff/characterization's `slew_klt_audit` re-applies to the pinned envelope.
The envelope returns no waveform, so this record carries no `vout_min_v`, `vout_max_v`,
`window_lo_v` or `window_hi_v` column and no supply current; `{paths['entry']}` is its
selection entry.

The harness record {harness_id} stays a same-DUT regression control (`{paths['compare']}`);
it is not a gate for a new DUT: this record is published before that comparison runs.

## Worst-corner summary

```
worst_sr_worst_v_per_us: {worst[0]:.6g} at {worst[1]}
best_sr_worst_v_per_us: {best[0]:.6g} at {best[1]}
op_pass failures: {counts['op_pass']} of {len(points)}
linearity_pass failures: {counts['linearity_pass']} of {len(points)}
traverse_pass failures: {counts['traverse_pass']} of {len(points)}
drive_pass failures: {counts['drive_pass']} of {len(points)}
```

Points failing a validity flag (excluded from any spec-row extremum): {"; ".join(failing) or "none"}.

Per-point data: `{paths['csv']}`.
"""


def _digest(path: Path) -> str:
    return "sha256:" + _klt_envelope().sha256_file(path)


def _klt_envelope():
    """sim/tools/klt_envelope.py, the shared envelope gate, loaded only for the
    record writer (the waveform path above stays free of it)."""
    tools = str(Path(__file__).resolve().parent.parent / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import klt_envelope  # noqa: E402
    return klt_envelope


def _request_limits(req, label: str) -> dict:
    if not isinstance(req, dict) or not isinstance(req.get("measurements"), list):
        raise KltRecordError(f"{label}: not a request object with a measurements[] array")
    limits = {}
    for m in req["measurements"]:
        if isinstance(m, dict) and m.get("name") and m.get("limits") is not None:
            limits[m["name"]] = m["limits"]
    return limits


def check_identity(env: dict, repo: Path, envelope: Path, request: Path, body: Path, out: Path,
                   rid: str, paths: dict, label: str) -> tuple:
    """The run identity the record states, and the DUT snapshot staged for it.

    The envelope's netlist_closure must name the bench body and exactly one DUT;
    the committed copies must still hash to what the run simulated (a file
    edited during the run stages nothing). Returns (identity, snapshot path)."""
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
    """{point_id: {corner, temp_c, vdd, vcm_v, every derived cell}} of a gated
    envelope, or KltRecordError naming the first problem. The gate is the
    shared klt_envelope one: every corner decided exactly once on the grid
    with Vcm = VDD/2, every measurement present and finite, no diagnostic."""
    E = _klt_envelope()
    try:
        E.check_nominal_pvt_summary(env, len(E.expected_keys()))
        indexed = E.index_envelope(env, label, KLT_MEASUREMENTS)
    except E.InputError as exc:
        raise KltRecordError(str(exc)) from exc
    # The aggregate count can lag a corner's own list; the signoff audit
    # refuses a corner that carries any diagnostic, so the writer does too.
    for corner in env.get("corners") or []:
        diagnostics = corner.get("diagnostics") or []
        if diagnostics:
            pid = f"{corner.get('process')}_{corner.get('temperature_c')}C_{float((corner.get('supply_v') or {}).get('vdd')):.2f}V"
            raise KltRecordError(
                f"point {pid}: the corner carries {len(diagnostics)} diagnostic(s): "
                + "; ".join(f"{d.get('code')}: {d.get('message')}" for d in diagnostics if isinstance(d, dict))
            )
    limits = _request_limits(req, "request")
    points = {}
    for key in E.expected_keys():
        pid = E.key_str(key)
        corner = indexed[key]
        vdd, vcm = key[2], key[2] / 2
        try:
            derived = klt_point(corner, vdd, vcm, limits)
        except KltRecordError as exc:
            raise KltRecordError(f"point {pid}: {exc}") from exc
        points[pid] = {"corner": key[0], "temp_c": key[1], "vdd": vdd, "vcm_v": vcm,
                       **{c: corner[c] for c in KLT_DC_CELLS}, **derived}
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
    identity, paths["snapshot"] = check_identity(env, repo, Path(a.envelope), request, body, out, rid, paths, label)
    points = record_points(env, req, label)
    csv_path, md_path = out / f"{rid}.csv", out / f"{rid}.md"
    csv_path.write_text(klt_csv_text(points), encoding="utf-8")
    md_path.write_text(klt_md_text(rid, points, identity, a.harness_id, paths), encoding="utf-8")
    entry = {
        "csv": paths["csv"],
        "csv_sha256": _digest(csv_path),
        "md": paths["md"],
        "md_sha256": _digest(md_path),
        "netlist_snapshot": paths["snapshot"],
        "grid": "pvt45",
        "valid_when": KLT_VALID_WHEN,
        "definition_checks": KLT_DEFINITION_CHECKS,
        "slew_klt": {
            "files": {
                "envelope": {"path": paths["envelope"], "sha256": identity["envelope_sha256"]},
                "request": {"path": paths["request"], "sha256": identity["request_sha256"]},
                "bench_body": {"path": paths["body"], "sha256": identity["bench_body_sha256"]},
            },
        },
    }
    doc = {
        "schema": RECORD_SCHEMA,
        "record_id": rid,
        "_comment": [
            f"The selection entry of batch slew-rate record {rid} (issue #497), written by "
            "sim/slew-rate/klt/run.sh from the run's own envelope: paste `record` under `records` in "
            "signoff/characterization/selection.json to select it. Every cell is re-derived from the pinned "
            "envelope by slew_klt_audit. The harness record stays a same-DUT regression control only.",
        ],
        "provenance": identity,
        "record": entry,
    }
    (out / f"{rid}.record.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


_PWL = re.compile(r"^Vinp\s+inp\s+0\s+dc\s+(\S+)\s+pwl\(([^)]*)\)", re.M)
_VDD = re.compile(r"^Vdd\s+vdd\s+0\s+dc\s+(\S+)\s*$", re.M)
_TRAN = re.compile(r"^tran\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$", re.M)
_WRDATA = re.compile(r"^wrdata\s+(\S+)\s+v\(out\)\s*$", re.M)


def _ns(tok, where):
    if not tok.endswith("n"):
        raise SlewError(f"{where}: time {tok!r} is not in ns")
    return _number(tok[:-1], where)


def rendered_config(text, name="netlist"):
    """The measurement inputs a rendered tb_slew netlist actually carries:
    supply, input common mode, the step schedule (t2 = rising-edge step,
    t3 = falling-edge step, tstop from the input source) and the .tran stop
    time, plus the wrdata target. Raises SlewError when a line is absent or
    not of the rendered shape."""
    out = {}
    m = _VDD.search(text)
    if not m:
        raise SlewError(f"{name}: no `Vdd vdd 0 dc <v>` line")
    out["vdd_v"] = _number(m.group(1), f"{name}: Vdd")
    m = _PWL.search(text)
    if not m:
        raise SlewError(f"{name}: no `Vinp inp 0 dc <vcm> pwl(...)` line")
    out["vcm_v"] = _number(m.group(1), f"{name}: Vinp dc")
    toks = m.group(2).split()
    if len(toks) != 16:
        raise SlewError(f"{name}: Vinp pwl has {len(toks)} tokens, expected 8 (time, value) pairs")
    times = [_ns(tok, f"{name}: Vinp pwl") if i else 0.0 for i, tok in enumerate(toks[0::2])]
    # pair 0 is time 0 (no unit), 3 = T2 hold, 5 = T3 hold, 7 = T_STOP
    out["t2_ns"], out["t3_ns"], out["tstop_ns"] = times[3], times[5], times[7]
    m = _TRAN.search(text)
    if not m:
        raise SlewError(f"{name}: no `tran <step> <stop> 0 <tmax>` line")
    out["tran_stop_ns"] = _ns(m.group(2), f"{name}: tran stop")
    m = _WRDATA.search(text)
    if not m:
        raise SlewError(f"{name}: no `wrdata <file> v(out)` line")
    out["wrdata"] = m.group(1)
    return out


def write_record_cli(argv) -> int:
    ap = argparse.ArgumentParser(prog="slew_post.py write-record", description="mint the batch slew-rate summary record")
    ap.add_argument("--rid", required=True)
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--envelope", required=True, help="the run's envelope; pinned at sim/slew-rate/klt/records/<rid>.sim.json")
    ap.add_argument("--request", required=True)
    ap.add_argument("--body", required=True)
    ap.add_argument("--harness-id", required=True, help="the harness record kept as the same-DUT control")
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    try:
        out = write_record(a)
    except (KltRecordError, OSError) as exc:
        print(f"slew_post.py: {exc}", file=sys.stderr)
        return 2
    print(f"slew_post.py: staged {out}")
    return 0


def main(argv):
    if len(argv) > 1 and argv[1] == "write-record":
        return write_record_cli(argv[2:])
    path = argv[1]
    vcm, w_out, w_in = float(argv[2]), float(argv[3]), float(argv[4])
    t2, t3, tstop = (float(x) * 1e-9 for x in argv[5:8])
    try:
        with open(path, encoding="utf-8") as f:
            t, v = parse_waveform(f.read(), path)
    except (OSError, UnicodeDecodeError, SlewError) as exc:
        print(f"slew_post.py: {exc}", file=sys.stderr)
        return 1
    print(" ".join(format_fields(measure(t, v, vcm, w_out, w_in, t2, t3, tstop))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
