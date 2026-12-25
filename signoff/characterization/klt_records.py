"""Load batch `klt sim` populations from pinned envelopes, requests, and bench bodies."""

from __future__ import annotations

import json
import math
import re
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from common import (
    CMRR_PSRR_KLT_DECKS,
    CMRR_PSRR_KLT_KINDS,
    ICMR_KLT_KINDS,
    ICMR_KLT_LIMITS,
    KLT_RAW_KINDS,
    NGSPICE_RE,
    NOISE_KLT_BAND,
    NOISE_KLT_BAND_REL,
    NOISE_KLT_EXPR,
    NOISE_KLT_LIMITS,
    NOISE_OP_CELLS,
    OFFSET_KLT_RAW_KINDS,
    SLEW_KLT_KINDS,
    SLEW_KLT_LIMITS,
    SLEW_KLT_MEASUREMENTS,
    SLEW_KLT_SPICE,
    _load_referenced_record_csv,
    _referenced_snapshot_issue,
    normalized_netlist_hash,
    parse_decimal,
    sha256_bytes,
    sha256_file,
)
from paths import cmrr_direct, icmr_record, icmr_replica_geometry, klt_envelope, noise_post
from rows import parse_capacitance, source_cl_statements

KLT_AC_MEASUREMENTS = {
    "av0_db": ".meas ac av0_db find vdb(out) at=1",
    "gbw_hz": ".meas ac gbw_hz when vdb(out)=0",
    "phase_at_ugf_rad": ".meas ac phase_at_ugf_rad find vp(out) when vdb(out)=0",
}
KLT_OP_PORT_MEASUREMENTS = {
    "ivdd_total_a": "-i(vdd)",
    "vout_dc_v": "v(out)",
    "op_vcm_frac": "v(inp)/v(vdd)",
    "op_vout_offset_frac": "abs(v(out) - v(vdd)/2)/v(vdd)",
    "op_vout_rail_frac": "v(out)/v(vdd)",
}
KLT_OP_INTERNAL_MEASUREMENTS = {
    "vd1_dc_v": "v(d1)",
    "vd2_dc_v": "v(d2)",
    "vtail_dc_v": "v(tail)",
    "vibias_dc_v": "v(ibias)",
    "op_vd1_rail_frac": "v(d1)/v(vdd)",
    "op_vd2_rail_frac": "v(d2)/v(vdd)",
    "op_vtail_rail_frac": "v(tail)/v(vdd)",
}
KLT_REQUIRED_OSDI = ("psp103.osdi", "psp103_nqs.osdi", "mosvar.osdi", "r3_cmc.osdi")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
KLT_BENCH_ELEMENTS = {
    "Lbreak": r"Lbreak\s+inn\s+out\s+1e18",
    "Cinn_acgnd": r"Cinn_acgnd\s+inn\s+vss\s+1",
    "Iibias": r"Iibias\s+vdd\s+ibias\s+dc\s+10u",
    "Vinp": r"Vinp\s+inp\s+0\s+dc\s+\S+\s+ac\s+1",
}
_KLT_CLOAD_RE = re.compile(r"^Cload\s+out\s+vss\s+(\S+)\s*$", re.IGNORECASE | re.MULTILINE)


def _klt_corner_ids(env: dict, label: str, expected_ids: list, problems: list, *, info_ok: bool = False) -> dict:
    """{point_id: corner} for an envelope, refusing duplicates, missing or
    extra points, and any errored, inconclusive or diagnostic-bearing corner.
    A corner whose status is `fail` (a limit miss) IS evidence. `info_ok`: a
    corner's `info` diagnostics (klt's post-grading narration) do not make it
    undecided; `error` and `warning` records still do."""
    out: dict = {}
    for corner in env.get("corners") or []:
        try:
            pid = f"{corner['process']}_{int(corner['temperature_c'])}C_{float(corner['supply_v']['vdd']):.2f}V"
        except (KeyError, TypeError, ValueError):
            problems.append(f"{label}: a corner has no process/temperature/vdd identity")
            continue
        if pid in out:
            problems.append(f"{label}: duplicate corner {pid}")
        out[pid] = corner
        blocking = klt_envelope.blocking_diagnostics(corner) if info_ok else (corner.get("diagnostics") or [])
        if corner.get("status") not in ("pass", "fail") or blocking:
            problems.append(
                f"{label}: point {pid} is not a decided corner "
                f"(status {corner.get('status')!r}, {len(blocking)} diagnostic(s))"
            )
    for pid in expected_ids:
        if pid not in out:
            problems.append(f"{label}: no corner for point {pid}")
    for pid in sorted(set(out) - set(expected_ids)):
        problems.append(f"{label}: corner {pid} is outside the expected grid")
    return out


def _load_pinned_klt_artifacts(
    repo: Path,
    key: str,
    files: dict,
    kinds,
    text_kinds,
    artifact_label: str,
    errors: list,
    *,
    parse_float=None,
) -> dict | None:
    """Hash-verify and read every present pinned artifact in `kinds` (raw text
    for `text_kinds`, JSON otherwise). Returns None when any pin check or read
    fails, appending diagnostics to `errors`."""
    n_err = len(errors)
    docs: dict = {}
    for kind in kinds:
        if kind not in files:
            continue
        pin = files[kind]
        path = repo / pin["path"]
        if not path.is_file():
            errors.append(f"record {key}: missing {artifact_label} {kind} {pin['path']}")
            continue
        try:
            data = path.read_bytes()
            actual = sha256_bytes(data)
            if actual != pin["sha256"]:
                errors.append(
                    f"record {key}: {pin['path']} does not match its selection pin "
                    f"(pinned {pin['sha256']}, actual {actual}) -- re-select deliberately, never re-read silently"
                )
                continue
            text = data.decode("utf-8")
            docs[kind] = text if kind in text_kinds else json.loads(text, parse_float=parse_float)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            errors.append(f"record {key}: cannot read {pin['path']} ({exc})")
    return None if len(errors) > n_err else docs


def _check_klt_envelope_shell(env, label: str, expected_ids: list, problems: list, *,
                              info_ok: bool = False) -> dict | None:
    """Verify an envelope is a JSON object representing a clean, complete batch
    run over `expected_ids`, returning {point_id: corner} (or None when `env`
    is not a dict). `info_ok` is `_klt_corner_ids`'s: the aggregate diagnostics
    count, which includes `info` records, is then not a refusal."""
    if not isinstance(env, dict):
        problems.append(f"{label}: not an object")
        return None
    for field in ("errored", "inconclusive"):
        if env.get(field) != 0:
            problems.append(f"{label}: {field} = {env.get(field)!r}")
    if not info_ok and (env.get("diagnostic_counts") or {}).get("corners_with_diagnostics") != 0:
        problems.append(f"{label}: corners carry diagnostics")
    remote = (env.get("environment") or {}).get("remote") or {}
    if not remote.get("job_id"):
        problems.append(f"{label}: no environment.remote.job_id (not a batch run)")
    corners = _klt_corner_ids(env, label, expected_ids, problems, info_ok=info_ok)
    count = env.get("corner_count")
    passed = env.get("passed")
    failed = env.get("failed")
    n_pass = sum(1 for c in corners.values() if c.get("status") == "pass")
    n_fail = sum(1 for c in corners.values() if c.get("status") == "fail")
    if (
        env.get("status") not in ("pass", "fail")
        or isinstance(count, bool)
        or isinstance(passed, bool)
        or isinstance(failed, bool)
        or count != len(expected_ids)
        or n_pass + n_fail != len(expected_ids)
        or passed != n_pass
        or failed != n_fail
        or env.get("status") != ("pass" if n_fail == 0 else "fail")
    ):
        problems.append(
            f"{label}: status {env.get('status')!r}, passed={passed!r}, "
            f"failed={failed!r} of {count!r} disagrees with the {len(expected_ids)}-corner grid "
            f"({n_pass} pass, {n_fail} fail)"
        )
    return corners


def _klt_optional_object(value, label: str, problems: list) -> dict:
    if isinstance(value, dict):
        return value
    if value is not None:
        problems.append(f"{label} must be an object or null")
    return {}


def _check_klt_pdk_and_deck(env: dict, label: str, problems: list) -> None:
    """Verify an envelope's provenance names ihp-sg13g2 and cornerMOSlv.lib at
    the recorded models_lib_sha256."""
    e = env.get("environment") or {}
    prov = env.get("provenance") or {}
    if (prov.get("pdk") or {}).get("name") != "ihp-sg13g2":
        problems.append(f"{label}: PDK is {(prov.get('pdk') or {}).get('name')!r}, not ihp-sg13g2")
    deck = prov.get("deck") or {}
    if deck.get("name") != "cornerMOSlv.lib" or deck.get("content_hash") != "sha256:" + str(e.get("models_lib_sha256")):
        problems.append(
            f"{label}: model deck identity {deck.get('name')!r} {deck.get('content_hash')!r} "
            "is not cornerMOSlv.lib at the recorded models_lib_sha256"
        )


def _check_klt_pair_engine(env_a: dict, env_b: dict, problems: list) -> str:
    """Verify two paired batch `klt sim` envelopes ran the same identified
    ngspice version and model deck hash, returning the version string."""
    ea, eb = env_a["environment"], env_b["environment"]
    if ea.get("engine") != "ngspice" or ea.get("engine") != eb.get("engine") or ea.get("engine_version") != eb.get("engine_version"):
        problems.append(
            f"the two envelopes disagree on the engine "
            f"({ea.get('engine')} {ea.get('engine_version')} vs {eb.get('engine')} {eb.get('engine_version')})"
        )
    version = str(ea.get("engine_version") or "")
    if not re.fullmatch(r"\d+", version):
        problems.append(f"unreadable engine_version {ea.get('engine_version')!r}")
    if ea.get("models_lib_sha256") != eb.get("models_lib_sha256") or not ea.get("models_lib_sha256"):
        problems.append("the two envelopes disagree on the model deck hash")
    return version


def _check_klt_envelope_provenance(
    env: dict,
    label: str,
    version: str,
    snapshot_rel: str,
    snap_hash: str | None,
    body_pin: dict,
    problems: list,
    *,
    family: Literal["open-loop", "slew", "offset", "noise", "icmr"],
) -> None:
    """Verify simulator banners, PDK, model deck, DUT closure, and bench-body
    provenance on one batch `klt sim` envelope."""
    e = env.get("environment") or {}
    remote = e.get("remote") or {}
    worker_label = f"{label}: environment.remote.worker_environment"
    worker = _klt_optional_object(remote.get("worker_environment"), worker_label, problems)
    simulator = _klt_optional_object(worker.get("simulator"), f"{worker_label}.simulator", problems)
    engine_build = _klt_optional_object(e.get("engine_build"), f"{label}: environment.engine_build", problems)
    for b_label, banner in (
        ("worker banner", simulator.get("version_banner")),
        ("engine_build banner", engine_build.get("version_banner")),
    ):
        if banner is not None and (not isinstance(banner, str) or sorted(set(NGSPICE_RE.findall(banner))) != [version]):
            problems.append(f"{label}: {b_label} does not name ngspice-{version} (contradictory simulator version)")
    _check_klt_pdk_and_deck(env, label, problems)
    entries = e.get("netlist_closure")
    if not isinstance(entries, list):
        problems.append(f"{label}: netlist_closure must be a list")
        return
    closure: list[tuple[str, str]] = []
    for index, entry in enumerate(entries):
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or not entry["path"]
            or not isinstance(entry.get("sha256"), str)
            or not _HEX64_RE.fullmatch(entry["sha256"])
        ):
            problems.append(f"{label}: malformed netlist_closure entry at index {index} (expected a path and SHA-256)")
            return
        closure.append((entry["path"], "sha256:" + entry["sha256"]))

    if family == "open-loop":
        dut = [(path, digest) for path, digest in closure if path == snapshot_rel]
        extra = {path for path, _ in closure} - {snapshot_rel, body_pin["path"]}
        if extra:
            problems.append(f"{label}: unexpected extra netlist_closure entries {sorted(extra)}")
    else:
        # Both offset benches include opamp_core.spice even when the selected copy is renamed.
        name = "opamp_core.spice" if family == "offset" else Path(snapshot_rel).name
        dut = [(path, digest) for path, digest in closure if Path(path).name == name]
    if not dut or (family in ("offset", "noise", "icmr") and len(dut) != 1) or any(digest != snap_hash for _, digest in dut):
        problems.append(
            f"{label}: simulated DUT (closure entries {dut}) "
            f"is not the selected netlist snapshot {snapshot_rel} ({snap_hash})"
        )

    body_path = (env.get("netlist") or {}).get("path")
    expected_path = body_path if family == "slew" else body_pin["path"]
    if family != "slew" and body_path != expected_path:
        problems.append(f"{label}: netlist path {body_path!r} is not the pinned bench body")
    body_hashes = {digest for path, digest in closure if path == expected_path}
    if body_hashes != {body_pin["sha256"]} or "sha256:" + str(e.get("netlist_sha256")) != body_pin["sha256"]:
        problems.append(f"{label}: simulated bench body is not the pinned {body_pin['path']}")


def _check_klt_bench_cload(body_text: str, body_label: str, md_text: str, problems: list) -> Decimal | None:
    """Verify a bench body declares exactly one `Cload out vss <val>` matching
    a CL stated in the record's markdown prose, returning its value in Farads."""
    body = "\n".join(line for line in body_text.splitlines() if not line.lstrip().startswith("*"))
    loads = _KLT_CLOAD_RE.findall(body)
    if len(loads) != 1:
        problems.append(f"{body_label}: {len(loads)} Cload elements (need exactly one)")
        return None
    try:
        cload = Decimal(loads[0])
    except InvalidOperation:
        cload = None
    stated = {parse_capacitance(s)[0] for s in source_cl_statements(md_text)} - {None}
    if cload is None or cload not in stated:
        problems.append(
            f"{body_label}: Cload {loads[0]} is not a CL the record's own prose states ({sorted(source_cl_statements(md_text))})"
        )
        return None
    return cload


def _klt_values(corner: dict, wanted) -> dict:
    got = {m.get("name"): m.get("value") for m in corner.get("measurements") or []}
    return {name: got.get(name) for name in wanted}


def _klt_osdi_map(env: dict, label: str, problems: list) -> dict[str, str]:
    try:
        by_name = klt_envelope.osdi_hashes(env.get("environment") or {}, label)
    except klt_envelope.InputError as exc:
        problems.append(str(exc))
        return {}
    missing = [m for m in KLT_REQUIRED_OSDI if m not in by_name]
    if missing:
        problems.append(f"{label}: missing required OSDI preload model(s) {missing}")
    return by_name


def _load_klt_population(repo: Path, key: str, kr: dict, expected: list, snapshot_rel: str,
                         md_text: str, records: dict, errors: list) -> dict | None:
    """Pin-check and strictly cross-check the open-loop `klt sim` evidence and
    return the per-point raw values (KLT_AUDIT_RULE). None when anything is
    wrong; problems name the artifact and point. klt's `info` diagnostics are
    narration (`klt_envelope.blocking_diagnostics`); `error` and `warning`
    records make the corner undecided."""
    expected_ids = [pid for pid, _ in expected]
    docs = _load_pinned_klt_artifacts(
        repo, key, kr["files"], KLT_RAW_KINDS, ("bench_body",), "raw klt artifact", errors
    )
    if docs is None:
        return None
    problems: list[str] = []
    snap = repo / snapshot_rel
    snap_hash = sha256_file(snap) if snap.is_file() else None
    snap_norm = normalized_netlist_hash(snap) if snap.is_file() else None
    body_pin = kr["files"]["bench_body"]
    envs = {}
    for kind in ("ac", "op"):
        env = docs[kind]
        label = f"{kind} envelope {kr['files'][kind]['path']}"
        corners = _check_klt_envelope_shell(env, label, expected_ids, problems, info_ok=True)
        if corners is not None:
            envs[kind] = {"env": env, "corners": corners, "label": label}
    if problems:
        errors.extend(f"record {key}: klt raw evidence: {p}" for p in problems)
        return None

    ac_env, op_env = envs["ac"]["env"], envs["op"]["env"]
    version = _check_klt_pair_engine(ac_env, op_env, problems)
    ea, eo = ac_env["environment"], op_env["environment"]
    ac_osdi = _klt_osdi_map(ac_env, "ac envelope", problems)
    op_osdi = _klt_osdi_map(op_env, "op envelope", problems)
    if ac_osdi and op_osdi and ac_osdi != op_osdi:
        problems.append("the two envelopes disagree on the preloaded OSDI binary hashes")
    ac_csl = {(x.get("name"), x.get("sha256")) for x in ea.get("corner_section_libs") or [] if isinstance(x, dict)}
    op_csl = {(x.get("name"), x.get("sha256")) for x in eo.get("corner_section_libs") or [] if isinstance(x, dict)}
    if ac_csl != op_csl:
        problems.append("the two envelopes disagree on corner_section_libs")
    for kind, env in (("ac", ac_env), ("op", op_env)):
        _check_klt_envelope_provenance(
            env, f"{kind} envelope", version, snapshot_rel, snap_hash, body_pin, problems,
            family="open-loop",
        )
    # requests: the measurement definitions the audit relies on
    ac_req, op_req = docs["ac_request"], docs["op_request"]
    if (ac_req.get("analysis") or {}).get("kind") != "ac" or (ac_req.get("analysis") or {}).get("args") != "dec 20 1 1g":
        problems.append("ac request: analysis is not `ac dec 20 1 1g` (Av0 is read at 1 Hz)")
    if (op_req.get("analysis") or {}).get("kind") != "op":
        problems.append("op request: analysis is not `op`")
    ac_defs = {m.get("name"): m.get("spice") for m in ac_req.get("measurements") or []}
    for name, spice in KLT_AC_MEASUREMENTS.items():
        if ac_defs.get(name) != spice:
            problems.append(f"ac request: measurement {name} is {ac_defs.get(name)!r}, not {spice!r}")
    cont_key = kr.get("dc_continuity")
    op_defs = {m.get("name"): m.get("expr") for m in op_req.get("measurements") or []}
    schematic_op = (cont_key is None) or any(name in op_defs for name in KLT_OP_INTERNAL_MEASUREMENTS)
    required_op_defs = (
        {**KLT_OP_PORT_MEASUREMENTS, **KLT_OP_INTERNAL_MEASUREMENTS}
        if schematic_op
        else KLT_OP_PORT_MEASUREMENTS
    )
    for name, expr in required_op_defs.items():
        if op_defs.get(name) != expr:
            problems.append(f"op request: measurement {name} is {op_defs.get(name)!r}, not {expr!r}")
    for kind, req in (("ac", ac_req), ("op", op_req)):
        if Path(str(req.get("netlist"))).name != Path(body_pin["path"]).name:
            problems.append(f"{kind} request: netlist {req.get('netlist')!r} is not the pinned bench body")
    # bench body: load and the AC-grounded loop
    body = "\n".join(line for line in docs["bench_body"].splitlines() if not line.lstrip().startswith("*"))
    cload = _check_klt_bench_cload(body, "bench body", md_text, problems)
    for name, pattern in KLT_BENCH_ELEMENTS.items():
        if len(re.findall(r"^" + pattern + r"\s*$", body, re.MULTILINE | re.IGNORECASE)) != 1:
            problems.append(f"bench body: element {name} is not present exactly once as `{pattern}`")

    # Optional DC continuity record (when comparing two configurations on the same DUT,
    # or standing in for internal-node OP on the archived port-only record).
    cont_rows: dict = {}
    if cont_key is not None:
        cont_label = f"dc_continuity record {cont_key}"
        cont, _, crows = _load_referenced_record_csv(
            repo, records, cont_key, problems,
            missing=lambda c: f"{cont_label}: CSV is missing",
            pin=lambda c: f"{cont_label}: {c} does not match its selection pin",
            parse=lambda c, exc: f"{cont_label}: cannot parse {c} ({exc})",
        )
        if crows is not None:
            cont_rows = {(r.get("point_id") or "").strip(): r for r in crows}
        issue = _referenced_snapshot_issue(
            repo, cont, lambda: snap_norm,
            missing=lambda rel: f"{cont_label}: netlist_snapshot is missing",
            mismatch=lambda rel: f"{cont_label}: simulated netlist {rel} is not the same circuit as {snapshot_rel}",
        )
        if issue:
            problems.append(issue)

    has_measurement = "measurement" in docs
    measurement = {}
    if has_measurement:
        for corner in docs["measurement"].get("corners") or []:
            try:
                proc, vdd_s, temp_s = corner["corner_id"].split("/")
                pid = f"{proc}_{int(temp_s[:-1])}C_{float(vdd_s[:-1]):.2f}V"
            except (KeyError, ValueError, AttributeError):
                problems.append(f"measurement document: unreadable corner id {corner.get('corner_id')!r}")
                continue
            measurement[pid] = {m.get("name"): m.get("value") for m in corner.get("measurements") or []}
    op_wanted = tuple(required_op_defs)
    frac_keys = (
        ("op_vcm_frac", "op_vout_offset_frac", "op_vout_rail_frac", "op_vd1_rail_frac", "op_vd2_rail_frac", "op_vtail_rail_frac")
        if schematic_op
        else ("op_vcm_frac", "op_vout_offset_frac", "op_vout_rail_frac")
    )
    points: dict = {}
    for pid in expected_ids:
        a = _klt_values(envs["ac"]["corners"][pid], KLT_AC_MEASUREMENTS)
        o_corner = envs["op"]["corners"][pid]
        o = _klt_values(o_corner, op_wanted)
        bad = [n for n, v in (*a.items(), *o.items()) if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v)]
        if bad:
            problems.append(f"point {pid}: missing or non-finite raw value(s) {bad}")
            continue
        sup = o_corner.get("supply_v") or {}
        if envs["ac"]["corners"][pid].get("supply_v") != sup:
            problems.append(f"point {pid}: the AC and OP envelopes use different supplies")
        op_statuses = {
            m.get("name"): m.get("status")
            for m in o_corner.get("measurements") or []
            if isinstance(m, dict) and str(m.get("name") or "").startswith("op_")
        }
        pt_entry = {
            "av0_db": a["av0_db"], "gbw_hz": a["gbw_hz"], "phase_rad": a["phase_at_ugf_rad"],
            "ivdd": o["ivdd_total_a"], "vout": o["vout_dc_v"], "vdd": sup.get("vdd"), "vinp": sup.get("vinp"),
            "schematic_op": schematic_op,
            "reported": {k: o[k] for k in frac_keys},
            "op_statuses": op_statuses,
            "has_measurement": has_measurement,
            "measurement": measurement.get(pid) if has_measurement else None,
            "continuity": cont_rows.get(pid) if cont_key is not None else None,
        }
        if schematic_op:
            pt_entry.update({
                "vout_dc_v": o["vout_dc_v"],
                "vd1_dc_v": o["vd1_dc_v"],
                "vd2_dc_v": o["vd2_dc_v"],
                "vtail_dc_v": o["vtail_dc_v"],
                "vibias_dc_v": o["vibias_dc_v"],
            })
        points[pid] = pt_entry
    if problems:
        errors.extend(f"record {key}: klt raw evidence: {p}" for p in problems)
        return None
    assert cload is not None
    return {
        "points": points, "version": version, "continuity_record": cont_key,
        "schematic_op": schematic_op,
        "jobs": {k: envs[k]["env"]["environment"]["remote"]["job_id"] for k in ("ac", "op")},
        "ibias_a": 10e-6, "cload_f": float(cload),
    }


def _load_slew_klt_population(repo: Path, key: str, sk: dict, expected: list, snapshot_rel: str,
                              md_text: str, errors: list) -> dict | None:
    """Pin-check and strictly cross-check the batch slew `klt sim` envelope
    (issue #501) and return the per-point raw values (SLEW_KLT_AUDIT_RULE).
    A corner that merely misses a limit is a clean (failing) corner, and klt's
    `info` diagnostics are narration; an errored/inconclusive/missing/duplicate/
    outside corner, a `warning` diagnostic, a missing or non-finite
    measurement, a stale DUT or bench hash, or an inconsistent simulator
    version is an error naming the artifact, corner and field."""
    expected_ids = [pid for pid, _ in expected]
    docs = _load_pinned_klt_artifacts(
        repo, key, sk["files"], SLEW_KLT_KINDS, ("bench_body",), "batch slew artifact", errors
    )
    if docs is None:
        return None
    env, req = docs["envelope"], docs["request"]
    label = f"envelope {sk['files']['envelope']['path']}"
    problems: list[str] = []
    corners = _check_klt_envelope_shell(env, label, expected_ids, problems, info_ok=True)
    if not isinstance(req, dict):
        problems.append("slew request: not an object")
    if corners is None or not isinstance(req, dict):
        errors.extend(f"record {key}: slew klt evidence: {p}" for p in problems)
        return None
    e = env.get("environment") or {}
    remote = e.get("remote") or {}
    version = str(e.get("engine_version") or "")
    if e.get("engine") != "ngspice" or not re.fullmatch(r"\d+", version):
        problems.append(f"{label}: engine {e.get('engine')!r} {e.get('engine_version')!r} is not an identified ngspice")
    stated = sorted(set(NGSPICE_RE.findall(md_text)))
    if stated and stated != [version]:
        problems.append(f"{label}: ran ngspice-{version} but the selected record's prose names {', '.join('ngspice-' + s for s in stated)}")
    snap = repo / snapshot_rel
    snap_hash = sha256_file(snap) if snap.is_file() else None
    body_pin = sk["files"]["bench_body"]
    _check_klt_envelope_provenance(
        env, label, version, snapshot_rel, snap_hash, body_pin, problems,
        family="slew",
    )
    if Path(str(req.get("netlist"))).name != Path(body_pin["path"]).name:
        problems.append(f"slew request: netlist {req.get('netlist')!r} is not the pinned bench body")
    if (req.get("analysis") or {}).get("kind") != "tran" or (req.get("analysis") or {}).get("args") != "1n 800n 0 0.05n":
        problems.append("slew request: analysis is not `tran 1n 800n 0 0.05n`")
    defs = {m.get("name"): m for m in req.get("measurements") or []}
    for name in SLEW_KLT_MEASUREMENTS:
        if name not in defs:
            problems.append(f"slew request: measurement {name} is not declared")
    for name, spice in SLEW_KLT_SPICE.items():
        if name in defs and defs[name].get("spice") != spice:
            problems.append(f"slew request: measurement {name} is {defs[name].get('spice')!r}, not {spice!r}")
    for name, limits in SLEW_KLT_LIMITS.items():
        if name in defs and defs[name].get("limits") != limits:
            problems.append(f"slew request: measurement {name} limits are {defs[name].get('limits')!r}, not {limits!r} (a validity bound is never relaxed)")
    cload = _check_klt_bench_cload(docs["bench_body"], "bench body", md_text, problems)
    points: dict = {}
    for pid in expected_ids:
        corner = corners.get(pid)
        if corner is None or corner.get("status") not in ("pass", "fail") or klt_envelope.blocking_diagnostics(corner):
            continue
        got = _klt_values(corner, SLEW_KLT_MEASUREMENTS)
        bad = [n for n in SLEW_KLT_MEASUREMENTS
               if not isinstance(got.get(n), (int, float)) or isinstance(got.get(n), bool) or not math.isfinite(got[n])]
        if bad:
            problems.append(f"point {pid}: missing or non-finite measurement(s) {bad} (no crossing, so no measurement exists)")
            continue
        sup = corner.get("supply_v") or {}
        vdd, vinp = sup.get("vdd"), sup.get("vinp")
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in (vdd, vinp)) or vdd <= 0 or abs(vinp - vdd / 2) > 1e-9:
            problems.append(f"point {pid}: supplies {sup!r} do not put Vcm at VDD/2")
            continue
        points[pid] = {"values": {n: float(got[n]) for n in SLEW_KLT_MEASUREMENTS}, "vdd": float(vdd), "vinp": float(vinp)}
    if problems:
        errors.extend(f"record {key}: slew klt evidence: {p}" for p in problems)
        return None
    assert cload is not None
    return {
        "points": points, "version": version, "job": remote["job_id"],
        "envelope": sk["files"]["envelope"]["path"], "cload_f": float(cload),
    }


def _load_noise_klt_provenance(repo: Path, key: str, batch: dict, expected: list, snapshot_rel: str,
                               md_text: str, errors: list) -> dict | None:
    """Pin-check and strictly cross-check the batch `klt sim` evidence a
    batch-derived `noise_raw` names (issue #502): the envelope, the request it
    ran and the bench body the retained per-corner logs and spectra were taken
    from. Returns {label, corners, version, job, envelope, request}, `corners`
    mapping point_id to the envelope's own measurement values that
    `_load_noise_population` binds each retained pair to; None when anything is
    wrong. A corner that merely misses the ratified bound is a clean (failing)
    corner, and klt's `info` records (`dc_homotopy_recovery`: a completed DC
    stepping method, the path the harness logs show too) are narration. An
    errored/inconclusive/missing/duplicate/outside corner, a `warning`
    diagnostic, a missing or non-finite measurement, a band integrity check
    away from its expected value or not passing, a stale DUT or bench hash, a
    request that is not the documented band, measurements and bound, or an
    inconsistent simulator version is an error naming the artifact, corner
    and field."""
    expected_ids = [pid for pid, _ in expected]
    # The request is read with Decimal numbers, as the grid check
    # (_check_direct_request_grid) and the limit comparison need them.
    docs = _load_pinned_klt_artifacts(
        repo, key, batch["files"], ("envelope", "bench_body"), ("bench_body",), "batch noise artifact", errors
    )
    requests = _load_pinned_klt_artifacts(
        repo, key, batch["files"], ("request",), (), "batch noise artifact", errors, parse_float=Decimal
    )
    if docs is None or requests is None:
        return None
    env, req = docs["envelope"], requests["request"]
    label = f"envelope {batch['files']['envelope']['path']}"
    problems: list[str] = []
    corners = _check_klt_envelope_shell(env, label, expected_ids, problems, info_ok=True)
    if not isinstance(req, dict):
        problems.append("noise request: not an object")
    if corners is None or not isinstance(req, dict):
        errors.extend(f"record {key}: noise klt evidence: {p}" for p in problems)
        return None
    e = env.get("environment") or {}
    remote = e.get("remote") or {}
    version = str(e.get("engine_version") or "")
    if e.get("engine") != "ngspice" or not re.fullmatch(r"\d+", version):
        problems.append(f"{label}: engine {e.get('engine')!r} {e.get('engine_version')!r} is not an identified ngspice")
    stated = sorted(set(NGSPICE_RE.findall(md_text)))
    if stated and stated != [version]:
        problems.append(f"{label}: ran ngspice-{version} but the selected record's prose names {', '.join('ngspice-' + s for s in stated)}")
    snap = repo / snapshot_rel
    snap_hash = sha256_file(snap) if snap.is_file() else None
    body_pin = batch["files"]["bench_body"]
    _check_klt_envelope_provenance(
        env, label, version, snapshot_rel, snap_hash, body_pin, problems,
        family="noise",
    )
    _check_klt_pdk_and_deck(env, label, problems)
    _klt_osdi_map(env, "noise envelope", problems)
    analysis = req.get("analysis") or {}
    if analysis.get("kind") != "noise" or analysis.get("args") != "v(out) Vinp dec 20 100 1meg":
        problems.append("noise request: analysis is not `noise v(out) Vinp dec 20 100 1meg` (the band is part of the number)")
    defs = _direct_measurements(req.get("measurements"), NOISE_KLT_EXPR, "noise request", problems)
    for name, expr in NOISE_KLT_EXPR.items():
        if name in defs and defs[name].get("expr") != expr:
            problems.append(f"noise request: measurement {name} is {defs[name].get('expr')!r}, not {expr!r}")
    for name, limits in NOISE_KLT_LIMITS.items():
        if name in defs and defs[name].get("limits") != limits:
            problems.append(f"noise request: measurement {name} limits are {defs[name].get('limits')!r}, not {limits!r} (the ratified bound and the band are never relaxed)")
    _check_direct_request_grid(req, "noise", problems)
    cload = _check_klt_bench_cload(docs["bench_body"], "bench body", md_text, problems)
    wanted = (noise_post.KLT_INTEGRATED, *noise_post.KLT_SPOTS)
    points: dict = {}
    for pid in expected_ids:
        corner = corners.get(pid)
        if corner is None or corner.get("status") not in ("pass", "fail"):
            continue
        got = _klt_values(corner, NOISE_KLT_EXPR)
        bad = [n for n in (*wanted, *NOISE_KLT_BAND)
               if not isinstance(got.get(n), (int, float)) or isinstance(got.get(n), bool) or not math.isfinite(got[n])]
        if bad:
            problems.append(f"point {pid}: missing or non-finite measurement(s) {bad}")
            continue
        by_name = {m.get("name"): m for m in corner.get("measurements") or []}
        band_bad = [f"{n} = {got[n]!r}" for n, want in NOISE_KLT_BAND.items()
                    if abs(got[n] - want) > NOISE_KLT_BAND_REL * want]
        band_bad += [f"{n} status {by_name.get(n, {}).get('status')!r}" for n in NOISE_KLT_BAND
                     if by_name.get(n, {}).get("status") != "pass"]
        if band_bad:
            problems.append(f"point {pid}: {', '.join(band_bad)} (the band/spot grid is part of the number; expected {NOISE_KLT_BAND})")
            continue
        sup = corner.get("supply_v") or {}
        vdd, vinp = sup.get("vdd"), sup.get("vinp")
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in (vdd, vinp)) or vdd <= 0 or abs(vinp - vdd / 2) > 1e-9:
            problems.append(f"point {pid}: supplies {sup!r} do not put Vcm at VDD/2")
            continue
        points[pid] = {n: float(got[n]) for n in wanted}
    if problems:
        errors.extend(f"record {key}: noise klt evidence: {p}" for p in problems)
        return None
    assert cload is not None
    return {
        "label": label, "corners": points, "version": version, "job": remote["job_id"],
        "envelope": batch["files"]["envelope"]["path"], "request": batch["files"]["request"]["path"],
        "cload_f": float(cload),
    }


def _check_direct_request_identity(req: dict, env: dict, deck: str, repo: Path,
                                   pins: dict, problems: list) -> dict | None:
    """Check the pinned request against the run and return its initialization evidence."""
    label = f"{deck} request"
    e = env.get("environment") or {}
    prov = env.get("provenance") or {}
    models = _klt_optional_object(req.get("models"), f"{label}: models", problems)
    backend = _klt_optional_object(e.get("backend"), f"{deck} envelope: backend", problems)
    recorded_deck = (prov.get("deck") or {}).get("name")
    for field, requested, recorded in (
        ("models.pdk", models.get("pdk"), (prov.get("pdk") or {}).get("name")),
        ("models.lib", models.get("lib"), f"libs.tech/ngspice/models/{recorded_deck}"),
        ("engine", req.get("engine"), e.get("engine")),
        ("netlist_source", req.get("netlist_source"), e.get("netlist_source")),
    ):
        if requested is None or requested != recorded:
            problems.append(f"{label}: {field} {requested!r} disagrees with the recorded run ({recorded!r})")
    if not (req.get("backend") == backend.get("requested") == backend.get("resolved") == "batch"):
        problems.append(f"{label}: backend {req.get('backend')!r} disagrees with the batch execution {backend}")
    if e.get("netlist_source") != "schematic":
        problems.append(f"{deck} envelope: netlist_source must identify the selected schematic")

    options = _klt_optional_object(req.get("options"), f"{label}: options", problems)
    if options.get("stage_model_inputs") is not True:
        problems.append(f"{label}: options.stage_model_inputs must agree with the recorded staged models")
    preloads = options.get("osdi_preload")
    resolved = e.get("osdi_preload_runner_resolved")
    if not isinstance(preloads, list) or not all(isinstance(path, str) for path in preloads):
        problems.append(f"{label}: options.osdi_preload must name the recorded OSDI binaries")
    elif isinstance(resolved, list):
        # Jobs record the original request paths by index, even when the manifest is reordered.
        entries = {item["index"]: item.get("entry") for item in resolved
                   if isinstance(item, dict) and type(item.get("index")) is int}
        if entries != dict(enumerate(preloads)) or len(entries) != len(resolved):
            problems.append(f"{label}: options.osdi_preload disagrees with the runner-resolved preload list")
    else:
        try:
            names = klt_envelope.osdi_hashes(e, f"{deck} envelope")
        except klt_envelope.InputError as exc:
            problems.append(str(exc))
        else:
            if [Path(path).name for path in preloads] != list(names):
                problems.append(f"{label}: options.osdi_preload disagrees with the recorded OSDI binaries")

    body = repo / pins[f"{deck}_body"]["path"]
    directory = (repo / pins[f"{deck}_request"]["path"]).parent
    netlist = req.get("netlist")
    if (not isinstance(netlist, str) or Path(netlist).is_absolute() or not (directory / netlist).is_file()
            or (directory / netlist).resolve() != body.resolve()):
        problems.append(f"{label}: netlist {netlist!r} is not the pinned bench body")
    envelope_label = f"{deck} envelope {pins[f'{deck}_envelope']['path']}"
    try:
        reported = cmrr_direct.check_sweep_settings(req, env, deck, envelope_label)
    except klt_envelope.InputError as exc:
        problems.append(str(exc))
        return None
    return _direct_init_evidence(options["ngspice_init"], env, reported, envelope_label, problems)


def _direct_init_evidence(requested: list, env: dict, reported: list, label: str, problems: list) -> dict | None:
    diagnostics = env.get("diagnostics", [])
    if not isinstance(diagnostics, list):
        problems.append(f"{label}: expected a list of diagnostics")
        return None
    warnings = [d for d in diagnostics if isinstance(d, dict) and d.get("code") == "batch_ngspice_init_unverified"]
    for warning in warnings:
        jobs = warning.get("jobs")
        if warning.get("simulator_application") != "unverified" or not isinstance(jobs, list):
            problems.append(f"{label}: invalid ngspice_init worker diagnostic")
            return None
        for job in jobs:
            if not isinstance(job, dict) or job.get("request_identity") not in ("unverified", "digest_reported"):
                problems.append(f"{label}: invalid ngspice_init job identity in worker diagnostic")
                return None
            if job["request_identity"] == "digest_reported" and job.get("job_id") not in reported:
                problems.append(f"{label}: ngspice_init diagnostic claims a digest for job {job.get('job_id')} without a matching worker digest")
                return None
    return {"requested_lines": requested, "jobs_with_matching_digest": reported,
            "simulator_application": "unverified", "diagnostics": warnings}


def _check_direct_request_grid(req: dict, deck: str, problems: list) -> None:
    """PVT45 sweeps process and temperature independently, and pairs VINP with VDD by index."""
    axes = req.get("corners")
    if not isinstance(axes, dict):
        problems.append(f"{deck} request: missing corners axes")
        return
    extra_axes = axes.keys() - {"process", "temperature_c", "supply_v"}
    if extra_axes:
        problems.append(f"{deck} request: unsupported nominal PVT45 axes in corners: {sorted(extra_axes)}")
    if req.get("exclude") not in (None, []):
        problems.append(f"{deck} request: nominal PVT45 does not permit exclude rules")
    for field in ("monte_carlo", "_explicit_points"):
        if req.get(field) is not None:
            problems.append(f"{deck} request: {field} overrides the nominal PVT45 population")

    def covers(values, expected):
        return (isinstance(values, list) and len(values) == len(expected)
                and all(values.count(item) == 1 for item in expected))

    processes = axes.get("process")
    if isinstance(processes, list) and all(isinstance(p, dict) for p in processes):
        names = [p.get("name") for p in processes]
        for process in processes:
            sections = [process.get("name"),
                        {"lib": "libs.tech/ngspice/models/cornerCAP.lib", "section": "cap_typ"},
                        {"lib": "libs.tech/ngspice/models/cornerRES.lib", "section": "res_typ"}]
            if process.get("sections") != sections:
                problems.append(f"{deck} request: process {process.get('name')!r} has unexpected model sections")
    else:
        names = []
    if not covers(names, klt_envelope.PROCESSES):
        problems.append(f"{deck} request: process axis does not cover the five selected sections once")
    if not covers(axes.get("temperature_c"), klt_envelope.TEMPERATURES):
        problems.append(f"{deck} request: temperature_c axis does not cover the selected temperatures once")
    supply = axes.get("supply_v")
    if isinstance(supply, dict) and set(supply) == {"vdd", "vinp"}:
        vdd, vinp = supply["vdd"], supply["vinp"]
        if isinstance(vdd, list) and isinstance(vinp, list) and len(vdd) == len(vinp):
            if covers(list(zip(vdd, vinp)), [(v, v / 2) for v in klt_envelope.DECIMAL_SUPPLIES]):
                return
    problems.append(f"{deck} request: supply_v axis must pair each selected VDD with VINP = VDD/2")


def _direct_measurements(entries, names, label, problems):
    """Index by name without silently collapsing duplicates or accepting extra measurements."""
    by_name = {}
    for m in entries if isinstance(entries, list) else ():
        if not isinstance(m, dict) or m.get("name") not in names or m["name"] in by_name:
            problems.append(f"{label}: unexpected or duplicate measurement {m!r}")
            continue
        by_name[m["name"]] = m
    return by_name


def _load_cmrr_psrr_klt_population(repo: Path, key: str, ck: dict, expected: list, snapshot_rel: str,
                                   md_text: str, records: dict, errors: list) -> dict | None:
    """Pin-check and strictly cross-check the CMRR and PSRR direct-deck `klt sim`
    envelopes (issue #514) and return the per-point raw values
    (CMRR_PSRR_KLT_AUDIT_RULE). klt's `info` diagnostics are narration
    (`klt_envelope.blocking_diagnostics`). Every defect is an error naming the
    artifact, corner and field: a missing/duplicate/outside/undecided corner,
    a corner carrying a `warning` diagnostic, a missing or non-finite
    measurement, a stale DUT or bench hash, an edited request definition or
    limit, two envelopes that are not the same run conditions, or an
    inconsistent simulator version. The harness record named as `control`
    contributes its Acm0 column only."""
    n_err = len(errors)
    expected_ids = [pid for pid, _ in expected]
    # Grade the decimal written by the simulator, including values near a floor.
    docs = _load_pinned_klt_artifacts(
        repo, key, ck["files"], CMRR_PSRR_KLT_KINDS, ("cmrr_body", "psrr_body"),
        "batch cmrr-psrr artifact", errors, parse_float=Decimal,
    )
    control_acm0: dict[str, Decimal] = {}
    control_key = ck["control"]
    control, control_csv, crows = _load_referenced_record_csv(
        repo, records, control_key, errors,
        missing=lambda c: f"record {key}: control record {control_key!r} csv {c} is missing",
        pin=lambda c: f"record {key}: control record {c} does not match its selection pin",
        parse=lambda c, exc: f"record {key}: cannot parse control record {c} ({exc})",
    )
    # Issue #497: the control's Acm0 is this DUT's only when the control
    # simulated this record's circuit. A dispatch worker cannot run a new
    # harness control, so a control of another netlist is admitted and its
    # Acm0 is simply not compared (the report states the lost coverage); the
    # same-DUT comparison and its tolerance are unchanged.
    snap = repo / snapshot_rel
    control_same_dut = _referenced_control_same_dut(repo, control, lambda: normalized_netlist_hash(snap))
    if control_same_dut is None:
        errors.append(
            f"record {key}: control record {control_key!r}: netlist_snapshot "
            f"{control.get('netlist_snapshot')!r} is missing -- the control's circuit cannot be identified"
        )
    elif control_same_dut and crows is not None:
        for row in crows:
            value, _ = parse_decimal(row.get("acm0_db"))
            if value is not None:
                control_acm0[(row.get("point_id") or "").strip()] = value
        for pid in expected_ids:
            if pid not in control_acm0:
                errors.append(f"record {key}: control record {control_csv}: no finite acm0_db for point {pid}")
    if docs is None or len(errors) > n_err:
        return None
    problems: list[str] = []
    decks: dict = {}
    snap_hash = sha256_file(snap) if snap.is_file() else None
    cl_stated = {parse_capacitance(s)[0] for s in source_cl_statements(md_text)} - {None}
    for deck, spec in CMRR_PSRR_KLT_DECKS.items():
        env, req = docs[f"{deck}_envelope"], docs[f"{deck}_request"]
        pins = ck["files"]
        label = f"envelope {pins[f'{deck}_envelope']['path']}"
        if not isinstance(env, dict) or not isinstance(req, dict):
            problems.append(f"{deck}: envelope and request must be JSON objects")
            continue
        if not isinstance(env.get("corners"), list):
            problems.append(f"{label}: no corners[] array")
            continue
        try:
            klt_envelope.check_nominal_pvt_summary(env, len(expected_ids), info_ok=True)
        except klt_envelope.InputError as exc:
            problems.append(f"{label}: {exc}")
        try:
            klt_envelope.check_coverage(env, label)
        except klt_envelope.InputError as exc:
            problems.append(str(exc))
        e = env.get("environment") or {}
        jobs = klt_envelope.batch_job_ids(env)
        if not jobs:
            problems.append(f"{label}: no environment.remote batch job (not a batch run)")
        version = str(e.get("engine_version"))
        try:
            klt_envelope.check_batch_ngspice(env, label)
        except klt_envelope.InputError as exc:
            problems.append(str(exc))
        stated = sorted(set(NGSPICE_RE.findall(md_text)))
        if stated and stated != [version]:
            problems.append(f"{label}: ran ngspice-{version} but the selected record's prose names {', '.join('ngspice-' + s for s in stated)}")
        _check_klt_pdk_and_deck(env, label, problems)
        try:
            closure = klt_envelope.netlist_closure(env, label)
        except klt_envelope.InputError as exc:
            problems.append(str(exc))
            continue
        dut = {p: "sha256:" + str(h) for p, h in closure.items() if Path(p).name == Path(snapshot_rel).name}
        if not dut or set(dut.values()) != {snap_hash}:
            problems.append(f"{label}: simulated DUT {dut or sorted(closure)} is not the selected netlist snapshot {snapshot_rel} ({snap_hash})")
        body_pin = pins[f"{deck}_body"]
        try:
            cmrr_direct.check_body_identity(env, closure, body_pin["path"], body_pin["sha256"].removeprefix("sha256:"), label)
        except klt_envelope.InputError as exc:
            problems.append(str(exc))
        init_evidence = _check_direct_request_identity(req, env, deck, repo, pins, problems)
        _check_direct_request_grid(req, deck, problems)
        defs = _direct_measurements(req.get("measurements"), spec["names"], f"{deck} request", problems)
        reported = _direct_measurements(env.get("measurements"), spec["names"], label, problems)
        for name in spec["names"]:
            if name not in defs:
                problems.append(f"{deck} request: measurement {name} is not declared")
                continue
            if defs[name].get("unit") != "dB":
                problems.append(f"{deck} request: measurement {name} unit must be dB")
            if name not in reported:
                problems.append(f"{label}: measurement {name} is missing from the envelope summary")
            else:
                for field in ("unit", "limits"):
                    if reported[name].get(field) != defs[name].get(field):
                        problems.append(f"{label}: measurement {name} {field} disagrees with the {deck} request")
            if "spice" in spec and name in spec["spice"] and defs[name].get("spice") != spec["spice"][name]:
                problems.append(f"{deck} request: measurement {name} is {defs[name].get('spice')!r}, not {spec['spice'][name]!r}")
            if name in spec["expr"] and defs[name].get("expr") != spec["expr"][name]:
                problems.append(f"{deck} request: measurement {name} is {defs[name].get('expr')!r}, not {spec['expr'][name]!r}")
            if defs[name].get("limits") != spec["limits"].get(name):
                problems.append(f"{deck} request: measurement {name} limits are {defs[name].get('limits')!r}, not {spec['limits'].get(name)!r} (a validity bound is never relaxed)")
        cload = cmrr_direct.output_load_f(docs[f"{deck}_body"])
        if cload not in cl_stated:
            problems.append(f"{deck} bench body: Cloada/Cloadb are not one CL the record's own prose states ({sorted(source_cl_statements(md_text))})")
        corners: dict = {}
        for corner in env.get("corners") or []:
            try:
                pid = klt_envelope.key_str(klt_envelope.exact_pvt_key(corner))
            except klt_envelope.InputError as exc:
                problems.append(f"{label}: {exc}")
                continue
            if pid in corners:
                problems.append(f"{label}: duplicate corner {pid}")
            corners[pid] = corner
        for pid in expected_ids:
            if pid not in corners:
                problems.append(f"{label}: no corner for point {pid}")
        for pid in sorted(set(corners) - set(expected_ids)):
            problems.append(f"{label}: corner {pid} is outside the expected grid")
        points: dict = {}
        for pid in expected_ids:
            corner = corners.get(pid)
            if corner is None:
                continue
            blocking = klt_envelope.blocking_diagnostics(corner)
            if corner.get("status") not in ("pass", "fail") or blocking:
                problems.append(f"{label}: point {pid} is not a decided corner (status {corner.get('status')!r}, {len(blocking)} diagnostic(s))")
                continue
            measures = _direct_measurements(corner.get("measurements"), spec["names"], f"{label}: point {pid}", problems)
            for name, m in measures.items():
                if m.get("unit") != "dB":
                    problems.append(f"{label}: point {pid}: measurement {name} unit must be dB")
                if m.get("status") not in ("pass", "fail"):
                    problems.append(f"{label}: point {pid}: measurement {name} has undecided status {m.get('status')!r}")
            got = {name: m.get("value") for name, m in measures.items()}
            bad = [n for n in spec["names"]
                   if not isinstance(got.get(n), (int, Decimal)) or isinstance(got.get(n), bool) or not math.isfinite(got[n])]
            if bad:
                problems.append(f"point {pid}: {deck} deck: missing or non-finite measurement(s) {bad}")
                continue
            points[pid] = {name: Decimal(value) for name, value in got.items()}
            points[pid]["vcm_v"] = corner["supply_v"]["vinp"]
        decks[deck] = {"points": points, "version": version, "ngspice_init": init_evidence,
                       "dut": dict(dut), "jobs": jobs, "envelope": pins[f"{deck}_envelope"]["path"],
                       "cload_f": float(cload) if cload is not None else None}
    if len(decks) == 2:
        a, b = decks["cmrr"], decks["psrr"]
        try:
            cmrr_direct.check_stimulus(docs["cmrr_body"], docs["psrr_body"])
        except klt_envelope.InputError as exc:
            problems.append(str(exc))
        try:
            klt_envelope.check_batch_model_inputs(docs["cmrr_envelope"], docs["psrr_envelope"])
        except klt_envelope.InputError as exc:
            problems.append(str(exc))
        for field in ("version", "dut"):
            if a[field] != b[field]:
                problems.append(f"the CMRR and PSRR envelopes are not the same run conditions: {field} {a[field]!r} vs {b[field]!r}")
    if problems:
        errors.extend(f"record {key}: cmrr-psrr klt evidence: {p}" for p in problems)
        return None
    return {
        "points": {pid: {"cmrr": decks["cmrr"]["points"][pid], "psrr": decks["psrr"]["points"][pid]} for pid in expected_ids},
        "version": decks["cmrr"]["version"],
        "jobs": {"cmrr": decks["cmrr"]["jobs"], "psrr": decks["psrr"]["jobs"]},
        "ngspice_init": {deck: data["ngspice_init"] for deck, data in decks.items()},
        "envelopes": {"cmrr": decks["cmrr"]["envelope"], "psrr": decks["psrr"]["envelope"]},
        "cload_f": decks["cmrr"]["cload_f"],
        "control": control_key, "control_csv": control_csv, "control_acm0": control_acm0,
        "control_same_dut": bool(control_same_dut),
    }


def _referenced_control_same_dut(repo: Path, ref: dict, snap_norm) -> bool | None:
    """Whether a referenced record's `netlist_snapshot` is the same circuit as
    the calling record's (`snap_norm()` yields its normalized hash): None when
    the referenced snapshot is missing, else the comparison."""
    ref_snap_rel = ref.get("netlist_snapshot")
    ref_snap = repo / ref_snap_rel if isinstance(ref_snap_rel, str) else None
    if ref_snap is None or not ref_snap.is_file():
        return None
    expected = snap_norm()
    return expected is not None and normalized_netlist_hash(ref_snap) == expected


# --------------------------------------------------------------------------
# the operating-point source of a batch-derived input-noise record (issue
# #497): `klt sim` runs ONE noise analysis per corner, so the harness's DC
# operating-point gate has no measurement of its own in the batch record. The
# selection names another selected record of the same DUT whose per-point DC
# node voltages (common.NOISE_OP_CELLS) the gate is re-derived from
# (defchecks._check_noise_raw).


def _load_noise_op_join(repo: Path, key: str, join_key: str, expected: list, snapshot_rel: str,
                        records: dict, errors: list) -> dict | None:
    """Pin-check the operating-point source a batch-derived `noise_raw` names
    (`batch.op_join`) and return its per-point DC node voltages, or None when
    anything is wrong. The source must be a selected record of THIS record's
    circuit: a different-DUT source is never joined silently. A source row
    missing for a grid point is an error naming the point."""
    n_err = len(errors)
    expected_ids = [pid for pid, _ in expected]
    label = f"operating-point source {join_key!r}"
    join, join_csv, jrows = _load_referenced_record_csv(
        repo, records, join_key, errors,
        missing=lambda c: f"record {key}: {label}: csv {c} is missing",
        pin=lambda c: f"record {key}: {label}: {c} does not match its selection pin",
        parse=lambda c, exc: f"record {key}: cannot parse {label} {c} ({exc})",
    )
    snap = repo / snapshot_rel
    issue = _referenced_snapshot_issue(
        repo, join, lambda: normalized_netlist_hash(snap),
        missing=lambda rel: f"record {key}: {label}: netlist snapshot {rel!r} is missing",
        mismatch=lambda rel: (
            f"record {key}: {label} simulated a different DUT ({rel}) than record {key} ({snapshot_rel}) "
            "-- an operating point from another circuit is never joined silently"
        ),
    )
    if issue:
        errors.append(issue)
    if jrows is None or len(errors) > n_err:
        return None
    points: dict = {}
    for row in jrows:
        pid = (row.get("point_id") or "").strip()
        if pid in points:
            errors.append(f"record {key}: {label}: duplicate point {pid}")
        cells = {}
        for col in NOISE_OP_CELLS:
            value, why = parse_decimal(row.get(col))
            if value is None:
                errors.append(f"record {key}: point {pid}: {label} {join_csv}: {col}: {why}")
            else:
                cells[col] = float(value)
        points[pid] = cells
    for pid in expected_ids:
        if pid not in points:
            errors.append(f"record {key}: point {pid}: {label} {join_csv} has no row for this point")
    if len(errors) > n_err:
        return None
    return {"record": join_key, "csv": join_csv, "points": points}


# --------------------------------------------------------------------------
# the input-offset `klt sim` family (issue #504): the null-sweep and
# closed-loop envelopes, their requests and bodies, and the Av0 join.

# The measurement definitions the audit relies on: name -> (spice | expr,
# limits). The ratified bound (vos_null_v +/- 21.9 mV [DR-2]) lives in the
# REQUEST, so a pinned request that grades anything else is refused.
# The bench-body elements the input-cmr audit relies on: the DUT's supplies
# and bias, and the differential input pinned at zero (DR-0006's definition).
ICMR_BENCH_ELEMENTS = {
    "Vdd": r"Vdd\s+vdd\s+0\s+dc\s+1\.2",
    "Vss": r"Vss\s+vss\s+0\s+dc\s+0",
    "Iibias": r"Iibias\s+vdd\s+ibias\s+dc\s+10u",
    "Vin": r"Vin\s+inn\s+inp\s+dc\s+0",
}


def _load_icmr_klt_population(repo: Path, key: str, ik: dict, expected: list, snapshot_rel: str,
                              md_text: str, errors: list) -> dict | None:
    """Pin-check and strictly cross-check the batch input-cmr `klt sim` envelope
    (issue #237) and return the per-point raw values (ICMR_KLT_AUDIT_RULE).
    This request carries no ratified limit, only integrity bounds, so the
    envelope goes through the bench's own gate (compare.index_envelope) and a
    failed measurement invalidates the evidence. klt's `info` diagnostics are
    narration; an errored/inconclusive/missing/duplicate/outside corner, a
    `warning` diagnostic, a missing or non-finite measurement, a stale DUT or
    bench hash, a replica card that is not the DUT's own drawn device, a request
    that dropped a measurement or relaxed an integrity limit, or a regression
    reference that does not show the bench reproducing its harness is an error
    naming the artifact, corner and field."""
    expected_ids = [pid for pid, _ in expected]
    docs = _load_pinned_klt_artifacts(
        repo, key, ik["files"], ICMR_KLT_KINDS, ("bench_body",), "batch input-cmr artifact", errors
    )
    if docs is None:
        return None
    env, req = docs["envelope"], docs["request"]
    label = f"envelope {ik['files']['envelope']['path']}"
    problems: list[str] = []
    corners = _check_klt_envelope_shell(env, label, expected_ids, problems, info_ok=True)
    if not isinstance(req, dict):
        problems.append("input-cmr request: not an object")
    if corners is None or not isinstance(req, dict):
        errors.extend(f"record {key}: icmr klt evidence: {p}" for p in problems)
        return None
    e = env.get("environment") or {}
    remote = e.get("remote") or {}
    version = str(e.get("engine_version") or "")
    if e.get("engine") != "ngspice" or not re.fullmatch(r"\d+", version):
        problems.append(f"{label}: engine {e.get('engine')!r} {e.get('engine_version')!r} is not an identified ngspice")
    stated = sorted(set(NGSPICE_RE.findall(md_text)))
    if stated and stated != [version]:
        problems.append(f"{label}: ran ngspice-{version} but the selected record's prose names {', '.join('ngspice-' + s for s in stated)}")
    snap = repo / snapshot_rel
    snap_hash = sha256_file(snap) if snap.is_file() else None
    body_pin = ik["files"]["bench_body"]
    _check_klt_envelope_provenance(
        env, label, version, snapshot_rel, snap_hash, body_pin, problems,
        family="icmr",
    )
    if Path(str(req.get("netlist"))).name != Path(body_pin["path"]).name:
        problems.append(f"input-cmr request: netlist {req.get('netlist')!r} is not the pinned bench body")
    analysis = req.get("analysis") or {}
    if analysis.get("kind") != "dc" or analysis.get("args") != "Vcsw 0 1.32 250u":
        problems.append("input-cmr request: analysis is not `dc Vcsw 0 1.32 250u`")
    defs = {m.get("name"): m for m in req.get("measurements") or []}
    for name in sorted({*icmr_record.MEASUREMENTS, *ICMR_KLT_LIMITS}):
        if name not in defs:
            problems.append(f"input-cmr request: measurement {name} is not declared")
    for name, limits in ICMR_KLT_LIMITS.items():
        if name in defs and defs[name].get("limits") != limits:
            problems.append(f"input-cmr request: measurement {name} limits are {defs[name].get('limits')!r}, not {limits!r} (an integrity bound is never relaxed)")
    cload = _check_klt_bench_cload(docs["bench_body"], "bench body", md_text, problems)
    body = "\n".join(line for line in docs["bench_body"].splitlines() if not line.lstrip().startswith("*"))
    for name, pattern in ICMR_BENCH_ELEMENTS.items():
        if len(re.findall(r"^" + pattern + r"\s*$", body, re.MULTILINE | re.IGNORECASE)) != 1:
            problems.append(f"bench body: element {name} is not present exactly once as `{pattern}`")
    # Both bounds are read off replica cards (DR-0006): each must still be the
    # DUT's own drawn device, the rule both of the bench's runners gate on.
    if snap.is_file():
        with tempfile.TemporaryDirectory(prefix="icmr-replicas-") as tmp:
            dut, deck = Path(tmp) / "opamp_core.spice", Path(tmp) / "tb_cmr.body.spice"
            dut.write_bytes(snap.read_bytes())
            deck.write_text(docs["bench_body"], encoding="utf-8")
            try:
                drift = icmr_replica_geometry.check(str(dut), str(deck), servo=True)
            except icmr_replica_geometry.GeometryError as exc:
                drift = [str(exc)]
        problems.extend(f"bench body: replica {d}" for d in drift)
    # The regression reference: PR #680's same-DUT comparison of this `klt sim`
    # form against the local harness that defined the bounds.
    ref = ik["regression_reference"]
    ref_path = repo / ref["path"]
    reference: dict = {}
    if not ref_path.is_file():
        errors.append(f"record {key}: missing regression reference {ref['path']}")
    else:
        data = ref_path.read_bytes()
        if sha256_bytes(data) != ref["sha256"]:
            errors.append(
                f"record {key}: {ref['path']} does not match its selection pin "
                f"(pinned {ref['sha256']}, actual {sha256_bytes(data)}) -- re-select deliberately, never re-read silently"
            )
        else:
            try:
                reference = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                problems.append(f"regression reference {ref['path']}: cannot be read ({exc})")
    if reference:
        if reference.get("status") != "agree" or reference.get("points_compared") != len(expected_ids) or sorted(reference.get("point_set") or []) != sorted(expected_ids):
            problems.append(
                f"regression reference {ref['path']}: status {reference.get('status')!r} over {reference.get('points_compared')!r} points "
                "is not the bench's 45-point same-DUT agreement with its harness"
            )
    # The writer's integrity gate, so bench and audit admit the same points.
    try:
        icmr_record.compare.index_envelope(env, label)
    except icmr_record.compare.E.InputError as exc:
        problems.append(str(exc))
    points: dict = {}
    for pid in expected_ids:
        corner = corners.get(pid)
        if corner is None or corner.get("status") not in ("pass", "fail") or klt_envelope.blocking_diagnostics(corner):
            continue
        got = _klt_values(corner, icmr_record.MEASUREMENTS)
        bad = [n for n in icmr_record.MEASUREMENTS
               if not isinstance(got.get(n), (int, float)) or isinstance(got.get(n), bool) or not math.isfinite(got[n])]
        if bad:
            problems.append(f"point {pid}: missing or non-finite measurement(s) {bad} (no located bound, so no measurement exists)")
            continue
        sup = corner.get("supply_v") or {}
        vdd, vcm = sup.get("vdd"), sup.get("vcm")
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in (vdd, vcm)) or vdd <= 0 or vcm != vdd / 2:
            problems.append(f"point {pid}: supplies {sup!r} do not put Vcm at VDD/2")
            continue
        points[pid] = {"values": {n: float(got[n]) for n in icmr_record.MEASUREMENTS}, "vdd": float(vdd), "vcm": float(vcm)}
    if problems:
        errors.extend(f"record {key}: icmr klt evidence: {p}" for p in problems)
        return None
    assert cload is not None
    return {
        "points": points, "version": version, "job": remote["job_id"],
        "envelope": ik["files"]["envelope"]["path"], "cload_f": float(cload),
        "reference": ref["path"],
    }


# The null-sweep windows the audit pins: the symmetric one (DR 0008, the drawn
# netlist's null sits within about 3 mV of zero) and the one written for the
# lumped netlist, which the batch records through #237's re-run ran.
OFFSET_NULL_ANALYSES = ("Vid -0.034 0.034 4u", "Vid 0.004 0.034 4u")
OFFSET_NULL_MEASUREMENTS = {
    "vos_null_v": (".meas dc vos_null_v when v(orel)=0 rise=1", {"min": -0.0219, "max": 0.0219}),
    "vos_crossings_n": ("mean((v(orel)[1,17000]*v(orel)[0,16999]) lt 0)*17000", {"min": 0.5, "max": 1.5}),
    "gain_local_vv": ("vecmax(((v(orel)[1,17000]*v(orel)[0,16999]) lt 0)*((v(out)[1,17000]-v(out)[0,16999])/4e-6))", {"min": 10.0}),
    "vd1_dc_v": (".meas dc vd1_dc_v find v(d1) when v(orel)=0 rise=1", None),
    "vd2_dc_v": (".meas dc vd2_dc_v find v(d2) when v(orel)=0 rise=1", None),
    "vtail_dc_v": (".meas dc vtail_dc_v find v(tail) when v(orel)=0 rise=1", None),
    "vout_null_dc_v": (".meas dc vout_null_dc_v find v(out) when v(orel)=0 rise=1", None),
    "vibias_dc_v": (".meas dc vibias_dc_v find v(ibias) when v(orel)=0 rise=1", None),
    "op_vd1_rail_frac": (".meas dc op_vd1_rail_frac find v(fd1) when v(orel)=0 rise=1", {"min": 0.02, "max": 0.98}),
    "op_vd2_rail_frac": (".meas dc op_vd2_rail_frac find v(fd2) when v(orel)=0 rise=1", {"min": 0.02, "max": 0.98}),
    "op_vtail_rail_frac": (".meas dc op_vtail_rail_frac find v(ftail) when v(orel)=0 rise=1", {"min": 0.02, "max": 0.98}),
}
OFFSET_NULL_MEASUREMENTS_LUMPED = dict(OFFSET_NULL_MEASUREMENTS, **{
    "vos_crossings_n": ("mean((v(orel)[1,7500]*v(orel)[0,7499]) lt 0)*7500", {"min": 0.5, "max": 1.5}),
    "gain_local_vv": ("vecmax(((v(orel)[1,7500]*v(orel)[0,7499]) lt 0)*((v(out)[1,7500]-v(out)[0,7499])/4e-6))", {"min": 10.0}),
})
OFFSET_CL_MEASUREMENTS = {"vout_cl_v": ("v(out)", None)}
OFFSET_BENCH_ELEMENTS = {
    "null:Vid": r"Vid\s+id\s+0\s+dc\s+\S+",
    "null:Vinp(cm)": r"Vinp\s+cm\s+0\s+dc\s+\S+",
    "null:Binp": r"Binp\s+inp\s+0\s+v\s*=\s*v\(cm\)\s*\+\s*v\(id\)/2",
    "null:Binn": r"Binn\s+inn\s+0\s+v\s*=\s*v\(cm\)\s*-\s*v\(id\)/2",
    "null:Borel": r"Borel\s+orel\s+0\s+v\s*=\s*v\(out\)-v\(cm\)",
    "cl:Lbreak": r"Lbreak\s+inn\s+out\s+1e18",
    "cl:Vinp(inp)": r"Vinp\s+inp\s+0\s+dc\s+\S+",
    "both:Iibias": r"Iibias\s+vdd\s+ibias\s+dc\s+10u",
}


def _load_offset_klt_population(repo: Path, key: str, kr: dict, expected: list, snapshot_rel: str,
                                md_text: str, records: dict, errors: list) -> dict | None:
    """Pin-check and strictly cross-check the input-offset `klt sim` evidence
    (both envelopes, both requests, both bodies, the Av0 join) and return the
    per-point raw values the definition check re-derives every cell from.
    None when anything is wrong; problems name the artifact and point. klt's
    `info` diagnostics are narration (`klt_envelope.blocking_diagnostics`);
    `error` and `warning` records make the corner undecided."""
    expected_ids = [pid for pid, _ in expected]
    docs = _load_pinned_klt_artifacts(
        repo, key, kr["files"], OFFSET_KLT_RAW_KINDS, ("null_body", "cl_body"), "raw offset-klt artifact", errors
    )
    if docs is None:
        return None
    problems: list[str] = []
    snap = repo / snapshot_rel
    snap_hash = sha256_file(snap) if snap.is_file() else None
    envs = {}
    for kind in ("null", "cl"):
        doc = docs[kind]
        label = f"{kind} envelope {kr['files'][kind]['path']}"
        corners = _check_klt_envelope_shell(doc, label, expected_ids, problems, info_ok=True)
        if corners is not None:
            envs[kind] = {"env": doc, "corners": corners, "label": label}
    if problems:
        errors.extend(f"record {key}: offset klt raw evidence: {p}" for p in problems)
        return None

    null_env, cl_env = envs["null"]["env"], envs["cl"]["env"]
    version = _check_klt_pair_engine(null_env, cl_env, problems)
    for kind, doc in (("null", null_env), ("cl", cl_env)):
        _check_klt_envelope_provenance(
            doc, f"{kind} envelope", version, snapshot_rel, snap_hash, kr["files"][f"{kind}_body"], problems,
            family="offset",
        )

    # Simulator version admission (floor / exact pin) is applied by the caller
    # through _carry_ngspice_version, the one shared policy; only the version
    # is reported here.

    # requests: the measurement definitions and analyses the audit relies on
    null_req, cl_req = docs["null_request"], docs["cl_request"]
    null_args = (null_req.get("analysis") or {}).get("args")
    if (null_req.get("analysis") or {}).get("kind") != "dc" or null_args not in OFFSET_NULL_ANALYSES:
        problems.append("null request: analysis is not one of `dc Vid -0.034 0.034 4u` / `dc Vid 0.004 0.034 4u` (the 4 uV fine-step windows)")
    if (cl_req.get("analysis") or {}).get("kind") != "op":
        problems.append("cl request: analysis is not `op`")
    null_defs = OFFSET_NULL_MEASUREMENTS_LUMPED if null_args == "Vid 0.004 0.034 4u" else OFFSET_NULL_MEASUREMENTS
    for kind, req, defs in (("null", null_req, null_defs), ("cl", cl_req, OFFSET_CL_MEASUREMENTS)):
        got = {m.get("name"): (m.get("spice") or m.get("expr"), m.get("limits")) for m in req.get("measurements") or []}
        if set(got) != set(defs):
            problems.append(f"{kind} request: measurements {sorted(got)} are not exactly {sorted(defs)}")
        else:
            for name, (definition, limits) in defs.items():
                if got[name][0] != definition:
                    problems.append(f"{kind} request: measurement {name} is {got[name][0]!r}, not {definition!r}")
                if (got[name][1] or None) != limits:
                    problems.append(f"{kind} request: measurement {name} limits {got[name][1]!r} are not the pinned {limits!r}")
        if Path(str(req.get("netlist"))).name != Path(kr["files"][f"{kind}_body"]["path"]).name:
            problems.append(f"{kind} request: netlist {req.get('netlist')!r} is not the pinned bench body")

    # bench bodies: the harness topologies, element for element
    bodies = {
        kind: "\n".join(line for line in docs[f"{kind}_body"].splitlines() if not line.lstrip().startswith("*"))
        for kind in ("null", "cl")
    }
    for kind, body in bodies.items():
        _check_klt_bench_cload(body, f"{kind} bench body", md_text, problems)
        if sum(line.lower().startswith(".include") for line in body.splitlines()) != 1:
            problems.append(f"{kind} bench body: needs exactly one .include of the DUT netlist")
    for name, pattern in OFFSET_BENCH_ELEMENTS.items():
        scope, element = name.split(":")
        kinds = ("null", "cl") if scope == "both" else (scope,)
        for kind in kinds:
            if len(re.findall(r"^" + pattern + r"\s*$", bodies[kind], re.MULTILINE | re.IGNORECASE)) != 1:
                problems.append(f"{kind} bench body: element {element} is not present exactly once as `{pattern}`")

    # the Av0 join: the explicitly selected same-DUT open-loop record, by pin
    join_key = kr["av0_join"]
    av0: dict[str, float] = {}
    join_label = f"av0_join record {join_key}"
    join, join_csv, jrows = _load_referenced_record_csv(
        repo, records, join_key, problems,
        missing=lambda c: f"{join_label}: CSV is missing",
        pin=lambda c: f"{join_label}: {c} does not match its selection pin",
        parse=lambda c, exc: f"{join_label}: cannot parse {c} ({exc})",
    )
    if jrows is not None:  # the CSV passed its pin: only then is the join snapshot checked
        issue = _referenced_snapshot_issue(
            repo, join, lambda: normalized_netlist_hash(snap),
            missing=lambda rel: f"{join_label}: netlist snapshot {rel!r} is missing",
            mismatch=lambda rel: (
                f"{join_label}: simulated a different DUT ({rel}) than "
                f"record {key} ({snapshot_rel}) -- an Av0 from another circuit is never joined silently"
            ),
        )
        if issue:
            problems.append(issue)
    if jrows is not None:
        for row in jrows:
            jid = (row.get("point_id") or "").strip()
            try:
                spelled = f"{(row.get('corner') or '').strip()}_{int(float(row['temp_c']))}C_{float(row['vdd_v']):.2f}V"
            except (TypeError, ValueError, OverflowError):
                problems.append(f"av0_join record {join_key}: point {jid}: unreadable corner/temp_c/vdd_v columns")
                continue
            if jid != spelled:
                problems.append(
                    f"av0_join record {join_key}: point {jid}: its corner/temp_c/vdd_v columns spell {spelled!r} "
                    "-- an Av0 bound to the wrong corner"
                )
                continue
            try:
                value = float(row["av0_db"])
            except (KeyError, TypeError, ValueError):
                value = float("nan")
            if jid in av0:
                problems.append(f"av0_join record {join_key}: duplicate point {jid}")
            av0[jid] = value
        for pid in expected_ids:
            if pid not in av0:
                problems.append(f"av0_join record {join_key}: point {pid}: no row in the joined record {join_csv}")
            elif not math.isfinite(av0[pid]):
                problems.append(f"av0_join record {join_key}: point {pid}: no finite Av0 in the joined record {join_csv}")
    if problems:
        errors.extend(f"record {key}: offset klt raw evidence: {p}" for p in problems)
        return None

    points: dict = {}
    for pid in expected_ids:
        n = _klt_values(envs["null"]["corners"][pid], OFFSET_NULL_MEASUREMENTS)
        c = _klt_values(envs["cl"]["corners"][pid], OFFSET_CL_MEASUREMENTS)
        bad = [name for name, v in (*n.items(), *c.items()) if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v)]
        if bad:
            problems.append(f"point {pid}: missing or non-finite raw value(s) {bad}")
            continue
        sup = envs["null"]["corners"][pid].get("supply_v") or {}
        if envs["cl"]["corners"][pid].get("supply_v") != sup:
            problems.append(f"point {pid}: the null and cl envelopes use different supplies")
            continue
        points[pid] = {
            "null": dict(n), "vout_cl_v": c["vout_cl_v"], "vdd": sup.get("vdd"),
            "av0_db": av0.get(pid),
        }
    if problems:
        errors.extend(f"record {key}: offset klt raw evidence: {p}" for p in problems)
        return None
    return {
        "points": points, "version": version, "av0_join": join_key, "join_csv": join_csv,
        "jobs": {k: envs[k]["env"]["environment"]["remote"]["job_id"] for k in ("null", "cl")},
    }
