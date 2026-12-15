# Source me (via sim/preflight.sh, or directly from an offline test):
#   source "${SIM_DIR}/env-identity.sh"
#
# The run-time PDK/model identity lifecycle (issues #191, #209), split out of
# sim/preflight.sh -- like sim/record-paths.sh -- so it can be exercised
# offline against a fake PDK install: this file sources nothing, checks no
# PDK/OSDI/ngspice and runs no simulator. At CALL time it needs SIM_DIR,
# PDK_ROOT, PDK and NGSPICE_VERSION (all set by sim/preflight.sh), python3 on
# PATH, and sg13g2_publish_noclobber (sim/record-paths.sh) for finalize,
# which also needs a working `ngspice -v` (re-observed, issue #212).
#
# Batch runs (issue #428) use a second pair, sg13g2_env_identity_begin_batch
# / sg13g2_env_identity_finalize_batch, selected by the klt wrapper when
# KLT_RUNNER_IDENTITY=1 (tools/klt_backend.sh): the simulator is the fleet
# runner, so the OSDI identity is the runner's own report in the envelope, not
# this host's build manifest. That pair needs SIM_DIR, PDK_ROOT, PDK and
# REPO_ROOT but neither NGSPICE_VERSION nor a simulator, and the finalize half
# takes the envelope as a fourth argument. See each function's header.
#
# Contract (issue #209). A record's <id>.env.json sidecar describes the
# model/include closure, OSDI build manifest, observed release marker,
# ngspice and configured pin the run STARTED with, and it is published only
# if a fresh capture immediately before finalization still matches:
#
#   sg13g2_preflight_record_paths / klt_begin_record     (reserve the id)
#   sg13g2_env_identity_begin <id> <scratch-file>        (before 1st solver)
#   ... solvers ...
#   sg13g2_env_identity_finalize <id> <scratch-file> records/<id>.env.json
#   ... only then publish the record's finalized files (.md / .sim.json) ...
#
# At finalize the simulator version is RE-OBSERVED (`ngspice -v`, normalized
# like preflight's) rather than reusing preflight's NGSPICE_VERSION; a
# missing executable, nonzero exit, empty or unparseable output refuses
# finalization (exit 4) just like drift (issue #212).
#
# Guarantee: a PERSISTENT change to any of those inputs between the begin
# capture and the finalize recheck refuses finalization (exit 4, nothing
# published, incomplete artifacts kept). Limitation: this is a before/after
# comparison, NOT an immutable snapshot of the PDK -- a file changed and
# restored before the finalize recheck is not detected, and a record cannot
# prove which bytes each individual solver invocation read. Snapshotting the
# install is deliberate future work (see sim/README.md).
#
# This file is sourced, not executed, so it has no shebang; the directive
# below tells shellcheck which dialect to assume.
# shellcheck shell=bash

_sg13g2_preflight_self="${_sg13g2_preflight_self:-$(basename "$0")}"

# sg13g2_capture_env_identity <record-id> <out-file>   (issue #191)
#   Writes one run-time PDK/model identity sidecar: the hashed SPICE
#   model/include closure this PDK install actually loads, the OSDI
#   build-manifest identity and the observed release marker, bound to
#   <record-id>. Contract and verifier: sim/tools/env_identity.py. Never
#   overwrites an existing file; returns non-zero (after saying why) on an
#   incompatible/unreadable install.
#
#   Do not call this directly from a runner: a capture taken only when a
#   record is finalized describes whatever bytes are on disk when the run
#   ENDS, not the bytes its measurements actually used. Use the
#   begin/finalize pair below (issue #209) so the record can only finalize
#   under the identity it started with.
sg13g2_capture_env_identity() {
  python3 "${SIM_DIR}/tools/env_identity.py" capture \
    --pdk-root "${PDK_ROOT}" --pdk "${PDK}" --pin "${SIM_DIR}/pdk.json" \
    --record-id "$1" --ngspice "${NGSPICE_VERSION}" --out "$2"
}

# sg13g2_env_identity_begin <record-id> <scratch-file>   (issue #209)
#   Capture the run-time PDK/model identity into private record scratch
#   BEFORE the first solver launches. Call it immediately after
#   sg13g2_preflight_record_paths / klt_begin_record and before any ngspice
#   (or `klt sim`) invocation. A capture failure here means this run could
#   not vouch for its environment BEFORE doing any work, so it aborts with
#   exit 3 (preflight) having simulated nothing -- the counterpart of the
#   end-of-run finalize below, which exits 4.
#
#   <scratch-file> must live outside records/ (the finalized sidecar is
#   published there only by finalize, no-clobber, on success) -- e.g. the
#   klt wrapper's SCRATCH dir, or the private mktemp dir run_pvt_sweep.sh
#   creates under TMPDIR.
sg13g2_env_identity_begin() {
  if [[ $# -ne 2 ]]; then
    echo "${_sg13g2_preflight_self}: sg13g2_env_identity_begin: expected <record-id> <scratch-file>, got $# argument(s)" >&2
    exit 3
  fi
  sg13g2_capture_env_identity "$1" "$2" || {
    echo "${_sg13g2_preflight_self}: could not capture the run-time PDK/model identity before solving -- refusing to start; nothing was simulated." >&2
    exit 3
  }
}

# sg13g2_observe_ngspice_version   (issue #212)
#   Print the live, normalized simulator version (e.g. `ngspice-46`) on
#   stdout. Returns non-zero, with a diagnostic on stderr and nothing on
#   stdout, if ngspice is not resolvable, `ngspice -v` exits non-zero, or
#   its line 2 does not normalize to `ngspice-<digit>...`. The exit status
#   is captured explicitly so a valid-looking banner printed by a failing
#   query is never laundered through a successful sed pipeline. Unlike
#   preflight's warn-only pin check, an unreadable observation is an error.
sg13g2_observe_ngspice_version() {
  local raw rc=0 ver
  if ! command -v ngspice >/dev/null 2>&1; then
    echo "${_sg13g2_preflight_self}: ngspice is no longer on PATH." >&2
    return 1
  fi
  raw="$(ngspice -v 2>&1)" || rc=$?
  if [[ ${rc} -ne 0 ]]; then
    echo "${_sg13g2_preflight_self}: 'ngspice -v' exited ${rc}." >&2
    return 1
  fi
  ver="$(printf '%s\n' "${raw}" | sed -n '2p' | sed -E 's/^\*\* *//; s/ *:.*$//')"
  if [[ -z "${ver}" ]]; then
    echo "${_sg13g2_preflight_self}: 'ngspice -v' produced no version line." >&2
    return 1
  fi
  if [[ ! "${ver}" =~ ^ngspice-[0-9] ]]; then
    echo "${_sg13g2_preflight_self}: unparseable 'ngspice -v' version '${ver}' (expected ngspice-NN)." >&2
    return 1
  fi
  printf '%s\n' "${ver}"
}

# sg13g2_env_identity_finalize <record-id> <begin-file> <dest>   (issue #209)
#   The finalize half of the identity lifecycle: recheck the BEGIN capture
#   taken before the first solver against a FRESH capture of the live
#   install, and only on a match publish the ORIGINAL begin sidecar
#   (never a fresh capture) to <dest> -- records/<record-id>.env.json --
#   with the shared no-clobber publish (sg13g2_publish_noclobber,
#   sim/record-paths.sh). On any drift -- a hashed model/include byte, the
#   model closure, the OSDI build manifest, the observed release marker,
#   ngspice or the configured environment differing from the begin capture
#   -- exit 4 and publish nothing: the record must not finalize, and its
#   incomplete artifacts stay on disk for inspection. If <dest> already
#   exists (a later suffixed envelope of the same record reusing the first
#   sidecar) it must be byte-identical to the begin capture, else exit 4.
#
#   Guarantee and limit: this detects PERSISTENT drift across the run. It
#   is a before/after comparison, not an immutable snapshot -- a change
#   reverted before the final recheck is undetected (documented in
#   sim/README.md; PDK snapshotting is deliberate future work).
sg13g2_env_identity_finalize() {
  if [[ $# -ne 3 ]]; then
    echo "${_sg13g2_preflight_self}: sg13g2_env_identity_finalize: expected <record-id> <begin-file> <dest>, got $# argument(s)" >&2
    exit 4
  fi
  local record_id="$1" begin="$2" dest="$3"
  if [[ ! -s "${begin}" ]]; then
    echo "${_sg13g2_preflight_self}: no begin identity capture at ${begin} -- sg13g2_env_identity_begin must run before the first solver; record ${record_id} not finalized." >&2
    exit 4
  fi
  local live_ngspice
  if ! live_ngspice="$(sg13g2_observe_ngspice_version)"; then
    echo "${_sg13g2_preflight_self}: could not re-observe the simulator version at finalization -- refusing to finalize record ${record_id}; incomplete artifacts kept for inspection, begin capture: ${begin}." >&2
    exit 4
  fi
  if ! python3 "${SIM_DIR}/tools/env_identity.py" compare \
      --before "${begin}" --pdk-root "${PDK_ROOT}" --pdk "${PDK}" \
      --pin "${SIM_DIR}/pdk.json" --ngspice "${live_ngspice}"; then
    echo "${_sg13g2_preflight_self}: run-time PDK/model identity drifted while record ${record_id} ran -- refusing to finalize; incomplete artifacts kept for inspection, begin capture: ${begin}." >&2
    exit 4
  fi
  # A sidecar already at <dest> (an earlier suffixed envelope of this record
  # id, or one published concurrently between the test and the `ln`) is
  # acceptable only if it is byte-identical to this run's begin capture.
  if [[ -e "${dest}" ]] || ! sg13g2_publish_noclobber "${begin}" "${dest}" 2>/dev/null; then
    if ! cmp -s "${begin}" "${dest}"; then
      echo "${_sg13g2_preflight_self}: could not publish the PDK identity sidecar ${dest}: it already exists with different content (records are append-only) or the publish failed; record ${record_id} not finalized." >&2
      exit 4
    fi
  fi
}

# sg13g2_env_identity_begin_batch <record-id> <scratch-file>   (issue #428)
#   The begin capture of a BATCH run (KLT_RUNNER_IDENTITY=1): the submitting
#   host's SPICE model closure -- the bytes `klt sim` stages for the fleet
#   runner -- into private scratch, before the job is submitted or
#   re-attached. No `.build-manifest` and no simulator are consulted: neither
#   ran on this host. The record's OSDI identity and its ngspice arrive with
#   the envelope (sg13g2_env_identity_finalize_batch). As locally, a capture
#   failure aborts with exit 3, having submitted nothing.
sg13g2_env_identity_begin_batch() {
  if [[ $# -ne 2 ]]; then
    echo "${_sg13g2_preflight_self}: sg13g2_env_identity_begin_batch: expected <record-id> <scratch-file>, got $# argument(s)" >&2
    exit 3
  fi
  python3 "${SIM_DIR}/tools/env_identity.py" capture-staged \
    --pdk-root "${PDK_ROOT}" --pdk "${PDK}" --pin "${SIM_DIR}/pdk.json" \
    --record-id "$1" --out "$2" || {
    echo "${_sg13g2_preflight_self}: could not capture the staged SPICE model closure before submitting -- refusing to start; nothing was submitted." >&2
    exit 3
  }
}

# sg13g2_env_identity_finalize_batch <record-id> <begin-file> <dest> <envelope> [--retained SHA256=PATH ...]   (issue #428)
#   The finalize half for a batch run. The simulator was the fleet runner, so
#   the OSDI identity is the runner's own report in <envelope>: every
#   executing job must carry a complete, agreeing `runner_osdi_preload` for
#   all four required models. env_identity.py finalize-batch refuses an
#   envelope whose block is missing, null, empty, malformed, short or
#   disagreeing, whose staged model sources or recorded netlist closure are
#   not this checkout's, or whose submitting-host closure drifted since the
#   begin capture -- exit 4, nothing published, the raw envelope and the
#   begin capture kept in scratch. A closure entry klt reports by digest
#   alone (scope external, no path: a netlist staged from a gitignored
#   path) binds to the file of that digest named by --retained, and refuses
#   without one. On success the schema-2 sidecar (runner
#   digests bound into identity_sha256; the runner's ngspice as observed) is
#   published no-clobber to <dest> before any envelope; an existing <dest>
#   must be byte-identical, as for the local lifecycle. There is no bypass:
#   a run that cannot show runner evidence cannot publish a record.
sg13g2_env_identity_finalize_batch() {
  if [[ $# -lt 4 || ( $# -gt 4 && "$5" != --retained ) ]]; then
    echo "${_sg13g2_preflight_self}: sg13g2_env_identity_finalize_batch: expected <record-id> <begin-file> <dest> <envelope> [--retained SHA256=PATH ...], got $# argument(s)" >&2
    exit 4
  fi
  local record_id="$1" begin="$2" dest="$3" envelope="$4" built="${2%.env.json}.env.runner.json"
  local -a retained=()
  if [[ $# -gt 4 ]]; then retained=("${@:5}"); fi
  if [[ ! -s "${begin}" ]]; then
    echo "${_sg13g2_preflight_self}: no begin identity capture at ${begin} -- sg13g2_env_identity_begin_batch must run before the job is submitted; record ${record_id} not finalized." >&2
    exit 4
  fi
  if [[ ! -s "${envelope}" ]]; then
    echo "${_sg13g2_preflight_self}: no klt envelope at ${envelope} to read the runner's OSDI identity from; record ${record_id} not finalized." >&2
    exit 4
  fi
  if [[ -z "${REPO_ROOT:-}" ]]; then
    echo "${_sg13g2_preflight_self}: REPO_ROOT is unset -- the envelope's netlist closure cannot be bound to this checkout; record ${record_id} not finalized." >&2
    exit 4
  fi
  if ! python3 "${SIM_DIR}/tools/env_identity.py" finalize-batch \
      --before "${begin}" --envelope "${envelope}" --pdk-root "${PDK_ROOT}" --pdk "${PDK}" \
      --pin "${SIM_DIR}/pdk.json" --record-id "${record_id}" --repo-root "${REPO_ROOT}" \
      --out "${built}" ${retained[@]+"${retained[@]}"}; then
    echo "${_sg13g2_preflight_self}: the batch envelope does not establish a runner OSDI identity for record ${record_id} -- refusing to finalize; incomplete artifacts kept for inspection, begin capture: ${begin}, envelope: ${envelope}." >&2
    exit 4
  fi
  if [[ -e "${dest}" ]] || ! sg13g2_publish_noclobber "${built}" "${dest}" 2>/dev/null; then
    if ! cmp -s "${built}" "${dest}"; then
      echo "${_sg13g2_preflight_self}: could not publish the runner identity sidecar ${dest}: it already exists with different content (records are append-only) or the publish failed; record ${record_id} not finalized." >&2
      exit 4
    fi
  fi
}
