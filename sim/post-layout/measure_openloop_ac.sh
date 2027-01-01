#!/usr/bin/env bash
#
# `klt pex --measure-command` target: the open-loop AC bench (T1 item 7).
#
#   sim/post-layout/measure_openloop_ac.sh <dut-netlist>
#
# Measures the given device-under-test netlist with the committed open-loop AC
# bench (sim/open-loop-ac/klt/, the `klt sim` form of
# sim/open-loop-ac/testbench/tb_openloop_ac.spice.tmpl) over the ratified
# 45-point grid (cornerMOSlv.lib mos_tt/ss/ff/sf/fs x -40/27/125 C x
# 1.08/1.20/1.32 V, CL = 2 pF [DR-1]) and prints, on stdout and nowhere else,
# the measurement document `klt pex` expects:
#
#   {"corners": [{"corner_id": "mos_tt/1.20V/27C",
#                 "measurements": [{"name": "av0_db", "value": ..}, ...]}]}
#
# Four rows per corner -- av0_db, gbw_hz, pm_deg, iq_a (total Vdd current,
# incl. the external 10 uA ibias reference) -- i.e. the spec/target-spec.md
# Sec 2 rows DC gain, GBW, phase margin and quiescent power. klt pex computes
# every schematic-vs-extracted delta itself; the bounds are checked by
# sim/post-layout/check_bounds.py.
#
# The grid is NOT looped here. It is two `klt sim` requests (an AC analysis and
# an OP analysis -- klt sim runs one analysis per corner) whose corners go to
# whatever backend the request declares ("batch": the Spot fleet), submitted
# through the shared klt_run_request (sim/tools/klt_run_common.sh), like every
# sim/<bench>/klt/run.sh (issue #629). A new batch submission therefore waits
# for fleet capacity: `--wait-for-capacity ${KLT_CAPACITY_WAIT_S:-600}` (issue
# #484) has the client retry a vCPU-budgeted refusal (batch_no_capacity) with
# backoff for up to that long, so each submission can take up to 600 s beyond
# the simulation itself; KLT_CAPACITY_WAIT_S=0 is a single attempt. This script
# never launches ngspice itself, so there is no local-grid path to refuse.
# Override with KLT_PEX_SIM_BACKEND=local|local-parallel on a box where a local
# grid is appropriate (no batch-only flag is then sent);
# SG13G2_PEX_POINTS="mos_tt:27:1.20" restricts the grid to one point (a debug
# probe). KLT selects the klt executable (default `klt`).
#
# Loud, never partial: an `error` or unknown corner status, a missing value, a
# corner or measurement the generated request asks for that is absent, a refused or failed submit, an envelope-level error,
# or a non-regulating DC point exits 1 with NO document on stdout -- an
# unmeasured leg must not read as a measured one. The one exception (issue
# #768) is a corner `klt sim` graded `inconclusive` (exit 4; e.g. a DC point
# reached by source stepping after gmin stepping failed, which the bench's
# fail_on_diagnostic refuses to grade): the leg was measured, so the document
# is written with that corner's rows `value: null` and a `message` naming the
# leg and the diagnostic. `klt pex` grades such a row `error`, never a pass,
# and exits 4 with the report, which run_pex.sh keeps. On a klt sim exit 4,
# `klt_measure.py accept` checks the envelope for that leg. The bench and its
# known GBW interpolation bias are described in sim/post-layout/README.md.
#
# Environment (all optional): KLT_PEX_ARTIFACTS_DIR (kept requests/envelopes;
# default a temp dir), KLT_PEX_SIDE (label only).

set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 <dut-netlist>" >&2
  exit 2
fi
NAME="$(basename "$0")"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# PDK / PDK_ROOT resolution only (klt sim resolves the models through them).
# shellcheck source=/dev/null
source "${REPO_ROOT}/sim/env.sh" >&2
# shellcheck source=/dev/null
source "${REPO_ROOT}/sim/tools/klt_run_common.sh"

read -r -a KLT_CMD <<< "${KLT:-klt}"
command -v "${KLT_CMD[0]}" >/dev/null 2>&1 || { echo "${NAME}: klt not found (${KLT_CMD[*]})" >&2; exit 1; }

ART="${KLT_PEX_ARTIFACTS_DIR:-$(mktemp -d)}"
mkdir -p "${ART}"
python3 -I "${SCRIPT_DIR}/klt_measure.py" build "$1" "${ART}"

# klt resolves repo-relative netlist/model paths from the invoking directory.
cd "${REPO_ROOT}"
# klt pex holds an outdir lock on the tree KLT_PEX_ARTIFACTS_DIR lives in, and
# klt sim refuses to write its default `.klt/sim` next to the request inside it
# (outdir_locked). Point -o at a scratch dir outside that tree.
SIMOUT="$(mktemp -d "${TMPDIR:-/tmp}/klt-pex-sim.XXXXXX")"
trap 'rm -rf "${SIMOUT}"' EXIT
for kind in ac op; do
  # Keep the shared helper's command log off the measurement document's stdout.
  envelope="${ART}/${kind}.envelope.json"
  klt_run_request "${ART}/openloop_${kind}.request.json" "${envelope}" \
    "${ART}/${kind}.stderr" -o "${SIMOUT}/${kind}" 1>&2
  case "${KLT_SIM_RC}" in
    0|3) continue ;;
    4)
      if python3 -I "${SCRIPT_DIR}/klt_measure.py" accept "${kind}" \
          "${ART}/openloop_${kind}.request.json" "${envelope}" >&2; then
        echo "${NAME}: klt sim (${kind}) envelope carried -- inconclusive corners go to the document as null rows (issue #768)." >&2
        continue
      fi
      ;;
  esac
  echo "${NAME}: klt sim (${kind}) produced no gradable envelope -- no measurement document." >&2
  python3 -I - "${envelope}" >&2 <<'PY' || true
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    sys.exit()
if "error" in d:
    print("  error:", d["error"].get("message"))
for c in (d.get("corners") or [])[:1]:
    for x in c.get("diagnostics", []):
        print("  diagnostic:", x.get("code"), x.get("runner_code", ""), "-", x.get("message", "")[:400])
PY
  exit 1
done

python3 -I "${SCRIPT_DIR}/klt_measure.py" convert \
  "${ART}/openloop_ac.request.json" "${ART}/openloop_op.request.json" \
  "${ART}/ac.envelope.json" "${ART}/op.envelope.json"
