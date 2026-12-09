# Work Log Archive — 2026-10

Sections moved byte-for-byte from [WORK_LOG.md](../WORK_LOG.md) by `loom-daemon work-docs archive`.

### 2026-10-09

- **Issue #122** (closed): Auditor Capability Request: Python unavailable for offline signoff validation
- **PR #130**: sim: input-noise bench as a klt sim request (Part of #96, first increment)
- **PR #128**: spec: draft reproducible GDS bounding-box area definition for TBD-12
- **PR #127**: post-layout: klt-sim-based measure command for item 7 (partial; run blocked by batch runner mismatch) (#86)
- **PR #126**: signoff: post-layout pex harness for T1 item 7 (partial, #86)
- **PR #125**: ci: enforce append-only evidence against the previous Git tree
- **PR #120**: ci: run sim/ offline tests and evidence checkers in signoff.yml
- **PR #118**: sim: express the slew-rate bench as a klt sim request (T1 item 5, #95)
- **PR #117**: spec: draft DR-0006 resolving the ICMR row (not ratified)
- **PR #116**: post-layout: klt pex harness for T1 item 7 (#86) - grid NOT run
- **PR #113**: test(signoff): negative controls for check_signoff.py and sync_integrator.py
- **PR #112**: sim: guard MC runners against local grid execution under batch backend
- **PR #109**: signoff: record why T1 item 6 stays unmet; stage offset-MC sample-set (#105)
- **PR #104**: feat(signoff): continuously validate the item 1/9/10 inventory entries
- **PR #103**: integration: synchronize published GDS availability and graded maturity
- **PR #94**: signoff: per-spec-row characterization report from committed evidence (T1 item 8)
- **Issue #115** (closed): spec: select an area definition (resolve TBD-12) now that a DRC-clean routed GDS exists
- **Issue #121** (closed): ci: enforce append-only evidence against the previous Git tree
- **Issue #119** (closed): ci: run the sim/ offline tests and evidence checkers in signoff.yml
- **Issue #114** (closed): spec: resolve the unratified ICMR row -- measured lower bound excludes mid-rail Vcm at 15 of 45 PVT points
- **Issue #111** (closed): signoff: negative-control tests for check_signoff.py and sync_integrator.py
- **Issue #110** (closed): sim: guard MC runners against local grid execution when KLT_SIM_BACKEND=batch
- **Issue #92** (closed): signoff: continuously validate the static audit inventory entries
- **Issue #91** (closed): integration: synchronize published GDS availability and graded maturity
- **Issue #90** (closed): characterization: generate a reproducible per-row report from committed evidence
- **Issue #89** (closed): Auditor guard review: keep literal body=@path rejection
- **PR #115**: sim: atomic record-id reservation in sim_record_paths (#113)
- **PR #111**: test: unit-test layout/lvs_reference.py partition and card-rewrite invariants
- **PR #110**: ci: add pinned ShellCheck shell-lint job (#105)
- **PR #107**: test: unit-test parse_core_envelope.py against a trimmed wrdata fixture
- **PR #99**: sim: validate committed-DUT variant reports and summarize ratified-row coverage
- **PR #98**: ci: run vendored-model provenance check in signoff workflow
- **PR #96**: Consolidate duplicated RF helpers in the core-envelope postprocessors
- **PR #93**: ci: layout-citation scope guard in the signoff drift check (#80)
- **PR #92**: ci: netlist-freshness gate for lna.sch vs committed netlist (#88)
- **PR #91**: ci: layout-freshness gate for committed layout evidence
- **PR #85**: ci: replay the committed core-envelope derivation against retained RF data
- **PR #74**: sim: preflight klt >= 0.7.0 for the inductor-variant campaign (#72)
- **PR #71**: docs: add a 'Reproducing the results' index to the top-level README
- **PR #65**: test: unit tests and CI job for lna-characterization reduction code
- **Issue #113** (closed): sim: reserve record IDs atomically to prevent same-second evidence collisions
- **Issue #108** (closed): ci: add a single local runner that mirrors the signoff.yml checks
- **Issue #109** (closed): test: unit-test layout/lvs_reference.py partition and card-rewrite invariants
- **Issue #105** (closed): ci: add a shellcheck lint job for the sim runners and check scripts
- **Issue #104** (closed): test: unit-test parse_core_envelope.py against a trimmed wrdata fixture
- **Issue #101** (closed): tests: unit-test hbt-characterization/rederive_nf_fixed_t0.py (fixed-T0 NF correction) and run it in CI
- **Issue #87** (closed): sim: validate committed-DUT variant reports and summarize ratified-row coverage
- **Issue #94** (closed): Consolidate duplicated RF helpers in the core-envelope postprocessors
- **Issue #79** (closed): Auditor: refine unresolved-variable confinement guard for temporary LVS diagnostics
- **Issue #80** (closed): signoff: enforce the partial-layout scope guard before accepting met block rows
- **Issue #88** (closed): ci: check the committed netlist's device inventory against design/lna.sch, and drop the leaked local sch_path
- **Issue #86** (closed): ci: layout evidence freshness gate (GDS hash vs provenance, regenerated LVS reference vs committed)
- **Issue #83** (closed): ci: replay the committed core-envelope derivation against retained RF data
- **Issue #67** (closed): ci: enforce the sim/ append-only rule mechanically (fail PRs that modify or delete committed records)
- **Issue #66** (closed): Dedupe PVT corner->section tables repeated across sim run scripts
- **Issue #63** (closed): layout: bring up the klt layout/DRC/LVS flow on the core + bias island (T1 items 2, 3, 4)
- **Issue #75** (closed): ci: mechanically check that record ids cited in docs resolve to committed sim/ evidence
- **Issue #72** (closed): sim: pin and preflight the klt version floor for the inductor-variant campaign (currently prose only)
- **Issue #69** (closed): docs: add a 'Reproducing the results' index to the top-level README (T1 items 9 and 10)

### 2026-10-08

- **PR #88**: signoff: bind T1 items 1, 9 and 10 to audited artifacts (klt 3a75c3ae)
- **Issue #84** (closed): signoff: bind T1 items 1, 9 and 10 to audited artifacts (klayout-tools#2718 landed)
- **PR #62**: spec: correct NF and Gain disclosure notes per decision record 0004, Option A
- **PR #60**: sim: stamped EM inductor model and lossy-inductor variant bench (issue #56, partial: 45-cell run blocked on fleet klt)

### 2026-10-03

- **Issue #71** (closed): Retire the scaffold_smoke fixture: its DRC coverage is a strict subset of opamp_core's, and nothing cites it
- **PR #81**: Retire scaffold_smoke fixture; relocate DRC-deck negative control

