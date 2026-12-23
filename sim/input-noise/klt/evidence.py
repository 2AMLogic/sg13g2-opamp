#!/usr/bin/env python3
"""Retain, pin and summarize the evidence a `klt sim` noise run brings home (issue #502).

    evidence.py write-record --rid <id> --repo-root <dir> --envelope <noise.sim.json> \
        --request <noise.request.json> --body <tb_noise.body.spice> --harness-id <id> \
        --out-dir <dir>

sim/input-noise/klt/run.sh calls this once the envelope passed compare.py's
`validate`, before anything is published. With `options.waveforms` and
`options.keep_artifacts` set (noise.request.json) every corner's
`artifacts.log` and `artifacts.waveform_spectrum` are local files; this module
stages, under <out-dir>:

  evidence/<point_id>.log          the corner's ngspice log, byte for byte
  evidence/<point_id>_noise.csv    its 81-point spectrum (frequency, inoise_spectrum,
                                   onoise_spectrum) in the harness's 4-column wrdata
                                   shape, each value its exact double (the rawfile's 16
                                   significant digits round-trip unchanged)
  <id>.record.json                 the record's selection entry: every retained file
                                   pinned by sha256, beside the envelope, request and
                                   bench body they were taken from
  <id>.csv, <id>.md                the batch record
  opamp_core.spice                 the DUT the run simulated, as the record's snapshot

Every cell of the record is derived here through ../noise_post.py -- the one
module run_noise_sweep.sh and signoff/characterization's `noise_raw_audit`
share -- from the STAGED copies, after each was re-parsed with the audit's own
strict parsers and bound to its envelope corner (noise_post.klt_disagreements):
the audit re-derives what this writer derived from the same bytes, never a
second copy of the numbers. `vni_int_vrms` is the log's `inoise_int_vrms`
token verbatim; every other cell is `noise_post.derive` serialized %.6g.

Refused, naming the point and file: a corner that brought home no log or no
spectrum (a runner image that predates the spectrum export omits
waveform_spectrum silently), a log or spectrum that is not its envelope
corner's, a spectrum outside the documented band, a missing / duplicate /
extra / undecided corner, and a DUT or bench body that is not the one the
envelope simulated.

Offline and stdlib-only: it reads a finished envelope and its artifacts and
runs no simulator. Exit 0: staged. Exit 1: refused; whatever was written under
<out-dir> before the refusal is not evidence.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent / "tools"))
import klt_envelope as E  # noqa: E402
import noise_post  # noqa: E402

BENCH_REL = "sim/input-noise"
KLT_REL = f"{BENCH_REL}/klt"
RECORDS_REL = f"{BENCH_REL}/records"
RECORD_SCHEMA = "sg13g2-opamp/input-noise/klt-noise-record/1"
SPECTRUM_PLOT = "Noise Spectral Density Curves"
SPECTRUM_VARIABLES = ("frequency", "inoise_spectrum", "onoise_spectrum")
COLUMNS = ("point_id", "corner", "temp_c", "vdd_v", "vcm_v", "vni_int_vrms", *noise_post.SPECTRUM_FIELDS)
RID_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-z]{4,40}$")


class EvidenceError(Exception):
    """The run carries no auditable per-corner evidence (the message names point and file)."""


def _finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _digest(path: Path) -> str:
    return "sha256:" + E.sha256_file(path)


def read_spectrum(path) -> list[tuple[float, float, float]]:
    """(frequency, inoise_spectrum, onoise_spectrum) per point of a corner's
    `waveform_spectrum` artifact (ngspice's `Noise Spectral Density Curves` plot)."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EvidenceError(f"{path}: unreadable spectrum artifact ({exc})") from exc
    variables = doc.get("variables") if isinstance(doc, dict) else None
    names = tuple(v.get("name") for v in variables if isinstance(v, dict)) if isinstance(variables, list) else ()
    if not isinstance(doc, dict) or doc.get("plotname") != SPECTRUM_PLOT or names != SPECTRUM_VARIABLES:
        raise EvidenceError(
            f"{path}: not the noise spectrum plot {SPECTRUM_PLOT!r} carrying {list(SPECTRUM_VARIABLES)}"
        )
    points = doc.get("points")
    if not isinstance(points, list) or len(points) != noise_post.N_POINTS:
        got = len(points) if isinstance(points, list) else type(points).__name__
        raise EvidenceError(f"{path}: expected {noise_post.N_POINTS} swept points, got {got}")
    rows = []
    for index, point in enumerate(points):
        if not (isinstance(point, list) and len(point) == 3 and all(_finite(x) for x in point)):
            raise EvidenceError(f"{path}: point {index} is not three finite numbers")
        rows.append(tuple(float(x) for x in point))
    return rows


def spectrum_text(rows) -> str:
    """The harness's wrdata shape -- freq, inoise, freq, onoise -- which
    noise_post.parse_spectrum accepts unchanged; each value is printed as its
    exact double, so reading the text back gives the artifact's values bit for bit."""
    return "".join(f"{f:.16e} {i:.16e} {f:.16e} {o:.16e}\n" for f, i, o in rows)


def indexed_corners(env, label: str) -> dict:
    """{point_id: corner} of an envelope covering the ratified 45-point grid once,
    every corner decided (a limit miss is a decided, failing corner)."""
    problems: list[str] = []
    if not isinstance(env, dict):
        raise EvidenceError(f"{label}: not an object")
    for field in ("errored", "inconclusive"):
        if env.get(field) != 0:
            problems.append(f"{label}: {field} = {env.get(field)!r}")
    out: dict = {}
    keys: list = []
    for corner in env.get("corners") or []:
        try:
            key = E.exact_pvt_key(corner)
        except E.InputError as exc:
            problems.append(f"{label}: {exc}")
            continue
        pid = E.key_str(key)
        if pid in out:
            problems.append(f"{label}: duplicate corner {pid}")
        out[pid] = corner
        keys.append(key)
        blocking = E.blocking_diagnostics(corner)
        if corner.get("status") not in ("pass", "fail") or blocking:
            problems.append(
                f"{label}: point {pid} is not a decided corner "
                f"(status {corner.get('status')!r}, {len(blocking)} blocking diagnostic(s): "
                + "; ".join(f"{d.get('code')}: {d.get('message')}" for d in blocking) + ")"
            )
    E.check_grid(keys, label, problems)
    if problems:
        raise EvidenceError("; ".join(problems))
    return out


def retain_corner(corner: dict, pid: str, dest: Path, label: str) -> dict:
    """Stage one corner's log and spectrum under `dest`, re-parse both with the
    audit's parsers and bind them to the envelope corner. Returns the population
    entry `noise_raw_audit` consumes ({token, value, freqs, dens})."""
    artifacts = corner.get("artifacts") or {}
    paths = {}
    for field, kind, noun in (("log", "log", "ngspice log"), ("waveform_spectrum", "spectrum", "noise spectrum")):
        value = artifacts.get(field)
        if not isinstance(value, str) or not Path(value).is_file():
            hint = (
                " (a runner image that predates the spectrum export omits waveform_spectrum silently)"
                if field == "waveform_spectrum" else ""
            )
            raise EvidenceError(f"point {pid}: the run brought home no {noun} artifact ({value!r}){hint}")
        paths[kind] = Path(value)
    log_bytes = paths["log"].read_bytes()
    (dest / f"{pid}.log").write_bytes(log_bytes)
    text = spectrum_text(read_spectrum(paths["spectrum"]))
    (dest / f"{pid}_noise.csv").write_text(text, encoding="utf-8")
    try:
        token, value = noise_post.parse_klt_log_total(log_bytes.decode("utf-8"), str(paths["log"]))
        freqs, dens = noise_post.parse_spectrum(text, str(paths["spectrum"]))
    except (noise_post.NoiseError, UnicodeDecodeError) as exc:
        raise EvidenceError(f"point {pid}: {exc}") from exc
    got = {m.get("name"): m.get("value") for m in corner.get("measurements") or []}
    problems = noise_post.klt_disagreements(token, dens, got)
    if problems:
        raise EvidenceError(
            f"point {pid}: the retained log/spectrum is not the one {label} measured: " + "; ".join(problems)
        )
    return {"token": token, "value": value, "freqs": freqs, "dens": dens}


def _repo_rel(path: Path, repo: Path, what: str) -> str:
    rel = os.path.relpath(path.resolve(), repo)
    if rel.startswith(".."):
        raise EvidenceError(f"{what} {path} is outside the repository {repo}")
    return rel.replace(os.sep, "/")


def check_identity(env: dict, repo: Path, envelope: Path, request: Path, body: Path, out: Path,
                   rid: str, paths: dict, label: str) -> tuple[dict, str]:
    """The run identity the record states, and the DUT snapshot staged for it.

    The envelope's netlist_closure must name the bench body and exactly one DUT;
    the committed copies must still hash to what the run simulated (a netlist
    edited during the run stages nothing). Returns (identity, snapshot path)."""
    e = env.get("environment")
    e = e if isinstance(e, dict) else {}
    closure = [x for x in e.get("netlist_closure") or [] if isinstance(x, dict)]
    body_sha = _digest(body)
    if "sha256:" + str(e.get("netlist_sha256")) != body_sha or [x.get("sha256") for x in closure if x.get("path") == paths["body"]] != [body_sha[7:]]:
        raise EvidenceError(f"{label}: the bench body {body} ({body_sha}) is not the netlist the run simulated")
    dut = [x for x in closure if x.get("path") != paths["body"]]
    if len(dut) != 1 or not isinstance(dut[0].get("path"), str) or not dut[0]["path"]:
        raise EvidenceError(f"{label}: netlist_closure does not name exactly one DUT beside the bench body ({dut})")
    source = repo / dut[0]["path"]
    source_sha = _digest(source) if source.is_file() else None
    if "sha256:" + str(dut[0].get("sha256")) != source_sha:
        raise EvidenceError(
            f"{label}: the committed DUT {dut[0]['path']} hashes to {source_sha}, but the run simulated "
            f"sha256:{dut[0].get('sha256')} -- the netlist changed during the run; nothing is staged"
        )
    engine, version = e.get("engine"), str(e.get("engine_version") or "")
    if engine != "ngspice" or not re.fullmatch(r"\d+", version):
        raise EvidenceError(f"{label}: engine {engine!r} {e.get('engine_version')!r} is not an identified ngspice")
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


def record_md(rid: str, rows: list, corners: dict, identity: dict, harness_id: str, paths: dict) -> str:
    index = {name: i for i, name in enumerate(COLUMNS)}
    by = {row[0]: row for row in rows}

    def extreme(name, high):
        pairs = [(float(row[index[name]]), row[0]) for row in rows if math.isfinite(float(row[index[name]]))]
        if not pairs:
            return "nan", "none"
        return max(pairs) if high else min(pairs)

    failing = sorted(pid for pid in by if corners[pid].get("status") == "fail")
    fail_text = "none" if not failing else "; ".join(f"{pid} = {by[pid][index['vni_int_vrms']]}" for pid in failing)
    deviations = [(abs(float(row[index["vni_int_crosscheck_ratio"]]) - 1.0), row[0]) for row in rows]
    finite_dev = [d for d in deviations if math.isfinite(d[0])]
    worst_dev = max(finite_dev) if finite_dev else ("nan", "none")
    summary = [
        ("worst_vni_int_vrms", *extreme("vni_int_vrms", True)),
        ("best_vni_int_vrms", *extreme("vni_int_vrms", False)),
    ]
    summary += [
        (f"worst_{name}", *extreme(name, True))
        for name in ("vni_100hz_v_rthz", "vni_1khz_v_rthz", "vni_10khz_v_rthz",
                     "vni_100khz_v_rthz", "vni_1mhz_v_rthz", "thermal_floor_v_rthz")
    ]
    summary += [
        ("highest_flicker_corner_hz", *extreme("flicker_corner_hz", True)),
        ("lowest_flicker_corner_hz", *extreme("flicker_corner_hz", False)),
        ("lowest_flicker_frac_of_msq", *extreme("flicker_frac_of_msq", False)),
        ("worst_int_crosscheck_ratio_dev", *worst_dev),
    ]
    summary_block = "\n".join(
        f"{name}: {noise_post.serialize(value) if isinstance(value, float) else value} at {pid}"
        if pid != "none" else f"{name}: {value}"
        for name, value, pid in summary
    )
    return f"""# input-noise batch record {rid} (noise_raw spectrum-audit evidence)

Generated by `sim/input-noise/klt/run.sh` (issue #502) from the `klt sim` envelope
`{paths['envelope']}` against `design/netlist/opamp_core.spice` (snapshot:
`{paths['snapshot']}`, sha256 `{identity['dut_sha256']}`) through `klt sim` (job
`{identity['job_id'] or 'n/a'}`, runner klt {identity['runner_klt_version'] or 'n/a'}).
Request `{paths['request']}` (sha256 `{identity['request_sha256']}`); bench body
`{paths['body']}` (sha256 `{identity['bench_body_sha256']}`).

Engine: the envelope's environment block names the simulator and its version -- that is
the pin the selection audits (against the sim/pdk.json toolchain floor), not this prose.

Configuration: unity-gain (voltage-follower) closed loop into `CL = 2e-12 F` [DR-1], 10 uA
external `ibias` -- the same circuit as `testbench/tb_noise.spice.tmpl` (see `README.md`
"Why closed loop").

Band: input-referred noise integrated over **100 Hz - 1e6 Hz** (`vni_int_vrms`, RMS volts),
plus the spot densities, flicker/thermal split, flicker corner and trapezoidal
cross-check the harness record carries -- see `README.md` "Choosing the band".

Grid: cornerMOSlv.lib `mos_tt/ss/ff/sf/fs` [DR-1] x temperature `{{-40, 27, 125}} C` x supply
`{{1.08, 1.20, 1.32}} V` = 45 points. {len(rows)} of 45 corners decided; {len(failing)}
over the ratified 108.9 uVrms bound [DR-2] ({fail_text}) -- a bound miss is a result,
recorded as such.

Evidence retained per corner under `{paths['evidence']}`: `<point_id>.log` (the ngspice
log the run brought home, byte for byte) and `<point_id>_noise.csv` (the 81-point spectrum
of the run's `waveform_spectrum` artifact, in the harness's 4-column wrdata shape at the
rawfile's 16 significant digits). `{paths['entry']}` pins every one of them by sha256 beside
the envelope, request and bench body they were taken from.

Every cell of this record is derived through `noise_post.py` -- the one module
`run_noise_sweep.sh` and signoff/characterization's `noise_raw_audit` share -- from those
staged bytes: `vni_int_vrms` is the log's `inoise_int_vrms` token verbatim; every other
column is `noise_post.derive` on the retained spectrum, serialized printf %.6g.

Not a complete input-noise record: `klt sim` runs ONE analysis per corner, so the harness's DC operating-point sanity check and closed-loop-gain guard are not reproduced; this record
has no `op_pass`, `vout_dc_v`, `vd1_dc_v`, `vd2_dc_v`, `vtail_dc_v`, `vibias_dc_v`,
`ivdd_total_a`, `clgain_100hz` or `clgain_1mhz` column and declares no `valid_when`.
Selecting it for the `input_noise` row needs an operating-point source: `noise_raw.batch.op_join`
naming a selected same-DUT record whose per-point DC node voltages the audit re-derives the
harness op_pass gate from (issue #497). The harness record {harness_id} stays the selected evidence and
the same-DUT regression control (`{paths['compare']}`).

## Worst-corner summary

```
{summary_block}
```

Per-point data: `{paths['csv']}`.
"""


def write_record(a) -> Path:
    """Stage the retained evidence, the DUT snapshot, the record and its
    selection entry of run `a.rid`; returns the out-dir."""
    repo = Path(a.repo_root).resolve()
    rid = a.rid
    if not RID_RE.fullmatch(rid):
        raise EvidenceError(f"bad record id {rid!r}")
    request, body = Path(a.request), Path(a.body)
    paths = {
        "envelope": f"{KLT_REL}/records/{rid}.sim.json",
        "evidence": f"{KLT_REL}/records/{rid}",
        "entry": f"{KLT_REL}/records/{rid}.record.json",
        "compare": f"{KLT_REL}/records/{rid}.compare.json",
        "csv": f"{RECORDS_REL}/{rid}.csv",
        "request": _repo_rel(request, repo, "request"),
        "body": _repo_rel(body, repo, "bench body"),
    }
    try:
        env = E.read_envelope(a.envelope)
    except E.InputError as exc:
        raise EvidenceError(f"{paths['envelope']}: {exc}") from exc
    label = f"envelope {paths['envelope']}"
    corners = indexed_corners(env, label)
    out = Path(a.out_dir)
    if out.exists():
        raise EvidenceError(f"{out} already exists; staging starts from an empty directory")
    evidence = out / "evidence"
    evidence.mkdir(parents=True)
    identity, paths["snapshot"] = check_identity(env, repo, Path(a.envelope), request, body, out, rid, paths, label)
    files, rows = {}, []
    for key in E.expected_keys():
        pid = E.key_str(key)
        raw = retain_corner(corners[pid], pid, evidence, label)
        files[pid] = {
            "log": {"path": f"{paths['evidence']}/{pid}.log", "sha256": _digest(evidence / f"{pid}.log")},
            "spectrum": {"path": f"{paths['evidence']}/{pid}_noise.csv",
                         "sha256": _digest(evidence / f"{pid}_noise.csv")},
        }
        cells = [noise_post.serialize(v) for v in noise_post.derive(raw["freqs"], raw["dens"], raw["value"])]
        if len(cells) != len(noise_post.SPECTRUM_FIELDS):
            raise EvidenceError(
                f"point {pid}: derived {len(cells)} values for {len(noise_post.SPECTRUM_FIELDS)} SPECTRUM_FIELDS"
            )
        vinp = corners[pid]["supply_v"]["vinp"]
        rows.append([pid, key[0], str(key[1]), f"{key[2]:.2f}", noise_post.serialize(vinp), raw["token"], *cells])
    csv_path, md_path = out / f"{rid}.csv", out / f"{rid}.md"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    md_path.write_text(record_md(rid, rows, corners, identity, a.harness_id, paths), encoding="utf-8")
    entry = {
        "csv": paths["csv"],
        "csv_sha256": _digest(csv_path),
        "md": f"{RECORDS_REL}/{rid}.md",
        "md_sha256": _digest(md_path),
        "netlist_snapshot": paths["snapshot"],
        "grid": "pvt45",
        "valid_when": [],
        "definition_checks": ["noise_raw_audit"],
        "noise_raw": {
            "band": {
                "lo_hz": format(noise_post.BAND_LO_HZ, "g"),
                "hi_hz": format(noise_post.BAND_HI_HZ, "g"),
                "points": noise_post.N_POINTS,
                "points_per_decade": noise_post.POINTS_PER_DECADE,
            },
            "batch": {
                "files": {
                    "envelope": {"path": paths["envelope"], "sha256": identity["envelope_sha256"]},
                    "request": {"path": paths["request"], "sha256": identity["request_sha256"]},
                    "bench_body": {"path": paths["body"], "sha256": identity["bench_body_sha256"]},
                },
            },
            "files": files,
        },
    }
    doc = {
        "schema": RECORD_SCHEMA,
        "record_id": rid,
        "_comment": [
            f"The selection entry of batch noise record {rid} (issue #502), written by "
            "sim/input-noise/klt/run.sh from the run's own artifacts: paste `record` under `records` in "
            "signoff/characterization/selection.json to select it. Its `noise_raw.batch` block names the "
            "envelope, request and bench body the retained per-corner log and spectrum were taken from; "
            "signoff/characterization re-derives every cell from those bytes (noise_raw_audit).",
            "The entry declares no `valid_when`: this record carries no op_pass column (klt sim runs one "
            "analysis per corner; the harness's operating-point sanity and closed-loop-gain guards are not "
            "reproduced). Selecting it for the input_noise row needs an operating-point source: add "
            "`noise_raw.batch.op_join` naming the selected same-DUT record whose CSV carries the per-point "
            "vout_dc_v / vd1_dc_v / vd2_dc_v / vtail_dc_v the audit re-derives the harness op_pass gate "
            "from (issue #497); signoff/characterization refuses the entry without it.",
        ],
        "provenance": identity,
        "record": entry,
    }
    (out / f"{rid}.record.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write-record", help="stage the retained evidence, the record and its selection entry")
    w.add_argument("--rid", required=True)
    w.add_argument("--repo-root", required=True)
    w.add_argument("--envelope", required=True,
                   help="the run's envelope; pinned at sim/input-noise/klt/records/<rid>.sim.json")
    w.add_argument("--request", required=True)
    w.add_argument("--body", required=True)
    w.add_argument("--harness-id", required=True, help="the harness record kept as the same-DUT control")
    w.add_argument("--out-dir", required=True)
    a = parser.parse_args(argv)
    try:
        out = write_record(a)
    except (EvidenceError, OSError) as exc:
        print(f"evidence.py: {exc}", file=sys.stderr)
        return 1
    print(f"evidence.py: staged {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
