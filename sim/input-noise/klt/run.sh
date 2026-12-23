#!/usr/bin/env bash
# Cold-start invocation:
#
#   export PDK_ROOT=/path/to/ihp-open-pdk   # parent dir containing ihp-sg13g2/
#   export PDK=ihp-sg13g2
#   sim/tools/build-osdi.sh                 # one-time: build the OSDI models
#   sim/input-noise/klt/run.sh
#
# The input-noise bench (sim/input-noise/) expressed as a `klt sim` request
# (issue #96): runs noise.request.json over the ratified 45-point grid, gates
# the envelope with compare.py's `validate`, and only then writes it,
# unmodified, as
#
#   klt/records/<UTC YYYYmmdd-HHMMSS>-<short sha>.sim.json
#
# The request keeps waveforms and artifacts (issue #502), so the run also
# brings every corner's ngspice log and 81-point noise spectrum home from the
# batch backend. evidence.py stages them, binds each to its envelope corner
# and derives the batch record from them through ../noise_post.py -- the
# module the signoff audit re-applies -- before anything is published:
#
#   klt/records/<id>/<point_id>.log          the corner's ngspice log, byte for byte
#   klt/records/<id>/<point_id>_noise.csv    its spectrum in the harness's 4-column wrdata shape
#   klt/records/<id>.record.json             the record's selection entry: every retained file
#                                            pinned by sha256 beside the envelope, request and bench body
#   records/<id>.csv, records/<id>.md        (sim/input-noise/records/) the batch record
#   netlist-snapshots/<id>/opamp_core.spice  the DUT the run simulated
#
# followed by compare.py's join of the envelope against the harness record of
# the same bench,
#
#   klt/records/<id>.compare.json
#
# The harness CSV stays what it always was: the selected evidence and a
# same-DUT regression control. The batch record carries no op_pass / DC
# operating-point / closed-loop-gain column (klt sim runs ONE analysis per
# corner), so it declares no `valid_when`; selecting it for the input_noise
# row needs an operating-point source another selected record owns (issue #497).
#
# Backend: the request declares `"backend": "batch"` (2am's EDA batch fleet):
# 45 noise corners is a grid, and grids do not run on shared dispatch
# hosts. Set NOISE_KLT_BACKEND=local (or local-parallel) on a machine where
# running the grid locally is appropriate; it is passed to klt as --backend.
# KLT selects the klt executable (default: `klt` on PATH), e.g.
# KLT="uvx --from klayout-tools==X.Y.Z klt" to match a fleet runner. On the
# batch backend the record's PDK/OSDI identity is the fleet runner's own
# report in the envelope (issue #428); the host needs neither built OSDI
# models nor ngspice.
#
# Exit status: 0 records written; 3 preflight failed (PDK/OSDI/ngspice/klt
# missing -- nothing written); 4 the run produced no gradable envelope
# (PDK/model identity drifted during the run, issue #209; klt error, errored/inconclusive corner, incomplete coverage -- nothing
# written to records/, the raw output is kept in a scratch dir named on
# stderr), or no auditable per-corner evidence (a corner without its log or
# spectrum, e.g. a runner image that predates the spectrum export; a log or
# spectrum that is not its envelope corner's; a DUT that changed during the
# run -- nothing published, the raw output kept the same way); 5 records
# written but compare.py found a point outside tolerance or an unexplained
# bound-verdict disagreement (see the compare.json it wrote -- reported,
# never hidden). The envelope's own pass/fail verdict does not change the
# exit status: a ratified bound missed at some corner is a result, recorded
# as such.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SIM_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BENCH_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${SIM_DIR}/.." && pwd)"

req="${SCRIPT_DIR}/noise.request.json"

# Which machine simulates decides which identity the record can carry, so the
# backend is settled (the one rule klt itself applies) BEFORE preflight:
# sim/preflight.sh reads KLT_RUNNER_IDENTITY and skips the host's OSDI
# build-manifest and ngspice guards for the batch grid (issue #428). The
# override reaches klt as the --backend flag the shared request helper joins on.
# shellcheck source=/dev/null
source "${SIM_DIR}/tools/klt_backend.sh"
if [[ -n "${NOISE_KLT_BACKEND:-}" ]]; then
  klt_select_backend "${req}" --backend "${NOISE_KLT_BACKEND}"
else
  klt_select_backend "${req}"
fi

# shellcheck source=/dev/null
source "${SIM_DIR}/preflight.sh"
sg13g2_preflight_require_netlist
# shellcheck source=/dev/null
source "${SIM_DIR}/tools/klt_run_common.sh"

klt_check_client

HARNESS_ID="20260918-203850-90844d2"
HARNESS_CSV="sim/input-noise/records/${HARNESS_ID}.csv"

klt_begin_record noise

out="${SCRATCH}/noise.sim.json"
# --outdir: where klt keeps the per-corner artifacts the request retains, the
# logs and spectra evidence.py stages. The run's private scratch, so nothing
# is left in the tree; the envelope names it, and the retained evidence is
# published under klt/records/<id>/ below.
klt_run_request_with_backend "${NOISE_KLT_BACKEND:-}" "${req}" "${out}" "${SCRATCH}/noise.stderr" \
  --outdir "${SCRATCH}/artifacts"
klt_validate_envelope "${out}"
klt_require_complete

# Stage the retained evidence, the DUT snapshot, the record and its selection
# entry from the scratch envelope. A run that cannot be audited publishes
# nothing: evidence.py has refused before klt_write_envelope runs.
python3 "${SCRIPT_DIR}/evidence.py" write-record \
  --rid "${RECORD_ID}" --repo-root "${REPO_ROOT}" \
  --envelope "${out}" --request "${req}" --body "${SCRIPT_DIR}/tb_noise.body.spice" \
  --harness-id "${HARNESS_ID}" \
  --out-dir "${SCRATCH}/record" || exit 4

klt_write_envelope "${out}"

EVIDENCE_DIR="${RECORDS_DIR}/${RECORD_ID}"
if ! sg13g2_exclusive_mkdir "${EVIDENCE_DIR}"; then
  echo "run.sh: refusing to overwrite ${EVIDENCE_DIR} -- records are append-only." >&2
  exit 4
fi
for f in "${SCRATCH}"/record/evidence/*; do
  sg13g2_publish_noclobber "${f}" "${EVIDENCE_DIR}/$(basename "${f}")" || exit 4
done
sg13g2_publish_noclobber "${SCRATCH}/record/${RECORD_ID}.record.json" "${RECORDS_DIR}/${RECORD_ID}.record.json" || exit 4
echo "run.sh: wrote records/${RECORD_ID}/ (per-corner log + spectrum) and records/${RECORD_ID}.record.json"
SNAPSHOT_DIR="${REPO_ROOT}/sim/input-noise/netlist-snapshots/${RECORD_ID}"
mkdir -p "${SNAPSHOT_DIR}"
sg13g2_publish_noclobber "${SCRATCH}/record/opamp_core.spice" "${SNAPSHOT_DIR}/opamp_core.spice" || exit 4
echo "run.sh: wrote netlist-snapshots/${RECORD_ID}/opamp_core.spice"
for f in "${RECORD_ID}.csv" "${RECORD_ID}.md"; do
  sg13g2_publish_noclobber "${SCRATCH}/record/${f}" "${BENCH_DIR}/records/${f}" || exit 4
  echo "run.sh: wrote records/${f}"
done

KLT_PROVENANCE_EXTRA=("backend_override=${NOISE_KLT_BACKEND:-none (request field: batch)}")
klt_compare_and_finish --harness-csv "${HARNESS_CSV}"
