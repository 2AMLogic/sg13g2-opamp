#!/usr/bin/env bash
# Cold-start invocation:
#
#   export PDK_ROOT=/path/to/ihp-open-pdk   # parent dir containing ihp-sg13g2/
#   export PDK=ihp-sg13g2
#   sim/input-cmr/klt/run.sh grid           # 45 points, batch backend
#
# The input-cmr (ICMR) bench (sim/input-cmr/) as a `klt sim` request (issue
# #325). `run.sh nominal` (the default) runs icmr.nominal.request.json (mos_tt
# / 27 C / 1.20 V, ONE operating point) on the LOCAL backend and needs what
# every local harness needs: `sim/tools/build-osdi.sh` built models and
# ngspice. `run.sh grid` submits icmr.request.json (the 45-point grid) to the
# BATCH backend, as the host rules require (a dispatch worker never
# hand-launches a grid), and needs only the PDK's SPICE model files: the
# simulator is the fleet runner, so the record's OSDI identity is the runner's
# own report, not this host's build manifest (issue #428). Either way the
# envelope is gated by compare.py's `validate` and only then written,
# unmodified, as
#
#   records/<UTC YYYYmmdd-HHMMSS>-<short sha>[.nominal].sim.json
#
# with its identity sidecar records/<id>[.nominal].env.json, followed by
# compare.py's join against the committed local-harness record,
#
#   records/<id>[.nominal].compare.json
#
# Records are append-only: an existing id is refused, never overwritten.
#
# KLT selects the klt executable (default: `klt` on PATH), e.g.
# KLT="uvx --from klayout-tools==X.Y.Z klt". ICMR_KLT_ATTACH=<job id>
# re-attaches to an already-submitted batch job (e.g. after the client was
# interrupted) instead of submitting a new grid; the recovered job's recorded
# request and staged model hashes must still match this checkout and this
# install, or nothing is published. A failed batch submit is reported and
# exits non-zero; there is NO local fallback for the grid. A batch run needs a
# klt client at or above klayout-tools v0.10.0 (sim/tools/klt_backend.sh): an
# older client writes no runner OSDI digests, which the record refuses.
#
# Exit status: 0 records written and the join agrees; 3 preflight failed
# (PDK/OSDI/ngspice/klt missing or too old, or a replica card that is not the
# DUT's own geometry -- nothing written); 4 the run
# produced no publishable record (klt error, errored/inconclusive, incomplete
# coverage, failed validation; a local run whose PDK/model identity drifted,
# issue #209; a batch envelope without a complete, agreeing runner OSDI digest
# block, or one whose staged models or deck are not this checkout's, issue #428
# -- nothing written to records/, the raw output is kept in a scratch dir
# named on stderr); 5 records written but compare.py found a point outside
# tolerance or an unexplained label disagreement (see the compare.json it
# wrote -- reported, never hidden).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SIM_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
REPO_ROOT="$(cd "${SIM_DIR}/.." && pwd)"

MODE="${1:-nominal}"
case "${MODE}" in
  nominal|grid) ;;
  *) echo "usage: run.sh [nominal|grid]   (default nominal; grid = 45 points on the batch backend)" >&2; exit 3 ;;
esac
# The modes differ here only (issue #652): one record pipeline serves both.
# RUN_ARGS is born populated and only appended to, never expanded empty: under
# `set -u` an empty "${A[@]}" is an unbound variable on Bash 3.2 (the
# klt_run_request pattern, sim/tools/klt_run_common.sh).
if [[ "${MODE}" == nominal ]]; then
  suffix=".nominal"
  points="nominal"
  RUN_ARGS=(--backend local)
else
  suffix=""
  points="grid"
  RUN_ARGS=(--backend batch)
  [[ -n "${ICMR_KLT_ATTACH:-}" ]] && RUN_ARGS+=(--attach "${ICMR_KLT_ATTACH}")
fi
stem="icmr${suffix}"
req="${SCRIPT_DIR}/${stem}.request.json"

# Which machine simulates decides which identity the record can carry, so the
# backend is settled (the one rule klt itself applies) BEFORE preflight:
# sim/preflight.sh reads KLT_RUNNER_IDENTITY and skips the host's OSDI
# build-manifest and ngspice guards for the batch grid (issue #428).
# shellcheck source=/dev/null
source "${SIM_DIR}/tools/klt_backend.sh"
klt_select_backend "${req}" "${RUN_ARGS[@]}"
if [[ "${KLT_RUNNER_IDENTITY}" -eq 1 ]]; then IDENTITY_SOURCE="runner"; else IDENTITY_SOURCE="host"; fi

# shellcheck source=/dev/null
source "${SIM_DIR}/preflight.sh"
sg13g2_preflight_require_netlist

# The deck's replica cards against the DUT they stand in for, before a
# record is begun or a job submitted (issue #691): XMpairr for XM1/XM2, XM5r
# for XM5 and XMbiasr for XMbias, on model, w, l, ng and m, then the pair
# replica's servo current against the criterion at that geometry. Both
# bounds are read off the replicas. Verify the deck's sole DUT include
# resolves to DUT_NETLIST_SRC as well, so a different netlist cannot pass
# this check. A replica left at another geometry by a
# redrawn (#237) or resized (#332) DUT measures another device's edge, and
# no later check compares either with the schematic. sim/input-cmr/
# replica_geometry.py names each DUT device and differing parameter.
# A private repository gives klt the same repo-relative file identities on
# submit and attach. Neither the request nor the deck needs a path rewrite.
input_root="$(mktemp -d "${TMPDIR:-/tmp}/icmr-inputs.XXXXXX")" || exit 3
input_root="$(cd "${input_root}" && pwd -P)" || exit 3
trap 'rm -rf -- "${input_root}"' EXIT
git init --quiet --template= "${input_root}" || exit 3
req_rel="${req#"${REPO_ROOT}"/}"
dut_rel="${DUT_NETLIST_SRC#"${REPO_ROOT}"/}"
geometry_rc=0
(cd "${input_root}" && python3 -I "${SCRIPT_DIR}/../replica_geometry.py" check \
  --dut "${dut_rel}" --request "${req_rel}" --copy-from "${REPO_ROOT}" --servo-current) || geometry_rc=$?
if [[ "${geometry_rc}" -eq 1 ]]; then
  echo "run.sh: update the replica cards in tb_cmr.body.spice (XMpairr, XM5r, XMbiasr and the Bsv servo current) to the DUT's drawn geometry, then re-run. Nothing was submitted." >&2
  exit 3
elif [[ "${geometry_rc}" -ne 0 ]]; then
  echo "run.sh: the replica cards in tb_cmr.body.spice could not be compared with ${DUT_NETLIST_SRC} (replica_geometry.py exit ${geometry_rc}). Nothing was submitted." >&2
  exit 3
fi

# shellcheck source=/dev/null
source "${SIM_DIR}/tools/klt_run_common.sh"

klt_check_client

HARNESS_ID="20260921-174405-65f5fb4"
HARNESS_CSV="sim/input-cmr/records/${HARNESS_ID}.csv"

# Nominal point or the 45-point grid (batch backend only): the same begin,
# run, validate, completeness gate, publication and comparison, against the
# same harness record.
# The record helper owns its reservation's EXIT trap. Keep it in a
# subshell so the outer trap also removes the input snapshot on every exit.
(
  klt_begin_record icmr "${suffix}"
  out="${SCRATCH}/${stem}.sim.json"
  frozen_req="${input_root}/${req_rel}"
  # Keep receipts and shard maps at the same location across invocations.
  klt_run_request "${frozen_req}" "${out}" "${SCRATCH}/${stem}.stderr" "${RUN_ARGS[@]}" \
    --outdir "${SCRIPT_DIR}/.klt/sim"
  klt_validate_envelope "${out}" --points "${points}"
  klt_require_complete
  klt_write_envelope "${out}"
  KLT_OK_NOTE="within tolerance"
  KLT_PROVENANCE_EXTRA=(
    "command=${KLT_CMD[*]} sim ${stem}.request.json ${RUN_ARGS[*]} --format json"
    "request_sha256=$(sha256sum "${frozen_req}" | cut -d' ' -f1)"
    "identity_source=${IDENTITY_SOURCE}")
  # Grid only: where the batch job ran.
  if [[ "${MODE}" == grid ]]; then
    KLT_PROVENANCE_EXTRA+=("remote=$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])).get("environment",{}).get("remote")))' "${out}")")
  fi
  klt_compare_and_finish --points "${points}" --harness-csv "${HARNESS_CSV}"
)
