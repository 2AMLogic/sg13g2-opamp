#!/usr/bin/env bash
# Shared by pnpm check:ci and the signoff job before it installs klt.
# Run from the repo root with Bash, Python 3 (stdlib) and Git.
set -euo pipefail

group() {
  group_name="$1"
  echo "== ${group_name}"
}
trap 'echo "FAILED: ${group_name}" >&2' ERR

# Check manifest shape, artifact pins and record consistency. This also
# re-derives the item 8 characterization report from the selected sim/ records.
group "Signoff manifest, pins and records"
python3 signoff/check_signoff.py

# Two PRs can pass independently but break a helper's callers when merged
# (#734). Check resolvable calls across sim, signoff, scripts, layout and
# design. The merge gate runs this command directly (docs/ci-merge-policy.md).
group "Python call signatures"
python3 scripts/check_call_signatures.py

# The item 1/9/10 envelopes bind inventory bytes. Check what they name too:
# paths, executable runners and shell syntax, templates, records and headings.
group "Design, testbench and hygiene inventories"
python3 signoff/check_inventories.py

# A new signoff record changes the integrator view's counts, record and GDS
# path. Refresh these managed fields with sync_integrator.py --update.
group "Integrator view freshness"
python3 signoff/sync_integrator.py --check

# Sync leaves ports and ratified rows alone. Check those against the symbol
# and the anchored bounds in spec/target-spec.md.
group "Integrator ports and ratified bounds"
python3 -I signoff/check_integrator_contract.py

# Discover test_*.py per directory so hyphenated benches and new suites run.
# test_post_layout.py covers check_bounds.py, which needs a PEX report to run
# directly. The evidence writer tests use a stubbed klt.
group "Bench negative controls and evidence tests"
bash sim/tools/run-offline-tests.sh sim

# Both Monte Carlo runners must refuse a batch worker's local grid before
# preflight. This shell control and the ICMR audit are outside unittest.
group "grid-guard refusal controls"
bash sim/tools/test-grid-guard.sh

# Validate the committed ICMR grid against its evidence without simulation.
group "ICMR evidence checker"
python3 sim/input-cmr/check_icmr_evidence.py

# Rebuild the sample set byte for byte, catching drift even if the committed
# draws CSV is unchanged.
group "Offset yield-input sample set"
python3 -I signoff/yield-inputs/offset_draws_to_sampleset.py --check

# Per-directory discovery includes checker and regeneration fixtures,
# characterization and the yield-inputs converter (a non-package directory).
group "Signoff offline tests"
bash sim/tools/run-offline-tests.sh signoff

# Exercise the signature and artifact checks, including their negative cases.
group "Repository script tests"
bash sim/tools/run-offline-tests.sh scripts

# New evidence lives in the fleet store (manifests/README.md). Check the
# schema and artifact: URIs, rejecting storage locations and tracked payloads.
group "Artifact manifests"
python3 -I scripts/check_artifact_manifests.py
