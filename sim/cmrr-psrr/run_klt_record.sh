#!/usr/bin/env bash
# Cold-start invocation:
#
#   export PDK_ROOT=/path/to/ihp-open-pdk   # parent dir containing ihp-sg13g2/
#   export PDK=ihp-sg13g2
#   sim/cmrr-psrr/run_klt_record.sh
#
# The batch CMRR/PSRR record the characterization report selects (issue #514).
# Runs the two direct decks on the batch fleet through their own runners
# (klt/run_direct.sh: PSRR, klt/run_cmrr_direct.sh: CMRR; each gates its
# envelope and waits for fleet capacity, and neither falls back to a local
# grid), then summarizes the pair those runners checked into
#
#   records/<cmrr-envelope-id>.csv and records/<cmrr-envelope-id>.md
#
# with klt/summarize_batch.py. Append-only: an existing record id is never
# overwritten. The characterization report re-derives every cell from the
# pinned envelopes (definition check cmrr_psrr_klt_audit); selecting the new
# record there is a deliberate edit of signoff/characterization/selection.json.
#
# Each fixed baseline (the two-envelope join, the harness record) is compared
# only when it simulated the envelope's circuit (issue #716). A changed design
# netlist still gets its record: the comparators' records and the record .md
# state what was not compared, and the netlist that was simulated is published
# as netlist-snapshots/<record-id>/opamp_core.spice, named in the .md.
#
# Set SKIP_RUN=1 to summarize the already committed newest envelopes without
# submitting anything. To publish a revised summary of the same envelopes,
# set RECORD_ID to a fresh record ID; the default is the CMRR envelope ID.
#
# Exit status: 0 record written; 1 summarize failed or the record id is taken
# (nothing written); 2 an envelope is missing; 3, 4 or 5 a runner stopped
# before any record (its own exit status, kept by `set -e`).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KLT_RECORDS="${SCRIPT_DIR}/klt/records"

scratch_root="$(cd -- "${TMPDIR:-/tmp}" && pwd)"
SCRATCH="$(mktemp -d "${scratch_root}/cmrr-psrr-record.XXXXXXXX")"
trap 'rm -rf -- "${SCRATCH}"' EXIT
trap 'exit 1' INT TERM
if [[ "${SKIP_RUN:-0}" == "1" ]]; then
  CMRR_ENV="$(find "${KLT_RECORDS}" -name '*.cmrr.sim.json' | sort | tail -1)"
  PSRR_ENV="$(find "${KLT_RECORDS}" -name '*.direct.sim.json' | sort | tail -1)"
else
  KLT_ENVELOPE_PATH_FILE="${SCRATCH}/psrr.path" "${SCRIPT_DIR}/klt/run_direct.sh"
  PSRR_ENV="$(< "${SCRATCH}/psrr.path")"
  CMRR_PSRR_DIRECT_ENVELOPE="${PSRR_ENV}" KLT_ENVELOPE_PATH_FILE="${SCRATCH}/cmrr.path" \
    "${SCRIPT_DIR}/klt/run_cmrr_direct.sh"
  CMRR_ENV="$(< "${SCRATCH}/cmrr.path")"
fi
if [[ -z "${CMRR_ENV}" || -z "${PSRR_ENV}" ]]; then
  echo "error: no CMRR and/or PSRR direct envelope under ${KLT_RECORDS}" >&2
  exit 2
fi
RECORD_ID="${RECORD_ID:-$(basename "${CMRR_ENV}" .cmrr.sim.json)}"
if [[ ! "${RECORD_ID}" =~ ^[[:alnum:]_-][[:alnum:]_.-]*$ ]]; then
  echo "error: invalid record id: ${RECORD_ID}" >&2
  exit 1
fi
# shellcheck source=../record-paths.sh
source "${SCRIPT_DIR}/../record-paths.sh"
RECORDS_DIR="${SCRIPT_DIR}/records"
OUT="${RECORDS_DIR}/${RECORD_ID}"
SNAPSHOT_OUT="${SCRIPT_DIR}/netlist-snapshots/${RECORD_ID}"
RESERVATION="${RECORDS_DIR}/.reserve-${RECORD_ID}"
mkdir -p "${RECORDS_DIR}"
if ! sg13g2_exclusive_mkdir "${RESERVATION}"; then
  echo "error: record ${RECORD_ID} is reserved by another writer" >&2
  exit 1
fi
trap 'rm -rf -- "${SCRATCH}"; rmdir -- "${RESERVATION}"' EXIT
if [[ -e "${OUT}.csv" || -L "${OUT}.csv" || -e "${OUT}.md" || -L "${OUT}.md" \
      || -e "${SNAPSHOT_OUT}" || -L "${SNAPSHOT_OUT}" ]]; then
  echo "error: record ${RECORD_ID} already exists; records are append-only" >&2
  exit 1
fi
python3 "${SCRIPT_DIR}/klt/summarize_batch.py" "${CMRR_ENV}" "${PSRR_ENV}" \
  "${SCRATCH}/record.csv" "${SCRATCH}/record.md" "${RECORD_ID}" "${SCRATCH}/snapshot"
# Finish the short link operations (or their rollback) if interrupted.
trap '' INT TERM
discard_snapshot() {
  if [[ -d "${SNAPSHOT_OUT}" ]]; then
    rm -- "${SNAPSHOT_OUT}/opamp_core.spice"
    rmdir -- "${SNAPSHOT_OUT}"
  fi
}
if [[ -d "${SCRATCH}/snapshot" ]]; then
  mkdir -p "${SCRIPT_DIR}/netlist-snapshots"
  if ! sg13g2_exclusive_mkdir "${SNAPSHOT_OUT}"; then
    echo "error: netlist snapshot ${SNAPSHOT_OUT} already exists; records are append-only" >&2
    exit 1
  fi
  if ! sg13g2_publish_noclobber "${SCRATCH}/snapshot/opamp_core.spice" "${SNAPSHOT_OUT}/opamp_core.spice"; then
    discard_snapshot
    exit 1
  fi
fi
if ! sg13g2_publish_noclobber "${SCRATCH}/record.csv" "${OUT}.csv"; then
  discard_snapshot
  exit 1
fi
if ! sg13g2_publish_noclobber "${SCRATCH}/record.md" "${OUT}.md"; then
  unlink "${OUT}.csv"
  discard_snapshot
  exit 1
fi
echo "wrote ${OUT}.csv and ${OUT}.md"
