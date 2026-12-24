"""Shared `klt sim` envelope validation core for the sim/*/klt/compare.py benches.

Stdlib only, offline: reads committed files and runs no simulator. Each bench's
compare.py imports this module (it puts sim/tools on sys.path itself) and keeps
only what is genuinely per bench: its MEASUREMENTS tuple, any extra per-corner
checks, its harness column tuple and the comparison itself. The harness CSV
loader is shared too (load_harness_csv_rows, issue #181).

What lives here (issue #142; previously copy-pasted into each compare.py):

* the ratified 45-point grid (PROCESSES x TEMPERATURES x SUPPLIES) and its key
  helpers expected_keys / make_key / key_str;
* InputError (the "inputs cannot be compared at all" exit-2 condition);
* read_envelope / index_envelope / check_grid -- the envelope gate the bench
  runners (sim/*/klt/run.sh) apply via `compare.py validate` before an envelope
  may enter records/;
* index_pinned_envelope / literal_verdict -- the pinned-bound gate for
  input common-mode and output swing;
* finite / sha256_file;
* the CLI scaffold above them (issue #146): tol / load_envelope / summary_tail /
  run_cli -- the validate subcommand, --json-out, --provenance KEY=VALUE, the
  InputError -> stderr -> exit 2 path, the inputs sha256 stanza and the
  exit-0-iff-agree rule;
* the compare-report builders (issue #385): metric_entry / tool_summary /
  tool_summary_lines -- the per-metric comparison entry with its
  out-of-tolerance message, the row.tool stanza and the text-summary tool
  lines, previously copy-pasted across the benches (open-loop-ac's
  bias-corrected entry variant stays per bench);
* check_identity (issue #735): the admission gate of the batch record writers
  (input-cmr's klt/record.py, input-noise's klt/evidence.py and slew-rate's
  slew_post.py write-record), previously one copy per writer. A writer passes
  its own exception class and its BENCH_REL; the gate refuses an envelope
  whose bench body or single DUT no longer hashes to the committed bytes, or
  whose engine is not an identified ngspice, and otherwise writes the DUT
  snapshot into the writer's out-dir and returns the identity dict and the
  snapshot path the record states.

The output-swing bench (issue #176) needs a selectable point set, a `vcm`
supply key and extra envelope- and measurement-level rules; those are the
points= / supply_key= / accept_statuses= parameters, the envelope_check and
measurement_check hooks and run_cli's common_args / validate_args /
compare_index_kw / validate_noun. Their
defaults reproduce the behaviour every other bench already relied on.

key_str is shared on purpose: every bench joins its envelope against a harness
CSV whose `point_id` column uses the same `<process>_<T>C_<VDD>V` spelling, so
the per-bench copies were byte-identical and must stay so. A bench whose harness
spelled point ids differently would need its own key_str AND its own
check_grid / index_envelope messages; none does today.

Every message string and the order in which problems are collected are kept
exactly as they were in the per-bench copies: the compare reports and the exit
status they drive are evidence (sim/ is append-only), so this refactor is
byte-neutral by construction and test_klt_envelope.py (beside this file)
pins the strings.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# ---------------------------------------------------------------- the grid
# spec/target-spec.md section 1 [DR-1]/[DR-2]: cornerMOSlv.lib's five
# sections x {-40, 27, 125} C x {1.08, 1.20, 1.32} V.
PROCESSES = ("mos_tt", "mos_ss", "mos_ff", "mos_sf", "mos_fs")
TEMPERATURES = (-40, 27, 125)
SUPPLIES = (1.08, 1.20, 1.32)
DECIMAL_SUPPLIES = tuple(Decimal(str(v)) for v in SUPPLIES)

Key = Tuple[str, int, float]

# Per-corner hook: (key, indexed values, problems) -> None. Appends any
# bench-specific problem for the corner to `problems`; runs after the declared
# measurements are indexed and before the corner is stored.
CornerCheck = Callable[[Key, Dict[str, object], List[str]], None]

# Envelope-level hook: (env, label, problems) -> None. Runs once, after the
# aggregate checks and before the corners are walked; may raise InputError
# (stop at once) or append problems (collected with the per-corner ones).
EnvelopeCheck = Callable[[dict, str, List[str]], None]

# Per-measurement hook: (key, name, measurement dict, finite value, problems)
# -> keep. Runs after the status and finiteness checks on each declared
# measurement; returning False drops the value (the hook appended why).
MeasurementCheck = Callable[[Key, str, dict, float, List[str]], bool]


def expected_keys() -> List[Key]:
    return [(p, t, v) for p in PROCESSES for t in TEMPERATURES for v in SUPPLIES]


def make_key(process: str, temp, vdd) -> Key:
    return (str(process), int(round(float(temp))), round(float(vdd), 3))


def key_str(k: Key) -> str:
    """The harness's own point_id spelling, e.g. mos_fs_125C_1.08V."""
    return f"{k[0]}_{k[1]}C_{k[2]:.2f}V"


class InputError(Exception):
    """Inputs cannot be compared at all (exit 2)."""


def finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def blocking_diagnostics(corner: dict) -> list:
    """The diagnostics that make a corner's evidence unusable: every record of
    `error` or `warning` severity, and any record that does not say `info`.

    klt emits `info` records after grading, as narration that never changes a
    status (`dc_homotopy_recovery`: the DC operating point was reached through
    a completed stepping method -- the same path the harness logs show). Every
    reader of a batch population admits a corner carrying only those and
    refuses a corner carrying THESE (issue #709)."""
    diagnostics = corner.get("diagnostics") or []
    return [d for d in diagnostics if not (isinstance(d, dict) and d.get("severity") == "info")]


def _numeric(value) -> bool:
    """True when float(value) succeeds: a number or a numeric string."""
    try:
        float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return True


def batch_job_ids(env: dict) -> List[str]:
    """A single batch job, or the set of jobs in a sharded fleet run."""
    environment = env.get("environment")
    remote = environment.get("remote") if isinstance(environment, dict) else None
    if not isinstance(remote, dict):
        return []
    ids = [remote.get("job_id")]
    fleet = remote.get("fleet")
    if isinstance(fleet, list):
        ids.extend(f.get("job_id") for f in fleet if isinstance(f, dict))
    return sorted({job for job in ids if isinstance(job, str) and job})


def _batch_jobs(env: dict, label: str) -> list[dict]:
    remote = (env.get("environment") or {}).get("remote")
    if not isinstance(remote, dict):
        raise InputError(f"{label}: missing batch job metadata")
    fleet = remote.get("fleet")
    if fleet is None:
        return [remote]
    if not isinstance(fleet, list) or not all(isinstance(job, dict) for job in fleet):
        raise InputError(f"{label}: malformed fleet")
    return [remote, *fleet]


def check_batch_ngspice(env: dict, label: str, *, require_build_banner: bool = False) -> None:
    """Reconcile the reported ngspice major with every available execution banner."""
    environment = env.get("environment") or {}
    version = str(environment.get("engine_version"))
    if environment.get("engine") != "ngspice" or not re.fullmatch(r"[0-9]+", version):
        raise InputError(f"{label}: expected an identified ngspice engine, got {environment.get('engine')!r} {version!r}")

    def check_banner(metadata, source, required=False):
        if metadata is not None and not isinstance(metadata, dict):
            raise InputError(f"{label}: {source} must be an object")
        banner = (metadata or {}).get("version_banner")
        if banner is None and not required:
            return
        majors = set(re.findall(r"\bngspice-([0-9]+)\b", banner)) if isinstance(banner, str) else set()
        if majors != {version}:
            raise InputError(f"{label}: {source} banner reports {sorted(majors)}, expected ngspice-{version}")

    check_banner(environment.get("engine_build"), "engine_build", require_build_banner)
    for job in _batch_jobs(env, label):
        worker = job.get("worker_environment")
        if worker is not None:
            if not isinstance(worker, dict):
                raise InputError(f"{label}: malformed worker environment")
            check_banner(worker.get("simulator"), f"job {job.get('job_id')} worker simulator")


def batch_init_digest_jobs(env: dict, requested: list[str], label: str) -> list[str]:
    """Check every recorded init identity and return workers with a matching file digest."""
    def matches(metadata: dict, location: str) -> bool:
        init = metadata.get("ngspice_init")
        if init is None:
            return False
        if not isinstance(init, dict) or init.get("source") not in ("runner", "request"):
            raise InputError(f"{location}: ngspice_init does not identify the requested initialization")
        lines, digest = init.get("lines"), init.get("sha256")
        candidates = [requested]
        threads = metadata.get("threads_per_worker")
        if type(threads) is int and threads > 0:
            # KLT may prepend the worker launch pin to the requested .spiceinit file.
            candidates.append([f"set num_threads={threads}", *requested])
        for candidate in candidates:
            if lines is not None and lines != candidate:
                continue
            data = ("\n".join(candidate) + "\n").encode("utf-8")
            if digest is None or digest == "sha256:" + hashlib.sha256(data).hexdigest():
                return digest is not None
        raise InputError(f"{location}: ngspice_init lines or sha256 disagree with the request")

    matches(env["environment"], label)
    reported = set()
    for job in _batch_jobs(env, label):
        worker = job.get("worker_environment")
        if worker is None:
            continue
        if not isinstance(worker, dict):
            raise InputError(f"{label}: malformed worker environment")
        job_id = job.get("job_id")
        if matches(worker, f"{label} job {job_id}"):
            if not isinstance(job_id, str) or not job_id:
                raise InputError(f"{label}: ngspice_init digest has no batch job ID")
            reported.add(job_id)
    return sorted(reported)


def _named_hashes(entries, label: str, *, osdi=False, hash_key="sha256", name_key="name") -> dict[str, str]:
    """Read a manifest by file name. Duplicate or absent evidence cannot establish identity."""
    if not isinstance(entries, list) or not entries:
        raise InputError(f"{label}: missing file hashes")
    hashes = {}
    for item in entries:
        name = item.get(name_key) if isinstance(item, dict) else None
        if osdi and not isinstance(name, str) and isinstance(item, dict) and isinstance(item.get("entry"), str):
            name = Path(item["entry"]).name
        if not isinstance(name, str) or not name:
            raise InputError(f"{label}: missing file name")
        if name in hashes:
            raise InputError(f"{label}: duplicate file {name}")
        digest = item.get(hash_key)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise InputError(f"{label}: {name} lacks a valid {hash_key}")
        hashes[name] = digest
    return hashes


def netlist_closure(env: dict, label: str) -> dict[str, str]:
    """Index the recorded netlist hashes without dropping duplicate paths."""
    entries = (env.get("environment") or {}).get("netlist_closure")
    return _named_hashes(entries, f"{label} netlist_closure", name_key="path")


def _check_same_hashes(left: dict, right: dict, label: str) -> None:
    different = sorted(name for name in left.keys() | right.keys() if left.get(name) != right.get(name))
    if different:
        raise InputError(f"{label}: file hashes differ for {', '.join(different)}")


def osdi_hashes(environment: dict, label: str) -> dict[str, str]:
    """Read either KLT preload manifest, checking agreement when both are present."""
    preloads = environment.get("osdi_preload")
    resolved = environment.get("osdi_preload_runner_resolved")
    if resolved is None:
        return _named_hashes(preloads, f"{label} OSDI preload", osdi=True)
    hashes = _named_hashes(resolved, f"{label} runner-resolved OSDI preload", osdi=True)
    if preloads is not None:
        _check_same_hashes(hashes, _named_hashes(preloads, f"{label} OSDI preload", osdi=True), f"{label} OSDI manifests")
    return hashes


def _batch_model_hashes(env: dict, label: str) -> dict[str, dict[str, str]]:
    environment = env.get("environment") or {}
    inputs = environment.get("staged_model_inputs")
    source = _named_hashes(inputs, f"{label} model sources", hash_key="source_sha256")
    staged = _named_hashes(inputs, f"{label} staged models")
    osdi = osdi_hashes(environment, label)

    # A rewritten .include gives a library different source and staged hashes.
    # The client identifies its source library and each worker attests the staged bytes.
    deck = (env.get("provenance") or {}).get("deck") or {}
    root = deck.get("name")
    if not isinstance(root, str) or root not in source or source[root] != environment.get("models_lib_sha256"):
        raise InputError(f"{label}: model deck {root!r} disagrees with the staged source identity")
    if deck.get("content_hash") != "sha256:" + source[root]:
        raise InputError(f"{label}: model deck {root!r} disagrees with its provenance hash")
    sections = _named_hashes(environment.get("corner_section_libs"), f"{label} corner section libraries")
    for name, digest in sections.items():
        if source.get(name) != digest:
            raise InputError(f"{label}: corner section library {name} disagrees with its staged source identity")

    for job in _batch_jobs(env, label):
        job_label = f"{label} job {job.get('job_id')}"
        if "runner_models_lib_sha256" in job and job["runner_models_lib_sha256"] != staged[root]:
            raise InputError(f"{job_label}: {root} disagrees with its staged hash")
        for field, expected in (("runner_model_inputs", staged), ("runner_osdi_preload", osdi),
                                ("runner_corner_section_libs", {name: staged[name] for name in sections})):
            if field in job:
                _check_same_hashes(expected, _named_hashes(job[field], field), f"{job_label} {field}")
        worker = job.get("worker_environment") or {}
        if not isinstance(worker, dict):
            raise InputError(f"{job_label}: malformed worker environment")
        if "model_inputs" in worker:
            _check_same_hashes(staged, _named_hashes(worker["model_inputs"], job_label), f"{job_label} worker models")
    return {"model sources": source, "staged models": staged, "OSDI preload": osdi}


def check_batch_model_inputs(cmrr: dict, psrr: dict) -> None:
    """Require the same model sources, staged dependencies and preloaded binaries for a join."""
    left = _batch_model_hashes(cmrr, "CMRR envelope")
    right = _batch_model_hashes(psrr, "PSRR envelope")
    for label in left:
        _check_same_hashes(left[label], right[label], f"CMRR and PSRR {label}")


# --- runner OSDI identity of ONE batch envelope (issue #428) ---
#
# A record finalized from a batch run is vouched for by the fleet runner, not
# by the submitting host: the host's own OSDI build manifest describes binaries
# the job never loaded. The evidence is each executing job's own
# `environment.remote(.fleet[]).runner_osdi_preload` -- the runner's `klt sim`
# hashed the bytes it opened (klayout-tools #5562). The functions below read it
# strictly, so sim/tools/env_identity.py can bind it into a record's sidecar.

def executing_jobs(env: dict, label: str) -> list[dict]:
    """The jobs that actually simulated a batch envelope: `environment.remote`
    for a single job, else every `remote.fleet[]` member -- NOT the fleet's
    parent, which is only a summary and cannot answer for a member (#428).

    Every job must name itself with a non-empty `job_id`; an empty or
    malformed fleet, or a job without an id, refuses.
    """
    remote = (env.get("environment") or {}).get("remote")
    if not isinstance(remote, dict):
        raise InputError(f"{label}: missing batch job metadata")
    fleet = remote.get("fleet")
    if fleet is not None and not isinstance(fleet, list):
        raise InputError(f"{label}: malformed fleet")
    jobs = [remote] if fleet is None else fleet
    if not jobs:
        raise InputError(f"{label}: no executing batch job")
    for job in jobs:
        if not isinstance(job, dict):
            raise InputError(f"{label}: malformed batch job entry")
        if not isinstance(job.get("job_id"), str) or not job["job_id"]:
            raise InputError(f"{label}: batch job without a job_id")
    return jobs


def batch_job_identity(env: dict, label: str) -> list[dict]:
    """`[{job_id, runner_klt_version, client_klt_version}]` per executing job,
    in the envelope's order; either version is None when the runner did not
    report it (provenance only -- it is not part of the identity digest)."""
    executing_jobs(env, label)
    remote = (env.get("environment") or {}).get("remote")
    jobs = [remote] if remote.get("fleet") is None else remote["fleet"]
    return [{"job_id": j["job_id"],
             "runner_klt_version": j.get("runner_klt_version"),
             "client_klt_version": j.get("client_klt_version")} for j in jobs]


def check_runner_netlist_includes(env: dict, label: str, includes: list[str]) -> None:
    """klt reports the staged deck first, then its includes in resolution order.

    Staging rewrites the top deck's include paths. Its digest can differ from
    the retained deck's, but each included netlist must match its retained bytes.
    """
    for job in executing_jobs(env, label):
        closure = job.get("runner_netlist_closure")
        source = f"{label} job {job['job_id']} runner_netlist_closure"
        if not isinstance(closure, list) or not closure:
            raise InputError(f"{source}: missing worker netlist closure")
        hashes = []
        for entry in closure:
            digest = entry.get("sha256") if isinstance(entry, dict) else None
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise InputError(f"{source}: missing or malformed worker netlist digest")
            hashes.append(digest)
        if hashes[1:] != includes:
            raise InputError(f"{source}: worker include digests {hashes[1:]} differ from retained {includes}")


def runner_osdi_digests(env: dict, label: str, required: Sequence[str]) -> Dict[str, str]:
    """`{basename: sha256}` of the OSDI binaries the runner loaded, or refuse.

    Every executing job must report `runner_osdi_preload` (a missing key, a
    null and an empty list each refuse with their own message); every entry
    must carry a well-formed sha256 and a unique name; every name in
    `required` must be present; and every job must agree -- a fleet member that
    reports different bytes for any object refuses even when the client-side
    join (`osdi_preload_runner_resolved[].sha256`) looks complete. That join,
    when present, is corroborated against the runner's own arrays: it may
    neither name an object no runner reported nor disagree with one.
    """
    required = tuple(required)
    jobs = executing_jobs(env, label)
    agreed: Optional[Dict[str, str]] = None
    first = jobs[0]["job_id"]
    for job in jobs:
        job_label = f"{label} job {job['job_id']}"
        if "runner_osdi_preload" not in job:
            raise InputError(f"{job_label}: no runner_osdi_preload -- the runner did not report the OSDI bytes it loaded")
        reported = job["runner_osdi_preload"]
        if reported is None:
            raise InputError(f"{job_label}: runner_osdi_preload is null -- the runner did not report the OSDI bytes it loaded")
        if not isinstance(reported, list) or not reported:
            raise InputError(f"{job_label}: runner_osdi_preload is empty")
        hashes = _named_hashes(reported, f"{job_label} runner_osdi_preload")
        missing = [name for name in required if name not in hashes]
        if missing:
            raise InputError(f"{job_label}: runner_osdi_preload lacks {', '.join(missing)}")
        if agreed is None:
            agreed = hashes
            continue
        for name in sorted(agreed.keys() | hashes.keys()):
            if agreed.get(name) != hashes.get(name):
                raise InputError(f"{job_label}: runner OSDI digest for {name} differs from job {first} "
                                 f"({hashes.get(name)} vs {agreed.get(name)})")
    assert agreed is not None
    environment = env.get("environment") or {}
    joined = environment.get("osdi_preload_runner_resolved")
    if joined is not None:
        for name, digest in osdi_hashes(environment, label).items():
            if name not in agreed:
                raise InputError(f"{label}: runner-resolved OSDI preload names {name}, which no executing job reported")
            if agreed[name] != digest:
                raise InputError(f"{label}: runner-resolved OSDI digest for {name} ({digest}) disagrees with the "
                                 f"executing jobs ({agreed[name]})")
    return agreed


def check_batch_staged_models(env: dict, label: str) -> Dict[str, str]:
    """Require the staged SPICE model closure of one batch envelope to be
    self-consistent -- the deck and section libraries against their staged
    sources, and every executing job's runner and worker attestation against
    the staged bytes -- and return `{basename: source_sha256}`: the bytes, as
    they were on the submitting host, that the client staged (#528)."""
    return _batch_model_hashes(env, label)["model sources"]


def check_identity(env: dict, repo: Path, envelope: Path, request: Path, body: Path, out: Path,
                   rid: str, paths: dict, label: str, *, error: type[Exception], bench_rel: str) -> tuple[dict, str]:
    """The run identity a batch record states, and the DUT snapshot staged for it.

    The one admission gate of the batch record writers (issue #735): the
    envelope's netlist_closure must name the bench body (`paths["body"]`) and
    exactly one DUT, the committed copies must still hash to what the run
    simulated (a netlist edited during the run stages nothing), and the engine
    must be an identified ngspice. Every refusal raises `error`, the calling
    writer's own exception class, naming the cause; `out` is then untouched.

    On success the DUT's committed bytes are written to `out/<DUT name>` and
    (identity, snapshot path) is returned: the identity dict is the record's
    provenance block, and the snapshot path is where the writer publishes that
    file, under `bench_rel`."""
    e = env.get("environment")
    e = e if isinstance(e, dict) else {}
    closure = [x for x in e.get("netlist_closure") or [] if isinstance(x, dict)]
    body_sha = "sha256:" + sha256_file(body)
    if "sha256:" + str(e.get("netlist_sha256")) != body_sha or [x.get("sha256") for x in closure if x.get("path") == paths["body"]] != [body_sha[7:]]:
        raise error(f"{label}: the bench body {body} ({body_sha}) is not the netlist the run simulated")
    dut = [x for x in closure if x.get("path") != paths["body"]]
    if len(dut) != 1 or not isinstance(dut[0].get("path"), str) or not dut[0]["path"]:
        raise error(f"{label}: netlist_closure does not name exactly one DUT beside the bench body ({dut})")
    source = repo / dut[0]["path"]
    source_sha = ("sha256:" + sha256_file(source)) if source.is_file() else None
    if "sha256:" + str(dut[0].get("sha256")) != source_sha:
        raise error(
            f"{label}: the committed DUT {dut[0]['path']} hashes to {source_sha}, but the run simulated "
            f"sha256:{dut[0].get('sha256')} -- the netlist changed during the run; nothing is staged"
        )
    engine, version = e.get("engine"), str(e.get("engine_version") or "")
    if engine != "ngspice" or not re.fullmatch(r"\d+", version):
        raise error(f"{label}: engine {engine!r} {e.get('engine_version')!r} is not an identified ngspice")
    (out / source.name).write_bytes(source.read_bytes())
    remote = e.get("remote") if isinstance(e.get("remote"), dict) else {}
    identity = {
        "simulator": f"ngspice-{version}",
        "job_id": remote.get("job_id"),
        "runner_klt_version": remote.get("runner_klt_version"),
        "dut_sha256": source_sha,
        "request_sha256": "sha256:" + sha256_file(request),
        "bench_body_sha256": body_sha,
        "envelope_sha256": "sha256:" + sha256_file(envelope),
    }
    return identity, f"{bench_rel}/netlist-snapshots/{rid}/{source.name}"


def exact_pvt_key(corner: dict) -> Key:
    """Require a nominal KLT corner whose ID agrees with its measured PVT coordinates."""
    supply = corner.get("supply_v") if isinstance(corner, dict) else None
    if not isinstance(supply, dict):
        raise InputError(f"corner lacks supply_v: {supply!r}")
    if set(supply) != {"vdd", "vinp"}:
        raise InputError(f"corner supply_v must contain exactly vdd and vinp, got {supply!r}")
    process, temp, vdd = corner.get("process"), corner.get("temperature_c"), supply.get("vdd")
    supplies = DECIMAL_SUPPLIES if isinstance(vdd, Decimal) else SUPPLIES
    if process not in PROCESSES or temp not in TEMPERATURES or vdd not in supplies:
        raise InputError(f"corner {(process, temp, vdd)!r} is outside the expected grid")
    if supply.get("vinp") != vdd / 2:
        raise InputError(f"corner {(process, temp, vdd)!r}: supplies {supply!r} do not put Vcm at VDD/2")
    nominal_id = f"{process}/vdd={vdd:.3f}_vinp={supply['vinp']:.3f}V/{int(temp)}C"
    if corner.get("corner_id") != nominal_id:
        raise InputError(f"corner_id {corner.get('corner_id')!r} disagrees with nominal PVT corner {nominal_id}")
    for field in ("monte_carlo", "options", "params", "variant", "supply_waveforms"):
        if corner.get(field) is not None:
            raise InputError(f"corner {nominal_id}: {field} is outside the nominal PVT grid")
    return process, int(temp), float(vdd)


def check_nominal_pvt_summary(env: dict, expected_count: int, *, info_ok: bool = False) -> None:
    """Require a nominal run with decided counts covering the full population.

    `info_ok`: klt's `info` records are narration (`blocking_diagnostics`), so
    the aggregate diagnostic count, which includes them, is not held to zero;
    a corner carrying a blocking diagnostic is refused instead."""
    if (env.get("environment") or {}).get("monte_carlo") is not None:
        raise InputError("environment.monte_carlo identifies a sampled run")
    measurements = env.get("measurements", [])
    if not isinstance(measurements, list):
        raise InputError("expected a measurements[] summary")
    for measurement in measurements:
        if isinstance(measurement, dict) and measurement.get("monte_carlo") is not None:
            raise InputError(f"measurement {measurement.get('name')!r} has monte_carlo statistics")
    corners = env.get("corners")
    if not isinstance(corners, list):
        raise InputError("no corners[] array")
    statuses = [c.get("status") for c in corners if isinstance(c, dict)]
    passed, failed = statuses.count("pass"), statuses.count("fail")
    if (len(corners) != expected_count or env.get("corner_count") != expected_count
            or passed + failed != expected_count or env.get("passed") != passed or env.get("failed") != failed
            or env.get("status") != ("fail" if failed else "pass")
            or env.get("errored") != 0 or env.get("inconclusive") != 0):
        raise InputError(f"need all {expected_count} corners decided: {passed} passed, {failed} failed in corners[]")
    diagnostics = env.get("diagnostic_counts")
    if not isinstance(diagnostics, dict):
        raise InputError("corners carry diagnostics")
    if info_ok:
        blocking = [str(c.get("corner_id")) for c in corners if isinstance(c, dict) and blocking_diagnostics(c)]
        if blocking:
            raise InputError(f"corners carry blocking diagnostics ({len(blocking)} corner(s), e.g. {blocking[0]})")
    elif diagnostics.get("corners_with_diagnostics") != 0:
        raise InputError("corners carry diagnostics")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------- envelopes
def read_envelope(path: str) -> dict:
    """Parse the envelope JSON; an unreadable file is an InputError."""
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise InputError(f"{path}: unreadable envelope ({e})")


def check_grid(keys: Iterable[Key], label: str, problems: List[str],
               points: Optional[Iterable[Key]] = None) -> None:
    """Append a problem for every expected point missing from, and every
    unexpected point present in, `keys`. Expected is the ratified grid, or the
    caller's requested point set `points` when given."""
    got = set(keys)
    want = set(expected_keys() if points is None else points)
    extra = "not a point of the ratified grid" if points is None else \
        "unexpected point (not in the requested point set)"
    for k in sorted(want - got):
        problems.append(f"{key_str(k)}: missing from {label}")
    for k in sorted(got - want):
        problems.append(f"{key_str(k)}: {extra}")


def check_coverage(env: dict, label: str) -> None:
    """Require checked coverage with no skipped limits before using the measurements."""
    cov = env.get("coverage")
    if not isinstance(cov, dict):
        raise InputError(f"{label}: no coverage block")
    if cov.get("nothing_checked") is not False:
        raise InputError(f"{label}: coverage.nothing_checked is {cov.get('nothing_checked')!r}, expected false")
    skipped = cov.get("skipped", [])
    if not isinstance(skipped, list):
        raise InputError(f"{label}: coverage.skipped must be a list")
    if skipped:
        raise InputError(f"{label}: coverage.skipped is non-empty ({len(skipped)} item(s)), e.g. {skipped[0]}")


def index_envelope(env: dict, label: str, measurements: Sequence[str], *,
                   reject_statuses: Sequence[str] = (),
                   accept_statuses: Optional[Sequence[str]] = None,
                   supply_key: str = "vinp",
                   points: Optional[Sequence[Key]] = None,
                   envelope_check: Optional[EnvelopeCheck] = None,
                   corner_check: Optional[CornerCheck] = None,
                   measurement_check: Optional[MeasurementCheck] = None) -> Dict[Key, Dict[str, object]]:
    """Validate a `klt sim` envelope and index its corners by grid key.

    Every corner must sit on the ratified grid exactly once with Vcm = VDD/2, a
    pass/fail status, and each name in `measurements` reported once with a
    finite value. `reject_statuses`: measurement statuses that make the value
    unusable regardless of its number (checked before finiteness);
    `accept_statuses`, when given, rejects every other status the same way.
    `supply_key`: the supply_v entry that carries Vcm ("vinp" or "vcm").
    `points`: the exact key set required instead of the ratified grid (see
    check_grid). Hooks: envelope_check, corner_check, measurement_check (see
    EnvelopeCheck / CornerCheck / MeasurementCheck).

    Returns {key: {name: value, name + "__status": status}}; raises InputError
    naming every problem found.
    """
    if not isinstance(env, dict):
        raise InputError(f"{label}: not a JSON object")
    if "error" in env:
        raise InputError(f"{label}: klt error envelope: {env['error']}")
    corners = env.get("corners")
    if not isinstance(corners, list):
        raise InputError(f"{label}: no corners[] array")
    if env.get("corner_count") != len(corners):
        raise InputError(f"{label}: corner_count {env.get('corner_count')} != len(corners) {len(corners)}")
    check_coverage(env, label)
    if env.get("status") not in ("pass", "fail"):
        raise InputError(f"{label}: aggregate status {env.get('status')!r} -- only a complete pass/fail run is evidence")

    problems: List[str] = []
    if envelope_check is not None:
        envelope_check(env, label, problems)
    out: Dict[Key, Dict[str, object]] = {}
    for c in corners:
        cid = c.get("corner_id")
        supply = c.get("supply_v") or {}
        if "vdd" not in supply or supply_key not in supply or c.get("process") is None:
            problems.append(f"{cid}: missing process or supply_v.vdd/{supply_key}")
            continue
        if not _numeric(supply["vdd"]):
            problems.append(f"{cid}: supply_v.vdd {supply['vdd']!r} is missing or non-numeric")
            continue
        temp = c.get("temperature_c")
        try:
            int(round(float(temp)))
        except (TypeError, ValueError, OverflowError):
            problems.append(f"{cid}: temperature_c {temp!r} is missing or non-numeric")
            continue
        k = make_key(c["process"], temp, supply["vdd"])
        if k in out:
            problems.append(f"{key_str(k)}: duplicate corner")
            continue
        if not _numeric(supply[supply_key]):
            problems.append(f"{cid}: supply_v.{supply_key} {supply[supply_key]!r} is missing or non-numeric")
            continue
        if not math.isclose(float(supply[supply_key]), float(supply["vdd"]) / 2, rel_tol=0, abs_tol=1e-9):
            problems.append(f"{key_str(k)}: {supply_key} {supply[supply_key]} != vdd/2 ({supply['vdd']}/2)")
        if c.get("status") not in ("pass", "fail"):
            problems.append(f"{key_str(k)}: corner status {c.get('status')!r}")
        vals: Dict[str, object] = {}
        by_name: Dict[object, dict] = {}
        for m in c.get("measurements") or []:
            if m.get("name") in by_name:
                problems.append(f"{key_str(k)}: measurement {m.get('name')} reported twice")
            by_name[m.get("name")] = m
        for n in measurements:
            m = by_name.get(n)
            if m is None:
                problems.append(f"{key_str(k)}: measurement {n} missing")
                continue
            status = m.get("status")
            if status in reject_statuses or (accept_statuses is not None and status not in accept_statuses):
                problems.append(f"{key_str(k)}: measurement {n} status {m.get('status')!r}")
                continue
            if not finite(m.get("value")):
                problems.append(f"{key_str(k)}: measurement {n} value {m.get('value')!r} is missing or non-finite")
                continue
            v = float(m["value"])
            if measurement_check is not None and not measurement_check(k, n, m, v, problems):
                continue
            vals[n] = v
            vals[n + "__status"] = status
        if corner_check is not None:
            corner_check(k, vals, problems)
        out[k] = vals
    check_grid(out.keys(), label, problems, points)
    if problems:
        raise InputError(f"{label}: " + "; ".join(problems))
    return out


def literal_verdict(value: float, limits: Mapping[str, float]) -> str:
    """Grade a value against its inclusive min and max without tolerance."""
    lo, hi = limits.get("min"), limits.get("max")
    return "pass" if (lo is None or value >= lo) and (hi is None or value <= hi) else "fail"


def index_pinned_envelope(
    env: dict,
    label: str,
    measurement_units: Mapping[str, str],
    *,
    points: Sequence[Key],
    integrity_limits: Mapping[str, Mapping[str, float]],
    integrity_failure: str,
    ratified_limits: Mapping[str, Mapping[str, float]] | None = None,
) -> dict[Key, dict[str, object]]:
    """Index complete pass/fail evidence with exact bounds and consistent verdicts.

    Integrity failures invalidate the evidence. A consistent ratified failure
    remains gradable.
    """
    bound_groups = (("ratified", ratified_limits or {}), ("integrity", integrity_limits))

    def check_envelope(env: dict, label: str, problems: list[str]) -> None:
        for field in ("errored", "inconclusive"):
            if env.get(field) not in (0, None):
                raise InputError(f"{label}: {field} = {env.get(field)!r}, expected 0")
        top = {m.get("name"): m for m in env.get("measurements") or [] if isinstance(m, dict)}
        for kind, bounds in bound_groups:
            for name, limits in bounds.items():
                got = (top.get(name) or {}).get("limits")
                if got != limits:
                    problems.append(f"{name}: envelope limits {got!r} != literal {kind} bound {limits!r}")

    def check_measurement(key: Key, name: str, measurement: dict, value: float,
                          problems: list[str]) -> bool:
        unit = measurement.get("unit")
        expected_unit = measurement_units[name]
        if unit != expected_unit:
            problems.append(f"{key_str(key)}: measurement {name} unit {unit!r} != {expected_unit!r}")
            return False
        status = measurement["status"]
        for _, bounds in bound_groups:
            if name in bounds and status != literal_verdict(value, bounds[name]):
                problems.append(f"{key_str(key)}: measurement {name} status {status!r} "
                                f"contradicts value {value!r} against the literal bound {bounds[name]!r}")
                return False
        if name in integrity_limits and status != "pass":
            problems.append(f"{key_str(key)}: integrity measurement {name} = {value!r} failed -- "
                            f"{integrity_failure}")
            return False
        return True

    return index_envelope(env, label, tuple(measurement_units), accept_statuses=("pass", "fail"),
                          supply_key="vcm", points=points, envelope_check=check_envelope,
                          measurement_check=check_measurement)


# ------------------------------------------------------------- harness CSV
def load_harness_csv_rows(path: str, columns: Iterable[str], label: str, *,
                          points: Optional[Sequence[Key]] = None,
                          flag_columns: Iterable[str] = ()) -> Dict[Key, Dict[str, object]]:
    """Read a harness record CSV (issue #181; previously four per-bench loaders).

    Every row is keyed by its corner/temp_c/vdd_v columns (a malformed or short
    row is a problem, not a traceback), must be unique, must carry the
    `point_id` that key_str spells for that key, and must hold every name in
    `columns` as a finite float. `flag_columns` are read as booleans (cell
    "1"). The key set must be the ratified grid, or `points` when given: for a
    `points` set other than the full grid the rows outside it are parsed and
    checked like any other but then ignored (they are not under comparison).
    `label` names the file in messages. Any problem raises InputError naming
    all of them.
    """
    try:
        with open(path, newline="") as f:
            rows = list(csv.DictReader(f))
    except (OSError, csv.Error, UnicodeDecodeError) as e:
        raise InputError(f"{path}: unreadable {label} ({e})")
    columns = tuple(columns)
    flag_columns = tuple(flag_columns)
    problems: List[str] = []
    out: Dict[Key, Dict[str, object]] = {}
    for r in rows:
        try:
            k = make_key(r["corner"], r["temp_c"], r["vdd_v"])
        except (KeyError, TypeError, ValueError, OverflowError):
            problems.append(f"unparsable row {r!r}")
            continue
        if k in out:
            problems.append(f"{key_str(k)}: duplicate row")
            continue
        if r.get("point_id") != key_str(k):
            problems.append(f"{r.get('point_id')}: point_id disagrees with its corner/temp/vdd columns")
        row: Dict[str, object] = {}
        for col in columns:
            raw = r.get(col)
            try:
                v = float(raw)
            except (TypeError, ValueError):
                v = float("nan")
            if not math.isfinite(v):
                problems.append(f"{key_str(k)}: {label} {col} {raw!r} is missing or non-finite")
                continue
            row[col] = v
        for col in flag_columns:
            row[col] = str(r.get(col)).strip() == "1"
        out[k] = row
    full = set(expected_keys())
    if points is not None and set(points) != full:
        out = {k: v for k, v in out.items() if k in set(points)}
        check_grid(out.keys(), label, problems, points)
    else:
        check_grid(out.keys(), label, problems)
    if problems:
        raise InputError(f"{path}: " + "; ".join(problems))
    return out


# ------------------------------------------------------------ CLI scaffold
def tol(table: Dict[str, Dict[str, float]], metric: str, ref: float) -> float:
    """Absolute + relative tolerance for `metric` at reference value `ref`."""
    t = table[metric]
    return t["abs"] + t["rel"] * abs(ref)


def load_envelope(path: str, index_fn: Callable[..., dict], **kw) -> Tuple[dict, dict]:
    """Read the `klt sim` envelope and index its corners with the bench's gate
    (`kw` is passed through to it)."""
    env = read_envelope(path)
    return env, index_fn(env, path, **kw)


def summary_tail(lines: List[str], rep: dict) -> List[str]:
    """Append the OUT OF TOLERANCE / VERDICT DISAGREES lines every bench's
    _text_summary ends with; returns `lines`."""
    for line in rep["out_of_tolerance"]:
        lines.append(f"  OUT OF TOLERANCE: {line}")
    for d in rep["bound_verdict_disagreements"]:
        lines.append(f"  VERDICT DISAGREES: {d}")
    return lines


# --------------------------------------------------------- compare reports
# The compare-report builders (issue #385; previously copy-pasted across the
# benches): one metrics[m] entry with its out-of-tolerance message, the
# row.tool stanza and the text-summary tool lines. As with everything else in
# this module the strings and dict key orders are byte-neutral: the
# *-compare/1 report schemas are evidence and the benches' tests pin them.
# open-loop-ac keeps its own entry variant (a method-bias-corrected `ref`
# stands in for the harness value).
def metric_entry(tolerances: Dict[str, Dict[str, float]], metric: str,
                 tool_v: float, harness_v: float,
                 out_of_tol: List[str], point: str) -> dict:
    """One metrics[m] entry of a compare report: the harness/tool values, their
    delta, the tolerance (tol()) and the within flag -- plus the
    `<point> <metric>: tool ... vs harness ...` line appended to `out_of_tol`
    when the comparison misses (the `.9g`/`.3g` message format is pinned by
    the benches' tests)."""
    t = tol(tolerances, metric, harness_v)
    delta = tool_v - harness_v
    entry = {"harness": harness_v, "tool": tool_v, "delta": delta,
             "rel_delta": delta / harness_v if harness_v else None, "tolerance": t,
             "unit": tolerances[metric]["unit"], "within": abs(delta) <= t}
    if not entry["within"]:
        out_of_tol.append(f"{point} {metric}: tool {tool_v:.9g} vs harness {harness_v:.9g} "
                          f"(delta {delta:.3g} {tolerances[metric]['unit']}, tolerance {t:.3g})")
    return entry


def tool_summary(env: dict, names: Iterable[str]) -> Dict[str, dict]:
    """The row.tool stanza of a compare report: status / limits / worst_case
    for every envelope measurement named in `names`, in the envelope's own
    order. The caller keeps the `if env is not None` guard, so a compare run
    without an envelope still carries no tool stanza at all."""
    names = tuple(names)
    out: Dict[str, dict] = {}
    for m in env.get("measurements") or []:
        if m.get("name") in names:
            out[m["name"]] = {"status": m.get("status"), "limits": m.get("limits"),
                              "worst_case": m.get("worst_case")}
    return out


def tool_summary_lines(rep: dict) -> List[str]:
    """The `    tool <name>: ...` lines a bench's _text_summary appends from its
    row.tool stanza, in stanza order (none when the stanza is empty or
    absent)."""
    lines: List[str] = []
    for n, e in (rep["row"].get("tool") or {}).items():
        wc = e.get("worst_case") or {}
        lines.append(f"    tool {n}: {e.get('status')} (worst {wc.get('corner_id')} = {wc.get('value')}, margin {wc.get('margin')})")
    return lines


def run_cli(argv: Optional[List[str]], *, description: str, compare_help: str,
            harness_args: Sequence[Tuple[str, dict]],
            index_fn: Callable[[dict, str], dict],
            run: Callable[[argparse.Namespace, dict, dict], dict],
            inputs: Sequence[Tuple[str, str, bool]],
            summary: Callable[[dict], str],
            common_args: Sequence[Tuple[str, dict]] = (),
            validate_args: Sequence[Tuple[str, dict]] = (),
            compare_index_kw: Optional[Mapping[str, object]] = None,
            validate_noun: str = "corners",
            envelope_flag: str = "--envelope",
            envelope_key: str = "envelope",
            ok_statuses: Sequence[str] = ("agree",)) -> int:
    """The compare.py command line shared by every bench.

    harness_args: (flag, add_argument kwargs) for the bench's harness files, added
        between the envelope flag and --json-out.
    index_fn(env, label): the bench's envelope gate.
    run(args, tool, env) -> report: loads the harness files named by `args` and
        compares; may raise InputError (exit 2).
    inputs: (report key, argparse dest, hash it) for each harness file (an optional
        one left unset is skipped); the
        envelope is always first and always hashed.
    summary(report) -> the stdout text.
    common_args: (flag, add_argument kwargs) added to BOTH subcommands; each
        parsed value is also passed to index_fn as a keyword argument named by
        its argparse dest.
    validate_args: (flag, add_argument kwargs) added to the `validate`
        subcommand only (required= is honoured); each parsed value is passed to
        index_fn on the validate path, named by its argparse dest. For a flag
        meaningful only to the gate (open-loop-ac's --kind): a common_args
        entry cannot carry required=True, and forwarding it to compare would
        let the compare parser accept a flag its report never uses.
    compare_index_kw: fixed keyword arguments passed to index_fn on the
        `compare` path, standing in for the validate-only flags the compare
        parser does not define (open-loop-ac always gates its primary envelope
        with kind="ac").
    validate_noun: the word after the corner count in the validate line.
    envelope_flag, envelope_key: the `compare` flag and the inputs-stanza key for
        the primary envelope, for a bench that does not spell it --envelope /
        "envelope" (open-loop-ac takes two envelopes and names its primary one
        --ac / "ac_envelope"). The `validate` positional is unchanged; only its
        metavar follows envelope_key.
    ok_statuses: the report statuses that exit 0 -- by default only "agree". A
        bench that reports a comparison it deliberately did not make (a baseline
        of another circuit, cmrr-psrr's direct decks) names that status here.
    Exit 0 iff the report's status is in `ok_statuses`, 1 otherwise, 2 on InputError.
    """
    ap = argparse.ArgumentParser(description=description)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="gate the envelope before it may enter records/")
    v.add_argument("envelope", metavar=envelope_key)
    common_dests = [v.add_argument(flag, **kw).dest for flag, kw in common_args]
    validate_dests = [v.add_argument(flag, **kw).dest for flag, kw in validate_args]
    c = sub.add_parser("compare", help=compare_help)
    env_dest = c.add_argument(envelope_flag, required=True).dest
    for flag, kw in harness_args:
        c.add_argument(flag, **kw)
    for flag, kw in common_args:
        c.add_argument(flag, **kw)
    c.add_argument("--json-out")
    c.add_argument("--provenance", action="append", default=[], metavar="KEY=VALUE")
    a = ap.parse_args(argv)
    env_path = a.envelope if a.cmd == "validate" else getattr(a, env_dest)

    try:
        if a.cmd == "validate":
            index_kw = {d: getattr(a, d) for d in common_dests + validate_dests}
            env, idx = load_envelope(env_path, index_fn, **index_kw)
            print(f"validate: {env_path}: {len(idx)} {validate_noun}, status {env.get('status')}, ok")
            return 0
        index_kw = {d: getattr(a, d) for d in common_dests}
        index_kw.update(compare_index_kw or {})
        env, tool_idx = load_envelope(env_path, index_fn, **index_kw)
        rep = run(a, tool_idx, env)
    except InputError as e:
        print(f"compare.py: {e}", file=sys.stderr)
        return 2

    stanza = {envelope_key: {"path": env_path, "sha256": sha256_file(env_path)}}
    for key, dest, hashed in inputs:
        path = getattr(a, dest)
        if path is None:  # an optional input not given
            continue
        stanza[key] = {"path": path, "sha256": sha256_file(path)} if hashed else {"path": path}
    rep["inputs"] = stanza
    rep["provenance"] = dict(kv.split("=", 1) for kv in a.provenance)
    if a.json_out:
        with open(a.json_out, "w") as f:
            json.dump(rep, f, indent=2)
            f.write("\n")
    print(summary(rep))
    return 0 if rep["status"] in ok_statuses else 1
