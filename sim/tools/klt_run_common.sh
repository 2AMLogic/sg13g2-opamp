# shellcheck shell=bash
# Source me:  source "${SIM_DIR}/tools/klt_run_common.sh"
#
# Shared wrapper steps for every sim/<bench>/klt/run.sh (issue #151): the klt
# client check, record-id allocation (append-only), scratch dir, the
# `klt sim` invocation with its exit-code gate, the validate-before-write
# gate, writing the envelope into records/, and the offline compare with its
# exit-status mapping. Each bench's run.sh keeps only what is its own: header
# docs, request file, backend variable, harness record ids/paths, and any
# submit mode (cmrr-psrr's shard merge).
#
# The caller computes SCRIPT_DIR / SIM_DIR / REPO_ROOT, sources
# sim/preflight.sh and calls sg13g2_preflight_require_netlist BEFORE this
# file (sourcing preflight inside a function here would scope its variables
# locally), then calls, in order:
#
#   klt_check_client                       -> KLT_CMD, KLT_VERSION (exit 3)
#                                          (on a batch-path run, also exits 3
#                                          when the client is older than
#                                          KLT_BATCH_MIN_VERSION, #428)
#   klt_begin_record <scratch-prefix> [<record-suffix>]
#                                          -> REPO_GIT_SHA, RECORD_ID,
#                                             RECORDS_DIR, SCRATCH; cds to
#                                             REPO_ROOT (exit 3 if the record
#                                             id already exists). Also
#                                             captures the before-run PDK/
#                                             model identity into SCRATCH
#                                             via sg13g2_env_identity_begin
#                                             (issue #209; exit 3 if that
#                                             capture fails, before any
#                                             solver runs) -- or, on a
#                                             batch-path run, the staged
#                                             SPICE closure via
#                                             sg13g2_env_identity_begin_batch
#                                             (issue #428)
#   klt_run_request_with_backend <override> <req> <out> <err> [<klt sim args>...]
#                                          -> klt_run_request with `--backend
#                                             <override>` joined on when the
#                                             override is nonempty (#682)
#   klt_run_request <req> <out> <err> [<klt sim args>...]
#                                          -> sets KLT_SIM_RC to this invocation's
#                                             exit status; sets `incomplete`
#                                             on any exit other than 0 or 3
#                                             (new batch submissions add
#                                             --wait-for-capacity
#                                             ${KLT_CAPACITY_WAIT_S:-600},
#                                             issue #484)
#   klt_validate_envelope <out> [<validate args>...]
#   klt_require_complete                   -> exit 4 if `incomplete` is set
#   klt_write_envelope <out> [<ext>]       -> rechecks the model identity
#                                             against the begin capture
#                                             (issue #209; drift exits 4
#                                             before anything is
#                                             published), then copies into
#                                             records/<id><suffix><ext>
#                                             (<ext> default .sim.json) (+
#                                             the <id>.env.json PDK identity
#                                             sidecar, #191). On a batch-path
#                                             run the sidecar's OSDI identity
#                                             is the fleet runner's own
#                                             report, read out of this
#                                             envelope (#428; an envelope
#                                             without a complete, agreeing
#                                             runner digest block exits 4
#                                             and publishes nothing)
#   KLT_PROVENANCE_EXTRA=(key=value ...)   -> optional, placed before pdk=
#   KLT_RECORD_EXTS=(.ac.sim.json ...)     -> optional, set before
#                                             klt_begin_record: the destination
#                                             extensions it refuses on
#                                             (default .sim.json .compare.json
#                                             .shards). A bench that publishes
#                                             several envelopes per record id
#                                             (open-loop-ac: .ac/.op) lists
#                                             them all, plus .compare.json.
#   KLT_COMPARE_ENVELOPE_ARGS=(--ac f ...) -> optional, used by
#                                             klt_compare_and_finish in place
#                                             of the default
#                                             `--envelope records/<id>.sim.json`
#   KLT_IDENTITY=0                         -> optional, set before
#                                             klt_begin_record: skip the PDK/
#                                             model identity capture and
#                                             sidecar (default 1). Only for a
#                                             bench whose run.sh does not
#                                             source sim/preflight.sh.
#   KLT_RUNNER_IDENTITY=1                  -> set by klt_select_backend
#                                             (tools/klt_backend.sh) BEFORE
#                                             sim/preflight.sh is sourced, when
#                                             the request will run on the batch
#                                             fleet (or re-attach to a job that
#                                             did): the identity lifecycle then
#                                             takes its OSDI identity from the
#                                             envelope's runner-reported digests
#                                             and needs no host build manifest
#                                             (#428). Default 0: a local run.
#   KLT_COMPARE_PY=compare_direct.py       -> optional, the comparator script in
#                                             the bench dir that validate and
#                                             compare call (default compare.py)
#   klt_compare_and_finish <compare args>...
#                                          -> compare; exit 0 / 5
#
# Reservation (issue #171). klt_begin_record claims the record destinations
# BEFORE klt is invoked, with the same primitive as sim/record-paths.sh
# (#140): sg13g2_exclusive_mkdir, an un-`-p` mkdir(2) via python3 os.mkdir
# (#525: not the userland mkdir binary, which uutils coreutils was seen to
# double-succeed), atomic and failing on an existing path, so of any number of
# overlapping starts with the same <id><suffix> exactly one owns it. The reservation is the empty hidden directory
#
#   records/.reserve-<id><suffix>/
#
# (empty, so never tracked by git). The owner then refuses -- releasing the
# reservation and exiting 3, before any klt call -- if records/<id><suffix>
# .sim.json, .compare.json or .shards already exists, so a comparison-only
# leftover is protected too. Files are published by sg13g2_publish_noclobber
# (sim/record-paths.sh, sourced below; copy to a hidden temp in records/,
# then `ln`, which fails on an existing destination, then unlink the temp):
# a destination is never truncated or replaced. compare.py writes its report
# to scratch and it is published the same way. The model-identity sidecar is
# published through the same primitive by sg13g2_env_identity_finalize --
# only after a fresh capture matched the begin capture (#209), and before
# the sim envelope is published, so a drifted run publishes nothing.
#
# Cleanup/retention: an EXIT trap rmdirs the reservation on every normal exit
# (0, 3, 4, 5). A failed or incomplete run therefore leaves no reservation,
# only its raw output in ${SCRATCH} (exit 4); nothing was published, so a
# fresh invocation may reuse the id. Published evidence is never removed.
# Only a hard kill (SIGKILL, power loss) can strand the reservation; it is
# empty and harmless to other ids, and a later start with that same
# second+commit refuses naming it. Recover by confirming no run is live and
# `rmdir`-ing that directory (rmdir refuses a non-empty dir).
#
# <record-suffix> (default empty) goes between the record id and `.sim.json` /
# `.compare.json`, e.g. ".nominal". KLT_OK_NOTE overrides the exit-0 message
# parenthetical. Exit statuses are those documented in each run.sh header:
# 3 preflight (including a failed before-run identity capture, #209),
# 4 no gradable envelope or drifted model identity (nothing published),
# 5 compare disagreed or could not join.

incomplete=0
KLT_RESERVATION=""
RECORD_SUFFIX=""
KLT_OK_NOTE="all points within tolerance"
KLT_PROVENANCE_EXTRA=()
KLT_RECORD_EXTS=()
KLT_COMPARE_ENVELOPE_ARGS=()
KLT_IDENTITY=1
# 0 unless klt_select_backend (tools/klt_backend.sh) set it to 1 before this
# file was sourced: a batch-path record's identity source is the fleet runner.
KLT_RUNNER_IDENTITY="${KLT_RUNNER_IDENTITY:-0}"
KLT_COMPARE_PY="${KLT_COMPARE_PY:-compare.py}"

# Publication primitive: sg13g2_publish_noclobber lives in
# sim/record-paths.sh -- the offline-sourceable split of sim/preflight.sh
# that every caller has already sourced before this file. Sourcing it again
# here (idempotent: only definitions), located relative to THIS file, keeps
# this file standalone for its offline tests. The identity lifecycle
# (sg13g2_env_identity_begin/_finalize, sim/env-identity.sh) is NOT sourced
# here: it comes from sim/preflight.sh, and offline tests provide it
# explicitly (stubbed, or the real file against a fake PDK install).
# klt_backend.sh (klt_resolve_backend, klt_client_meets_floor) is sourced
# here for the same reason: a caller that never selected a backend still gets
# the one backend rule klt_run_request needs.
# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/../record-paths.sh"
# shellcheck source=/dev/null
source "$(dirname "${BASH_SOURCE[0]}")/klt_backend.sh"

klt_check_client() {
  read -r -a KLT_CMD <<< "${KLT:-klt}"
  if ! command -v "${KLT_CMD[0]}" >/dev/null 2>&1; then
    echo "run.sh: klt not found (${KLT_CMD[*]}) -- install klayout-tools or set KLT." >&2
    exit 3
  fi
  if ! KLT_VERSION="$("${KLT_CMD[@]}" --version 2>&1)"; then
    echo "run.sh: '${KLT_CMD[*]} --version' failed: ${KLT_VERSION}" >&2
    exit 3
  fi
  # Batch path (issue #428): the client writes the runner's OSDI digests into
  # the envelope only from klayout-tools v0.10.0 on (klt_backend.sh). An older
  # client would run the whole grid and then fail the strict identity guard at
  # finalization; refuse here, before anything is submitted.
  if [[ "${KLT_RUNNER_IDENTITY}" -eq 1 ]] && ! klt_client_meets_floor; then
    echo "run.sh: this run takes its OSDI identity from the batch runner, which needs a klt client at or above klayout-tools v${KLT_BATCH_MIN_VERSION} (the runner-OSDI digest lift, klayout-tools#5562) -- '${KLT_CMD[*]} --version' reports: ${KLT_VERSION}." >&2
    echo "run.sh: nothing was submitted. Re-run with a newer client, e.g. KLT=\"uvx --from klayout-tools==${KLT_BATCH_MIN_VERSION} klt\"." >&2
    exit 3
  fi
}

klt_begin_record() {
  local scratch_prefix="$1"
  RECORD_SUFFIX="${2:-}"
  REPO_GIT_SHA="$(cd "${REPO_ROOT}" && git rev-parse --short HEAD 2>/dev/null || echo unknown)"
  RECORD_ID="$(date -u +%Y%m%d-%H%M%S)-${REPO_GIT_SHA}"
  RECORDS_DIR="${SCRIPT_DIR}/records"
  mkdir -p "${RECORDS_DIR}"
  local rec="${RECORD_ID}${RECORD_SUFFIX}"
  KLT_RESERVATION="${RECORDS_DIR}/.reserve-${rec}"
  if ! sg13g2_exclusive_mkdir "${KLT_RESERVATION}"; then
    echo "run.sh: record ${rec} is reserved by another run (${KLT_RESERVATION}) -- nothing written." >&2
    echo "run.sh: if no run is live (killed earlier), rmdir that empty directory; otherwise re-run to mint a new id." >&2
    KLT_RESERVATION=""
    exit 3
  fi
  trap klt_release_reservation EXIT
  local taken=() f exts
  # Bash 3.2 (the stock macOS /bin/bash) treats the expansion of an empty
  # array as an unbound variable under `set -u` (#658), so each override is
  # expanded only when populated; `${#a[@]}` is 0 for an empty array there.
  if [[ "${#KLT_RECORD_EXTS[@]}" -gt 0 ]]; then
    exts=("${KLT_RECORD_EXTS[@]}")
  else
    exts=(.sim.json .compare.json .shards)
  fi
  for f in "${exts[@]/#/${RECORDS_DIR}/${rec}}"; do
    [[ -e "${f}" || -L "${f}" ]] && taken+=("${f}")
  done
  if [[ "${#taken[@]}" -gt 0 ]]; then
    echo "run.sh: refusing record ${rec} -- records are append-only; already exists:" >&2
    printf 'run.sh:   %s\n' "${taken[@]}" >&2
    exit 3
  fi
  # klt reports netlist/model paths relative to the invoking repo; run from its root.
  cd "${REPO_ROOT}" || exit
  SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/${scratch_prefix}-klt-${RECORD_ID}.XXXXXX")"
  # Run-time PDK/model identity, BEFORE any solver can run (issue #209):
  # captured into this run's private scratch; klt_write_envelope rechecks it
  # against a fresh capture before publishing anything. A capture failure is
  # a preflight failure (exit 3, reservation released by the EXIT trap): the
  # record would claim provenance it cannot vouch for, so nothing simulates.
  # A batch-path run (#428) captures the submitting host's SPICE closure only:
  # those are the bytes the client stages, and the OSDI identity arrives with
  # the envelope, from the runner.
  if [[ "${KLT_IDENTITY}" -ne 0 ]]; then
    if [[ "${KLT_RUNNER_IDENTITY}" -eq 1 ]]; then
      sg13g2_env_identity_begin_batch "${RECORD_ID}" "${SCRATCH}/${RECORD_ID}.env.json"
    else
      sg13g2_env_identity_begin "${RECORD_ID}" "${SCRATCH}/${RECORD_ID}.env.json"
    fi
  fi
}

klt_release_reservation() {
  if [[ -n "${KLT_RESERVATION:-}" ]]; then
    rmdir "${KLT_RESERVATION}" 2>/dev/null || true
    KLT_RESERVATION=""
  fi
}

# klt_run_request_with_backend <override> <req> <out> <err> [<klt sim args>...]
#   klt_run_request with a bench's --backend override joined on (issue #682):
#   the sim/<bench>/klt runners pass their expanded *_KLT_BACKEND variable
#   first, and `--backend <override>` is appended to the request arguments
#   only when it is nonempty. The override travels in the positional
#   parameters, never in an array: Bash 3.2 (the stock macOS /bin/bash)
#   treats the expansion of an empty array as an unbound variable under
#   `set -u` (#664), which each runner used to guard on its own.
klt_run_request_with_backend() {
  local override="$1"
  shift
  [[ -n "${override}" ]] && set -- "$@" --backend "${override}"
  klt_run_request "$@"
}

# Capacity wait (issue #484): the fleet is vCPU-budgeted, so a burst submit
# can be refused with batch_no_capacity / batch_concurrency_cap; the client
# retries the submit with backoff when --wait-for-capacity is passed (host
# rule 2am#6872; sim/post-layout/rz_candidate.py and
# rz_screen.py default capacity_wait_s=600 in-request, and
# sim/post-layout/measure_openloop_ac.sh, whose klt_measure.py requests carry
# no batch block, submits through this helper, #629). Added only to a NEW
# batch submission: the flag is batch-only
# (the client rejects it for local / local-parallel), and a --attach resume
# launches nothing, so both omit it. The effective backend comes from the one
# shared rule, klt_resolve_backend (tools/klt_backend.sh): the caller's
# --backend when given, else the request JSON's backend field, else
# $KLT_SIM_BACKEND, else local (unknown -> omitted, never guessed) -- the same
# answer klt itself will give. KLT_CAPACITY_WAIT_S overrides the 600 s default;
# KLT_CAPACITY_WAIT_S=0 forwards a literal zero (single attempt). A
# caller-supplied --wait-for-capacity is forwarded verbatim, never duplicated.
# The selection is resolved into locals: KLT_RUNNER_IDENTITY was fixed once,
# before preflight, by the wrapper's own klt_select_backend call, and a
# second request of another backend must not move it under the record.
klt_run_request() {
  local req="$1" out="$2" err="$3"
  shift 3
  local sim_argv=("${req}" "$@") backend attach have_wait=0 arg
  local identity="${KLT_RUNNER_IDENTITY}" backend_was="${KLT_BACKEND:-}" source_was="${KLT_BACKEND_SOURCE:-}" attach_was="${KLT_ATTACH:-0}"
  klt_resolve_backend "${sim_argv[@]}"
  backend="${KLT_BACKEND}" attach="${KLT_ATTACH}"
  KLT_RUNNER_IDENTITY="${identity}" KLT_BACKEND="${backend_was}" KLT_BACKEND_SOURCE="${source_was}" KLT_ATTACH="${attach_was}"
  for arg in "$@"; do
    case "${arg}" in
      --wait-for-capacity|--wait-for-capacity=*) have_wait=1 ;;
    esac
  done
  if [[ "${backend}" == "batch" && "${attach}" -eq 0 && "${have_wait}" -eq 0 ]]; then
    sim_argv+=(--wait-for-capacity "${KLT_CAPACITY_WAIT_S:-600}")
  fi
  sim_argv+=(--format json)
  echo "run.sh: ${KLT_CMD[*]} sim $(basename "${req}") ${sim_argv[*]:1}"
  KLT_SIM_RC=0
  "${KLT_CMD[@]}" sim "${sim_argv[@]}" > "${out}" 2> "${err}" || KLT_SIM_RC=$?
  # klt sim: 0 = pass, 3 = ran and some limit failed -- both are complete,
  # gradable runs. 1/2 = did not run; 4 = errored/inconclusive/not_checked.
  if [[ "${KLT_SIM_RC}" -ne 0 && "${KLT_SIM_RC}" -ne 3 ]]; then
    echo "run.sh: klt sim exited ${KLT_SIM_RC} -- not a gradable envelope; nothing written to records/." >&2
    sed 's/^/run.sh:   /' "${err}" >&2 || true
    incomplete=1
  fi
}

klt_validate_envelope() {
  local out="$1"
  shift
  if [[ "${incomplete}" -eq 0 ]] && ! python3 "${SCRIPT_DIR}/${KLT_COMPARE_PY}" validate "${out}" "$@"; then
    echo "run.sh: envelope failed validation -- nothing written to records/." >&2
    incomplete=1
  fi
}

klt_require_complete() {
  if [[ "${incomplete}" -ne 0 ]]; then
    echo "run.sh: incomplete run; raw klt output kept in ${SCRATCH}" >&2
    exit 4
  fi
}

klt_write_envelope() {
  # Run-time PDK/model identity sidecar (issues #191, #209): one per record
  # id, bound to it. Recheck the begin capture against the live install
  # BEFORE the envelope is published, so a drifted run leaves no
  # finalized-looking records/<id>.sim.json (exit 4; the raw envelope and
  # begin capture stay in SCRATCH). A later suffixed envelope of the same
  # id reuses the first sidecar, which must equal this run's begin capture.
  # A batch-path run (#428) instead establishes its OSDI identity from THIS
  # envelope's runner-reported digests -- every executing job must report all
  # four models, and the staged model closure and the deck the job ran must
  # still be this checkout's -- and publishes a schema-2 sidecar, or exits 4
  # with nothing published.
  if [[ "${KLT_IDENTITY}" -ne 0 ]]; then
    if [[ "${KLT_RUNNER_IDENTITY}" -eq 1 ]]; then
      sg13g2_env_identity_finalize_batch "${RECORD_ID}" "${SCRATCH}/${RECORD_ID}.env.json" \
               "${RECORDS_DIR}/${RECORD_ID}.env.json" "$1"
    else
      sg13g2_env_identity_finalize "${RECORD_ID}" "${SCRATCH}/${RECORD_ID}.env.json" \
        "${RECORDS_DIR}/${RECORD_ID}.env.json"
    fi
  fi
  local dest="${RECORD_ID}${RECORD_SUFFIX}${2:-.sim.json}"
  sg13g2_publish_noclobber "$1" "${RECORDS_DIR}/${dest}" || exit 4
  echo "run.sh: wrote records/${dest}"
}

klt_compare_and_finish() {
  local rel="${SCRIPT_DIR#"${REPO_ROOT}"/}"
  local rec="${RECORD_ID}${RECORD_SUFFIX}"
  local cmp_rc=0 env_args
  # Expanded only when populated: the Bash 3.2 rule of klt_begin_record (#658).
  if [[ "${#KLT_COMPARE_ENVELOPE_ARGS[@]}" -gt 0 ]]; then
    env_args=("${KLT_COMPARE_ENVELOPE_ARGS[@]}")
  else
    env_args=(--envelope "${rel}/records/${rec}.sim.json")
  fi
  python3 "${rel}/${KLT_COMPARE_PY}" compare "$@" \
    "${env_args[@]}" \
    --json-out "${SCRATCH}/${rec}.compare.json" \
    --provenance "record_id=${RECORD_ID}" \
    --provenance "repo_git_sha=${REPO_GIT_SHA}" \
    --provenance "klt_client_version=${KLT_VERSION}" \
    --provenance "host_ngspice=${NGSPICE_VERSION}" \
    "${KLT_PROVENANCE_EXTRA[@]/#/--provenance=}" \
    --provenance "pdk=${PDK} $(cat "${PDK_ROOT}/${PDK}/.fetched-version" 2>/dev/null || echo unknown-version)" \
    || cmp_rc=$?

  # compare.py wrote into scratch; publish without replacing (issue #171).
  if [[ -e "${SCRATCH}/${rec}.compare.json" ]] &&
     ! sg13g2_publish_noclobber "${SCRATCH}/${rec}.compare.json" "${RECORDS_DIR}/${rec}.compare.json"; then
    echo "run.sh: comparison not written; raw copy kept in ${SCRATCH}" >&2
    exit 5
  fi
  rm -rf "${SCRATCH}"
  # A runner may define klt_ok_note <published report> to word its exit-0 note
  # from the comparison itself, replacing KLT_OK_NOTE.
  if [[ "${cmp_rc}" -eq 0 ]] && declare -F klt_ok_note >/dev/null; then
    KLT_OK_NOTE="$(klt_ok_note "${RECORDS_DIR}/${rec}.compare.json")" ||
      KLT_OK_NOTE="status not readable here; see the record"
  fi
  case "${cmp_rc}" in
    0) echo "run.sh: wrote records/${rec}.compare.json (${KLT_OK_NOTE})" ;;
    1) echo "run.sh: wrote records/${rec}.compare.json -- OUT OF TOLERANCE points listed above; explain them in README.md before citing." >&2
       exit 5 ;;
    *) echo "run.sh: compare.py could not join the records (exit ${cmp_rc}); the envelope is written, the comparison is not." >&2
       exit 5 ;;
  esac
}
