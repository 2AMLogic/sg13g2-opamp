"""Load a selected characterization record and determine per-point validity.

`load_record` checks the summary CSV, metadata, and PDK and simulator
provenance. It dispatches population loading to `raw_records` and
`klt_records` and returns the state used to grade rows.
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path

from common import (
    HISTORICAL_KEYS,
    NGSPICE_RE,
    SelectionError,
    canonical_json,
    normalized_netlist_hash,
    parse_decimal,
    read_csv_rows,
    sha256_bytes,
    sha256_file,
)
from defchecks import DEFINITION_CHECKS
from klt_records import (
    _load_cmrr_psrr_klt_population,
    _load_icmr_klt_population,
    _load_klt_population,
    _load_noise_klt_provenance,
    _load_noise_op_join,
    _load_offset_klt_population,
    _load_slew_klt_population,
)
from paths import draws_contract, env_identity
from raw_records import (
    _load_noise_population,
    _load_sample_population,
    _load_slew_population,
    _load_swing_population,
    _load_swing_two_pass_population,
)
from rows import source_cl_statements

# Issue #513: the slew summary columns the batch envelope cannot derive (it
# returns crossings, not a waveform); only slew_raw_audit recomputes them.
SLEW_WAVEFORM_ONLY_COLUMNS = ("vout_min_v", "vout_max_v", "window_lo_v", "window_hi_v")

RECORD_JOINS = (
    ("mc_samples", "av0_join"),
    ("offset_klt_raw", "av0_join"),
    ("klt_raw", "dc_continuity"),
    ("cmrr_psrr_klt", "control"),
)
# Issue #497: the operating-point source a batch-derived `noise_raw` names,
# nested under its `batch` block (a dotted field walks into it).
NOISE_OP_JOIN = ("noise_raw", "batch.op_join")
ALL_RECORD_JOINS = (*RECORD_JOINS, NOISE_OP_JOIN)
# Which of the harness's two per-point guards (run_noise_sweep.sh) a
# batch-derived input-noise record reproduces through its operating-point
# source, stated in the report beside the join.
NOISE_OP_GUARDS = {
    "op_pass": (
        "reproduced: the shared sim/tools/op_sanity.py gate (|Vout - VDD/2| <= 0.15 VDD, and Vout, Vd1, "
        "Vd2, Vtail each within [0.02, 0.98] VDD) re-derived from the source record's per-point vout_dc_v, "
        "vd1_dc_v, vd2_dc_v and vtail_dc_v; a source row missing, non-finite or failing the gate is an "
        "error naming the point"
    ),
    "clgain": (
        "not reproduced: klt sim runs one noise analysis per corner, so the harness's closed-loop-gain "
        "guard (0.9 <= clgain <= 1.1 at 100 Hz and at 1 MHz) has no batch measurement"
    ),
}
# Stated in the report when a CMRR/PSRR control simulated another circuit
# (issue #497): what is and is not compared against it.
CMRR_CONTROL_OTHER_CIRCUIT = (
    "the harness control simulated another netlist, so its Acm0 is not this DUT's and is not compared: "
    "the same-DUT Acm0 regression check (wrong common-mode stimulus?) is lost for this record. Still "
    "checked: the pinned bench bodies' stimulus (unit AC magnitude), the two decks' shared Av0 and "
    "both plateau guards."
)


def join_key_of(spec: dict, population: str, field: str):
    """The record key a join field names, or None. A dotted `field` walks into
    a nested object (`batch.op_join` of a `noise_raw` population)."""
    obj = spec.get(population)
    for part in field.split("."):
        obj = obj.get(part) if isinstance(obj, dict) else None
    return obj


def _join_is_another_circuit(repo: Path, records: dict, join_key, snap_norm) -> bool:
    """True when the joined record's snapshot exists and is NOT the calling
    record's circuit (issue #497: the CMRR/PSRR harness control)."""
    rel = (records.get(join_key) or {}).get("netlist_snapshot")
    path = repo / rel if isinstance(rel, str) else None
    if path is None or not path.is_file() or snap_norm is None:
        return False
    return normalized_netlist_hash(path) != snap_norm


def _historical_standing(decl: dict | None) -> str:
    """How an error message names a record's netlist standing."""
    if decl is None:
        return "not declared historical (a record of the committed design netlist)"
    return (
        f"historical evidence of netlist {decl['netlist_normalized_sha256']} "
        f"superseded by {decl['superseded_by']}"
    )


def _join_declaration_issue(key: str, spec: dict, population: str, field: str, join_key, records: dict) -> str | None:
    """Why `field` of this record may not join `join_key`, or None.

    Both records must carry the same `historical` declaration, or neither must
    carry one. Two matching snapshots alone cannot establish that both
    records were selected as evidence of the same superseded circuit."""
    ours = spec.get("historical")
    join_spec = records.get(join_key)
    theirs = join_spec.get("historical") if isinstance(join_spec, dict) else None
    if (ours is None) == (theirs is None) and (
        ours is None or all(ours[k] == theirs[k] for k in HISTORICAL_KEYS)
    ):
        return None
    return (
        f"record {key}: {population}.{field} names record {join_key!r}, which is {_historical_standing(theirs)}, "
        f"while this record is {_historical_standing(ours)} -- a join across netlists is never made silently: "
        "historical records join only historical records of the same declared hash"
    )


def expected_points(grid: dict) -> list[tuple[str, dict]]:
    axes = grid["axes"]
    points = []
    for corner in axes["corner"]:
        for temp in axes["temp"]:
            for vdd in axes["vdd"]:
                values = {"corner": corner, "temp": temp, "vdd": vdd}
                points.append((grid["point_id"].format(**values), values))
    return points


def point_is_valid(point: dict, conditions: list) -> str | None:
    """None when every validity flag holds, else why the point failed."""
    for column, op, operand in conditions:
        cell = (point.get(column) or "").strip()
        if op == "==":
            if cell != operand:
                return f"{column}={cell!r} (needs {operand!r})"
        elif op == "==col":
            if cell != (point.get(operand) or "").strip():
                return f"{column}={cell!r} != {operand}={point.get(operand)!r}"
        elif op == ">=":
            value, why = parse_decimal(cell)
            if value is None or value < Decimal(operand):
                return f"{column}={cell!r} (needs >= {operand})" + (f", {why}" if why else "")
    return None


PROV_LEGACY = "legacy-unverified"
PROV_VERIFIED = "verified"
PROV_ERROR = "error"


def check_pdk_provenance(repo: Path, key: str, spec: dict, env: dict, state: dict) -> None:
    """Bind a selected record to its pinned run-time PDK/model identity sidecar (#191).

    No sidecar selected -> the record is shown as legacy/unverified (its numbers
    and verdicts are unchanged; provenance is never invented). A sidecar that is
    selected must exist, match its pin, parse, belong to THIS record, be
    compatible with the configured baseline and have observed the simulator the
    record's evidence ran on, or the record is an ERROR: it can never silently
    inherit the current PDK label. The simulator the summary names is compared
    here, before any envelope is loaded; each pinned envelope is compared in
    `_carry_ngspice_version` (issue #726).

    A verified sidecar's OSDI identity is recorded under its own schema's keys
    (#428, #720): the build-manifest digest for schema 1, the fleet runner's
    digest map for schema 2. Whatever is wrong with a sidecar -- including a
    verifier that fails on it -- is this record's error, never a crashed report.
    """
    prov = state["source"]["pdk_provenance"]
    errors = state["errors"]
    rel = spec.get("env_sidecar")
    if rel is None:
        if spec.get("env_sidecar_sha256") is not None:
            errors.append(f"record {key}: `env_sidecar_sha256` is set without an `env_sidecar`")
            prov["status"] = PROV_ERROR
        return
    prov.update({"status": PROV_ERROR, "sidecar": rel if isinstance(rel, str) else None})
    if not isinstance(rel, str):
        errors.append(f"record {key}: `env_sidecar` must be a path string")
        return
    path = repo / rel
    if not path.is_file():
        errors.append(f"record {key}: PDK provenance error: missing environment sidecar {rel}")
        return
    actual = sha256_file(path)
    prov["sidecar_sha256"] = actual
    if actual != spec.get("env_sidecar_sha256"):
        errors.append(
            f"record {key}: PDK provenance error: {rel} does not match its selection pin "
            f"(pinned {spec.get('env_sidecar_sha256')}, actual {actual}) -- re-select deliberately, never re-read silently"
        )
        return
    try:
        sidecar = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        errors.append(f"record {key}: PDK provenance error: {rel} is not valid JSON ({exc})")
        return
    pin = env.get("pin")
    if not isinstance(pin, dict):
        errors.append(f"record {key}: PDK provenance error: no readable PDK pin to check {rel} against")
        return
    record_id = Path(spec["csv"]).stem
    try:
        problems = env_identity.verify(sidecar, pin, record_id, env.get("ngspice"))
    except Exception as exc:
        errors.append(
            f"record {key}: PDK provenance error: {rel}: sim/tools/env_identity.py could not check this sidecar "
            f"({type(exc).__name__}: {exc})"
        )
        return
    if problems:
        for problem in problems:
            errors.append(f"record {key}: PDK provenance error: {rel}: {problem}")
        return
    sidecar_ngspice = sidecar["observed"].get("ngspice")
    state["sidecar_ngspice"] = sidecar_ngspice
    if state["source"].get("ngspice") is not None and sidecar_ngspice != state["source"]["ngspice"]:
        errors.append(
            f"record {key}: {spec['md']} names {state['source']['ngspice']}, "
            f"but sidecar {rel} observed {sidecar_ngspice!r}"
        )
        return
    osdi = sidecar["osdi"]
    if sidecar["schema"] == env_identity.SCHEMA_RUNNER:
        identity = {
            "osdi_source": osdi["source"],
            "osdi_runner_sha256": {name: osdi["digests"][name] for name in sorted(osdi["digests"])},
        }
    else:
        identity = {"osdi_manifest_sha256": osdi["manifest_sha256"]}
    prov.update(
        {
            "status": PROV_VERIFIED,
            "identity_sha256": sidecar["identity_sha256"],
            "observed_release_marker": sidecar["observed"]["release_marker"],
            "configured_release": f"{sidecar['configured']['source']} {sidecar['configured']['release_tag']}",
            "model_files": len(sidecar["models"]["files"]),
            **identity,
        }
    )


def _admit_ngspice_version(key: str, actual: str, env: dict, errors: list) -> None:
    """Apply the shared simulator policy in sim/tools/env_identity.py."""
    problem = env_identity.check_ngspice_version(actual, env.get("pin"), env.get("ngspice"))
    if problem:
        errors.append(
            f"record {key}: ran on {actual}, rejected by sim/pdk.json ({problem}) -- "
            "mixed simulation environments are not combined silently"
        )


def _carry_ngspice_version(key: str, state: dict, envelope_ngspice: str, origin_phrase: str, spec: dict, env: dict) -> None:
    """Carry an envelope's simulator version into src["ngspice"]: establish it
    when nothing has yet (summary .md or an earlier envelope, whichever came
    first), otherwise require agreement, never overwrite. The envelope's
    version goes through the shared admission policy when it establishes or
    disagrees; on agreement the establishing site already admitted it, so a
    second admit would only duplicate the error.

    A pinned sidecar is held to the same agreement (issue #726): it must have
    observed the simulator this envelope ran on, or the record has an error
    and its PDK provenance is not `verified`. `check_pdk_provenance` runs
    before any envelope is loaded, so it can only compare the sidecar with a
    version the summary names; a versionless summary takes its version from
    the envelopes, and every batch evidence path carries it through here."""
    src, errors = state["source"], state["errors"]
    if src["ngspice"] is None:
        src["ngspice"] = envelope_ngspice
        _admit_ngspice_version(key, envelope_ngspice, env, errors)
    elif src["ngspice"] != envelope_ngspice:
        errors.append(f"record {key}: {spec['md']} names {src['ngspice']}, but {origin_phrase} ran {envelope_ngspice}")
        _admit_ngspice_version(key, envelope_ngspice, env, errors)
    sidecar_ngspice = state.get("sidecar_ngspice")
    if sidecar_ngspice is not None and sidecar_ngspice != envelope_ngspice:
        errors.append(
            f"record {key}: sidecar {spec.get('env_sidecar')} observed {sidecar_ngspice!r}, "
            f"but {origin_phrase} ran {envelope_ngspice}"
        )
        src["pdk_provenance"]["status"] = PROV_ERROR


def load_record(repo: Path, key: str, spec: dict, grid: dict, env: dict, records: dict | None = None,
                *, grids: dict | None = None, audited: dict | None = None, ancestors: tuple = ()) -> dict:
    """Load each MC Av0 source before its consumer so the join uses audited points."""
    if audited is None:
        audited = {}
    if key in audited:
        return audited[key]
    if key in ancestors:
        raise SelectionError("cyclic mc_samples.av0_join: " + " -> ".join((*ancestors, key)))
    records = records or {}
    av0_source = None
    if "mc_samples" in spec:
        join_key = spec["mc_samples"]["av0_join"]
        if join_key in records:
            join_spec = records[join_key]
            if grids is None and join_spec["grid"] != spec["grid"]:
                raise SelectionError(f"record {key}: Av0 join {join_key} requires its own grid {join_spec['grid']}")
            join_grid = grids[join_spec["grid"]] if grids is not None else grid
            av0_source = load_record(repo, join_key, join_spec, join_grid, env, records,
                                     grids=grids, audited=audited, ancestors=(*ancestors, key))
    audited[key] = _read_record(repo, key, spec, grid, env, records, av0_source)
    return audited[key]


def _read_record(repo: Path, key: str, spec: dict, grid: dict, env: dict, records: dict, av0_source: dict | None) -> dict:
    """Read and audit one selected record. Never raises on bad evidence."""
    state = {
        "key": key,
        "errors": [],
        "points": {},
        "valid_ids": [],
        "invalid": {},
        "missing": [],
        "unexpected": [],
        "controls": {},
        "source": {
            "csv": spec.get("csv"),
            "csv_sha256": None,
            "md": spec.get("md"),
            "md_sha256": None,
            "netlist_snapshot": spec.get("netlist_snapshot"),
            "netlist_snapshot_sha256": None,
            "ngspice": None,
            "grid": spec.get("grid"),
            "filter": spec.get("filter"),
            "valid_when": spec.get("valid_when", []),
            "definition_checks": spec.get("definition_checks", []),
            "pdk_provenance": {"status": PROV_LEGACY},
        },
    }
    errors = state["errors"]
    src = state["source"]
    historical = spec.get("historical")
    if historical is not None:
        src["historical"] = dict(historical)

    # 1. presence and pins
    for field in ("csv", "md", "netlist_snapshot"):
        rel = spec.get(field)
        if not isinstance(rel, str):
            errors.append(f"record {key}: selection names no `{field}`")
            continue
        path = repo / rel
        if not path.is_file():
            errors.append(f"record {key}: missing record file {rel}")
            continue
        actual = sha256_file(path)
        src[f"{field}_sha256"] = actual
        pinned = spec.get(f"{field}_sha256")
        if field != "netlist_snapshot" and actual != pinned:
            errors.append(
                f"record {key}: {rel} does not match its selection pin "
                f"(pinned {pinned}, actual {actual}) -- re-select deliberately, "
                "never re-read silently"
            )
    draws_rel = spec.get("draws_csv")
    if draws_rel is not None:
        src["draws"] = {"csv": draws_rel, "status": "error"}
        path = repo / draws_rel
        if not path.is_file():
            errors.append(f"record {key}: missing draws population {draws_rel}")
        else:
            actual = sha256_file(path)
            src["draws"]["sha256"] = actual
            if actual != spec.get("draws_csv_sha256"):
                errors.append(
                    f"record {key}: {draws_rel} does not match its selection pin "
                    f"(pinned {spec.get('draws_csv_sha256')}, actual {actual}) -- "
                    "re-select deliberately, never re-read silently"
                )
    if errors:
        return state

    # 2. environment: simulator policy (env_identity.py), same circuit as design/
    md_text = (repo / spec["md"]).read_text(encoding="utf-8")
    state["stated_cl"] = source_cl_statements(md_text)
    versions = sorted(set(NGSPICE_RE.findall(md_text)))
    # A versionless summary is allowed exactly when a batch envelope is pinned
    # to carry the simulator version (3d, 3e, 3e'', 3g, 3h).
    batch_evidence = (spec.get("noise_raw") or {}).get("batch") is not None or any(
        spec.get(population) is not None
        for population in ("klt_raw", "slew_klt", "cmrr_psrr_klt", "offset_klt_raw", "icmr_klt")
    )
    if len(versions) != 1 and not (not versions and batch_evidence):
        errors.append(
            f"record {key}: {spec['md']} names {len(versions)} ngspice versions "
            f"({', '.join('ngspice-' + v for v in versions) or 'none'}) -- the "
            "simulation environment is not identifiable"
        )
    elif len(versions) == 1:
        src["ngspice"] = f"ngspice-{versions[0]}"
        _admit_ngspice_version(key, src["ngspice"], env, errors)
    check_pdk_provenance(repo, key, spec, env, state)
    snapshot_norm = normalized_netlist_hash(repo / spec["netlist_snapshot"])
    design_norm = env.get("netlist_normalized_sha256")
    if historical is not None:
        declared = historical["netlist_normalized_sha256"]
        if snapshot_norm != declared:
            errors.append(
                f"record {key}: declared historical evidence of netlist {declared}, but its simulated "
                f"netlist {spec['netlist_snapshot']} hashes to {snapshot_norm} -- the declaration must "
                "name the netlist the evidence describes"
            )
        elif design_norm and snapshot_norm == design_norm:
            errors.append(
                f"record {key}: is declared historical, but its simulated netlist {spec['netlist_snapshot']} "
                f"is the committed design netlist ({design_norm}) -- a record of the committed design is "
                "not historical; drop the declaration"
            )
    elif design_norm and snapshot_norm != design_norm:
        errors.append(
            f"record {key}: simulated netlist {spec['netlist_snapshot']} is not "
            f"the committed design netlist (ignoring comments/blank lines) -- "
            "this record characterizes a different circuit"
        )
    for population, field in ALL_RECORD_JOINS:
        join_key = join_key_of(spec, population, field)
        if join_key is not None:
            # The harness control's Acm0 is compared only when it simulated
            # this record's circuit (issue #497); a control of another netlist
            # crosses no evidence, so the declaration rule does not apply and
            # the population loader states what is and is not compared.
            if (population, field) == ("cmrr_psrr_klt", "control") and _join_is_another_circuit(repo, records or {}, join_key, snapshot_norm):
                continue
            issue = _join_declaration_issue(key, spec, population, field, join_key, records or {})
            if issue:
                errors.append(issue)

    # 3. rows: parse, de-duplicate, check identity against the grid
    try:
        header, rows = read_csv_rows(repo / spec["csv"])
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        errors.append(f"record {key}: cannot parse {spec['csv']} ({exc})")
        return state
    if "point_id" not in header:
        errors.append(f"record {key}: {spec['csv']} has no point_id column")
        return state
    state["header"] = header

    all_ids: dict[str, int] = {}
    for row in rows:
        pid = (row.get("point_id") or "").strip()
        all_ids[pid] = all_ids.get(pid, 0) + 1
    for pid, count in sorted(all_ids.items()):
        if count > 1:
            errors.append(f"record {key}: duplicate point_id {pid!r} ({count} rows)")

    flt = spec.get("filter")
    controls = set(spec.get("controls", []))
    selected = []
    for row in rows:
        pid = (row.get("point_id") or "").strip()
        if pid in controls:
            state["controls"][pid] = row
            continue
        if flt and (row.get(flt["column"]) or "").strip() != flt["equals"]:
            continue
        selected.append(row)

    expected = expected_points(grid)
    expected_ids = {pid for pid, _ in expected}
    columns = grid["columns"]
    for row in selected:
        pid = row["point_id"].strip()
        if pid not in expected_ids:
            state["unexpected"].append(pid)
            continue
        state["points"][pid] = row
    for pid, values in expected:
        row = state["points"].get(pid)
        if row is None:
            state["missing"].append(pid)
            continue
        for axis, column in columns.items():
            cell = (row.get(column) or "").strip()
            if cell != values[axis]:
                errors.append(
                    f"record {key}: point {pid} says {column}={cell!r}, but its "
                    f"point_id means {axis}={values[axis]!r}"
                )
    for pid in sorted(state["unexpected"]):
        errors.append(f"record {key}: point {pid!r} is outside the expected {spec['grid']} grid")
    for pid in sorted(controls - set(state["controls"])):
        state["missing"].append(pid)

    # 3b. draws population (issue #199): identity, completeness and the raw
    # passing values the per-point statistics audit recomputes from. The
    # converter's own contract validates draw indices, seeds, metadata and
    # PASS counts against the pinned summary; it never summarizes.
    draws_pass: dict[str, list[float]] | None = None
    if draws_rel is not None:
        try:
            draws_header, draw_rows = read_csv_rows(repo / draws_rel)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            errors.append(f"record {key}: cannot parse {draws_rel} ({exc})")
        else:
            missing_cols = [c for c in draws_contract.DRAW_COLS if c not in draws_header]
            if missing_cols:
                errors.append(f"record {key}: {draws_rel} is missing column(s) {missing_cols}")
            else:
                try:
                    draws_expected = draws_contract.load_expected(repo / spec["csv"])
                    got = draws_contract.validate(draw_rows, draws_expected, draws_rel)
                except draws_contract.DrawValidationError as exc:
                    shown, rest = exc.problems[:20], exc.problems[20:]
                    errors.extend(f"record {key}: draws population {draws_rel}: {p}" for p in shown)
                    if rest:
                        errors.append(
                            f"record {key}: draws population {draws_rel}: ... and "
                            f"{len(rest)} more problem(s)"
                        )
                else:
                    draws_pass = {
                        pid: [got[pid][i] for i in sorted(got[pid]) if got[pid][i] is not None]
                        for pid in got
                    }
                    src["draws"].update(
                        {
                            "status": "verified",
                            "points": len(draws_pass),
                            "draws": len(draw_rows),
                            "passing_draws": sum(len(v) for v in draws_pass.values()),
                        }
                    )

    # 3c. raw CMRR sample population (issue #208): every grid point's sample
    # file is pinned, strictly parsed, and Av0 is joined from the pinned
    # deterministic record. Problems are point-specific record errors.
    sample_pop: dict | None = None
    ms = spec.get("mc_samples")
    if ms is not None:
        sample_pop = _load_sample_population(repo, key, ms, expected, av0_source, errors, spec["netlist_snapshot"])
        src["samples"] = {
            "status": "verified" if sample_pop is not None else "error",
            "files": len(ms["files"]),
            "pins_sha256": sha256_bytes(canonical_json(ms["files"]).encode("utf-8")),
            "av0_join": ms["av0_join"],
            "acceptance": ms["acceptance"],
        }
        if sample_pop is not None:
            src["samples"]["draws"] = sum(e["n"] for e in sample_pop["points"].values())

    # 3d. raw noise artifacts (issue #213): one pinned log and one pinned
    # in-band spectrum per grid point, strictly parsed. A batch-derived
    # population (issue #502) is additionally bound to the envelope, request
    # and bench body it names, and the envelope carries the simulator version.
    noise_pop: dict | None = None
    noise_klt: dict | None = None
    nr = spec.get("noise_raw")
    if nr is not None:
        if nr.get("batch") is not None:
            noise_klt = _load_noise_klt_provenance(
                repo, key, nr["batch"], expected, spec["netlist_snapshot"], md_text, errors
            )
            if noise_klt is not None:
                noise_pop = _load_noise_population(repo, key, nr, expected, errors, batch=noise_klt)
        else:
            noise_pop = _load_noise_population(repo, key, nr, expected, errors)
        src["noise_raw"] = {
            "status": "verified" if noise_pop is not None else "error",
            "points": len(nr["files"]),
            "pins_sha256": sha256_bytes(canonical_json(nr["files"]).encode("utf-8")),
            "band": nr["band"],
        }
        if nr.get("batch") is not None:
            src["noise_raw"]["batch"] = {
                "status": "verified" if noise_klt is not None else "error",
                "pins_sha256": sha256_bytes(canonical_json(nr["batch"]["files"]).encode("utf-8")),
                "envelope": nr["batch"]["files"]["envelope"]["path"],
                "job": noise_klt["job"] if noise_klt is not None else None,
            }
            if noise_klt is not None:
                # Same carrier as the other batch evidence kinds (3e/3g):
                # establish-or-agree, admitted through the shared policy.
                _carry_ngspice_version(key, state, f"ngspice-{noise_klt['version']}", "the pinned noise envelope", spec, env)
            # 3d'. the operating-point source (issue #497): a batch run has no
            # DC analysis, so the harness's operating-point gate is re-derived
            # per point from the same-DUT source record's node voltages.
            op_join_key = nr["batch"].get("op_join")
            if op_join_key is not None:
                op_join = _load_noise_op_join(repo, key, op_join_key, expected, spec["netlist_snapshot"], records or {}, errors)
                if op_join is not None and noise_pop is not None:
                    for pid, entry in noise_pop.items():
                        entry["op"] = {"source": op_join["record"], "csv": op_join["csv"], **op_join["points"].get(pid, {})}
                src["noise_raw"]["batch"]["op_join"] = {
                    "record": op_join_key,
                    "csv": op_join["csv"] if op_join is not None else None,
                    "status": "verified" if op_join is not None else "error",
                    "guards": NOISE_OP_GUARDS,
                }

    # 3e. raw transient waveforms (issue #227): one pinned waveform and one
    # pinned rendered netlist per grid point, strictly parsed.
    slew_pop: dict | None = None
    sr = spec.get("slew_raw")
    if sr is not None:
        slew_pop = _load_slew_population(repo, key, sr, expected, errors)
        src["slew_raw"] = {
            "status": "verified" if slew_pop is not None else "error",
            "points": len(sr["files"]),
            "pins_sha256": sha256_bytes(canonical_json(sr["files"]).encode("utf-8")),
            "config": sr["config"],
        }

    # 3e'. batch slew `klt sim` envelope (issue #501), cross-checked.
    slew_klt_pop: dict | None = None
    sk = spec.get("slew_klt")
    if sk is not None and sr is None:
        # Issue #513: the envelope returns no waveform, so only slew_raw_audit
        # covers these columns; a pure-batch record must not declare them.
        unaudited = [c for c in SLEW_WAVEFORM_ONLY_COLUMNS if c in header]
        if unaudited:
            errors.append(
                f"record {key}: pins slew_klt without slew_raw, but {spec['csv']} declares "
                f"{', '.join(unaudited)}, which only the pinned waveform (slew_raw) audits -- "
                "pin slew_raw beside slew_klt or drop the columns"
            )
    if sk is not None:
        slew_klt_pop = _load_slew_klt_population(repo, key, sk, expected, spec["netlist_snapshot"], md_text, errors)
        src["slew_klt"] = {
            "status": "verified" if slew_klt_pop is not None else "error",
            "points": len(expected),
            "pins_sha256": sha256_bytes(canonical_json(sk["files"]).encode("utf-8")),
        }
        if slew_klt_pop is not None:
            src["slew_klt"]["job"] = slew_klt_pop["job"]
            src["slew_klt"]["cload_f"] = slew_klt_pop["cload_f"]
            envelope_ngspice = f"ngspice-{slew_klt_pop['version']}"
            # Same carrier as the klt_raw path (3g): the summary .md already went
            # through the shared policy; a versionless summary leaves the envelope
            # as the only source, so admit it here instead of exact-matching.
            _carry_ngspice_version(key, state, envelope_ngspice, "the pinned slew envelope", spec, env)

    # 3e''. batch cmrr-psrr `klt sim` envelopes (issue #514), cross-checked.
    cmrr_psrr_pop: dict | None = None
    ck = spec.get("cmrr_psrr_klt")
    if ck is not None:
        cmrr_psrr_pop = _load_cmrr_psrr_klt_population(repo, key, ck, expected, spec["netlist_snapshot"], md_text, records or {}, errors)
        src["cmrr_psrr_klt"] = {
            "status": "verified" if cmrr_psrr_pop is not None else "error",
            "points": len(expected),
            "pins_sha256": sha256_bytes(canonical_json(ck["files"]).encode("utf-8")),
            "control": ck["control"],
        }
        if cmrr_psrr_pop is not None:
            state["envelope_columns"] = {
                f"{deck}_db": {
                    "pin": ck["files"][f"{deck}_envelope"],
                    "values": {pid: point[deck][f"{deck}_db"] for pid, point in cmrr_psrr_pop["points"].items()},
                }
                for deck in ("cmrr", "psrr")
            }
            src["cmrr_psrr_klt"]["jobs"] = cmrr_psrr_pop["jobs"]
            src["cmrr_psrr_klt"]["ngspice_init"] = cmrr_psrr_pop["ngspice_init"]
            src["cmrr_psrr_klt"]["cload_f"] = cmrr_psrr_pop["cload_f"]
            if not cmrr_psrr_pop["control_same_dut"]:
                # Issue #497: emitted only for a control of another circuit, so
                # a same-DUT selection reproduces its report byte for byte.
                src["cmrr_psrr_klt"]["control_same_dut"] = False
                src["cmrr_psrr_klt"]["control_note"] = CMRR_CONTROL_OTHER_CIRCUIT
            envelope_ngspice = f"ngspice-{cmrr_psrr_pop['version']}"
            _carry_ngspice_version(key, state, envelope_ngspice, "the pinned cmrr-psrr envelopes", spec, env)

    # 3e-icmr. batch input-cmr `klt sim` envelope (issue #237), cross-checked.
    icmr_klt_pop: dict | None = None
    ik = spec.get("icmr_klt")
    if ik is not None:
        icmr_klt_pop = _load_icmr_klt_population(repo, key, ik, expected, spec["netlist_snapshot"], md_text, errors)
        src["icmr_klt"] = {
            "status": "verified" if icmr_klt_pop is not None else "error",
            "points": len(expected),
            "pins_sha256": sha256_bytes(canonical_json(ik["files"]).encode("utf-8")),
            "regression_reference": ik["regression_reference"]["path"],
        }
        if icmr_klt_pop is not None:
            src["icmr_klt"]["job"] = icmr_klt_pop["job"]
            src["icmr_klt"]["cload_f"] = icmr_klt_pop["cload_f"]
            _carry_ngspice_version(key, src, f"ngspice-{icmr_klt_pop['version']}", "the pinned input-cmr envelope", spec, env, errors)

    # 3f'. batch two-pass swing evidence (issue #503), the klt-era alternative.
    swing_pop: dict | None = None
    swtp = spec.get("swing_two_pass")
    if swtp is not None:
        swing_pop = _load_swing_two_pass_population(
            repo, key, swtp, expected, errors, src["netlist_snapshot_sha256"], src["ngspice"])
        src["swing_two_pass"] = {
            "status": "verified" if swing_pop is not None else "error",
            "points": len(swtp["files"]),
            "pins_sha256": sha256_bytes(canonical_json(swtp["files"]).encode("utf-8")),
        }

    # 3f. raw DC transfer curves (issue #230): both passes' pinned wrdata
    # curves and rendered netlists per grid point, strictly parsed.
    swr = spec.get("swing_raw")
    if swr is not None:
        swing_pop = _load_swing_population(repo, key, swr, expected, errors)
        src["swing_raw"] = {
            "status": "verified" if swing_pop is not None else "error",
            "points": len(swr["files"]),
            "pins_sha256": sha256_bytes(canonical_json(swr["files"]).encode("utf-8")),
            "config": swr["config"],
        }

    # 3h. the input-offset `klt sim` family (issue #504): the null and
    # closed-loop envelopes, both requests and both bench bodies, joined with
    # the selected open-loop record's per-corner Av0.
    offset_klt_pop: dict | None = None
    okr = spec.get("offset_klt_raw")
    if okr is not None:
        offset_klt_pop = _load_offset_klt_population(repo, key, okr, expected, spec["netlist_snapshot"], md_text, records or {}, errors)
        src["offset_klt_raw"] = {
            "status": "verified" if offset_klt_pop is not None else "error",
            "points": len(expected),
            "pins_sha256": sha256_bytes(canonical_json(okr["files"]).encode("utf-8")),
            "av0_join": okr["av0_join"],
        }
        if offset_klt_pop is not None:
            src["offset_klt_raw"]["jobs"] = offset_klt_pop["jobs"]
            src["offset_klt_raw"]["av0_join_csv"] = offset_klt_pop["join_csv"]
            envelope_ngspice = f"ngspice-{offset_klt_pop['version']}"
            # Same carrier as 3e/3g: establish-or-agree, admitted through the
            # shared policy (floor, else legacy exact pin) in one place.
            _carry_ngspice_version(key, state, envelope_ngspice, "the pinned envelopes", spec, env)

    # 3g. raw `klt sim` envelopes (issue #101 / #500): the AC and OP envelopes,
    # both requests and the bench body (plus optional measurement document), cross-checked.
    klt_pop: dict | None = None
    kr = spec.get("klt_raw")
    if kr is not None:
        klt_pop = _load_klt_population(repo, key, kr, expected, spec["netlist_snapshot"], md_text, records or {}, errors)
        src["klt_raw"] = {
            "status": "verified" if klt_pop is not None else "error",
            "points": len(expected),
            "pins_sha256": sha256_bytes(canonical_json(kr["files"]).encode("utf-8")),
        }
        if "dc_continuity" in kr:
            src["klt_raw"]["dc_continuity"] = kr["dc_continuity"]
        if klt_pop is not None:
            src["klt_raw"]["jobs"] = klt_pop["jobs"]
            src["klt_raw"]["ibias_a"] = klt_pop["ibias_a"]
            src["klt_raw"]["cload_f"] = klt_pop["cload_f"]
            if klt_pop["schematic_op"] and "dc_continuity" not in kr:
                src["klt_raw"]["schematic_op"] = True
            envelope_ngspice = f"ngspice-{klt_pop['version']}"
            # One carrier for the invariant: src["ngspice"] is set by the summary
            # .md or by the slew envelope (3e), whichever came first; every later
            # evidence kind must agree with it, never overwrite it.
            _carry_ngspice_version(key, state, envelope_ngspice, "the pinned envelopes", spec, env)

    # 4. validity flags and definitions, per point
    conditions = spec.get("valid_when", [])
    valid_av0_ids = set(av0_source["valid_ids"]) if av0_source is not None else None

    def run_definition_checks(pid: str, row: dict) -> None:
        for name in spec.get("definition_checks", []):
            check, needs = DEFINITION_CHECKS[name]
            pop = {"draws": draws_pass, "samples": sample_pop, "noise": noise_pop, "slew": slew_pop, "swing": swing_pop, "klt": klt_pop, "slew_klt": slew_klt_pop, "cmrr_psrr_klt": cmrr_psrr_pop, "offset_klt": offset_klt_pop, "icmr_klt": icmr_klt_pop}.get(needs)
            if needs and pop is None:
                continue  # the population load above already reported why
            problem = check(row, pop)
            if problem:
                errors.append(f"record {key}: point {pid} fails definition check {name}: {problem}")

    for pid, _ in expected:
        row = state["points"].get(pid)
        if row is None:
            continue
        why = point_is_valid(row, conditions)
        if not why and valid_av0_ids is not None and pid not in valid_av0_ids:
            join_issue = av0_source["invalid"].get(pid, "no audited grid point")
            why = f"Av0 join {ms['av0_join']}: {join_issue}"
        if why:
            state["invalid"][pid] = why
            continue
        run_definition_checks(pid, row)
        state["valid_ids"].append(pid)
    for pid, row in sorted(state["controls"].items()):
        why = point_is_valid(row, conditions)
        if why:
            state["invalid"][pid] = why
            continue
        # Controls are audited on their own population, exactly like grid
        # points; they are never pooled into another point's statistics.
        run_definition_checks(pid, row)

    src["expected_points"] = len(expected) + len(controls)
    src["observed_points"] = len(state["points"]) + len(state["controls"])
    src["valid_points"] = len(state["valid_ids"]) + sum(
        1 for pid in state["controls"] if pid not in state["invalid"]
    )
    src["missing_points"] = sorted(state["missing"])
    src["invalid_points"] = {pid: state["invalid"][pid] for pid in sorted(state["invalid"])}
    return state
