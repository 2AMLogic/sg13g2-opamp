# shellcheck shell=bash
# Source me:  source "${SIM_DIR}/tools/klt_backend.sh"
#
# ONE rule for "where will this `klt sim` run" (issue #428), shared by the
# sim/<bench>/klt/run.sh wrappers and by klt_run_request (klt_run_common.sh):
# an explicit --backend flag, else the request JSON's "backend" field, else
# $KLT_SIM_BACKEND, else "local" -- klt's own resolve_backend precedence, so
# the wrapper's prediction is the client's answer. It lives in its own file,
# with no dependency, because a wrapper must know the backend BEFORE it sources
# sim/preflight.sh: that file decides whether the submitting host's OSDI build
# manifest is the identity that matters (a local run) or whether the record's
# OSDI identity will be the fleet runner's own report (a batch run, or an
# --attach resume of one, which is batch-only), in which case the host needs
# neither a manifest nor a simulator.
#
# The client floor. A batch record's OSDI identity is read out of the envelope
# the CLIENT writes: klayout-tools lifts the runner's per-job
# `runner_osdi_preload` and joins those digests onto
# `osdi_preload_runner_resolved[].sha256` since klayout-tools#5562 (PR #5722),
# first released in v0.10.0 (9152898a). An older client writes an envelope with
# no such block, which the strict guard in sim/tools/env_identity.py refuses
# AFTER the whole grid has run. Refusing at preflight costs nothing; the floor
# is checked by klt_check_client (klt_run_common.sh) for a batch-path run only.
# The runner is not pinned here: its evidence is checked from the envelope
# itself (every executing job must report all four digests), so a runner that
# predates the report fails that guard however it is versioned.
#
# shellcheck disable=SC2034  # KLT_BACKEND_SOURCE and KLT_RUNNER_IDENTITY are read by the sourcing wrapper and sim/preflight.sh
KLT_BATCH_MIN_VERSION="0.10.0"

# klt_resolve_backend <request.json> [klt sim args...]
#   Sets KLT_BACKEND, KLT_BACKEND_SOURCE (flag | request | env | default) and
#   KLT_ATTACH (1 when an --attach resume is among the args, else 0). Reads the
#   request JSON for its "backend" field only; an unreadable request contributes
#   nothing and the client reports it in its own words.
klt_resolve_backend() {
  local req="$1"
  shift
  local backend="" a prev=""
  KLT_ATTACH=0
  for a in "$@"; do
    [[ "${prev}" == "--backend" ]] && backend="${a}"
    case "${a}" in
      --backend=*)          backend="${a#--backend=}" ;;
      --attach|--attach=*)  KLT_ATTACH=1 ;;
    esac
    prev="${a}"
  done
  KLT_BACKEND="local"
  KLT_BACKEND_SOURCE="default"
  if [[ -n "${backend}" ]]; then
    KLT_BACKEND="${backend}"
    KLT_BACKEND_SOURCE="flag"
    return
  fi
  backend="$(python3 -c 'import json,sys
print(json.load(open(sys.argv[1])).get("backend") or "")' "${req}" 2>/dev/null || true)"
  if [[ -n "${backend}" ]]; then
    KLT_BACKEND="${backend}"
    KLT_BACKEND_SOURCE="request"
  elif [[ -n "${KLT_SIM_BACKEND:-}" ]]; then
    KLT_BACKEND="${KLT_SIM_BACKEND}"
    KLT_BACKEND_SOURCE="env"
  fi
}

# klt_select_backend <request.json> [klt sim args...]
#   klt_resolve_backend, plus KLT_RUNNER_IDENTITY: 1 when the simulator is the
#   fleet runner (backend batch, or an --attach), 0 when it is this host.
#   sim/preflight.sh and the klt_run_common.sh record lifecycle read that flag.
klt_select_backend() {
  klt_resolve_backend "$@"
  if [[ "${KLT_BACKEND}" == "batch" || "${KLT_ATTACH}" -eq 1 ]]; then
    KLT_RUNNER_IDENTITY=1
  else
    KLT_RUNNER_IDENTITY=0
  fi
}

# klt_client_meets_floor
#   Succeeds when KLT_VERSION (as klt_check_client read it from
#   `klt --version`, e.g. "klt 0.10.1.dev12+g0b388b67") is a semantic version at
#   or above KLT_BATCH_MIN_VERSION. A version it cannot parse does not meet it.
klt_client_meets_floor() {
  local re='([0-9]+)\.([0-9]+)\.([0-9]+)' major minor patch
  [[ "${KLT_VERSION:-}" =~ ${re} ]] || return 1
  IFS=. read -r major minor patch <<< "${KLT_BATCH_MIN_VERSION}"
  local have=$(( 10#${BASH_REMATCH[1]} * 1000000 + 10#${BASH_REMATCH[2]} * 1000 + 10#${BASH_REMATCH[3]} ))
  local want=$(( 10#${major} * 1000000 + 10#${minor} * 1000 + 10#${patch} ))
  (( have >= want ))
}
