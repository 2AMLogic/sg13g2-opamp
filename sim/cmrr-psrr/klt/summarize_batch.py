#!/usr/bin/env python3
"""Produce the batch CMRR/PSRR per-point record from the two `klt sim` envelopes (#514).

  summarize_batch.py <cmrr.sim.json> <direct.sim.json> <out.csv> <out.md> [<record-id> <snapshot-stage>]

Checks each committed same-DUT envelope (45 corners) against the sweep settings
in `cmrr_direct.request.json` or `psrr_direct.request.json` and writes the record that
`signoff/characterization/selection.json` selects for `cmrr-psrr`:

  * av0_db, acm0_db, cmrr_db (= Av0 - Acm0, dB), cmrr_plateau_delta_db  <- CMRR deck
  * avs0_db, psrr_db (= Av0 - Avs0, dB), psrr_plateau_delta_db           <- PSRR deck

The CSV carries only what the envelopes measured. It has no operating-point
columns and no 1 kHz columns: neither deck measures them (see the .md).
klt's `info` diagnostics (post-grading narration such as dc_homotopy_recovery)
are admitted; `error` and `warning` records refuse the envelope
(`klt_envelope.blocking_diagnostics`).

The simulated DUT must be an identified netlist (compare_cmrr_direct.
simulated_netlist): the pinned September snapshot, or this checkout's design
netlist (issue #716). A DUT whose bytes are not the September snapshot's gets
its own snapshot: given <record-id> and <snapshot-stage>, the netlist that was
simulated is copied to <snapshot-stage>/opamp_core.spice for the runner to
publish as netlist-snapshots/<record-id>/opamp_core.spice, which the .md names.
By the audit's normalized-netlist rule the record is then either the September
circuit -- the harness control, the 1 kHz history and the open-loop
operating-point audit apply, as for the pinned snapshot itself -- or a changed
circuit, whose .md states that none of them was compared.

Stdlib only; loud (exit 1, nothing written) on a missing or malformed input.
The characterization generator re-derives every cell from the envelopes
(definition check `cmrr_psrr_klt_audit`), so this script is a convenience, not
a trust anchor.
"""
from __future__ import annotations

import csv
from decimal import Decimal
import hashlib
import io
import json
import re
import shutil
import sys
from pathlib import Path

from compare_cmrr_direct import (
    CMRR_SYSTEMATIC_BOUND_DB, DEFAULT_CMRR_BODY, DEFAULT_PSRR_BODY, DUT, PLATEAU_MAX_DB, REPO, SNAPSHOTS, SNAPSHOT,
    MEASUREMENTS as CMRR_NAMES, PSRR_MEASUREMENTS as PSRR_NAMES,
    check_body_hash, check_conditions, check_stimulus, check_sweep_settings, gain_problems,
    index_envelope, output_load_f, same_circuit, simulated_netlist,
)
from klt_envelope import (
    InputError, batch_job_ids, check_nominal_pvt_summary, exact_pvt_key, expected_keys,
    key_str, read_envelope, sha256_file,
)

COLUMNS = (
    "point_id", "corner", "temp_c", "vdd_v", "vcm_v",
    "av0_db", "acm0_db", "cmrr_db", "cmrr_plateau_delta_db",
    "avs0_db", "psrr_db", "psrr_plateau_delta_db",
)
PSRR_BOUND_DB = 1.87
HARNESS = "sim/cmrr-psrr/records/20260921-151815-707b34c.csv"
RECORD_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")


def load(path: Path, names: tuple, deck: str) -> tuple[dict, dict]:
    label = f"{deck.upper()} envelope"
    env = read_envelope(path)
    if not isinstance(env, dict) or not isinstance(env.get("corners"), list):
        raise InputError(f"{label}: {path} is not a klt sim envelope")
    if not batch_job_ids(env):
        raise InputError(f"{label}: no environment.remote batch job")
    request_path = Path(__file__).with_name(f"{deck}_direct.request.json")
    try:
        request = json.loads(request_path.read_bytes())
    except ValueError as exc:
        raise InputError(f"{request_path}: unreadable request ({exc})") from exc
    check_sweep_settings(request, env, deck, f"{label} {path}")
    check_nominal_pvt_summary(env, len(expected_keys()), info_ok=True)
    for corner in env["corners"]:
        key = exact_pvt_key(corner)
        measurements = corner.get("measurements")
        if not isinstance(measurements, list) or any(
                not isinstance(m, dict) or m.get("unit") != "dB" or m.get("status") not in ("pass", "fail")
                for m in measurements):
            raise InputError(f"{label}: {key_str(key)} requires decided measurements in dB")
    # The comparator checks counts, coverage, and exactly one finite set of
    # measurements at every required point. Keys have already passed exact_pvt_key.
    return env, index_envelope(env, label, names)


def g(x: float) -> str:
    return format(x, ".9g")


def snapshot_sentence(snapshot: Path, same_circuit_as_september: bool) -> str:
    """How the .md names the snapshot of the netlist that was simulated."""
    if snapshot == SNAPSHOT:
        return f"(snapshot `{snapshot.as_posix()}`, same sha256)."
    if same_circuit_as_september:
        return (f"(snapshot `{snapshot.as_posix()}`, same sha256; same circuit as "
                f"`{SNAPSHOT.as_posix()}`, comment and blank lines aside).")
    return (f"(snapshot `{snapshot.as_posix()}`, same sha256). A changed circuit:\n"
            f"`{DUT}` is not the circuit of `{SNAPSHOT.as_posix()}` (the normalized netlist hashes differ),\n"
            f"so no baseline of that circuit was compared with this record.")


DECISIONS = f"""- **Regression control.** `{HARNESS}` stays selected as
  `cmrr-psrr-harness`. The audit compares Acm0 only, point by point. Its Av0, CMRR and PSRR
  are the superseded floating-`inn` figures and are never compared.
- **PSRR at 1 kHz.** The selected November direct deck measures the DC shelf and its
  plateau guard. The October AC-grounded batch record `20261015-103521-0f41068`
  measured supply gain at 1 kHz and joined Av0 from a separate open-loop run,
  giving 26.90–36.33 dB across 45 corners. The selected row uses only the November
  in-deck measurements and therefore carries no 1 kHz figure.
- **Operating-point consistency (`op_pass`): not re-measured.** Neither deck prints an
  operating point, so this record has no `op_pass` column and no operating-point validity
  condition. The harness record's `op_pass` (45 of 45) is evidence about the superseded
  construction only. Same DUT hash and the open-loop record's operating-point audit
  (`open_loop_klt_audit`) cover the shared bias network.
"""

CHANGED_CIRCUIT_DECISIONS = f"""- **Regression control: not compared.** The harness record `{HARNESS}` simulated
  `{SNAPSHOT.as_posix()}`, another circuit; its `acm0_db` is not this DUT's. On a changed circuit a
  wrong common-mode stimulus is not detected through Acm0: stimulus coverage is the bench-body
  check (`check_stimulus`) and the bench-body hash.
- **PSRR at 1 kHz: not measured.** This record carries no 1 kHz figure. The October AC-grounded
  batch record `20261015-103521-0f41068` measured supply gain at 1 kHz on
  `{SNAPSHOT.as_posix()}`, so its 26.90–36.33 dB is not this DUT's history.
- **Operating-point consistency (`op_pass`): not re-measured.** Neither deck prints an
  operating point, so this record has no `op_pass` column and no operating-point validity
  condition. The harness record's `op_pass` and the open-loop record's operating-point audit
  (`open_loop_klt_audit`) belong to that circuit and do not cover this DUT's bias network.
"""


def main(argv: list[str]) -> int:
    if len(argv) not in (5, 7):
        print(__doc__, file=sys.stderr)
        return 2
    record_id, stage = (argv[5], Path(argv[6])) if len(argv) == 7 else (None, None)
    try:
        cenv, cm = load(Path(argv[1]), CMRR_NAMES, "cmrr")
        penv, ps = load(Path(argv[2]), PSRR_NAMES, "psrr")
        conditions = check_conditions(cenv, penv, require_build_banner=True)
        cmrr_body = check_body_hash(cenv, DEFAULT_CMRR_BODY, "CMRR")
        psrr_body = check_body_hash(penv, DEFAULT_PSRR_BODY, "PSRR")
        check_stimulus(cmrr_body, psrr_body)
        for label, body in (("CMRR", cmrr_body), ("PSRR", psrr_body)):
            if output_load_f(body) != Decimal("2e-12"):
                raise InputError(f"{label} bench body: expected a 2 pF load from each output to vss")
        for key in cm:
            problems = gain_problems(cm[key], ps[key])
            if problems:
                raise InputError(f"{key_str(key)}: " + "; ".join(problems))
        label = "CMRR and PSRR envelopes"
        simulated = simulated_netlist(conditions["dut_netlist_sha256"], label)
        same_bytes = conditions["dut_netlist_sha256"] == sha256_file(REPO / SNAPSHOT)
        same_circuit_as_september = same_bytes or same_circuit(simulated, REPO / SNAPSHOT, label)
        if same_bytes:
            snapshot = SNAPSHOT
        elif record_id is None or not RECORD_ID.fullmatch(record_id):
            raise InputError(f"DUT {conditions['dut_netlist_sha256']} is this checkout's {DUT}, not the bytes of "
                             f"snapshot {SNAPSHOT.as_posix()}: a valid record id and a snapshot stage are required "
                             f"to publish the netlist that was simulated")
        else:
            snapshot = SNAPSHOTS / record_id / "opamp_core.spice"
    except (InputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    rows = []
    for key in sorted(cm, key=key_str):
        process, temp, vdd = key
        c, p = cm[key], ps[key]
        rows.append({
            "point_id": key_str(key), "corner": process, "temp_c": temp, "vdd_v": f"{vdd:.2f}",
            "vcm_v": g(vdd / 2),
            **{n: g(c[n]) for n in CMRR_NAMES},
            "avs0_db": g(p["avs0_db"]), "psrr_db": g(p["psrr_db"]),
            "psrr_plateau_delta_db": g(p["psrr_plateau_delta_db"]),
        })
    csv_text = io.StringIO(newline="")
    writer = csv.DictWriter(csv_text, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)

    def worst(name: str):
        r = min(rows, key=lambda r: float(r[name]))
        return float(r[name]), r["point_id"], max(float(x[name]) for x in rows)

    cw, cp, cb = worst("cmrr_db")
    pw, pp, pb = worst("psrr_db")
    plat = max(max(float(r["cmrr_plateau_delta_db"]), float(r["psrr_plateau_delta_db"])) for r in rows)
    md = f"""# cmrr-psrr batch record (`klt sim`, inn AC-grounded)

Produced by `sim/cmrr-psrr/klt/summarize_batch.py` (issue #514) from the same-DUT
envelopes `{Path(argv[1]).name}` (jobs {', '.join('`' + j + '`' for j in batch_job_ids(cenv))}) and
`{Path(argv[2]).name}` (jobs {', '.join('`' + j + '`' for j in batch_job_ids(penv))}),
45 corners each, ngspice-{conditions['engine_version']}, into CL = 2 pF [DR-1]. DUT: `{DUT}`
{snapshot_sentence(snapshot, same_circuit_as_september)}

CMRR = Av0 - Acm0 and PSRR+ = Av0 - Avs0 are each ONE in-deck measurement (two DUT
copies per deck), in dB, read at the 10 mHz DC shelf. Av0 here is the AC-grounded-`inn`
gain of the same deck, not a join.

| row | bound | worst | at corner | best |
|---|---|---|---|---|
| CMRR systematic (context, superseded by DR-4) | >= {CMRR_SYSTEMATIC_BOUND_DB} dB | {cw:.4g} dB | {cp} | {cb:.4g} dB |
| PSRR+ (DC shelf) | >= {PSRR_BOUND_DB} dB | {pw:.4g} dB | {pp} | {pb:.4g} dB |
| plateau guard (0.1 Hz vs 10 mHz), both decks | <= {PLATEAU_MAX_DB} dB | {plat:.3g} dB | | |

## Decisions (issue #514)

{DECISIONS if same_circuit_as_september else CHANGED_CIRCUIT_DECISIONS}"""
    created = []
    try:
        for path, content in ((Path(argv[3]), csv_text.getvalue()), (Path(argv[4]), md)):
            with path.open("x", newline="", encoding="utf-8") as output:
                created.append(path)
                output.write(content)
        if not same_bytes:
            data = simulated.read_bytes()
            if hashlib.sha256(data).hexdigest() != conditions["dut_netlist_sha256"]:
                raise OSError(f"{simulated} changed under the record; it is no longer the netlist that was simulated")
            stage.mkdir(parents=True)
            created.append(stage)
            with (stage / "opamp_core.spice").open("xb") as output:
                output.write(data)
    except OSError as exc:
        for path in created:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
