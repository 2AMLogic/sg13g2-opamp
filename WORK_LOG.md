# Work Log

<!-- Maintained by the Loom Guide role. Newest entries first. -->

## Archives

- [2026-10](work_log/WORK_LOG_2026-10.md)
- [2026-09](work_log/WORK_LOG_2026-09.md)

## Entries

### 2026-12-07

- **PR #625**: docs: add guard checkpoint confinement report and repro script
- **PR #633**: fix: remove placeholder lint and broken worktree scripts
- **PR #636**: chore(loom): resync installed Loom to v0.20.101
- **PR #641**: refactor(sim): share pinned-bound envelope validation
- **PR #644**: perf(sim): decode batch swing waveforms directly, not via wrdata text
- **PR #646**: refactor: move shared env-identity sidecar checks into verify
- **PR #637**: docs(spec): record DR-0015 — superseded MC records, UNVERIFIED rows on the drawn netlist
- **PR #632**: refactor: route open-loop klt record submissions via klt_run_request
- **PR #631**: fix(sim): submit measure_openloop_ac.sh through klt_run_request
- **PR #643**: test(sim): fold input-cmr klt suite onto the shared refusal mixins
- **PR #645**: fix: gate open-loop klt record envelopes through the shared kit
- **PR #634**: feat: add historical record declarations and UNVERIFIED verdict
- **PR #655**: chore(loom): resync installed Loom to v0.20.103
- **PR #651**: ci: run design offline tests through the shared fail-closed runner
- **PR #656**: refactor(signoff): read regenerate.sh's klt launcher from check_signoff.py
- **PR #660**: refactor(sim): run the ICMR nominal and grid modes through one record pipeline
- **PR #657**: docs: restate the join-rule rationale on the historical declaration
- **PR #661**: fix(klt_envelope): report malformed corner temperature_c as InputError
- **Issue #326** (closed): decision: how do the offset-MC and CMRR-mismatch-MC rows follow the drawn-fingering netlist change (#237)
- **Issue #626** (closed): Share the capacity-wait policy in the schematic open-loop record runner
- **Issue #627** (closed): Share pinned-bound validation between input common-mode and output swing
- **Issue #630** (closed): Remove the dangling worktree:return entry and the exit-0 lint stub from package.json
- **Issue #639** (closed): Decode batch swing waveforms without a wrdata text round trip
- **Issue #640** (closed): Share the common environment-sidecar verification checks
- **Issue #629** (closed): Move measure_openloop_ac.sh onto klt_run_request: last batch submitter with no capacity wait and no test
- **Issue #638** (closed): test(sim): input-cmr klt suite re-transcribes the shared envelope refusals; mix in EnvelopeControlMixin and HarnessCsvControlMixin
- **Issue #635** (closed): Fold summarize_klt.py's hand-rolled klt envelope gate onto sim/tools/klt_envelope.py (the last sim-side reader outside the shared kit)
- **Issue #628** (closed): characterization: keep the two Monte Carlo records as superseded lumped-netlist evidence and grade their rows UNVERIFIED across the netlist change (DR-0015)
- **Issue #650** (closed): Use the shared offline test runner for design comparison tests
- **Issue #648** (closed): signoff: regenerate.sh builds its own pinned-klt launcher; read it from check_signoff.py's klt_command so the mint and the re-grade share one rule
- **Issue #652** (closed): Share the ICMR nominal and grid record pipeline
- **Issue #653** (closed): characterization README: the join-rule rationale is stale now that an mc_samples Av0 source's errors reach its consumer
- **Issue #654** (closed): klt_envelope: null temperature_c escapes index_envelope as TypeError instead of InputError

### 2026-12-05

- **PR #621**: chore(loom): resync installed Loom to v0.20.92
- **PR #620**: Install Repo Skills 0.27.8

### 2026-12-04

- **PR #618**: refactor(sim): share the output-swing audit cell mapping between batch and signoff
- **PR #614**: fix(sim): use batch runner identity and klt receipt digest in swing grid
- **PR #615**: test: reuse committed report in noise, slew, and swing audit checks
- **PR #613**: chore(loom): resync installed Loom to v0.20.87
- **Issue #617** (closed): Share the output-swing audit column mapping between batch and signoff
- **Issue #610** (closed): Reuse the committed report in six read-only characterization tests

### 2026-12-03

- **PR #604**: fix(sim): take a batch record's OSDI identity from the runner's reported digests
- **PR #565**: docs(spec): reconcile PSRR/CMRR evidence citations with the AC-grounded batch record (DR-0014)
- **PR #601**: fix: share offset crossing validation and skip invalid coarse points
- **PR #596**: refactor: split characterization loaders into raw and batch KLT modules
- **PR #595**: test: skip evidence copies for read-only characterization controls
- **PR #590**: fix: gate offset MC negative control on all N control draws passing
- **Issue #428** (closed): sim preflight: on batch-fleet runs take OSDI identity from the runner-reported digests, not a locally built .build-manifest, then write the #325 input-cmr record
- **Issue #539** (closed): Reconcile spec/target-spec.md §2 PSRR/CMRR prose (and the PSRR bound's basis) with the batch CMRR/PSRR evidence
- **Issue #600** (closed): Share the input-offset crossing parser between the coarse sweep and Monte Carlo
- **Issue #594** (closed): Split signoff/characterization/records.py (2,071 lines) into batch-KLT, raw-artifact, and core record modules
- **Issue #591** (closed): Use InPlaceEvidence (or no fixture) for 77 read-only and selection-only tests in signoff/characterization/test_generate.py
- **Issue #588** (closed): Check every offset Monte Carlo control draw before reporting zero spread

### 2026-12-02

- **PR #584**: test: restore evidence in place instead of fresh Fixture per subTest
- **PR #582**: test: read committed evidence in place for the read-only LoadCondition controls
- **PR #579**: test: build selection-validation controls from a temp selection, not evidence fixtures
- **PR #577**: refactor: consolidate remaining batch-KLT and referenced-record helpers
- **PR #575**: test: deduplicate CmrrPsrrKltAudit controls and Fixture copies
- **Issue #583** (closed): Eliminate 97 redundant Fixture() copies across 21 subTest and audit tests in signoff/characterization/test_generate.py
- **Issue #581** (closed): Avoid copying the evidence tree in nine read-only LoadCondition tests
- **Issue #578** (closed): Remove full evidence copies from three selection-validation tests
- **Issue #576** (closed): Factor remaining duplicated batch-KLT and referenced-record helpers in signoff/characterization/records.py and selection.py
- **Issue #572** (closed): Deduplicate CmrrPsrrKltAudit helpers, shared batch-pin controls, and 124 redundant Fixture() copies in signoff/characterization/test_generate.py

### 2026-12-01

- **PR #566**: chore(loom): resync installed Loom to v0.20.59

### 2026-11-30

- **PR #563**: chore: resync installed Loom surfaces

### 2026-11-27

- **PR #562**: test: restore PEX point selection in shared Rz scratch setup
- **PR #560**: fix: fail gm/ID sweep checks on missing device-length coverage
- **PR #558**: test: share batch KLT envelope audit controls across three families
- **PR #557**: fix: reject incomplete waveforms in the slew comparison
- **PR #554**: fix(signoff): render the swing audit rule and provenance cell for swing_two_pass evidence
- **PR #553**: feat(sim): capture and replay crossing-centred swing grids
- **PR #552**: fix: dispatch selection pin validation via POPULATION_VALIDATORS
- **PR #551**: test: reuse slew batch artifact setup and reset fixtures once
- **PR #538**: feat(signoff): admit batch two-pass swing evidence via swing_raw_audit
- **PR #528**: characterization: bind batch CMRR/PSRR envelopes behind a cmrr_psrr_klt audit
- **Issue #561** (closed): Share the post-layout scratch fixture and restore SG13G2_PEX_POINTS after tests
- **Issue #559** (closed): Consolidate gm/ID sanity checks so missing overdrive coverage fails the sweep
- **Issue #556** (closed): Deduplicate generic batch klt sim negative controls and helpers in signoff/characterization/test_generate.py
- **Issue #555** (closed): Reuse the slew waveform parser so incomplete samples fail the KLT comparison
- **Issue #549** (closed): signoff: POPULATION_AUDITS coverage is asserted against a hard-coded set, so a new pin kind can be pinned-and-ignored
- **Issue #548** (closed): Remove redundant fixture copies from SlewKltAudit
- **Issue #541** (closed): Report renderer does not know swing_two_pass: audit-rule paragraph and provenance cell drop out
- **Issue #514** (closed): Bind batch CMRR and PSRR envelopes into the cmrr-psrr characterization record
- **Issue #505** (closed): Measure systematic CMRR and PSRR+ for the same DUT on the batch fleet

### 2026-11-26

- **PR #544**: refactor: share batch klt envelope validation helpers and drop dead constants
- **Issue #543** (closed): Factor duplicated batch klt envelope loaders and drop two unused constants in signoff/characterization/records.py

### 2026-11-25

- **Issue #532** (closed): Pin vibias_dc_v's slew_klt definition, and cover the both-pinned slew record with a test
- **PR #535**: test: pin vibias_dc_v slew request and add both-pinned slew control
- **Issue #530** (closed): Fourth ngspice envelope carrier (3h offset_klt_raw) does not use _carry_ngspice_version
- **PR #536**: refactor: route offset klt ngspice version through shared carrier
- **Issue #529** (closed): Carry #525's unmeasured external-mkdir diagnostic forward, and fix the two interpretation comments PR #526 left stale
- **PR #537**: docs: align reservation-race diagnostics with os.mkdir claim primitive
- **Issue #533** (closed): Enforce "pinned evidence is never ignored" for all 7 populations, not just slew_klt and klt_raw
- **PR #534**: fix: refuse any pinned raw population whose audit does not run
- **PR #512**: feat(sim): pair and audit two-pass swing batch evidence offline
- **Issue #513** (closed): Close two residual coverage gaps in the batch-envelope audits (slew_klt, klt_raw)
- **PR #520**: feat(signoff): pin every slew_klt measurement and refuse pure-batch records with unaudited columns
- **Issue #523** (closed): Factor the duplicated ngspice envelope carrier in records.py into one helper
- **PR #527**: refactor: share envelope ngspice carrier between slew and klt_raw
- **PR #526**: fix: claim record reservations via os.mkdir instead of the mkdir binary
- **Issue #525** (closed): test flake (6th; uutils mkdir returns 0 twice for one inode): test_overlapping_starts_give_exactly_one_owner fails on T1 signoff register
- **PR #509**: feat(signoff): select input-offset record from same-DUT batch evidence
- **Issue #504** (closed): Add batch evidence for the deterministic input-offset null and its closed-loop cross-check
- **PR #522**: fix: admit slew envelope ngspice version via shared policy
- **Issue #519** (closed): slew_klt record admission still exact-matches ngspice, bypassing the ngspice_min_major floor
- **PR #517**: test(sim): add mkdir binary probe and os.mkdir race control to overlap-test failure message
- **PR #516**: feat(sim): batch systematic-CMRR deck joined to the PSRR direct evidence
- **PR #507**: test: fold cmrr-psrr envelope builders and Av0 negative controls onto sim/tools helpers
- **Issue #515** (closed): test flake (5th, two owners on one inode): test_overlapping_starts_give_exactly_one_owner fails on T1 signoff register
- **Issue #499** (closed): Fold cmrr-psrr test_compare.py's remaining envelope builders and open-loop Av0 controls onto sim/tools helpers
- **PR #511**: feat: audit schematic open-loop OP and ngspice floor policy
- **Issue #500** (closed): Audit schematic open-loop AC and DC continuity on the batch simulator
- **PR #510**: feat(signoff): audit the slew row from pinned batch klt envelope crossings
- **Issue #501** (closed): Derive the slew-rate characterization row from batch transient evidence
- **PR #508**: test(sim): share Tree.setup_preflight fixture across the three offline suites
- **Issue #506** (closed): Share Tree.setup_preflight across test_env_drift_lifecycle, test_log_field_reader, and test_op_sanity

### 2026-11-24

- **Issue #430** (closed): design: post-layout phase margin misses the 60 deg bound at mos_ff/1.32V/125C (extracted PM 59.81 deg; ng=1-vs-drawn representation -1.64 deg, parasitics -0.53 deg)
- **PR #495**: sim(post-layout): qualify the 24.3 um trim -- both bounds hold; add DR-0013 slew brackets
- **Issue #496** (closed): docs: refresh stale 25.3 um and pre-DR-0013 prose in candidate.patch when #312 lands
- **Issue #485** (closed): Keep the CMRR sample audit enabled when tests edit the corrected open-loop record
- **PR #493**: test(signoff): keep CMRR sample audit on under corrected-gain edits
- **PR #478**: docs(sim): fix controls() leg count and name both final-deck-hash generators
- **Issue #469** (closed): Two doc-accuracy nits in sim/post-layout after the deck_content_sha256 rollout
- **PR #475**: sim: read sweep log fields once so a missing marker skips only that point
- **Issue #471** (closed): Read sweep log fields once so a missing marker skips only the affected point

### 2026-11-23

- **PR #489**: test: report reserve mkdir rc and inode stat in reservation race diagnostic
- **Issue #488** (closed): test flake (4th, runner probe answers #459: t= is live): test_overlapping_starts_give_exactly_one_owner fails on T1 signoff register
- **PR #486**: sim: wait for fleet capacity on new batch klt sim submissions
- **Issue #484** (closed): sim/*/klt/run.sh batch submissions carry no capacity wait (--wait-for-capacity / batch.capacity_wait_s)
- **PR #483**: Retire five-job shard submission from the PSRR supply-gain runner (single request only)
- **Issue #444** (closed): Retire five-job submission from the PSRR supply-gain runner
- **PR #482**: refactor(sim): delegate ideal_swap's rppd rewrite to rewrite_rppd
- **Issue #479** (closed): sim/post-layout: ideal_swap still hand-rolls the rppd-card scan that rewrite_rppd now owns
- **PR #481**: test(signoff): share raw-pin controls via PointRawPinControlMixin
- **Issue #477** (closed): Deduplicate generic per-point raw-pin negative controls and leftover Fixture() loops in signoff
- **PR #476**: chore: gitignore .loom/account-ranking.* dispatcher state
- **Issue #464** (closed): .loom/account-ranking.codex (dispatcher-written) is untracked and not gitignored
- **PR #473**: refactor(sim): dedupe request/deck/hash helpers across post-layout generators
- **Issue #468** (closed): Consolidate duplicated request, deck-rewrite, and hashing helpers in sim/post-layout/
- **Issue #459** (closed): test flake (instrumented, two owners decisive): test_overlapping_starts_give_exactly_one_owner fails on T1 signoff register
- **PR #463**: test: give the reservation race diagnostic inode/ctime and a clock probe
- **Issue #470** (closed): Deduplicate generic harness-CSV negative controls across all six sim/*/klt/test_compare.py suites
- **PR #474**: test(sim): deduplicate harness-CSV negative controls into HarnessCsvControlMixin
- **Issue #466** (closed): sim: rz_solver.py manifest entries record no deck_content_sha256, so #451 legs still commit only a path-dependent body digest
- **PR #467**: feat(sim): record deck_content_sha256 in rz_solver manifest entries
- **Issue #432** (closed): Remove the circular dpkg-deb recovery instructions from the OSDI build
- **PR #434**: fix: replace circular dpkg-deb recovery recipe with install-and-retry hint
- **Issue #462** (closed): sim: rz_candidate manifest entries do not record the new deck_content_sha256, so future legs still commit no path-independent deck digest
- **PR #465**: feat(sim): record deck_content_sha256 in rz_candidate manifest entries
- **Issue #460** (closed): sim: generated bench decks embed an absolute DUT .include path, so committed envelope provenance digests are unreproducible across checkouts
- **PR #461**: feat(sim): report a path-independent deck digest from bench builders
- **Issue #451** (closed): sim: slew bench aborts with timestep_too_small once a PDK rppd card is on the extracted netlist
- **PR #458**: sim: name the extracted-leg slew abort — rppd body-terminal star leaf; DR-0013 keeps default solver settings
- **Issue #455** (closed): sim/post-layout/rz_candidate.py: drop dead _worst(), make control-request labelling consistent with its test name
- **PR #457**: refactor(sim/post-layout): drop dead _worst, document deliberate control-comment split

### 2026-11-22

- **Issue #454** (closed): klt body-file header comments still describe process bundles as cornerCAP-only after DR-0012
- **PR #456**: docs(sim): name the cap_typ + res_typ pair in klt body-file headers
- **PR #452**: sim: record the drawn nulling-resistor candidate, its corner grids and the slew-bench abort
- **Issue #448** (closed): Bench READMEs still describe process bundles as cornerCAP-only after DR-0012
- **PR #453**: docs(sim): name the cap_typ + res_typ pair in bench README bundles
- **PR #302**: docs: request EE and market key review of DR-0010
- **Issue #449** (closed): Consolidate remaining audit-suite boilerplate onto RawAuditCase in signoff/characterization/test_generate.py
- **PR #450**: refactor: share audit-suite fixture/edit/CSV helpers on RawAuditCase
- **Issue #446** (closed): Decide the MOS-to-resistor corner pairing before a drawn nulling resistor enters the corner grids
- **PR #447**: feat(sim): pair MOS corners with typical resistor models
- **PR #445**: sim: record the nulling-resistor screening of the Miller compensation
- **PR #439**: sim: record the 26.0 µm Miller-cap trial and its falling-slew failure
- **Issue #436** (closed): Share the malformed CSV fixtures across five comparator test suites
- **PR #442**: refactor: share the malformed-CSV fixtures via envelope_fixtures.malformed_csv_paths
- **Issue #440** (closed): Remove the stale 3σ methodology from the CMRR runner header
- **PR #443**: docs(cmrr): replace MC runner header narrative with README pointer
- **Issue #438** (closed): Share the error assertion across four characterization raw-audit suites
- **PR #441**: test: share the raw-audit error assertion via a RawAuditCase base

### 2026-11-18

- **PR #424**: docs: name merge-group runs in the three remaining push+PR-only CI trigger descriptions
- **Issue #422** (closed): Docs: three more sites still describe signoff.yml / layout-regen as push+PR only (missed by #419's grep pattern)
- **PR #421**: docs: name merge-group runs in signoff.yml trigger prose; re-pin hygiene evidence
- **Issue #419** (closed): Docs: four sites describe signoff.yml as running "on every push and PR" — merge_group runs now missing
- **PR #417**: ci: run the signoff gates on merge_group and select comparison commits in the checker
- **Issue #416** (closed): Merge queue: add the merge_group trigger and adapt the PR-metadata gates

### 2026-11-17

- **PR #413**: ci: build xschem from the fleet-pinned 3.4.7 tag instead of apt
- **Issue #412** (closed): xschem pin migration: migrate sg13g2-opamp to the fleet 3.4.7
- **PR #410**: chore(loom): resync installed Loom to v0.19.1306

### 2026-11-16

- **PR #405**: chore(loom): resync installed Loom to v0.19.1302

### 2026-11-15

- **PR #402**: test: collect race diagnostics before freeing hold, enrich BEGUN line
- **Issue #401** (closed): test flake (now shows two owners): test_overlapping_starts_give_exactly_one_owner fails on T1 signoff register
- **PR #399**: chore: drop 12 unused imports and an unused local across 13 Python files
- **Issue #398** (closed): Remove 12 unused imports and 1 unused local left in 13 Python files (sibling of #371)
- **PR #397**: fix: pin klt_envelope metavar via argparse error line, not width-wrapped usage line
- **PR #395**: fix: csv_summary raises KeyError on absent column, skips short-row None cells
- **PR #394**: refactor: fold the last four op_pass DC-sanity copies into one shared predicate
- **Issue #390** (closed): csv_summary.numeric() cannot distinguish a wholly-absent metric column from an unusable cell, so a writer/summariser column-name drift now prints "n/a" into a record instead of failing the sweep
- **Issue #387** (closed): test_klt_envelope metavar assertion depends on terminal width (COLUMNS)
- **Issue #380** (closed): Four more copies of the op_pass DC-sanity rule survive #366's dedupe (cmrr-mismatch x2, input-offset, post-layout)
- **PR #393**: chore: drop seven stdlib imports left unused in generate.py by the module split
- **PR #392**: test: dedupe the six benches' generic klt envelope refusals into one mixin
- **PR #391**: ci: run layout negative controls and per-device DRC on every push/PR
- **PR #388**: refactor: hoist the compare-report builders into the shared klt_envelope kit
- **PR #386**: docs: retire the completed output-swing Now item and refresh the roadmap stamp
- **PR #383**: fix: restore the validate --kind contract with a validate-only run_cli arg hook
- **PR #381**: refactor: extract klt_drc_json helper, dedupe three inline klt drc spawn+parse copies
- **PR #377**: refactor: fold the eight copied worst-corner CSV-column readers into sim/tools/csv_summary.py
- **Issue #385** (closed): Dedup the per-metric comparison entry, tool-summary block and tool text lines still copied across sim/*/klt/compare.py
- **Issue #384** (closed): CI never runs layout/opamp_core/generate.py's negative controls or per-device DRC
- **Issue #378** (closed): Dedupe the three inline klt drc subprocess+JSON copies in layout/opamp_core/generate.py
- **Issue #373** (closed): Dedup the numeric-CSV-column reader copied eight ways into the sim/*/run_*.sh worst-corner summaries
- **Issue #371** (closed): Drop seven unused stdlib imports left in signoff/characterization/generate.py by the module split
- **Issue #370** (closed): Deduplicate the generic klt envelope negative controls restated in all six sim/*/klt/test_compare.py
- **Issue #367** (closed): Follow-on: restore the validate --kind requirement loosened by PR #360's common_args routing
- **Issue #361** (closed): ROADMAP.md: retire the completed "Now" item 3 (cite the output-swing envelope) and refresh the snapshot line
- **PR #382**: test: pin run_cli envelope_flag/envelope_key in the shared CLI scaffold suite
- **PR #379**: test: fold open-loop-ac envelope fixtures into sim/tools kit
- **PR #376**: refactor: share the newest-signoff-record selector between check_signoff and sync_integrator
- **PR #374**: refactor: dedupe the op_pass DC sanity gate into sg13g2_op_sanity
- **PR #372**: refactor: drive test_generate.py's Fixture population detaches from one table
- **Issue #369** (closed): Fold open-loop-ac's remaining synthetic-envelope fixture wrapper onto sim/tools/envelope_fixtures.py
- **Issue #366** (closed): Dedup the op_pass operating-point sanity gate copied into four sim/*/run_*_sweep.sh runners
- **Issue #364** (closed): Share one newest-signoff-record helper: sync_integrator.py re-implements check_signoff.py's record ordering under a comment-only parity contract
- **Issue #363** (closed): Collapse the four hardcoded per-bench detach branches in test_generate.py's Fixture onto one table
- **Issue #362** (closed): open-loop-ac compare: --kind is documented as inert on `compare` but is forwarded to the AC envelope gate

### 2026-11-14

- **Issue #354** (closed): docs: ROADMAP.md attributes the graded register to the 0.8.0 pin; the committed report was graded at the prior revision
- **PR #365**: refactor: split the characterization generator into eight stdlib modules
- **PR #368**: refactor: fold the copied synthetic-envelope test fixtures onto sim/tools/envelope_fixtures.py
- **PR #360**: refactor: move open-loop-ac compare.py onto the shared run_cli and summary_tail
- **PR #359**: signoff: cite the committed 45-corner output-swing envelope in T1 item 5
- **PR #352**: docs: roadmap as of 2026-11-13
- **Issue #355** (closed): Split signoff/characterization/generate.py (2,972 lines) along its existing section banners
- **Issue #311** (closed): Bump klayout-tools pin 0.6.0, 44cc42323184 → 0.8.0
- **Issue #358** (closed): Fold the duplicated synthetic-envelope test fixtures in sim/*/klt/test_compare.py onto a shared sim/tools helper
- **Issue #357** (closed): Fold open-loop-ac compare.py onto the shared klt_envelope CLI: the last bench still hand-rolling run_cli and summary_tail
- **Issue #353** (closed): signoff: cite the committed 45-corner output-swing envelope in T1 item 5 (replace three stale gap rows)

### 2026-11-11

- **PR #349**: fix(sim): verify recorded ngspice against a major-version floor, not an exact pin
- **Issue #348** (closed): env_identity: accept the fleet ngspice pin via a >= floor, not exact !=

### 2026-11-05

- **PR #339**: test: make reservation race wait-loop failure self-diagnosing
- **Issue #338** (closed): test flake: test_overlapping_starts_give_exactly_one_owner fails on T1 signoff register
- **PR #252**: feat(sim): publish 200-sample full-DUT DC mismatch campaign from fleet
- **PR #254**: refactor(sim): share one file-SHA-256 helper across sim scripts
- **Issue #253** (closed): Dedupe the file-SHA-256 helper copied across nine sim scripts

### 2026-11-01

- **PR #323**: sim: 45-point output-swing klt envelope on the batch fleet with harness comparison
- **Issue #100** (closed): sim: express the output-swing bench as a klt sim request (T1 item 5 coverage, follow-up to #85)
- **PR #249**: feat(sim): add matched-DUT variant to the LNA PVT variant campaign
- **PR #247**: feat(design): add lp_noise matching network to the LNA (nominal-cell, not final)

### 2026-10-29

- **Issue #238** (closed): T1 grading: attest items 1, 9, 10 with klt signoff --attest and re-grade against the current tiers doc

### 2026-10-28

- **PR #318**: docs: make cmrr-psrr shard-bridge klt 0.5.0 pin statement historical
- **Issue #317** (closed): docs: sim/cmrr-psrr/README.md:343 still says the fleet runner pins klt 0.5.0
- **PR #316**: docs: point cmrr-psrr shard-mode client at klayout-tools 0.8.0

### 2026-10-27

- **PR #315**: docs: point cmrr-psrr forward-looking klt client instructions at 0.8.0
- **PR #313**: chore: pin signoff grading to klt 0.8.0 and assert the version in CI
- **PR #308**: sim: PSRR as one klt sim measurement via two DUT copies, cited in item 5
- **Issue #307** (closed): T1 item 5 (corner verification): make the ratified PSRR row a citable klt sim envelope instead of a declared gap
- **Issue #235** (closed): Bump klayout-tools pin 0.7.0 → 0.8.0

### 2026-10-25

- **PR #301**: docs: request EE and market key review of DR-0011

### 2026-10-24

- **PR #223**: feat: manifest-forward artifact store writer and CI check for new sim evidence
- **Issue #222** (closed): Adopt the common artifact store for sim evidence (manifests in git, bytes via klt artifact)

### 2026-10-23

- **PR #299**: chore: untrack pnpm workspace state and ignore node_modules
- **Issue #298** (closed): chore: untrack node_modules/.pnpm-workspace-state-v1.json and ignore node_modules/
- **PR #297**: feat: store new run output as artifact-store manifests instead of bytes in git
- **Issue #296** (closed): Adopt the common artifact store for sim evidence (manifests in git, bytes via klt artifact)
- **PR #295**: ci: share one fail-closed offline test runner and wire it into pnpm test
- **Issue #294** (closed): Replace exit-0 package.json test stubs and duplicated CI test enumeration with one offline test runner

### 2026-10-20

- **PR #293**: docs: request fresh two-key ratification of the unchanged DR-0002 requirements
- **PR #292**: characterization: grade the four open-loop rows from the corrected AC record behind a raw-envelope audit

### 2026-10-19

- **PR #289**: docs: propose yield requirements for offset-random and mismatch-CMRR rows (DR-0010)
- **PR #285**: refactor: pass PVT axes to cmrr-mismatch Python blocks via argv
- **Issue #284** (closed): Dedupe PVT axes: cmrr-mismatch embedded Python re-hardcodes grid after #281
- **PR #287**: refactor: load open-loop-ac harness CSV via shared loader
- **Issue #286** (closed): Move open-loop-ac compare.py harness CSV loader onto shared load_harness_csv_rows (last hand-rolled copy; crashes on short rows)

### 2026-10-18

- **PR #282**: refactor: define PVT temperature/supply axes and CL once in sim/preflight.sh
- **Issue #281** (closed): Hold the temperature/supply grid axes and CL once in sim/preflight.sh (9 runners copy them; corners already centralized by #54)
- **PR #280**: refactor: share the open-loop klt bench between pre- and post-layout legs
- **Issue #279** (closed): Remove duplicated open-loop AC klt bench copies under sim/post-layout/klt/
- **PR #276**: refactor: move open-loop klt run.sh onto the shared klt_run_common helper
- **Issue #274** (closed): Move sim/open-loop-ac/klt/run.sh onto klt_run_common.sh: last hand-copied klt wrapper, missing reservation/no-clobber/identity
- **PR #272**: refactor: consolidate serialized-cell checkers into one _cell_problem helper
- **Issue #271** (closed): Consolidate the four serialized-cell checkers in characterization generate.py into one helper
- **PR #270**: docs(signoff): count PSRR's complete klt sim request in item-5 summary
- **Issue #99** (closed): sim: express the PSRR bench as a klt sim request (T1 item 5 coverage, follow-up to #85)

### 2026-10-17

- **PR #267**: feat(signoff): cite klt sim envelopes for T1 item 5 with declared gaps
- **Issue #266** (closed): T1 item 5: cite the committed klt sim envelopes as a multi-row citation with declared gaps (klayout-tools#2959)
- **PR #263**: docs: record completed PR #27 authority search in DR-0009
- **PR #258**: refactor: share raw-artifact pin validation and read loop across characterization families
- **Issue #256** (closed): Collapse triplicated raw-artifact pin validation and pin-check/read loops in characterization generate.py
- **PR #261**: docs: add offset analysis to the design-margin plan
- **Issue #239** (closed): Prepare the offset-margin contribution to #101 while retaining the literal 21.9 mV limit
- **PR #259**: docs: plan four-row design margin and record literal-limit direction
- **PR #257**: refactor: delegate open-loop-ac index_envelope to shared klt_envelope gate
- **Issue #255** (closed): Remove duplicated index_envelope body in open-loop-ac compare.py (delegate to klt_envelope)
- **PR #253**: refactor: move open-loop-ac compare.py onto shared klt_envelope helpers
- **Issue #252** (closed): Consolidate open-loop-ac compare.py onto shared klt_envelope (drop ~65 LOC of duplicated helpers)
- **PR #218**: feat(signoff): attest T1 item 10 with an audited repo-hygiene inventory
- **Issue #217** (closed): signoff: attest T1 item 10 (repo hygiene) with a tool-produced klt signoff --attest 10 envelope

### 2026-10-16

- **PR #250**: sim: join PSRR Av0 from the open-loop klt sim envelope
- **PR #248**: sim: commit 45-corner klt sim envelopes for the open-loop AC bench
- **Issue #85** (closed): sim: express the open-loop AC bench as a `klt sim` request, the first gradable envelope toward T1 item 5

### 2026-10-15

- **PR #102**: sim: open-loop AC bench as klt sim AC + OP requests with a harness comparison (no envelope yet: fleet runner klt 0.5.0)
- **PR #243**: sim: AC-ground inn in the open-loop AC and PSRR benches; re-run 45 corners on the batch fleet
- **Issue #241** (closed): sim: open-loop AC bench leaves inn AC-floating (Lbreak with no C to ground) -- GBW about halved, PM overstated, parasitic-sensitive
- **PR #242**: sim: #237 fingering probe (inn-grounded diagnostic) + DR 0008 option 1; bench defect filed as #241
- **PR #240**: sim: input-offset (systematic) klt sim request and real 45-corner envelope (T1 item 5, #97)
- **Issue #97** (closed): sim: express the input-offset bench (systematic half) as a klt sim request (T1 item 5 coverage, follow-up to #85)
- **PR #238**: sim: real 45-corner slew-rate klt sim envelope + harness comparison (T1 item 5, #95)
- **Issue #95** (closed): sim: express the slew-rate bench as a klt sim request (T1 item 5 coverage, follow-up to #85)
- **PR #236**: feat(signoff): 45-corner post-layout pex run as uncited evidence; item 7 not met (#86)
- **PR #235**: sim: real 45-corner input-noise klt envelope + measured comparison (#96)
- **Issue #96** (closed): sim: express the input-noise bench as a klt sim request (T1 item 5 coverage, follow-up to #85)
- **PR #183**: signoff: attest T1 item 1 with an audited design-source inventory

### 2026-10-14

- **Issue #43** (closed): README: embed the fleet burndown chart (one line)
- **Issue #46** (closed): README: embed the fleet burndown chart (one line)

### 2026-10-13

- **PR #164**: ci: protect nested klt record trees with the append-only evidence gate
- **Issue #161** (closed): ci: protect nested klt record trees with the append-only evidence gate

### 2026-10-12

- **PR #231**: Audit output-swing summary against pinned DC curves (#230)
- **Issue #230** (closed): characterization: audit output-swing summaries against pinned DC curves

### 2026-10-11

- **PR #229**: Audit slew-rate summary against pinned transient waveforms (#227)
- **Issue #223** (closed): Auditor guard review: keep gh-api-rawfield-body-literal-at flagged
- **Issue #227** (closed): characterization: rederive slew measurements from pinned transient waveforms
- **PR #228**: sim: freeze admitted AC source bytes for all consumer lookups
- **Issue #226** (closed): sim: freeze admitted AC source bytes for all consumer lookups
- **PR #225**: sim: admission check for cross-record AC joins (#224)
- **Issue #224** (closed): sim: validate circuit and model compatibility before joining AC evidence
- **PR #220**: sim: refresh observed ngspice version before finalizing records
- **Issue #212** (closed): sim: refresh observed ngspice version before finalizing records
- **PR #219**: sim: detect live OSDI binary replacement at record finalization
- **Issue #218** (closed): sim: detect live OSDI binary replacement at record finalization
- **PR #217**: sim: bind native input-noise records to observed model identity
- **Issue #214** (closed): sim: bind native input-noise records to observed model identity
- **PR #216**: characterization: audit input-noise summaries against pinned logs and spectra
- **Issue #213** (closed): characterization: audit input-noise summaries against pinned logs and spectra
- **PR #211**: sim: refuse record finalization when model identity drifts during a run
- **Issue #209** (closed): sim: refuse record finalization when model identity drifts during a sweep
- **PR #210**: characterization: audit CMRR statistics against pinned raw sample populations
- **Issue #208** (closed): characterization: audit CMRR statistics against pinned raw sample populations
- **PR #207**: characterization: serialize mint publication behind a no-clobber store lock
- **Issue #205** (closed): characterization: reserve report publication to prevent concurrent mint overwrite
- **PR #206**: record-paths: exclude concurrent writers of one record (flock)
- **Issue #204** (closed): cmrr-mismatch: exclude concurrent writers when resuming a campaign
- **PR #202**: ci: gate byte-for-byte layout regeneration on the pinned PDK and klt
- **Issue #201** (closed): ci: run layout/opamp_core generate.py --check now that the PDK is provisioned in CI
- **PR #203**: characterization: audit offset MC statistics against the pinned draws
- **Issue #199** (closed): characterization: verify offset MC statistics against the recorded draws
- **PR #197**: ci: fail simulation test discovery on partial enumeration errors
- **Issue #195** (closed): ci: fail simulation test discovery on partial enumeration errors
- **PR #200**: characterization: validate reported load against selected source evidence
- **Issue #194** (closed): characterization: validate reported load against selected source evidence
- **Issue #193** (closed): Auditor guard telemetry: gh-api-rawfield-body-literal-at
- **PR #192**: characterization: bind PDK identity to finalized simulation records
- **Issue #191** (closed): characterization: bind PDK identity to finalized simulation records
- **PR #196**: ci: verify schematic-to-netlist regeneration (#190)
- **Issue #190** (closed): ci: verify schematic-to-netlist regeneration before trusting downstream evidence
- **PR #189**: ci(signoff): discover signoff tests per directory (incl. test_regenerate.py)
- **Issue #180** (closed): CI: signoff/test_regenerate.py is never run; discover all tests instead of hand-listing
- **Issue #170** (closed): Auditor guard telemetry: gh-api-rawfield-body-literal-at
- **PR #198**: sim: pin output-swing integrity bounds in the envelope gate
- **Issue #154** (closed): sim: pin output-swing integrity bounds in the envelope gate
- **PR #209**: signoff: classify layout/run_native_drc.py in the testbench inventory (#208)
- **PR #205**: sim: voltage-driven tank probe and completed input-Q/feed-isolation requirements run (#200, #202)
- **PR #204**: layout: version-checked native PDK DRC runner and provenance checks
- **PR #199**: sim: joint Le / input-match study on the finite base feed (#198): NO-GO, noise floor binds
- **Issue #202** (closed): sim: fix tank-probe drive in the #200 requirements study and complete the run
- **Issue #207** (closed): sim: correct ideal-choke isolation attribution in the requirements reducer
- **Issue #128** (closed): sim: keep partially failed core-envelope campaigns resumable
- **Issue #200** (closed): sim: quantify feed-isolation and input-Q requirements after the Le study NO-GO
- **Issue #185** (closed): layout: add a version-checked native PDK DRC runner and provenance checks
- **Issue #198** (closed): sim: jointly choose emitter degeneration and input match for the finite base feed
- **Issue #179** (closed): Auditor guard review: retain destructive reset and cleanup protection
- **Issue #153** (closed): Auditor guard review: retain shared stash protection
- **Issue #124** (closed): Auditor guard review: retain main-checkout write confinement

### 2026-10-10

- **PR #186**: input-cmr: consolidate raw-curve reader and fine hi-bound crossing into cmr_analysis.py
- **Issue #183** (closed): input-cmr: consolidate repeated raw-curve readers and fine upper-bound crossing
- **PR #185**: sim: bind OSDI build reuse to source and compiler provenance
- **Issue #182** (closed): sim: bind OSDI build reuse to source and compiler provenance
- **PR #184**: Consolidate harness CSV loader across four klt compare.py benches
- **Issue #181** (closed): Consolidate harness CSV loader duplicated across four klt compare.py scripts
- **PR #178**: output-swing: move compare.py onto shared klt_envelope gate and run_cli
- **Issue #176** (closed): Finish #142: move output-swing compare.py onto shared klt_envelope gate and run_cli
- **PR #179**: cmrr-mismatch: validate raw sample finiteness and unique OP/AC pairs
- **Issue #174** (closed): cmrr-mismatch: validate raw sample finiteness and unique OP/AC pairs
- **PR #177**: sim: reserve klt wrapper record destinations before submitting runs
- **Issue #171** (closed): sim: reserve klt wrapper record destinations before submitting runs
- **PR #194**: sim: finite resonant base-bias feed vs ideal-choke noise bound (#193)
- **PR #191**: sim: explicit DC reference on xout for matching verification decks, with measured sensitivity (#190)
- **PR #188**: sim: nominal-cell matching-network feasibility study with lossy inductors (#186)
- **PR #175**: test: unit-test sim/tools/reducer_common.py (#172)
- **PR #171**: sim: full-DUT DC mismatch campaign tooling; fleet run blocked by runner klt skew (#90)
- **PR #169**: test: unit-test layout/lvs_identity.py sidecar binding (#162)
- **PR #170**: sim: validate core-envelope wrdata integrity before counting stability violations
- **PR #167**: docs: spec/README decision-records entry and index (#161)
- **PR #166**: sim: bind HBT model-validity evidence to the complete DUT device inventory
- **PR #163**: sim: consolidate duplicated reducer helpers (#160)
- **PR #157**: sim: offline campaign prep for emitter array and cascode split (#58 milestone A)
- **PR #151**: docs: disclose missing DC and RF statistical evidence for T1 item 6
- **PR #147**: ratification: install the two-key reviewer variant (EE key + market key) (#73)
- **PR #146**: sim: validate and replay DC bias and startup reduction before accepting evidence
- **PR #142**: docs: correct Stage-1 biasref record id citation (#70)
- **PR #140**: ci: verify schematic connectivity through headless xschem regeneration
- **PR #136**: sim: extend 290 K NF measurement across the in-band frequency grid (#134)
- **PR #135**: sim: validate RF frequency grids before marking campaign points complete
- **PR #132**: layout: bind LVS verdicts to reference netlists and comparison requests
- **PR #131**: docs(signoff): refresh evidence status after DR-0003 re-baselining
- **PR #122**: sim: verify installed PDK identity against release pin in preflight
- **PR #121**: sim: record expected RF point coverage and validate complete drive pairs
- **Issue #187** (closed): measurements: use the derived 290 K noise floor in current reachability summaries
- **Issue #186** (closed): sim: nominal-cell matching-network feasibility study with lossy inductors (unblocks #27 design choice)
- **Issue #173** (closed): test: unit-test layout/pcell_env.py PDK resolution, PyCell digest, and generate.py grid snapping
- **Issue #172** (closed): test: unit-test sim/tools/reducer_common.py shared reducer helpers
- **Issue #165** (closed): sim: validate core-envelope wrdata integrity before counting stability violations
- **Issue #145** (closed): sim: replay breakdown summaries independently of the simulation runner
- **Issue #150** (closed): sim: reject invalid RF log measurements before coverage classification
- **Issue #160** (closed): Consolidate duplicated helpers across sim reducers
- **Issue #149** (closed): sim: validate and independently replay bias-reference phase reductions
- **Issue #144** (closed): sim: reject malformed HBT measurement tokens before CSV publication
- **Issue #117** (closed): sim: validate and replay DC bias and startup reduction before accepting evidence
- **Issue #70** (closed): docs: biasref-topology README and DR-0003 cite a Stage-1 record id (20260921-154716-f718094) that does not exist
- **Issue #138** (closed): ci: verify schematic connectivity through headless xschem regeneration
- **Issue #137** (closed): sim: validate cubic-region IIP3 before reporting accepted intercepts
- **Issue #133** (closed): sim: validate RF frequency grids before marking campaign points complete
- **Issue #130** (closed): layout: bind LVS verdicts to reference netlists and comparison requests
- **Issue #129** (closed): docs: refresh signoff evidence status after DR-0003 re-baselining
- **Issue #126** (closed): sim: guard core-envelope resume with input identity and immutable publication
- **Issue #118** (closed): sim: verify installed PDK identity against the release pin before recording results
- **Issue #116** (closed): sim: record expected RF point coverage and validate complete drive pairs

### 2026-10-10

- **Issue #141** (closed): yield-inputs: validate offset draw identities and gate sample-set reproducibility in CI
- **Issue #107** (closed): cmrr-mismatch: persist per-draw samples so T1 item 6 can be evidenced with klt yield
- **Issue #146** (closed): Dedup the compare.py CLI scaffold left after #142 (main/_tol/load_envelope x3)
- **Issue #151** (closed): Consolidate duplicated klt run.sh and compare.py across sim benches
- **Issue #157** (closed): signoff: honor the committed klt pin in local re-grading
- **Issue #158** (closed): signoff: publish verdict records atomically only after successful grading
- **Issue #162** (closed): integration: validate published port order and ratified bounds against their sources
- **Issue #135** (closed): Auditor guard telemetry: retain literal body path protection
- **Issue #155** (closed): characterization: validate the complete ratified bound instead of numeric substrings
- **Issue #166** (closed): input-offset: reject non-finite and malformed Monte Carlo sweep data
- **Issue #163** (closed): cmrr-mismatch: bind resumed campaigns to their original inputs
- **Issue #167** (closed): Auditor guard telemetry: scoped staging cleanup flagged inside source edit
- **PR #148**: yield-inputs: validate offset draw identities and gate sample-set reproduction in CI
- **PR #149**: sim: per-draw CMRR draws CSV from committed samples (Closes #107)
- **PR #150**: sim: share the compare.py CLI scaffold in klt_envelope (Closes #146)
- **PR #152**: sim: PSRR supply-gain 45-corner fleet envelope, shard bridge, measured comparison (Part of #99)
- **PR #153**: sim: output-swing one-point klt sim prototype, offline comparator and negative controls
- **PR #156**: sim: share the klt run.sh wrapper steps (Closes #151)
- **PR #159**: signoff: honor the committed klt pin in local re-grading
- **PR #160**: signoff: publish verdict records atomically only after successful grading
- **PR #165**: signoff: validate integrator ports and ratified bounds against their sources
- **PR #168**: characterization: validate complete ratified bound against cited clause
- **PR #172**: input-offset: reject non-finite and malformed MC sweep data
- **PR #173**: cmrr-mismatch: bind resumed campaigns to their original inputs

### 2026-10-10

- **Issue #142** (closed): Dedup the copy-pasted envelope validation core across sim/*/klt/compare.py
- **PR #145**: sim: share the klt envelope gate across sim/*/klt/compare.py
- **Issue #140** (closed): sim: reserve record IDs atomically and refuse overwriting finalized evidence
- **PR #144**: sim: reserve record IDs atomically and refuse overwriting finalized evidence
- **Issue #106** (closed): Install ratification/ee-key and ratification/market-key reviewer trees (product#151)
- **PR #143**: ratification: install ee-key and market-key reviewer trees (#106)
- **Issue #136** (closed): signoff: enforce LVS reference freshness from schematic netlist to recorded match
- **PR #138**: signoff: enforce LVS reference freshness from schematic netlist to recorded match
- **PR #139**: sim: PSRR supply-gain klt sim request, runner and comparator (first increment)
- **Issue #134** (closed): signoff: bind ERC supply-spec bytes to the structural power-delivery evidence
- **PR #137**: signoff: bind ERC supply-spec bytes to item-11 evidence
- **PR #133**: sim: one-corner DUT prototype of the input-noise klt sim request (Part of #96)
- **Issue #98** (closed): sim: express the ratified mismatch-inclusive CMRR row as klt sim evidence (T1 item 5 coverage, follow-up to #85)
- **Issue #123** (closed): Auditor guard review: temporary scratch variables blocked by worktree confinement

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

