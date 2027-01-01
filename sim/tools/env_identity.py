#!/usr/bin/env python3
"""Run-time PDK/model identity sidecar for finalized simulation records (#191).

Stdlib only. `capture` needs the installed PDK (it hashes the SPICE model/
include closure the run loads); `verify` and `identity_of` are pure functions
of the sidecar JSON and `sim/pdk.json` and need no PDK, simulator or network,
so offline report generation can check a committed sidecar.

Sidecar contract (`sim/<bench>/records/<record-id>.env.json`), schema
`sg13g2-opamp/env-identity/1`:

  record_id            the record this sidecar is bound to
  configured           {source, release_tag, variant}   -- what sim/pdk.json
                       ASSERTS at capture time (configuration, not evidence)
  observed             {release_marker, ngspice}        -- what the install
                       and simulator REPORTED (<PDK>/.fetched-version, ngspice -v)
  models               {roots, files: [{path, sha256}], unresolved}
                       the resolved .lib/.include closure of the SPICE model
                       files the run loads; `path` is relative to the PDK
                       install root, so host paths never define identity
  osdi                 {manifest_sha256, manifest_schema}
                       identity of the sim/tools/build-osdi.sh `.build-manifest`
                       (binds the Verilog-A inputs and compiled .osdi outputs)
                       capture (begin AND finalize) refuses unless every required
                       compiled .osdi binary still hashes to its manifest entry (#218)
  identity_sha256      sha256 over canonical JSON of {models.files, osdi}

Two installs with the same release marker but different model bytes therefore
have different `identity_sha256`. An install path alone cannot satisfy it.

Batch runs (issue #428), schema `sg13g2-opamp/env-identity/2`. A `klt sim` job on
the batch fleet is simulated by the fleet runner, not by the submitting host,
whose `.build-manifest` describes binaries the job never loaded (and which a
provisioned worker does not have). There the OSDI identity is the runner's
own report: every executing job's `environment.remote(.fleet[])
.runner_osdi_preload`, read strictly by klt_envelope.runner_osdi_digests.
The sidecar differs from schema 1 only in `osdi` and `observed.ngspice`:

  observed.ngspice     `ngspice-<major>` as the envelope reports the engine
  osdi                 {source: "runner", digests: {<name>.osdi: sha256},
                        jobs: [{job_id, runner_klt_version, client_klt_version}],
                        backend: the envelope's resolved-backend block}
  identity_sha256      sha256 over canonical JSON of {models.files,
                        osdi_runner_sha256: osdi.digests}; `jobs` and `backend`
                        are provenance and are not hashed.

`models` is still the SUBMITTING host's closure: those are the bytes the client
staged, so the #209 before/after check applies to them, and finalization also
requires the envelope's recorded source hashes (what the job staged) and
netlist-closure hashes (the deck it ran) to equal the files on disk now -- the
binding that lets an `--attach` to an older job publish a record.

CLI:
  env_identity.py capture --pdk-root R --pdk P --pin sim/pdk.json --record-id ID
                          --ngspice ngspice-46 --model cornerMOSlv.lib ... --out F
  env_identity.py verify  --sidecar F --pin sim/pdk.json [--record-id ID]
  env_identity.py compare --before F --pdk-root R --pdk P --pin sim/pdk.json
                          --ngspice ngspice-46 [--model cornerMOSlv.lib ...]
  env_identity.py capture-staged --pdk-root R --pdk P --pin sim/pdk.json
                          --record-id ID [--model cornerMOSlv.lib ...] --out F
  env_identity.py finalize-batch --before F --envelope E --pdk-root R --pdk P
                          --pin sim/pdk.json --record-id ID --repo-root ROOT
                          [--retained SHA256=PATH ...] --out F
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA = "sg13g2-opamp/env-identity/1"
SCHEMA_RUNNER = "sg13g2-opamp/env-identity/2"
SIDECAR_SUFFIX = ".env.json"
MODELS_SUBDIR = "libs.tech/ngspice/models"
OSDI_MANIFEST_REL = "libs.tech/ngspice/osdi/.build-manifest"
OSDI_DIR_REL = "libs.tech/ngspice/osdi"
# Contract shared with sim/tools/build-osdi.sh (MODELS=(...) names and
# MANIFEST_SCHEMA); test_env_identity.py asserts the two agree (#218).
OSDI_MANIFEST_SCHEMA = "1"
REQUIRED_OSDI_MODELS = ("psp103", "psp103_nqs", "r3_cmc", "mosvar")
# The same four models as the runner names them: the OSDI file basenames.
REQUIRED_OSDI_FILES = tuple(f"{m}.osdi" for m in REQUIRED_OSDI_MODELS)
OSDI_SOURCE_RUNNER = "runner"
DEFAULT_MODELS = ("cornerMOSlv.lib", "cornerCAP.lib", "cornerRES.lib")
_DIRECTIVE_RE = re.compile(r'^\s*\.(lib|include|inc)\s+(?:"([^"]+)"|\'([^\']+)\'|(\S+))(\s+\S+)?', re.IGNORECASE)
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_NGSPICE_RE = re.compile(r"^ngspice-(\d+)(?:$|[.+_-])")


class IdentityError(Exception):
    pass


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def identity_of(models_files: list, osdi: dict) -> str:
    """The identity digest: model closure bytes + the OSDI identity. No paths outside the PDK root.

    Schema 1 binds the build manifest's digest (`osdi_manifest_sha256`); a
    runner-identity sidecar binds the canonical {basename: sha256} map the
    fleet runner reported (`osdi_runner_sha256`). The two keys differ, so a
    manifest identity can never be confused with a runner one, and the schema 1
    payload -- hence every committed sidecar's digest -- is unchanged.

    A malformed `osdi` block (a digest map that is no map) is folded onto the
    manifest payload, never raised on: `verify` reports the block itself."""
    payload = {
        "models": [[f["path"], f["sha256"]] for f in sorted(models_files, key=lambda f: f["path"])],
    }
    digests = osdi.get("digests") if isinstance(osdi, dict) else None
    if isinstance(digests, dict) and osdi.get("source") == OSDI_SOURCE_RUNNER:
        payload["osdi_runner_sha256"] = {name: digests[name] for name in sorted(digests)}
    else:
        payload["osdi_manifest_sha256"] = osdi.get("manifest_sha256") if isinstance(osdi, dict) else None
    return sha256_bytes(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def resolve_closure(install: Path, roots: list[str]) -> tuple[list[dict], list[str]]:
    """Follow .lib/.include directives from `roots` (names under the models dir)."""
    files: dict[str, str] = {}
    unresolved: list[str] = []
    install = install.resolve()
    queue = [(install / MODELS_SUBDIR / r) for r in roots]
    seen: set[Path] = set()
    while queue:
        path = queue.pop()
        try:
            path = path.resolve()
        except OSError:
            continue
        if path in seen:
            continue
        seen.add(path)
        try:
            rel = path.relative_to(install).as_posix()
        except ValueError:
            unresolved.append(f"outside-install:{path.name}")
            continue
        if not path.is_file():
            unresolved.append(rel)
            continue
        data = path.read_bytes()
        files[rel] = sha256_bytes(data)
        for line in data.decode("utf-8", errors="replace").splitlines():
            m = _DIRECTIVE_RE.match(line)
            if not m:
                continue
            quoted = bool(m.group(2) or m.group(3))
            if m.group(1).lower() == "lib" and not quoted and not m.group(5):
                continue  # `.lib <section>` opens a section definition, it names no file
            target = m.group(2) or m.group(3) or m.group(4)
            if re.search(r"[$@{]", target):
                continue  # parameter expression, not a file
            cand = Path(target)
            queue.append(cand if cand.is_absolute() else path.parent / cand)
    return [{"path": p, "sha256": files[p]} for p in sorted(files)], sorted(set(unresolved))


# Everything a sidecar's comparison key covers (#209): two captures of one
# run must agree on all of this for the record to finalize. `record_id` is
# deliberately excluded -- begin and finalize capture the same record.
def _cfg(sidecar: dict, key: str):
    value = sidecar.get("configured")
    return value.get(key) if isinstance(value, dict) else None


def _obs(sidecar: dict, key: str):
    value = sidecar.get("observed")
    return value.get(key) if isinstance(value, dict) else None


def _closure(sidecar: dict) -> dict:
    models = sidecar.get("models")
    files = models.get("files") if isinstance(models, dict) else None
    if not isinstance(files, list):
        return {}
    return {f.get("path"): f.get("sha256") for f in files if isinstance(f, dict)}


def _models(sidecar: dict) -> dict:
    value = sidecar.get("models")
    return value if isinstance(value, dict) else {}


def _osdi(sidecar: dict, key: str):
    value = sidecar.get("osdi")
    return value.get(key) if isinstance(value, dict) else None


def _closure_errors(before: dict, after: dict) -> list[str]:
    """Closure drift between two captures: files removed, added, or re-hashed,
    and a changed `unresolved` list (#209). Shared by the local-run compare and
    the batch-run compare_staged, which both re-resolve the same roots."""
    errs: list[str] = []
    was_files, now_files = _closure(before), _closure(after)
    for path in sorted(set(was_files) - set(now_files)):
        errs.append(f"model file removed from the closure during the run: {path}")
    for path in sorted(set(now_files) - set(was_files)):
        errs.append(f"model file added to the closure during the run: {path}")
    for path in sorted(set(was_files) & set(now_files)):
        if was_files[path] != now_files[path]:
            errs.append(f"model file {path} changed during the run (sha256 {was_files[path]} -> {now_files[path]})")
    was, now = _models(before).get("unresolved"), _models(after).get("unresolved")
    if was != now:
        errs.append(f"model closure unresolved includes changed during the run ({was!r} -> {now!r})")
    return errs


def compare(before: dict, after: dict) -> list[str]:
    """Drift errors between the begin and finalize captures of one run (#209).

    Pure: both arguments are sidecar dicts as `capture` returns them. Every
    comparison-key field but `record_id` must be equal -- `configured`,
    `observed`, `models.files`, `models.unresolved`, `osdi` and
    `identity_sha256`. Model paths are install-relative, so moving the PDK
    root (same bytes) is not drift; changed bytes, a changed closure, a
    changed OSDI build, release marker, simulator or configured environment
    each are. Empty list means the run finished under the identity it
    started with.
    """
    if not isinstance(before, dict) or not isinstance(after, dict):
        return ["sidecar is not a JSON object"]
    errs: list[str] = []
    for key in ("source", "release_tag", "variant"):
        was, now = _cfg(before, key), _cfg(after, key)
        if was != now:
            errs.append(f"configured {key} changed during the run ({was!r} -> {now!r})")
    was, now = _obs(before, "release_marker"), _obs(after, "release_marker")
    if was != now:
        errs.append(f"observed release marker changed during the run ({was!r} -> {now!r})")
    was, now = _obs(before, "ngspice"), _obs(after, "ngspice")
    if was != now:
        errs.append(f"observed ngspice changed during the run ({was!r} -> {now!r})")
    errs.extend(_closure_errors(before, after))

    for key, label in (("manifest_sha256", "OSDI build-manifest sha256"), ("manifest_schema", "OSDI manifest schema")):
        was, now = _osdi(before, key), _osdi(after, key)
        if was != now:
            errs.append(f"{label} changed during the run ({was!r} -> {now!r})")

    was, now = before.get("identity_sha256"), after.get("identity_sha256")
    if was != now:
        errs.append(f"model/OSDI identity changed during the run (identity_sha256 {was} -> {now})")
    return errs


def validate_osdi_outputs(osdi_dir: Path, raw: bytes) -> None:
    """Refuse unless every required compiled OSDI binary matches the manifest (#218).

    `raw` is the bytes of `.build-manifest`. The manifest is accepted as an
    identity only after its `output.<model>.osdi=<sha256>` claims are shown
    to hold against the live binaries under `osdi_dir`. Raises IdentityError
    naming the affected model (all problems are reported together).
    """
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    schema = None
    outputs: dict[str, list[str]] = {}
    for line in lines:
        key, sep, value = line.partition("=")
        if not sep:
            continue
        if key == "schema":
            schema = value if schema is None else schema
        elif key.startswith("output.") and key.endswith(".osdi"):
            outputs.setdefault(key[len("output."):-len(".osdi")], []).append(value)
    if schema != OSDI_MANIFEST_SCHEMA:
        raise IdentityError(
            f"OSDI build manifest has unsupported schema {schema!r} (supported: {OSDI_MANIFEST_SCHEMA!r}); "
            "run sim/tools/build-osdi.sh to rebuild")
    root = osdi_dir.resolve()
    errs: list[str] = []
    for model in REQUIRED_OSDI_MODELS:
        claims = outputs.get(model)
        if not claims:
            errs.append(f"{model}: no output.{model}.osdi entry in the OSDI build manifest")
            continue
        if len(claims) != 1 or not _SHA_RE.match(claims[0]):
            errs.append(f"{model}: malformed output.{model}.osdi entry in the OSDI build manifest (need exactly one sha256)")
            continue
        path = osdi_dir / f"{model}.osdi"
        try:
            resolved = path.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            errs.append(f"{model}: {model}.osdi resolves outside the PDK OSDI directory")
            continue
        if not resolved.is_file():
            errs.append(f"{model}: OSDI binary {model}.osdi is missing from {OSDI_DIR_REL}")
            continue
        try:
            live = sha256_bytes(resolved.read_bytes())
        except OSError as exc:
            errs.append(f"{model}: OSDI binary {model}.osdi is unreadable ({exc.strerror or exc})")
            continue
        if live != claims[0]:
            errs.append(f"{model}: OSDI binary {model}.osdi does not match the build manifest (manifest {claims[0]}, live {live})")
    if errs:
        raise IdentityError(
            "live OSDI binaries do not satisfy the build manifest -- run sim/tools/build-osdi.sh to rebuild:\n  "
            + "\n  ".join(errs))


def capture(pdk_root: Path, pdk: str, pin: dict, record_id: str, ngspice: str, models=DEFAULT_MODELS) -> dict:
    install = Path(pdk_root) / pdk
    if not install.is_dir():
        raise IdentityError(f"no PDK install at {install}")
    files, unresolved = resolve_closure(install, list(models))
    manifest = install / OSDI_MANIFEST_REL
    osdi: dict = {"manifest_sha256": None, "manifest_schema": None}
    if manifest.is_file():
        raw = manifest.read_bytes()
        validate_osdi_outputs(install / OSDI_DIR_REL, raw)
        osdi["manifest_sha256"] = sha256_bytes(raw)
        m = re.search(rb"^schema=(\S+)$", raw, re.MULTILINE)
        osdi["manifest_schema"] = m.group(1).decode() if m else None
    marker_file = install / ".fetched-version"
    marker = marker_file.read_text(encoding="utf-8").strip() if marker_file.is_file() else None
    return {
        "schema": SCHEMA,
        "record_id": record_id,
        "configured": {k: pin.get(k) for k in ("source", "release_tag", "variant")},
        "observed": {"release_marker": marker, "ngspice": ngspice},
        "models": {"roots": sorted(models), "files": files, "unresolved": unresolved},
        "osdi": osdi,
        "identity_sha256": identity_of(files, osdi),
    }


def _release_of(tag) -> str | None:
    return tag[1:] if isinstance(tag, str) and tag.startswith("v") else tag if isinstance(tag, str) else None


def check_ngspice_version(observed, pin: dict | None, ngspice: str | None = None) -> str | None:
    """Return why `observed` violates the configured simulator policy in `pin`
    (`sim/pdk.json`), or None when acceptable.

    When `osdi_toolchain.ngspice_min_major` is configured as an integer, require
    an `ngspice-<major>` simulator with `<major> >= ngspice_min_major`; when the
    floor is absent, fall back to exact equality against `ngspice` (or
    `osdi_toolchain.ngspice_actually_used`).
    """
    toolchain = (pin.get("osdi_toolchain") if isinstance(pin, dict) else None) or {}
    floor = toolchain.get("ngspice_min_major")
    if isinstance(floor, int) and not isinstance(floor, bool):
        # Fleet policy: a floor on the ngspice major, not an exact pin.
        m = _NGSPICE_RE.match(observed) if isinstance(observed, str) else None
        if not m or int(m.group(1)) < floor:
            return f"incompatible: observed simulator {observed!r}, floor ngspice-{floor}"
        return None
    want_ngspice = ngspice or toolchain.get("ngspice_actually_used")
    if want_ngspice and observed != want_ngspice:
        return f"incompatible: observed simulator {observed!r}, expected {want_ngspice!r}"
    return None


def _files_of(models: dict) -> list | None:
    """`models.files` when it is a well-formed non-empty [{path, sha256}] list, else None."""
    files = models.get("files") if isinstance(models, dict) else None
    well_formed = isinstance(files, list) and files and all(
        isinstance(f, dict) and isinstance(f.get("path"), str) and isinstance(f.get("sha256"), str) and _SHA_RE.match(f["sha256"])
        for f in files
    )
    return files if well_formed else None


def _closure_shape_errors(files: list, models: dict) -> list[str]:
    errs: list[str] = []
    if any(f["path"].startswith("/") or ".." in Path(f["path"]).parts for f in files):
        errs.append("sidecar model paths must be relative to the PDK install root (host paths cannot define identity)")
    if models.get("unresolved"):
        errs.append(f"model closure has unresolved includes: {models['unresolved']}")
    return errs


def _pin_errors(cfg: dict, obs: dict, pin: dict, ngspice: str | None) -> list[str]:
    """Compatibility with the CURRENT configured baseline: source, release tag,
    observed release marker and the simulator policy of `sim/pdk.json`."""
    errs = _configured_release_errors(cfg, obs, pin)
    ngspice_err = check_ngspice_version(obs.get("ngspice"), pin, ngspice)
    if ngspice_err:
        errs.append(ngspice_err)
    return errs


def _configured_release_errors(cfg: dict, obs: dict, pin: dict) -> list[str]:
    """The configured `source`/`release_tag` and the observed release marker
    against `sim/pdk.json` -- what a begin capture can already be held to."""
    errs: list[str] = []
    for key in ("source", "release_tag"):
        if cfg.get(key) != pin.get(key):
            errs.append(f"incompatible: record was run against configured {key} {cfg.get(key)!r}, sim/pdk.json now says {pin.get(key)!r}")
    marker = obs.get("release_marker")
    if not marker:
        errs.append("sidecar carries no observed release marker (install .fetched-version)")
    elif marker != _release_of(pin.get("release_tag")):
        errs.append(f"incompatible: observed install release {marker!r} is not the configured release {pin.get('release_tag')!r}")
    return errs


def _verify_manifest(sidecar: dict, osdi: dict, files: list) -> list[str]:
    """Schema 1: the build-manifest identity of a run simulated on this host.

    Exactly one OSDI identity, the build manifest's: its digest, no runner
    identity beside it (the mirror of schema 2's rule, issue #720), and the
    identity digest computed over it. Only this schema's own rules; the checks
    every sidecar shares are `verify`'s."""
    errs: list[str] = []
    if not (isinstance(osdi.get("manifest_sha256"), str) and _SHA_RE.match(osdi["manifest_sha256"])):
        errs.append("sidecar carries no OSDI build-manifest identity (osdi.manifest_sha256)")
    if osdi.get("source") == OSDI_SOURCE_RUNNER or osdi.get("digests") is not None:
        errs.append("sidecar carries a runner OSDI identity beside the build-manifest identity (osdi.source and osdi.digests must be absent)")
    if not isinstance(sidecar.get("identity_sha256"), str) or sidecar["identity_sha256"] != identity_of(files, osdi):
        errs.append("identity_sha256 does not match the recorded model closure and OSDI manifest (tampered or corrupt)")
    return errs


def _verify_runner(sidecar: dict, osdi: dict, files: list) -> list[str]:
    """Schema 2 (issue #428): the runner-reported OSDI identity of a batch run.

    Exactly one OSDI identity, the runner's: a non-empty `{name: sha256}` map
    holding every required model, no build-manifest digest beside it, at least
    one executing job, and an `identity_sha256` over the closure and that map.
    Only this schema's own rules; the checks every sidecar shares are `verify`'s."""
    errs: list[str] = []
    digests = osdi.get("digests")
    if osdi.get("source") != OSDI_SOURCE_RUNNER or not isinstance(digests, dict) or not digests:
        errs.append("sidecar carries no runner OSDI identity (osdi.source 'runner' with a non-empty osdi.digests map)")
        digests = None
    else:
        if osdi.get("manifest_sha256") is not None:
            errs.append("sidecar carries a build-manifest identity beside the runner OSDI identity (osdi.manifest_sha256 must be absent)")
        for name, digest in sorted(digests.items(), key=lambda kv: str(kv[0])):
            if not isinstance(name, str) or not name or not isinstance(digest, str) or not _SHA_RE.match(digest):
                errs.append(f"osdi.digests entry {name!r} is not a {{name, sha256}} pair")
        missing = [name for name in REQUIRED_OSDI_FILES if name not in digests]
        if missing:
            errs.append(f"runner OSDI identity lacks {', '.join(missing)}")
    jobs = osdi.get("jobs")
    if not isinstance(jobs, list) or not jobs or not all(
        isinstance(j, dict) and isinstance(j.get("job_id"), str) and j["job_id"] for j in jobs
    ):
        errs.append("osdi.jobs must be a non-empty list of executing jobs, each with a job_id")
    expected = identity_of(files, osdi) if digests is not None else None
    if not isinstance(sidecar.get("identity_sha256"), str) or expected is None or sidecar["identity_sha256"] != expected:
        errs.append("identity_sha256 does not match the recorded model closure and runner OSDI digests (tampered or corrupt)")
    return errs


def verify(sidecar, pin: dict, record_id: str | None = None, ngspice: str | None = None) -> list[str]:
    """Explicit provenance errors for a sidecar; empty list means verified and compatible.

    Both schemas follow this one path for the checks every sidecar is held to:
    a well-formed `models.files` list (a malformed one is reported alone, before
    anything else is looked at), a closure whose paths are PDK-relative and whose
    includes all resolved, the binding to `record_id`, and compatibility with
    the CURRENT configured baseline in `sim/pdk.json` -- source, release tag,
    observed release marker and the simulator policy, applied alike to a local
    record and to the simulator the envelope reported for a batch runner.
    Between the closure and the binding the schema's own helper adds its OSDI
    identity rules and its identity digest check: schema 1 (build-manifest
    identity) through `_verify_manifest`, schema 2 (runner OSDI identity,
    issue #428) through `_verify_runner`. A sidecar of any other schema is
    refused. Every sidecar committed before issue #428 is schema 1 and verifies
    exactly as it did."""
    if not isinstance(sidecar, dict):
        return ["sidecar is not a JSON object"]
    schema = sidecar.get("schema")
    if schema not in (SCHEMA, SCHEMA_RUNNER):
        return [f"sidecar schema is {schema!r}, expected {SCHEMA!r} or {SCHEMA_RUNNER!r}"]
    cfg, obs = sidecar.get("configured"), sidecar.get("observed")
    models, osdi = sidecar.get("models"), sidecar.get("osdi")
    if not isinstance(cfg, dict) or not isinstance(obs, dict) or not isinstance(models, dict) or not isinstance(osdi, dict):
        return ["sidecar is malformed: configured/observed/models/osdi must all be objects"]
    files = _files_of(models)
    if files is None:
        return ["sidecar is malformed: models.files must be a non-empty list of {path, sha256}"]
    check = _verify_runner if schema == SCHEMA_RUNNER else _verify_manifest
    errs = _closure_shape_errors(files, models)
    errs.extend(check(sidecar, osdi, files))
    if record_id is not None and sidecar.get("record_id") != record_id:
        errs.append(f"sidecar is bound to record {sidecar.get('record_id')!r}, not {record_id!r}")
    errs.extend(_pin_errors(cfg, obs, pin, ngspice))
    return errs


# ---------------------------------------------------------- batch runs (#428)
def _envelope_module():
    """sim/tools/klt_envelope.py, imported lazily: only the batch lifecycle
    needs it, so a local-run tree that copies env_identity.py alone still works."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import klt_envelope  # noqa: E402
    return klt_envelope


def capture_staged(pdk_root: Path, pdk: str, pin: dict, record_id: str, models=DEFAULT_MODELS) -> dict:
    """The begin capture of a BATCH run: the submitting host's SPICE model
    closure -- the bytes `klt sim` stages for the fleet runner -- with the
    configured pin and the observed release marker. Needs no `.build-manifest`
    and no simulator: neither ran on this host. The runner's OSDI digests and
    its ngspice arrive with the envelope (finalize_batch)."""
    install = Path(pdk_root) / pdk
    if not install.is_dir():
        raise IdentityError(f"no PDK install at {install}")
    files, unresolved = resolve_closure(install, list(models))
    if unresolved:
        raise IdentityError(f"model closure has unresolved includes: {unresolved}")
    marker_file = install / ".fetched-version"
    marker = marker_file.read_text(encoding="utf-8").strip() if marker_file.is_file() else None
    errs = _configured_release_errors({k: pin.get(k) for k in ("source", "release_tag", "variant")}, {"release_marker": marker}, pin)
    if errs:
        raise IdentityError("; ".join(errs))
    return {
        "schema": SCHEMA_RUNNER,
        "stage": "begin",
        "record_id": record_id,
        "configured": {k: pin.get(k) for k in ("source", "release_tag", "variant")},
        "observed": {"release_marker": marker},
        "models": {"roots": sorted(models), "files": files, "unresolved": unresolved},
    }


def compare_staged(before: dict, after: dict) -> list[str]:
    """Drift between the begin capture of a batch run and a fresh capture of
    the submitting host: the configured pin, the release marker and the model
    closure. The OSDI identity is not compared here -- only the envelope
    carries it."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return ["begin capture is not a JSON object"]
    errs: list[str] = []
    for key in ("source", "release_tag", "variant"):
        was, now = _cfg(before, key), _cfg(after, key)
        if was != now:
            errs.append(f"configured {key} changed during the run ({was!r} -> {now!r})")
    was, now = _obs(before, "release_marker"), _obs(after, "release_marker")
    if was != now:
        errs.append(f"observed release marker changed during the run ({was!r} -> {now!r})")
    errs.extend(_closure_errors(before, after))
    return errs


def _file_sha256(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def finalize_batch(before: dict, env: dict, pdk_root: Path, pdk: str, pin: dict, repo_root: Path, record_id: str,
                   retained: dict[str, Path] | None = None) -> dict:
    """Build the schema-2 sidecar of a finished BATCH run, or refuse (issue #428).

    `before` is the begin capture (capture_staged) taken before the job was
    submitted or re-attached; `env` is the `klt sim` envelope it produced.
    Everything is checked before anything is returned, so a refusal publishes
    nothing. In order: the envelope must say it ran on the batch backend with
    an identified ngspice; every executing job must report a complete, agreeing
    `runner_osdi_preload` (klt_envelope.runner_osdi_digests: a missing, null,
    empty, malformed, short or disagreeing block refuses); the staged model
    closure must be self-consistent (runner and worker attestations against
    the staged bytes); a fresh capture of the submitting host must equal the
    begin capture; every captured model file must have been staged from these
    very bytes, per the envelope's recorded source hashes; and the deck the
    job ran -- its recorded netlist closure -- must be the repo's files as
    they are now. The last two binds are what let an `--attach` to an older
    job publish a record: two reads of today's files alone would say nothing
    about what that job used.

    `retained` ({sha256: path}) names the files that stand in for the
    checkout's when klt reports a closure entry by digest alone -- a netlist
    staged from a gitignored path is scope "external" with no path
    (klayout-tools#9460). Such an entry binds to the retained file of its
    digest and refuses without one. When retained files are supplied, every
    worker must also attest the digests of the includes under its staged deck.
    """
    E = _envelope_module()
    label = "envelope"
    retained = dict(retained or {})
    if not isinstance(before, dict) or before.get("schema") != SCHEMA_RUNNER or before.get("stage") != "begin":
        raise IdentityError("batch finalization needs a schema-2 begin capture (env_identity.py capture-staged)")
    if before.get("record_id") != record_id:
        raise IdentityError(f"begin capture is bound to record {before.get('record_id')!r}, not {record_id!r}")
    if not isinstance(env, dict):
        raise IdentityError("envelope is not a JSON object")
    environment = env.get("environment")
    if not isinstance(environment, dict):
        raise IdentityError("envelope has no environment block")
    backend = environment.get("backend")
    if not isinstance(backend, dict) or backend.get("resolved") != "batch":
        raise IdentityError(f"envelope backend is {backend!r}, not a resolved batch run -- runner OSDI identity applies to a batch run only")
    try:
        E.check_batch_ngspice(env, label)
        digests = E.runner_osdi_digests(env, label, REQUIRED_OSDI_FILES)
        jobs = E.batch_job_identity(env, label)
        sources = E.check_batch_staged_models(env, label)
    except E.InputError as exc:
        raise IdentityError(str(exc)) from exc
    roots = tuple(_models(before).get("roots") or DEFAULT_MODELS)
    after = capture_staged(pdk_root, pdk, pin, record_id, roots)
    errs = compare_staged(before, after)
    for f in after["models"]["files"]:
        name = Path(f["path"]).name
        staged = sources.get(name)
        if staged is None:
            errs.append(f"model file {f['path']} was not staged for the batch job")
        elif staged != f["sha256"]:
            errs.append(f"model file {f['path']} was staged from different bytes than the captured closure "
                        f"(staged source sha256 {staged}, captured {f['sha256']})")
    netlist = env.get("netlist")
    provenance = env.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    recorded = environment.get("netlist_closure")
    if not isinstance(netlist, dict) or not isinstance(recorded, list) or not recorded:
        raise IdentityError("envelope records neither a netlist nor a netlist closure")
    deck = netlist.get("path")
    recorded_input = provenance.get("input") if isinstance(provenance.get("input"), dict) else {}
    # A deck klt could only name by digest (scope "external") is the closure
    # entry carrying the envelope's netlist digest.
    digest_only = deck is None and netlist.get("scope") == "external"
    deck_sha = environment.get("netlist_sha256") or str(recorded_input.get("content_hash") or "").removeprefix("sha256:")
    if not digest_only and (not isinstance(deck, str) or not deck):
        raise IdentityError(f"envelope netlist path is {deck!r}")
    deck_hash = None
    include_hashes = []
    for entry in recorded:
        if not isinstance(entry, dict):
            raise IdentityError(f"netlist_closure entry is {entry!r}")
        if entry.get("path") is None and entry.get("scope") == "external":
            kept = retained.get(entry.get("sha256"))
            if kept is None:
                raise IdentityError(f"netlist_closure entry sha256 {entry.get('sha256')!r} names no path and no retained file carries it")
            rel = str(kept)
            try:
                live = _file_sha256(Path(kept))
            except OSError as exc:
                errs.append(f"retained netlist_closure {rel}: not readable ({exc.strerror or exc})")
                continue
            if entry.get("sha256") != live:
                errs.append(f"retained netlist_closure {rel}: the job ran sha256 {entry.get('sha256')}, the retained file hashes {live}")
        else:
            if entry.get("scope") != "repo":
                scope = entry.get("scope")
                raise IdentityError(f"netlist_closure entry of unsupported scope {scope!r} (only repo files can be bound to this checkout)")
            rel = entry.get("path")
            if not isinstance(rel, str) or not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
                raise IdentityError(f"netlist_closure entry has an unusable path {rel!r}")
            try:
                live = _file_sha256(Path(repo_root) / rel)
            except OSError as exc:
                errs.append(f"netlist_closure {rel}: not readable in this checkout ({exc.strerror or exc})")
                continue
            if entry.get("sha256") != live:
                errs.append(f"netlist_closure {rel}: the job ran sha256 {entry.get('sha256')}, this checkout's file hashes {live}")
        if rel == deck or (digest_only and entry.get("sha256") == deck_sha):
            deck_hash = live
        else:
            include_hashes.append(live)
    if deck_hash is None:
        named = f"netlist sha256 {deck_sha}" if digest_only else f"netlist.path {deck}"
        errs.append(f"{named} is not in the envelope's netlist closure")
    if deck_hash is not None and recorded_input.get("content_hash") != "sha256:" + deck_hash:
        errs.append(f"the deck the job ran (provenance.input.content_hash {recorded_input.get('content_hash')!r}) "
                    f"is not this checkout's {deck} (sha256:{deck_hash})")
    pdk_provenance = provenance.get("pdk") if isinstance(provenance.get("pdk"), dict) else {}
    if pdk_provenance.get("name") != pdk or pdk_provenance.get("version") != f"fetched:{after['observed']['release_marker']}":
        errs.append(f"the submitting install the job recorded ({pdk_provenance.get('name')!r} {pdk_provenance.get('version')!r}) "
                    f"is not {pdk!r} fetched:{after['observed']['release_marker']}")
    if errs:
        raise IdentityError("the batch envelope does not match the inputs on this host -- refusing to finalize:\n  " + "\n  ".join(errs))
    if retained:
        if retained.keys() - {deck_hash, *include_hashes}:
            raise IdentityError("retained netlist missing from the envelope's netlist closure")
        try:
            E.check_runner_netlist_includes(env, label, include_hashes)
        except E.InputError as exc:
            raise IdentityError(str(exc)) from exc
    osdi = {"source": OSDI_SOURCE_RUNNER, "digests": digests, "jobs": jobs, "backend": backend}
    side = {
        "schema": SCHEMA_RUNNER,
        "record_id": record_id,
        "configured": after["configured"],
        "observed": {"release_marker": after["observed"]["release_marker"],
                     "ngspice": f"ngspice-{environment['engine_version']}"},
        "models": after["models"],
        "osdi": osdi,
        "identity_sha256": identity_of(after["models"]["files"], osdi),
    }
    errs = verify(side, pin, record_id)
    if errs:
        raise IdentityError("the batch sidecar does not verify against sim/pdk.json:\n  " + "\n  ".join(errs))
    return side


def _write_new(out: Path, side: dict, what: str) -> int:
    """Write `side` to `out`, never over an existing file (records are append-only)."""
    if out.exists():
        print(f"env_identity: refusing to overwrite {out}", file=sys.stderr)
        return 1
    out.write_text(canonical_json(side), encoding="utf-8")
    identity = side.get("identity_sha256")
    suffix = f"identity {identity[:12]}" if isinstance(identity, str) else what
    print(f"env_identity: wrote {out} ({suffix})")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("capture")
    c.add_argument("--pdk-root", type=Path, required=True)
    c.add_argument("--pdk", required=True)
    c.add_argument("--pin", type=Path, required=True)
    c.add_argument("--record-id", required=True)
    c.add_argument("--ngspice", required=True)
    c.add_argument("--model", action="append", default=None)
    c.add_argument("--out", type=Path, required=True)
    v = sub.add_parser("verify")
    v.add_argument("--sidecar", type=Path, required=True)
    v.add_argument("--pin", type=Path, required=True)
    v.add_argument("--record-id")
    cmp = sub.add_parser("compare")
    cmp.add_argument("--before", type=Path, required=True)
    cmp.add_argument("--pdk-root", type=Path, required=True)
    cmp.add_argument("--pdk", required=True)
    cmp.add_argument("--pin", type=Path, required=True)
    cmp.add_argument("--record-id", default=None)
    cmp.add_argument("--ngspice", required=True)
    cmp.add_argument("--model", action="append", default=None)
    cs = sub.add_parser("capture-staged")
    cs.add_argument("--pdk-root", type=Path, required=True)
    cs.add_argument("--pdk", required=True)
    cs.add_argument("--pin", type=Path, required=True)
    cs.add_argument("--record-id", required=True)
    cs.add_argument("--model", action="append", default=None)
    cs.add_argument("--out", type=Path, required=True)
    fb = sub.add_parser("finalize-batch")
    fb.add_argument("--before", type=Path, required=True)
    fb.add_argument("--envelope", type=Path, required=True)
    fb.add_argument("--pdk-root", type=Path, required=True)
    fb.add_argument("--pdk", required=True)
    fb.add_argument("--pin", type=Path, required=True)
    fb.add_argument("--record-id", required=True)
    fb.add_argument("--repo-root", type=Path, required=True)
    fb.add_argument("--retained", action="append", default=[], metavar="SHA256=PATH",
                    help="a file standing in for a netlist-closure entry klt reports by digest alone (scope external, no path)")
    fb.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        pin = json.loads(a.pin.read_text(encoding="utf-8"))
        if a.cmd == "capture":
            side = capture(a.pdk_root, a.pdk, pin, a.record_id, a.ngspice, tuple(a.model or DEFAULT_MODELS))
            errs = verify(side, pin, a.record_id, a.ngspice)
            if errs:
                for e in errs:
                    print(f"env_identity: {e}", file=sys.stderr)
                return 1
            return _write_new(a.out, side, "schema 1")
        if a.cmd == "compare":
            before = json.loads(a.before.read_text(encoding="utf-8"))
            if not isinstance(before, dict):
                raise IdentityError(f"{a.before} is not a JSON object")
            record_id = a.record_id or before.get("record_id") or "unknown"
            # Re-resolve the SAME model roots the begin capture followed.
            roots = (before.get("models") or {}).get("roots") if isinstance(before.get("models"), dict) else None
            models = tuple(a.model or roots or DEFAULT_MODELS)
            after = capture(a.pdk_root, a.pdk, pin, record_id, a.ngspice, models)
            errs = compare(before, after)
            if errs:
                print("env_identity: run-time PDK/model identity DRIFTED since the run began -- the record is not finalizable:", file=sys.stderr)
                for e in errs:
                    print(f"env_identity:   {e}", file=sys.stderr)
                return 1
            print(f"env_identity: identity unchanged since the run began (identity {after['identity_sha256'][:12]})")
            return 0
        if a.cmd == "capture-staged":
            side = capture_staged(a.pdk_root, a.pdk, pin, a.record_id, tuple(a.model or DEFAULT_MODELS))
            return _write_new(a.out, side, f"staged closure, {len(side['models']['files'])} model files")
        if a.cmd == "finalize-batch":
            before = json.loads(a.before.read_text(encoding="utf-8"))
            env = json.loads(a.envelope.read_text(encoding="utf-8"))
            retained = {}
            for item in a.retained:
                sha, sep, path = item.partition("=")
                if not sep or not _SHA_RE.match(sha) or not path:
                    raise IdentityError(f"--retained {item!r} is not SHA256=PATH")
                retained[sha] = Path(path)
            side = finalize_batch(before, env, a.pdk_root, a.pdk, pin, a.repo_root, a.record_id, retained)
            return _write_new(a.out, side, "schema 2")
        errs = verify(json.loads(a.sidecar.read_text(encoding="utf-8")), pin, a.record_id)
    except (OSError, ValueError, IdentityError) as exc:
        print(f"env_identity: {exc}", file=sys.stderr)
        return 1
    for e in errs:
        print(f"env_identity: {e}", file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
