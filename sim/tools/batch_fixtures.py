#!/usr/bin/env python3
"""Synthetic batch-envelope fixtures for the #428 runner-identity tests.

Stdlib only, offline, no simulator: builds a `klt sim`-shaped BATCH envelope
that is self-consistent with a fake PDK install and a fake repo tree, in the
shape of the committed records (the November 24 input-offset single job and
the November 25 direct-PSRR fleet), so sim/tools/env_identity.py's
finalize_batch can be driven through its real path. Nothing here is evidence
about any circuit; only the envelope shape is reproduced.

build_envelope(pdk_root, repo_root, deck_rel, jobs=1, variant="")
    The envelope a fleet runner would write for a request whose deck is
    `deck_rel` (relative to repo_root) and whose models are the fake install's
    closure: every captured model file is staged with its own bytes, the deck
    and DUT are the repo's files, every job reports all four OSDI digests and
    attests the staged bytes. `jobs` > 1 gives the fleet shape (remote.fleet[]
    members and a parent that is only a summary).

mutate(env, variant)
    One named defect, for the negative controls; ValueError for an unknown
    name so a typo in a test cannot pass as a control.
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import env_identity as ei  # noqa: E402

PDK = "ihp-sg13g2"
DECK_DEFAULT = "sim/bench/klt/tb.body.spice"
DUT = "design/netlist/opamp_core.spice"
RUNNER_KLT = "0.10.0"
CLIENT_KLT = "0.10.1.dev3+g0123456789ab"
NGSPICE = "47"
BANNER = f"******\n** ngspice-{NGSPICE} : Circuit level simulation program (stub)\n******\n"

#: {basename: sha256} the runner is taken to have loaded -- one per required model.
OSDI = {name: ei.sha256_bytes(f"runner bytes for {name}\n".encode()) for name in ei.REQUIRED_OSDI_FILES}


def _sha(path: Path) -> str:
    return ei.sha256_bytes(path.read_bytes())


def _job(job_id: str, closure: list[dict], sections: list[dict]) -> dict:
    staged = [{"name": Path(f["path"]).name, "sha256": f["sha256"]} for f in closure]
    return {
        "job_id": job_id,
        "runner_klt_version": RUNNER_KLT,
        "client_klt_version": CLIENT_KLT,
        "runner_compatibility": "match",
        "runner_osdi_preload": [{"name": n, "sha256": d} for n, d in OSDI.items()],
        "runner_model_inputs": [dict(e) for e in staged],
        "runner_corner_section_libs": [{"name": s["name"], "sha256": s["sha256"]} for s in sections],
        "runner_models_lib_sha256": next(f["sha256"] for f in closure if f["path"].endswith("/cornerMOSlv.lib")),
        "worker_environment": {
            "simulator": {"version_banner": BANNER, "version_probe": "ok"},
            "model_inputs": [dict(e) for e in staged],
            "pdk": {"variant": PDK, "root": "/opt/pdk", "models_staged": True, "stamp_scope": "image"},
        },
    }


def build_envelope(pdk_root, repo_root, deck_rel: str = DECK_DEFAULT, jobs: int = 1) -> dict:
    install = Path(pdk_root) / PDK
    closure, unresolved = ei.resolve_closure(install, list(ei.DEFAULT_MODELS))
    if unresolved:
        raise ValueError(f"fake install has unresolved includes: {unresolved}")
    marker = (install / ".fetched-version").read_text(encoding="utf-8").strip()
    source = {Path(f["path"]).name: f["sha256"] for f in closure}
    deck_name = "cornerMOSlv.lib"
    sections = [{"name": n, "path": None, "scope": "external", "sha256": source[n]} for n in ("cornerCAP.lib", "cornerRES.lib")]
    netlist_closure = [{"path": rel, "scope": "repo", "sha256": _sha(Path(repo_root) / rel)} for rel in (deck_rel, DUT)]
    members = [_job(f"klt-sim-{i:012d}", closure, sections) for i in range(jobs)]
    remote: dict = {"runner_compatibility": "match"}
    if jobs == 1:
        remote.update(members[0])
    else:
        remote.update({"fleet": members, "job_ids": [m["job_id"] for m in members], "run": {"shards": jobs}})
    return {
        "schema_version": 3,
        "status": "pass",
        "netlist": {"path": deck_rel, "scope": "repo"},
        "provenance": {
            "klt_version": CLIENT_KLT,
            "deck": {"name": deck_name, "content_hash": "sha256:" + source[deck_name], "released": False},
            "input": {"content_hash": "sha256:" + netlist_closure[0]["sha256"], "role": "netlist"},
            "pdk": {"name": PDK, "source": "PDK_ROOT environment variable", "version": f"fetched:{marker}"},
        },
        "environment": {
            "backend": {"resolved": "batch", "source": "request", "requested": "batch"},
            "engine": "ngspice",
            "engine_version": NGSPICE,
            "engine_host": "worker",
            "engine_build": {"version_banner": BANNER},
            "models_lib_sha256": source[deck_name],
            "corner_section_libs": sections,
            "netlist_closure": netlist_closure,
            "staged_model_inputs": [
                {"name": Path(f["path"]).name, "field": "models.lib", "kind": "library",
                 "sha256": f["sha256"], "rewritten": False, "source_sha256": f["sha256"]} for f in closure
            ],
            "osdi_preload": None,
            "osdi_preload_runner_resolved": [
                {"entry": f"$PDK_ROOT/{PDK}/{ei.OSDI_DIR_REL}/{n}", "index": i, "reason": "env_var", "sha256": d}
                for i, (n, d) in enumerate(OSDI.items())
            ],
            "remote": remote,
        },
    }


def _members(env: dict) -> list[dict]:
    remote = env["environment"]["remote"]
    return remote["fleet"] if "fleet" in remote else [remote]


def mutate(env: dict, variant: str) -> None:
    """Apply one named defect to `env` in place (#428 negative controls)."""
    E = env["environment"]
    remote = E["remote"]
    members = _members(env)
    if variant == "":
        return
    if variant == "digest_null":                      # one digest is null
        members[0]["runner_osdi_preload"][0]["sha256"] = None
    elif variant == "digest_malformed":               # not a 64-hex digest
        members[0]["runner_osdi_preload"][0]["sha256"] = "sha256:abc"
    elif variant == "digest_field_missing":          # the job does not report at all
        members[0].pop("runner_osdi_preload")
    elif variant == "digest_block_null":
        members[0]["runner_osdi_preload"] = None
    elif variant == "digest_block_empty":
        members[0]["runner_osdi_preload"] = []
    elif variant == "digest_short":                   # one required model absent
        members[0]["runner_osdi_preload"] = members[0]["runner_osdi_preload"][:3]
    elif variant == "digest_duplicate":
        members[0]["runner_osdi_preload"] = members[0]["runner_osdi_preload"] + [members[0]["runner_osdi_preload"][0]]
    elif variant == "member_digest_differs":          # fleet: one member loaded other bytes
        members[-1]["runner_osdi_preload"][1]["sha256"] = "1" * 64
    elif variant == "member_field_missing":           # fleet: one member does not report
        members[-1].pop("runner_osdi_preload")
    elif variant == "member_null":
        members[-1]["runner_osdi_preload"] = None
    elif variant == "join_disagrees":                 # the client-side join tells another story
        E["osdi_preload_runner_resolved"][0]["sha256"] = "0" * 64
    elif variant == "join_null":
        E["osdi_preload_runner_resolved"][0]["sha256"] = None
    elif variant == "fleet_empty":
        remote["fleet"] = []
    elif variant == "fleet_parent_only":              # members gone: a summary cannot answer for them
        remote.pop("fleet")
        remote.pop("job_ids")
    elif variant == "job_without_id":
        members[0].pop("job_id")
    elif variant == "backend_local":                  # not a batch run at all
        E["backend"] = {"resolved": "local", "source": "request", "requested": "local"}
    elif variant == "backend_unresolved":
        E["backend"] = None
    elif variant == "engine_unknown":
        E["engine"] = None
        E["engine_version"] = None
    elif variant == "engine_banner_disagrees":
        E["engine_version"] = "46"
    elif variant == "staged_source_drift":            # the job staged other model bytes than this install has
        E["staged_model_inputs"][-1]["source_sha256"] = "2" * 64  # an include: neither the deck nor a section library
    elif variant == "staged_unattested":              # a worker attests bytes the client did not stage
        members[0]["worker_environment"]["model_inputs"][0]["sha256"] = "3" * 64
    elif variant == "runner_models_differ":           # the runner resolved other model bytes
        members[0]["runner_model_inputs"][0]["sha256"] = "4" * 64
    elif variant == "attach_mismatch":                # the job ran a different deck than this checkout has
        E["netlist_closure"][0]["sha256"] = "5" * 64
    elif variant == "dut_mismatch":                   # ... or a different DUT netlist
        E["netlist_closure"][1]["sha256"] = "6" * 64
    elif variant == "input_hash_mismatch":
        env["provenance"]["input"]["content_hash"] = "sha256:" + "7" * 64
    elif variant == "closure_not_repo":               # a deck outside the checkout cannot be bound
        E["netlist_closure"][0]["scope"] = "external"
    elif variant == "closure_digest_only":            # klt names a netlist staged from a gitignored path by digest alone (#9460)
        for member in members:
            member["runner_netlist_closure"] = [{"sha256": "b" * 64}, {"sha256": E["netlist_closure"][1]["sha256"]}]
        for entry in E["netlist_closure"]:
            entry.update(path=None, scope="external")
        E["netlist_sha256"] = E["netlist_closure"][0]["sha256"]
        env["netlist"] = {"path": None, "scope": "external"}
    elif variant == "closure_escape":
        E["netlist_closure"][0]["path"] = "../elsewhere.spice"
    elif variant == "pdk_provenance_other":
        env["provenance"]["pdk"]["version"] = "fetched:0.2.9"
    elif variant == "no_netlist_closure":
        E.pop("netlist_closure")
    else:
        raise ValueError(f"unknown batch fixture variant {variant!r}")
