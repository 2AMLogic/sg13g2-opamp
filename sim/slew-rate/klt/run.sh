#!/usr/bin/env bash
# Cold-start invocation:
#
#   export PDK_ROOT=/path/to/ihp-open-pdk   # parent dir containing ihp-sg13g2/
#   export PDK=ihp-sg13g2
#   sim/tools/build-osdi.sh                 # one-time: build the OSDI models
#   sim/slew-rate/klt/run.sh
#
# The slew-rate bench (sim/slew-rate/) expressed as a `klt sim` request
# (issue #95): runs slew.request.json over the ratified 45-point grid, gates
# the envelope with compare.py's `validate`, and only then writes it,
# unmodified, as
#
#   records/<UTC YYYYmmdd-HHMMSS>-<short sha>.sim.json
#
# followed by compare.py's join against the harness record of the same bench,
#
#   records/<id>.compare.json
#
# One envelope (the whole bench is one transient analysis, unlike
# sim/open-loop-ac/klt/'s AC + OP pair).
#
# The summary record (issue #497). The envelope alone is not a record the
# signoff characterization report can select: a selection entry needs a CSV,
# a Markdown twin and a DUT netlist snapshot. klt/run.sh therefore derives
# them from the envelope through ../slew_post.py (`write-record`: both edge
# rates from the four measured window crossings, the four validity flags from
# the reported quantities and the request's limits -- the derivation
# signoff/characterization's slew_klt_audit re-applies) and publishes, before
# the harness comparison runs,
#
#   records/<id>.csv, records/<id>.md        (sim/slew-rate/records/)
#   netlist-snapshots/<id>/opamp_core.spice  the DUT the run simulated
#   klt/records/<id>.record.json             the record's selection entry
#
# so a changed DUT whose numbers disagree with the old harness record still
# gets its record; that disagreement is the comparison's exit 5, reported
# after the fact, never a gate on the record.
#
# Backend: the request declares `"backend": "batch"` (2am's EDA batch fleet):
# 45 transient corners is a grid, and grids do not run on shared dispatch
# hosts. Set SLEW_KLT_BACKEND=local (or local-parallel) on a machine where
# running the grid locally is appropriate; it is passed to klt as --backend.
# KLT selects the klt executable (default: `klt` on PATH), e.g.
# KLT="uvx --from klayout-tools==X.Y.Z klt" to match a fleet runner. On the
# batch backend the record's PDK/OSDI identity is the fleet runner's own
# report in the envelope (issue #428); the submitting host needs neither built
# OSDI models nor ngspice -- only the PDK path klt resolves models through.
#
# Exit status: 0 records written; 3 preflight failed (PDK/klt missing, or a
# local backend without OSDI/ngspice -- nothing written); 4 the run produced
# no gradable envelope, or none that could be minted into a summary record
# (PDK/model identity drifted during the run, issue #209; klt error,
# errored/inconclusive corner, incomplete coverage; a DUT or bench body that
# is not the one the envelope simulated; a request without the limits the
# flags are derived from -- nothing written to records/, the raw output is
# kept in a scratch dir named on stderr); 5 records written but compare.py
# found a point outside tolerance or an unexplained bound-verdict
# disagreement (see the compare.json it wrote -- reported, never hidden). The
# envelope's own pass/fail verdict does not change the exit status: a
# ratified bound missed at some corner is a result, recorded as such.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SIM_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BENCH_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${SIM_DIR}/.." && pwd)"

req="${SCRIPT_DIR}/slew.request.json"

# Which machine simulates decides which identity the record can carry, so the
# backend is settled (the one rule klt itself applies) BEFORE preflight:
# sim/preflight.sh reads KLT_RUNNER_IDENTITY and skips the host's OSDI
# build-manifest and ngspice guards for the batch grid (issue #428), as
# sim/input-noise/klt/run.sh and sim/input-offset/klt/run.sh do. The override
# reaches klt as the --backend flag the shared request helper joins on.
# shellcheck source=/dev/null
source "${SIM_DIR}/tools/klt_backend.sh"
if [[ -n "${SLEW_KLT_BACKEND:-}" ]]; then
  klt_select_backend "${req}" --backend "${SLEW_KLT_BACKEND}"
else
  klt_select_backend "${req}"
fi

# shellcheck source=/dev/null
source "${SIM_DIR}/preflight.sh"
sg13g2_preflight_require_netlist
# shellcheck source=/dev/null
source "${SIM_DIR}/tools/klt_run_common.sh"

klt_check_client

HARNESS_ID="20260918-210216-90844d2"
HARNESS_CSV="sim/slew-rate/records/${HARNESS_ID}.csv"
HARNESS_TRAN_DIR="sim/slew-rate/corners/${HARNESS_ID}"

klt_begin_record slew

out="${SCRATCH}/slew.sim.json"
klt_run_request_with_backend "${SLEW_KLT_BACKEND:-}" "${req}" "${out}" "${SCRATCH}/slew.stderr"
klt_validate_envelope "${out}"
klt_require_complete

# Derive the summary record from the envelope BEFORE anything is published: a
# run that cannot be minted into a record the signoff audit would accept
# publishes nothing (slew_post.py has refused before klt_write_envelope runs).
python3 "${BENCH_DIR}/slew_post.py" write-record \
  --rid "${RECORD_ID}" --repo-root "${REPO_ROOT}" \
  --envelope "${out}" --request "${req}" --body "${SCRIPT_DIR}/tb_slew.body.spice" \
  --harness-id "${HARNESS_ID}" \
  --out-dir "${SCRATCH}/record" || exit 4

klt_write_envelope "${out}"

SNAPSHOT_REL="sim/slew-rate/netlist-snapshots/${RECORD_ID}/opamp_core.spice"
mkdir -p "${REPO_ROOT}/$(dirname "${SNAPSHOT_REL}")"
sg13g2_publish_noclobber "${SCRATCH}/record/opamp_core.spice" "${REPO_ROOT}/${SNAPSHOT_REL}" || exit 4
echo "run.sh: wrote ${SNAPSHOT_REL}"
for f in "${RECORD_ID}.csv" "${RECORD_ID}.md"; do
  sg13g2_publish_noclobber "${SCRATCH}/record/${f}" "${BENCH_DIR}/records/${f}" || exit 4
  echo "run.sh: wrote records/${f}"
done
sg13g2_publish_noclobber "${SCRATCH}/record/${RECORD_ID}.record.json" "${RECORDS_DIR}/${RECORD_ID}.record.json" || exit 4
echo "run.sh: wrote records/${RECORD_ID}.record.json (the selection entry)"

KLT_PROVENANCE_EXTRA=("backend_override=${SLEW_KLT_BACKEND:-none (request field: batch)}")
klt_compare_and_finish \
  --harness-csv "${HARNESS_CSV}" \
  --harness-tran-dir "${HARNESS_TRAN_DIR}"
