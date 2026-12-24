"""The record selection file: load it, and validate every pin's shape.

Split out of generate.py (issue #355). `load_selection` is the single reader
of `signoff/characterization/selection.json`; the `_validate_*_selection`
family holds each raw-artifact pin to its bench's measurement configuration.

Depends on `common`, `paths` and `defchecks`. `_validate_klt_raw_selection`
sat inside the definition-checks banner in the single-file version but belongs
to this family.

Stdlib only; pure validation -- it reads no evidence.
"""

from __future__ import annotations

import json
import math
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, NamedTuple

from common import (
    BOUND_OPS,
    DECISION_RECORD_RE,
    EXTREMA,
    HISTORICAL_KEYS,
    KLT_RAW_KINDS,
    KLT_RAW_REQUIRED_KINDS,
    NOISE_KLT_KINDS,
    NOISE_PIN_KINDS,
    OFFSET_KLT_RAW_KINDS,
    ROW_CLASSES,
    ICMR_KLT_KINDS,
    ROW_HISTORICAL_KEYS,
    SELECTION_SCHEMA,
    SLEW_KLT_KINDS,
    CMRR_PSRR_KLT_KINDS,
    SLEW_PIN_KINDS,
    SWING_PIN_KINDS,
    SWING_TWO_PASS_KINDS,
    SHA256_PREFIX_RE,
    VALID_OPS,
    SelectionError,
    _no_duplicate_keys,
)
from defchecks import DEFINITION_CHECKS
from paths import noise_post, slew_post, swing_post


def load_selection(path: Path) -> dict:
    try:
        selection = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicate_keys)
    except OSError as exc:
        raise SelectionError(f"cannot read selection {path}: {exc}") from exc
    except ValueError as exc:
        raise SelectionError(f"selection {path} is not valid JSON: {exc}") from exc
    if not isinstance(selection, dict) or selection.get("schema") != SELECTION_SCHEMA:
        raise SelectionError(f"selection {path}: `schema` must be {SELECTION_SCHEMA!r}")
    for key in ("block", "spec", "inventory", "pdk_pin", "design_netlist"):
        if not isinstance(selection.get(key), str):
            raise SelectionError(f"selection: `{key}` must be a string")
    for key in ("grids", "records"):
        if not isinstance(selection.get(key), dict):
            raise SelectionError(f"selection: `{key}` must be an object")
    if not isinstance(selection.get("rows"), list) or not selection["rows"]:
        raise SelectionError("selection: `rows` must be a non-empty list")
    seen = set()
    for row in selection["rows"]:
        rid = row.get("id")
        if not isinstance(rid, str) or rid in seen:
            raise SelectionError(f"selection: row id {rid!r} missing or duplicated")
        seen.add(rid)
        if row.get("class") not in ROW_CLASSES:
            raise SelectionError(f"selection: row {rid}: `class` must be one of {ROW_CLASSES}")
        if "historical" in row:
            if row["class"] == "pending":
                raise SelectionError(
                    f"selection: row {rid}: a pending row reads no record, so it cannot be declared historical"
                )
            _validate_historical_selection(f"selection: row {rid}", row["historical"], ROW_HISTORICAL_KEYS)
        if row["class"] == "pending":
            continue
        if "load" in row:
            raise SelectionError(f"selection: row {rid}: free-text `load` is gone; use a structured `load_condition`")
        if not isinstance(row.get("load_condition"), dict):
            raise SelectionError(f"selection: row {rid}: needs a `load_condition` object")
        if row.get("record") not in selection["records"]:
            raise SelectionError(f"selection: row {rid} names unknown record {row.get('record')!r}")
        if row.get("extremum") not in EXTREMA:
            raise SelectionError(f"selection: row {rid}: `extremum` must be one of {EXTREMA}")
        try:
            Decimal(row.get("scale", ""))
        except InvalidOperation as exc:
            raise SelectionError(f"selection: row {rid}: bad `scale`") from exc
        bound = row.get("bound")
        if row["class"] in ("ratified", "superseded"):
            if not isinstance(bound, dict) or bound.get("op") not in BOUND_OPS:
                raise SelectionError(f"selection: row {rid}: a {row['class']} row needs a bound")
            try:
                Decimal(bound.get("value", ""))
            except InvalidOperation as exc:
                raise SelectionError(f"selection: row {rid}: bound value is not a number") from exc
        elif bound is not None:
            raise SelectionError(f"selection: row {rid}: a measured (unratified) row carries no bound")
    for key, rec in selection["records"].items():
        if rec.get("grid") not in selection["grids"]:
            raise SelectionError(f"selection: record {key} names unknown grid {rec.get('grid')!r}")
        if "historical" in rec:
            _validate_historical_selection(f"selection: record {key}", rec["historical"], HISTORICAL_KEYS)
        for cond in rec.get("valid_when", []):
            if not (isinstance(cond, list) and len(cond) == 3 and cond[1] in VALID_OPS):
                raise SelectionError(f"selection: record {key}: bad valid_when entry {cond!r}")
        if ("env_sidecar" in rec) != ("env_sidecar_sha256" in rec):
            raise SelectionError(f"selection: record {key}: `env_sidecar` and `env_sidecar_sha256` go together")
        if "draws_csv_sha256" in rec and "draws_csv" not in rec:
            POPULATION_PINS["draws_csv"].validate(key, None, rec, selection["records"])
        for population, pin in POPULATION_PINS.items():
            if population in rec:
                pin.validate(key, rec[population], rec, selection["records"])
        for population, pin in POPULATION_PINS.items():
            if population in rec and pin.audit not in rec.get("definition_checks", []):
                raise SelectionError(
                    f"selection: record {key}: `{population}` is named, so the definition check "
                    f"{pin.audit!r} must run (raw evidence is never pinned and then ignored)"
                )
        for name in rec.get("definition_checks", []):
            if name not in DEFINITION_CHECKS:
                raise SelectionError(f"selection: record {key}: unknown definition check {name!r}")
            need = DEFINITION_CHECKS[name][1]
            if need == "slew" and rec.get("slew_raw") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies raw "
                    "transient waveforms; name hash-pinned `slew_raw` beside the summary"
                )
            if need == "slew_klt" and rec.get("slew_klt") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies the batch "
                    "`klt sim` slew envelope; name hash-pinned `slew_klt` beside the summary"
                )
            if need == "cmrr_psrr_klt" and rec.get("cmrr_psrr_klt") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies the batch "
                    "CMRR/PSRR `klt sim` envelopes; name hash-pinned `cmrr_psrr_klt` beside the summary"
                )
            if need == "draws" and rec.get("draws_csv") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies a raw "
                    "draws population; name a hash-pinned `draws_csv` beside the summary"
                )
            if need == "samples" and rec.get("mc_samples") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies raw "
                    "CMRR samples; name hash-pinned `mc_samples` beside the summary"
                )
            if need == "noise" and rec.get("noise_raw") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies raw "
                    "noise artifacts; name hash-pinned `noise_raw` beside the summary"
                )
            if need == "klt" and rec.get("klt_raw") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies the raw "
                    "`klt sim` envelopes; name hash-pinned `klt_raw` beside the summary"
                )
            if need == "offset_klt" and rec.get("offset_klt_raw") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies the raw "
                    "input-offset `klt sim` envelopes; name hash-pinned `offset_klt_raw` "
                    "beside the summary"
                )
            if need == "icmr_klt" and rec.get("icmr_klt") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies the batch "
                    "input-cmr `klt sim` envelope; name hash-pinned `icmr_klt` beside the summary"
                )
            if need == "swing" and rec.get("swing_raw") is None and rec.get("swing_two_pass") is None:
                raise SelectionError(
                    f"selection: record {key}: definition check {name!r} verifies raw "
                    "DC curves; name hash-pinned `swing_raw` (or batch `swing_two_pass`) beside the summary"
                )
    return selection


def _validate_historical_selection(where: str, decl, keys: tuple) -> None:
    """Shape of a `historical` declaration (issue #628, DR-0015): the normalized
    netlist hash the evidence describes, the decision record that supersedes it
    and, on a row, the release condition. Shape only -- whether the record's
    snapshot hashes to the declared value is evidence, which `load_record`
    checks."""
    if not isinstance(decl, dict) or sorted(decl) != sorted(keys):
        raise SelectionError(f"{where}: `historical` must be an object with exactly {list(keys)}")
    for key in keys:
        if not isinstance(decl[key], str) or not decl[key].strip():
            raise SelectionError(f"{where}: `historical.{key}` must be a non-empty string")
    if not SHA256_PREFIX_RE.fullmatch(decl["netlist_normalized_sha256"]):
        raise SelectionError(
            f"{where}: `historical.netlist_normalized_sha256` must be a normalized netlist hash as the "
            "report writes it (`sha256:` followed by 64 hex digits), so it compares equal to the record's "
            "snapshot and to the committed design netlist"
        )
    if not DECISION_RECORD_RE.fullmatch(decl["superseded_by"]):
        raise SelectionError(
            f"{where}: `historical.superseded_by` must name a decision record under spec/decision-records/"
        )


def _validate_draws_csv_selection(key: str, dc, rec: dict, _records: dict) -> None:
    """Shape of a record's `draws_csv` pin: a path string paired with
    `draws_csv_sha256`."""
    if ("draws_csv" in rec) != ("draws_csv_sha256" in rec):
        raise SelectionError(
            f"selection: record {key}: `draws_csv` and `draws_csv_sha256` go "
            "together; a draws population is named only with its hash pin"
        )
    if not isinstance(dc, str):
        raise SelectionError(f"selection: record {key}: `draws_csv` must be a path string")


MC_ACCEPTANCE_KEYS = ("op_rail_frac", "op_mid_frac", "plateau_tol_db")


def _validate_mc_samples_selection(key: str, ms, _rec: dict, records: dict) -> None:
    """Shape of a record's `mc_samples` pin (a pinned LIST of raw sample files,
    not the offset-specific draws CSV contract)."""
    where = f"selection: record {key}: `mc_samples`"
    if not isinstance(ms, dict):
        raise SelectionError(f"{where} must be an object")
    if ms.get("av0_join") not in records:
        raise SelectionError(f"{where}.av0_join must name a selected record")
    acc = ms.get("acceptance")
    if not isinstance(acc, dict) or sorted(acc) != sorted(MC_ACCEPTANCE_KEYS):
        raise SelectionError(f"{where}.acceptance must have exactly {list(MC_ACCEPTANCE_KEYS)}")
    for name, text in acc.items():
        try:
            if not math.isfinite(float(text)) or float(text) < 0:
                raise ValueError
        except (TypeError, ValueError) as exc:
            raise SelectionError(f"{where}.acceptance.{name} must be a non-negative number string") from exc
    files = ms.get("files")
    if not isinstance(files, dict) or not files:
        raise SelectionError(f"{where}.files must be a non-empty object of point_id -> pinned file")
    for pid, entry in files.items():
        if not (isinstance(entry, dict) and isinstance(entry.get("path"), str)
                and isinstance(entry.get("sha256"), str)):
            raise SelectionError(f"{where}.files[{pid!r}] needs string `path` and `sha256` (a sample file is never named without its pin)")


def _validate_raw_pins(where: str, files, kinds: tuple, shape: str) -> None:
    """Shape of a `*_raw` record's `files`: a non-empty object of point_id ->
    exactly `kinds`, each a pin with a string `path` and `sha256`. `shape` is
    the family's rendering of the entry in the "non-empty object" message."""
    if not isinstance(files, dict) or not files:
        raise SelectionError(f"{where}.files must be a non-empty object of point_id -> {shape}")
    for pid, entry in files.items():
        if not isinstance(entry, dict) or sorted(entry) != sorted(kinds):
            raise SelectionError(f"{where}.files[{pid!r}] needs exactly {list(kinds)}")
        for kind in kinds:
            pin = entry[kind]
            if not (isinstance(pin, dict) and isinstance(pin.get("path"), str) and isinstance(pin.get("sha256"), str)):
                raise SelectionError(
                    f"{where}.files[{pid!r}].{kind} needs string `path` and `sha256` "
                    "(a raw artifact is never named without its pin)"
                )


def _validate_noise_raw_selection(key: str, nr, _rec: dict, _records: dict) -> None:
    """Shape of a record's `noise_raw` pin: per point, one pinned log and one
    pinned in-band spectrum, plus the documented measurement band. A
    batch-derived population (issue #502) also names `batch`: the envelope,
    request and bench body the retained files were taken from, each pinned,
    and `op_join` (issue #497): the selected same-DUT record whose per-point DC
    operating point stands in for the op analysis `klt sim` did not run -- a
    batch noise record is never graded without an operating-point source."""
    where = f"selection: record {key}: `noise_raw`"
    if not isinstance(nr, dict):
        raise SelectionError(f"{where} must be an object")
    band = nr.get("band")
    want = {
        "lo_hz": format(noise_post.BAND_LO_HZ, "g"),
        "hi_hz": format(noise_post.BAND_HI_HZ, "g"),
        "points": noise_post.N_POINTS,
        "points_per_decade": noise_post.POINTS_PER_DECADE,
    }
    if band != want:
        raise SelectionError(f"{where}.band must be exactly {want} (the documented band the shared post-processing enforces)")
    _validate_raw_pins(where, nr.get("files"), NOISE_PIN_KINDS, f"{{log, spectrum}}")
    if nr.get("batch") is not None:
        _validate_flat_klt_selection(key, "noise_raw.batch", nr["batch"], _records, NOISE_KLT_KINDS, ref_field="op_join")


def _validate_slew_raw_selection(key: str, sr, _rec: dict, _records: dict) -> None:
    """Shape of a record's `slew_raw` pin: the measurement configuration, plus
    per point one pinned transient waveform and one pinned rendered netlist."""
    where = f"selection: record {key}: `slew_raw`"
    if not isinstance(sr, dict):
        raise SelectionError(f"{where} must be an object")
    if sr.get("config") != slew_post.CONFIG:
        raise SelectionError(
            f"{where}.config must be exactly {slew_post.CONFIG} (the measurement configuration of "
            "sim/slew-rate/run_slew_sweep.sh that the shared post-processing is defined for)"
        )
    _validate_raw_pins(where, sr.get("files"), SLEW_PIN_KINDS, f"{{tran, netlist}}")


def _validate_flat_klt_selection(key: str, pop_name: str, obj, records: dict, kinds: tuple, *,
                                 required_kinds: tuple | None = None, ref_field: str | None = None,
                                 ref_optional: bool = False) -> None:
    """Shape of a flat batch-KLT pin: `files` (kind -> {path, sha256}), plus
    an optional or required sibling reference to another selected record."""
    where = f"selection: record {key}: `{pop_name}`"
    if ref_field is None:
        if not isinstance(obj, dict) or sorted(obj) != ["files"]:
            raise SelectionError(f"{where} must be an object with exactly `files`")
    elif ref_optional:
        if not isinstance(obj, dict) or "files" not in obj or set(obj) - {"files", ref_field}:
            raise SelectionError(f"{where} must be an object with `files` and optional `{ref_field}`")
    else:
        if not isinstance(obj, dict) or sorted(obj) != sorted(["files", ref_field]):
            raise SelectionError(f"{where} must be an object with exactly `files` and `{ref_field}`")
    if ref_field is not None and ref_field in obj and (obj[ref_field] not in records or obj[ref_field] == key):
        raise SelectionError(f"{where}.{ref_field} must name another selected record")
    files = obj["files"]
    if required_kinds is None:
        if not isinstance(files, dict) or sorted(files) != sorted(kinds):
            raise SelectionError(f"{where}.files must have exactly {list(kinds)}")
    else:
        required = set(required_kinds)
        if not isinstance(files, dict) or not required.issubset(files) or set(files) - set(kinds):
            raise SelectionError(f"{where}.files must have {sorted(required)} (within {list(kinds)})")
    for kind, pin in files.items():
        if not (isinstance(pin, dict) and isinstance(pin.get("path"), str) and isinstance(pin.get("sha256"), str)):
            raise SelectionError(f"{where}.files.{kind} needs string `path` and `sha256` (a raw artifact is never named without its pin)")


def _validate_slew_klt_selection(key: str, sk, _rec: dict, _records: dict) -> None:
    """Shape of a record's `slew_klt` pin: the batch envelope, the request it
    ran and the bench body, each with its sha256 (issue #501)."""
    _validate_flat_klt_selection(key, "slew_klt", sk, _records, SLEW_KLT_KINDS)


def _validate_cmrr_psrr_klt_selection(key: str, ck, _rec: dict, records: dict) -> None:
    """Shape of a record's `cmrr_psrr_klt` pin: both decks' envelope, request and
    bench body with their sha256, plus the harness record kept as regression
    control (issue #514)."""
    _validate_flat_klt_selection(key, "cmrr_psrr_klt", ck, records, CMRR_PSRR_KLT_KINDS, ref_field="control")


def _validate_swing_raw_selection(key: str, sw, _rec: dict, _records: dict) -> None:
    """Shape of a record's `swing_raw` pin: the measurement configuration, plus
    per point one pinned coarse and one fine transfer curve and their rendered
    netlists."""
    where = f"selection: record {key}: `swing_raw`"
    if not isinstance(sw, dict):
        raise SelectionError(f"{where} must be an object")
    if sw.get("config") != swing_post.CONFIG:
        raise SelectionError(
            f"{where}.config must be exactly {swing_post.CONFIG} (the measurement configuration of "
            "sim/output-swing/run_swing_sweep.sh that the shared post-processing is defined for)"
        )
    _validate_raw_pins(where, sw.get("files"), SWING_PIN_KINDS, f"{list(SWING_PIN_KINDS)}")


def _validate_swing_two_pass_selection(key: str, sw, rec: dict, _records: dict) -> None:
    """Shape of a record's `swing_two_pass` pin (issue #503): per point one
    hash-pinned coarse and one hash-pinned fine pass-evidence JSON (see
    sim/output-swing/klt/two_pass.py for the pass schema)."""
    where = f"selection: record {key}: `swing_two_pass`"
    if not isinstance(sw, dict) or sorted(sw) != ["files"]:
        raise SelectionError(f"{where} must be an object with exactly `files`")
    _validate_raw_pins(where, sw.get("files"), SWING_TWO_PASS_KINDS, f"{list(SWING_TWO_PASS_KINDS)}")
    if "swing_raw" in rec:
        raise SelectionError(
            f"selection: record {key}: `swing_raw` and `swing_two_pass` are alternative "
            "evidence for the same summary; name exactly one")


def _validate_klt_raw_selection(key: str, kr, _rec: dict, records: dict) -> None:
    """Shape of a record's `klt_raw` pin: pinned AC/OP envelopes, requests and
    bench body (plus optional `measurement`, and optional `dc_continuity` when
    comparing two configurations or standing in for a legacy port-only run)."""
    _validate_flat_klt_selection(
        key, "klt_raw", kr, records, KLT_RAW_KINDS,
        required_kinds=KLT_RAW_REQUIRED_KINDS, ref_field="dc_continuity", ref_optional=True,
    )


def _validate_offset_klt_raw_selection(key: str, kr, _rec: dict, records: dict) -> None:
    """Shape of a record's `offset_klt_raw` pin (issue #504): one pinned file
    per kind (both envelopes, both requests, both circuit bodies), plus the
    selected same-DUT open-loop record the closed-loop referral joins Av0
    from."""
    _validate_flat_klt_selection(key, "offset_klt_raw", kr, records, OFFSET_KLT_RAW_KINDS, ref_field="av0_join")


def _validate_icmr_klt_selection(key: str, ik, _rec: dict, _records: dict) -> None:
    """Shape of a record's `icmr_klt` pin (issue #237): the batch envelope, the
    request it ran and the bench body, each with its sha256, plus the pinned
    same-DUT comparison (PR #680) that is the bench's regression reference."""
    where = f"selection: record {key}: `icmr_klt`"
    if not isinstance(ik, dict) or sorted(ik) != ["files", "regression_reference"]:
        raise SelectionError(f"{where} must be an object with exactly `files` and `regression_reference`")
    _validate_flat_klt_selection(key, "icmr_klt", {"files": ik["files"]}, _records, ICMR_KLT_KINDS)
    ref = ik["regression_reference"]
    if not (isinstance(ref, dict) and isinstance(ref.get("path"), str) and isinstance(ref.get("sha256"), str)):
        raise SelectionError(f"{where}.regression_reference needs string `path` and `sha256` (a raw artifact is never named without its pin)")


class PopulationPin(NamedTuple):
    """One raw-population pin kind: the shape validator `load_selection` runs
    on a record that names it, and the definition check that must audit it."""

    validate: Callable[[str, object, dict, dict], None]
    audit: str


# population key -> its pin. `load_selection` dispatches `validate` for every
# population a record names (all shapes before any audit check) and then
# requires `audit` in the record's definition checks, so raw evidence is never
# pinned and then ignored; the two are registered together, and a pin cannot
# be admitted without its audit. The reverse direction (a check that needs a
# population) is the `need` tag in DEFINITION_CHECKS.
POPULATION_PINS = {
    "draws_csv": PopulationPin(_validate_draws_csv_selection, "offset_mc_statistics"),
    "mc_samples": PopulationPin(_validate_mc_samples_selection, "cmrr_mc_statistics"),
    "noise_raw": PopulationPin(_validate_noise_raw_selection, "noise_raw_audit"),
    "slew_raw": PopulationPin(_validate_slew_raw_selection, "slew_raw_audit"),
    "swing_raw": PopulationPin(_validate_swing_raw_selection, "swing_raw_audit"),
    "swing_two_pass": PopulationPin(_validate_swing_two_pass_selection, "swing_raw_audit"),
    "slew_klt": PopulationPin(_validate_slew_klt_selection, "slew_klt_audit"),
    "klt_raw": PopulationPin(_validate_klt_raw_selection, "open_loop_klt_audit"),
    "offset_klt_raw": PopulationPin(_validate_offset_klt_raw_selection, "offset_klt_audit"),
    "cmrr_psrr_klt": PopulationPin(_validate_cmrr_psrr_klt_selection, "cmrr_psrr_klt_audit"),
    "icmr_klt": PopulationPin(_validate_icmr_klt_selection, "icmr_klt_audit"),
}
