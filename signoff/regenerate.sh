#!/usr/bin/env bash
#
# Re-grade this block's T1 evidence and mint a new verdict of record.
#
#   bash signoff/regenerate.sh            # write signoff/reports/<record-id>.signoff.json
#   bash signoff/regenerate.sh --dry-run  # print the text report, write nothing
#
# Runs `klt signoff --manifest signoff/block-manifest.json` through the klt
# launcher signoff/check_signoff.py selects (`--print-klt-command`): by default
# the revision pinned in signoff/klt-pin.txt via `uvx`, so a `klt` on PATH never
# grades; KLT_SIGNOFF_CMD overrides it. Needs network on first run (uvx caches
# afterwards); needs no PDK, no ngspice and no klayout install of its own.
#
# Records are append-only evidence, exactly like sim/*/records: this script
# adds a file, never rewrites one. The record id is
# <UTC yyyymmdd>-<UTC HHMMSS>-<short sha of HEAD>, so the record says which
# commit's artifacts it graded.
#
# The record is graded into a staging file, validated, then hard-linked into
# place: a failed or malformed run publishes nothing (issue #158).
#
# Exit codes: 0 report written (or printed), 1 klt failed / record refused.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

DRY_RUN=0
for arg in "$@"; do
  case "${arg}" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help) sed -n '2,18p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown option: ${arg}" >&2; exit 1 ;;
  esac
done

KLT_CMD="$(python3 signoff/check_signoff.py --print-klt-command)" || exit 1
read -r -a KLT <<<"${KLT_CMD}"

# `klt signoff --manifest` exits 3 when the block is not yet T1 (at least one
# item `unmet`) and 0 only at full T1 -- both mean "the report rendered".
# Anything else (1 unreadable manifest/tier doc, 2 usage) is a real failure.
# Treating 3 as failure here would make this script unrunnable on exactly the
# blocks it exists to measure.
run_klt() {
  local rc=0
  "${KLT[@]}" "$@" || rc=$?
  if [ "${rc}" -ne 0 ] && [ "${rc}" -ne 3 ]; then
    echo "klt signoff failed (exit ${rc})" >&2
    exit 1
  fi
}

echo "== klt signoff (${KLT_CMD}) =="
run_klt signoff --manifest signoff/block-manifest.json

if [ "${DRY_RUN}" -eq 1 ]; then
  echo
  echo "--dry-run: no record written"
  exit 0
fi

RECORD_ID="$(date -u +%Y%m%d-%H%M%S)-$(git rev-parse --short=7 HEAD)"
OUT="signoff/reports/${RECORD_ID}.signoff.json"
mkdir -p signoff/reports
# Fast-fail only; the atomic refusal is the hard link below.
if [ -e "${OUT}" ]; then
  echo "refusing to overwrite existing record ${OUT}" >&2
  exit 1
fi

# Grade into a staging file the checker's *.signoff.json glob can never match,
# validate it, and only then publish it. A failed or malformed JSON pass leaves
# signoff/reports/ untouched, and `ln` (EEXIST on an existing destination)
# makes publication atomic and non-clobbering even against a concurrent run
# that picked the same record id.
TMP="$(mktemp "signoff/reports/.staging.XXXXXX")"
trap 'rm -f -- "${TMP}"' EXIT
trap 'exit 1' INT TERM

rc=0
"${KLT[@]}" signoff --manifest signoff/block-manifest.json --format json >"${TMP}" || rc=$?
if [ "${rc}" -ne 0 ] && [ "${rc}" -ne 3 ]; then
  echo "klt signoff --format json failed (exit ${rc}); no record written" >&2
  exit 1
fi

if ! python3 -I - "${TMP}" <<'PY'
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        d = json.load(f)
except (OSError, ValueError) as e:
    sys.exit(f"invalid JSON report: {e}")
n = d.get("t1_item_count") if isinstance(d, dict) else None
ok = (
    isinstance(d, dict)
    and "block" in d
    and "kind" in d
    and isinstance(d.get("items"), list) and len(d["items"]) > 0
    and isinstance(n, int) and not isinstance(n, bool)
)
if not ok:
    sys.exit("report lacks block/kind/non-empty items/integer t1_item_count")
PY
then
  echo "klt signoff JSON failed validation; no record written" >&2
  exit 1
fi

if ! ln "${TMP}" "${OUT}" 2>/dev/null; then
  echo "refusing to overwrite existing record ${OUT}" >&2
  exit 1
fi
echo
echo "wrote ${OUT}"
echo "next: python3 signoff/check_signoff.py --run-klt"
