#!/usr/bin/env python3
"""Pure, stdlib-only pairing and audit of the two-pass output-swing batch
evidence (issue #503).

The archived single-pass window (-10..+40 mV) cannot show that a
changed circuit's crossing lies inside it. The harness definition centres a
+-25 mV fine sweep on the coarse pass's measured Vout = Vcm crossing; klt
cannot centre a sweep on a measured value, so the producer runs the coarse
pass first, calls `fine_window` per corner, and submits that corner's fine
request with the rendered window. This module is the offline half: given the
two passes' pinned evidence for one corner it validates that they describe
the same DUT, bench, simulator and PVT point, that the fine window is the
serialized crossing +- half-span, and then reconstructs every
`swing_post.AUDIT_FIELDS` cell with the existing definitions (never a second
copy of them). Nothing here touches ngspice, klt or the network.

A "pass" is a dict:
  pid          "<corner>_<temp>C_<vdd>V" point id
  dut_sha256   hash of the simulated circuit (netlist closure)
  bench_sha256 hash of the simulated bench body
  simulator    engine + version string
  worker_version_banner, worker_ngspice_sha256, runner_klt_version   worker build, simulator binary and runner
  model_inputs, runner_osdi_digests   staged model and loaded OSDI hashes by name
  process, temp_c, vdd_v, vcm_v   the PVT key actually simulated
  start, stop, step               the Vid sweep actually run
  vid, vout [, ivdd]              the sampled curves (ivdd: fine pass only)
`waveform_to_pass_curves` converts a klt waveform artifact into those curves.
"""
from __future__ import annotations

import math
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

_SWING = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SWING))
sys.path.insert(0, str(_SWING.parent / "tools"))
import swing_post  # noqa: E402
from env_identity import REQUIRED_OSDI_FILES  # noqa: E402

# Ratified limits (spec/target-spec.md section 2 [DR-2]); literal numbers, as
# the native fine measurements carry them. Source of truth: signoff/characterization/
# selection.json rows swing_headroom_vdd / swing_headroom_vss / swing_span;
# the characterization reader applies those limits to the audited values.
LIMITS = {"headroom_hi_v": 0.251, "headroom_lo_v": 0.141, "swing_span_v": 0.571}
# tb_swing.body.spice with Cload out vss 2e-12. The record's "CL = 2 pF"
# statement applies to this exact bench, even when replaying after a bench edit.
BENCH_2PF_SHA256 = "20d7d6b5a2a7fb9d4b63329f23090479487fbe341395cb41981b0c7a157646e2"
IDENTITY_KEYS = ("dut_sha256", "bench_sha256", "simulator", "process", "temp_c", "vdd_v", "vcm_v")


class PairError(Exception):
    """A corner's evidence cannot be paired or measured; the text names the corner and reason."""

    def __init__(self, pid, reason):
        super().__init__(f"point {pid}: {reason}")
        self.pid = pid
        self.reason = reason


def _waveform_rows(points, cols, pid):
    """(line, scale, [value per vector]) per waveform point, 1-based line:
    the JSON numbers converted directly, each refused unless finite (a JSON
    document may carry NaN or Infinity, and so may a numeric string)."""
    for i, p in enumerate(points):
        try:
            row = [float(p[c]) for c in cols]
        except (IndexError, TypeError, ValueError) as exc:
            raise PairError(pid, f"waveform row {i} is short or non-numeric ({exc!r}): {p!r}") from None
        if not all(map(math.isfinite, row)):
            bad = next(x for x in row if not math.isfinite(x))
            raise PairError(pid, f"invalid curve: {pid}:{i + 1}: non-finite value '{bad}'")
        yield i + 1, row[0], row[1:]


def waveform_to_pass_curves(wf, vectors, pid="waveform"):
    """(vid, [column per vector]) from a klt waveform JSON
    ({"variables": [...], "points": [[x, y...]...]}); the sweep variable is
    variables[0]. Every requested vector must be present and finite, and the
    sweep strictly increasing with at least two samples -- the wrdata
    reader's rules, through swing_post.sweep_columns. The JSON numbers are
    the columns; nothing is re-serialized as wrdata text."""
    variables = wf.get("variables") or []
    if not all(isinstance(v, dict) for v in variables):
        raise PairError(pid, f"waveform variables must be objects with a name, got {variables!r}")
    names = [v.get("name") for v in variables]
    try:
        cols = [0] + [names.index(v) for v in vectors]
    except ValueError as exc:
        raise PairError(pid, f"waveform lacks a requested vector ({exc}); has {names}") from None
    try:
        return swing_post.sweep_columns(_waveform_rows(wf.get("points") or [], cols, pid), len(vectors), pid)
    except swing_post.SwingError as exc:
        raise PairError(pid, f"invalid curve: {exc}") from None


def fine_window(coarse_vid, coarse_vout, vcm, halfspan=None):
    """The fine sweep window for one corner: the serialized (%.9g) unique
    coarse crossing +- half-span, exactly the hop the harness runner makes.
    The producer must pin the returned start/stop at full float precision
    (repr): `audit_pair` compares them for exact equality, and a %.9g
    re-serialization of the window fails that check on most corners.
    Raises PairError-free ValueError when there is not exactly one crossing."""
    half = float(swing_post.CONFIG["fine_halfspan_v"]) if halfspan is None else halfspan
    c = swing_post.coarse_measure(coarse_vid, coarse_vout, vcm)
    if c["n_crossings"] != 1:
        raise ValueError(f"{c['n_crossings']} Vout=Vcm crossings (expected exactly 1)")
    vos9 = float(swing_post.serialize(c["vos"]))
    return vos9 - half, vos9 + half, vos9


def _identity(pid, label, p):
    curves = ("vid", "vout") + (("ivdd",) if label == "fine" else ())
    for k in IDENTITY_KEYS + ("start", "stop", "step") + curves:
        if k not in p:
            raise PairError(pid, f"{label} pass records no {k}")
    if p["bench_sha256"] != BENCH_2PF_SHA256:
        raise PairError(pid, f"{label} pass bench_sha256 {p['bench_sha256']!r} differs from the supported 2 pF bench")
    for field in ("worker_version_banner", "runner_klt_version"):
        value = p.get(field)
        if not isinstance(value, str) or not value.strip():
            raise PairError(pid, f"{label} pass records no {field}")
    if not isinstance(p.get("worker_ngspice_sha256"), str) or not re.fullmatch("[0-9a-f]{64}", p["worker_ngspice_sha256"]):
        raise PairError(pid, f"{label} pass records no worker_ngspice_sha256")
    for field in ("model_inputs", "runner_osdi_digests"):
        models = p.get(field)
        if not isinstance(models, dict) or not models or not all(
            isinstance(name, str) and name.strip() and isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)
            for name, digest in models.items()
        ):
            raise PairError(pid, f"{label} pass records invalid {field}")
    missing = sorted(set(REQUIRED_OSDI_FILES) - p["runner_osdi_digests"].keys())
    if missing:
        raise PairError(pid, f"{label} pass runner_osdi_digests lacks {', '.join(missing)}")


def _check_same_worker(pid, label, evidence, reference):
    for field in ("worker_version_banner", "worker_ngspice_sha256", "runner_klt_version",
                  "model_inputs", "runner_osdi_digests"):
        if evidence[field] != reference[field]:
            raise PairError(pid, f"{label} worker differs from the coarse pass at {reference['pid']} on {field}")


def audit_pair(pid, coarse, fine, criterion=None):
    """Validate and measure one corner. Returns {"fields": {AUDIT_FIELD: serialized},
    "verdicts": {limit: bool}, "valid": True, "coarse": coarse_measure dict,
    "fine": fine_measure dict (what defchecks._check_swing_raw consumes)}; raises PairError on any
    evidence problem (the corner and reason are in the message)."""
    crit = float(swing_post.CONFIG["criterion_frac"]) if criterion is None else criterion
    for label, p in (("coarse", coarse), ("fine", fine)):
        _identity(pid, label, p)
        if p.get("pid") != pid:
            raise PairError(pid, f"{label} pass is for point {p.get('pid')!r}")
    _check_same_worker(pid, "fine", fine, coarse)
    for k in IDENTITY_KEYS:
        if coarse[k] != fine[k]:
            raise PairError(pid, f"coarse/fine passes disagree on {k} ({coarse[k]!r} vs {fine[k]!r}) -- not the same DUT/corner")
    cfg = {k: float(v) for k, v in swing_post.CONFIG.items()}
    if (coarse["start"], coarse["stop"], coarse["step"]) != (cfg["coarse_start_v"], cfg["coarse_stop_v"], cfg["coarse_step_v"]):
        raise PairError(pid, f"coarse sweep {coarse['start']}..{coarse['stop']} step {coarse['step']} is not the pinned configuration")
    if fine["step"] != cfg["fine_step_v"]:
        raise PairError(pid, f"fine step {fine['step']} is not the pinned {cfg['fine_step_v']}")
    for label, p in (("coarse", coarse), ("fine", fine)):
        want = swing_post.sweep_count(p["start"], p["stop"], p["step"])
        for k in ("vid", "vout") + (("ivdd",) if label == "fine" else ()):
            if len(p[k]) != want:
                raise PairError(pid, f"{label} curve has {len(p[k])} samples; its sweep declares {want}"
                                     + ("" if k == "vid" else f" ({k})"))
        # The count pins (stop-start)/step, not start: reconcile the declared
        # window with the sweep axis the curve actually carries.
        tol = 0.5 * p["step"]
        if abs(p["vid"][0] - p["start"]) > tol or abs(p["vid"][-1] - p["stop"]) > tol:
            raise PairError(pid, f"{label} curve spans {p['vid'][0]!r}..{p['vid'][-1]!r}, "
                                 f"not the declared sweep {p['start']!r}..{p['stop']!r}")
    if abs(2.0 * coarse["vcm_v"] - coarse["vdd_v"]) > 1e-9:
        raise PairError(pid, "common mode is not VDD/2")
    c = swing_post.coarse_measure(coarse["vid"], coarse["vout"], coarse["vcm_v"])
    if c["n_crossings"] != 1:
        raise PairError(pid, f"coarse sweep has {c['n_crossings']} Vout=Vcm crossings (expected exactly 1)")
    if c["plateau_ok"] != 1:
        raise PairError(pid, "coarse sweep does not clip flat on both ends (plateau check failed)")
    vos9 = float(swing_post.serialize(c["vos"]))
    if fine["start"] != vos9 - cfg["fine_halfspan_v"] or fine["stop"] != vos9 + cfg["fine_halfspan_v"]:
        raise PairError(
            pid, f"fine window {fine['start']!r}..{fine['stop']!r} is not the coarse crossing "
                 f"{swing_post.serialize(c['vos'])} +/- {cfg['fine_halfspan_v']:g} V")
    clip_high = float(swing_post.serialize(c["clip_high"]))
    clip_low = float(swing_post.serialize(c["clip_low"]))
    m = swing_post.fine_measure(
        fine["vid"], fine["vout"], fine["ivdd"], fine["vdd_v"], fine["vcm_v"],
        clip_high, clip_low, c["plateau_ok"], vos9,
        float("nan"), float("nan"), float("nan"), crit)
    if m["fail"] is not None:
        raise PairError(pid, f"fine sweep: {m['fail']}")
    if m["op_pass"] != 1:
        raise PairError(pid, "per-point sanity rule failed (op_pass=0)")
    fields = {"vdd_v": swing_post.serialize(fine["vdd_v"]), "vcm_v": swing_post.serialize(fine["vcm_v"])}
    fields.update(swing_post.audit_cells(c, m))
    if tuple(fields) != swing_post.AUDIT_FIELDS:
        raise PairError(pid, "audit fields drifted from swing_post.AUDIT_FIELDS")
    verdicts = {name: float(fields[name]) >= lim for name, lim in LIMITS.items()}
    return {"fields": fields, "verdicts": verdicts, "valid": True, "coarse": c, "fine": m}


def _cell_matches(cell, printed):
    """The summary cell is the reproduced %.9g serialization compared
    numerically (Decimal), as signoff/characterization/defchecks._cell_problem
    does: '1.20' and '1.2' are the same cell; a nan matches only a nan."""
    text = (str(cell) if cell is not None else "").strip()
    if printed == "nan":
        return text.lower() == "nan"
    try:
        return Decimal(text) == Decimal(printed)
    except InvalidOperation:
        return False


def check_summary(pid, summary, audited):
    """Compare a summary row (field -> cell text) to the audited cells, each
    numerically at the 9-digit serialization (no tolerance beyond it); this
    also covers the authored vdd_v/vcm_v texts ('1.20'). Returns the problems,
    naming corner and field."""
    bad = []
    for f in swing_post.AUDIT_FIELDS:
        if not _cell_matches(summary.get(f), audited["fields"][f]):
            bad.append(f"point {pid}: {f} summary {summary.get(f)!r} != reproduced {audited['fields'][f]!r}")
    return bad


def audit_population(pids, coarse_passes, fine_passes):
    """Audit every expected corner against a common worker environment.
    Collect missing, duplicate or mismatched passes and measurement failures per corner."""
    problems, out = [], {}
    index = {}
    for label, passes in (("coarse", coarse_passes), ("fine", fine_passes)):
        seen = {}
        for p in passes:
            pid = p.get("pid")
            if pid in seen:
                problems.append(f"point {pid}: duplicate {label} pass")
            seen[pid] = p
        index[label] = seen
        for pid in sorted(set(seen) - set(pids), key=str):
            problems.append(f"point {pid}: {label} pass is outside the expected grid")
    reference = None
    for pid in pids:
        for label in ("coarse", "fine"):
            if pid not in index[label]:
                problems.append(f"point {pid}: missing {label} pass")
        if pid in index["coarse"] and pid in index["fine"]:
            try:
                coarse = index["coarse"][pid]
                measured = audit_pair(pid, coarse, index["fine"][pid])
                if reference is None:
                    reference = coarse
                else:
                    _check_same_worker(pid, "coarse", coarse, reference)
                out[pid] = measured
            except PairError as exc:
                problems.append(str(exc))
    return out, problems


if __name__ == "__main__":
    print(__doc__)
    sys.exit(2)
