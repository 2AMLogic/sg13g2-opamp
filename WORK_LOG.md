# Work Log

<!-- Maintained by the Loom Guide role. Newest entries first. -->

## Archives

- [2026-10](work_log/WORK_LOG_2026-10.md)
- [2026-09](work_log/WORK_LOG_2026-09.md)

## Entries

### 2026-12-30

- **PR #783**: refactor(cmrr-psrr): retire the redundant direct PSRR baseline probe
- **PR #782**: refactor(slew-rate): share the batch rate field list with the signoff audit
- **Issue #760** (closed): Retire the redundant direct PSRR baseline probe
- **Issue #778** (closed): Share the batch slew-rate columns between CSV output and signoff audit

### 2026-12-29

- **PR #780**: chore(loom): resync installed Loom to v0.20.203
- **PR #779**: test(cmrr-psrr): drop shard-body comparison from the retired PSRR bridge test
- **PR #777**: chore(loom): resync installed Loom to v0.20.200
- **PR #776**: chore(loom): resync installed Loom to v0.20.199
- **Issue #711** (closed): Remove the shard regeneration test that ties the retired PSRR bridge to the live DUT netlist

### 2026-12-28

- **PR #774**: chore(loom): resync installed Loom to v0.20.196

### 2026-12-27

- **PR #773**: post-layout: first complete klt pex report on the drawn netlist fails PM at ff/1.32 V/125 C; item 7 stays uncited (#86)
- **PR #772**: refactor(post-layout): inline slew_leg into _slew and drop insert_gear (#771)
- **PR #770**: fix(post-layout): carry an inconclusive corner as null rows so klt pex writes its report (#768)
- **PR #769**: post-layout: first klt pex run on the drawn netlist fails PM at ff/1.32 V/125 C; item 7 stays uncited (#86)
- **Issue #86** (closed): signoff: first `klt pex` post-layout run on opamp_core.gds (T1 item 7)
- **Issue #771** (closed): Fold the retired solver’s slew helper into the Rz candidate generator
- **Issue #768** (closed): post-layout harness: an inconclusive corner aborts the leg with no klt pex report (extracted tt/1.08 V/27 C: dynamic gmin stepping failed, source stepping recovered)

### 2026-12-26

- **PR #764**: refactor(signoff): derive a named audit's required pins from their registrations
- **PR #762**: sim: open-loop AC klt runner reports a different-netlist baseline as not compared (exit 0)
- **PR #759**: chore(loom): resync installed Loom to v0.20.187
- **PR #758**: chore(loom): resync installed Loom to v0.20.186
- **Issue #763** (closed): Derive required characterization pins from their audit registrations
- **Issue #761** (closed): Open-loop AC klt runner: report a different-netlist baseline as not compared, exit 0
- **Issue #752** (closed): Retire the stale lumped-netlist baseline join in the open-loop AC klt runner

### 2026-12-25

- **PR #757**: Retire the superseded two-envelope PSRR runner (sim/cmrr-psrr/klt/run.sh), keeping its records and comparator
- **PR #756**: chore(loom): resync installed Loom to v0.20.184
- **PR #751**: post-layout: keep pex sim evidence and harden run_pex (partial, #86)
- **PR #753**: scripts: retire the delivered #222 guard repro script and its CI tests
- **PR #754**: sim: retire the #237 fingering-probe scripts, keeping their evidence
- **Issue #727** (closed): Retire the superseded two-envelope PSRR runner (sim/cmrr-psrr/klt/run.sh), keeping its records and comparator
- **Issue #723** (closed): Retire the delivered #222 guard repro script and its CI tests, keeping the report
- **Issue #736** (closed): Retire the delivered #237 fingering-probe scripts, keeping their records
- **PR #750**: sim: retire the closed #451 solver-investigation generator, keeping its records
- **Issue #742** (closed): Retire the closed #451 solver-investigation generator (sim/post-layout/rz_solver.py), keeping its records
- **Issue #300** (closed): Open the ratification PRs for DR-0011 (#101) and then DR-0010 (#108), with both key reviews
- **PR #748**: feat: schematic carries the drawn fingering; pre-layout benches re-run on the drawn netlist (DR 0008)
- **Issue #237** (closed): design: reconcile schematic device representation with drawn fingering before citing post-layout (T1 item 7)

### 2026-12-24

- **PR #743**: feat: gate merges on a call-signature check of the merge tree
- **Issue #740** (closed): Semantically conflicting PRs can merge green and leave main red (no re-test against a moved base)
- **PR #745**: refactor: share one batch run identity check across the record writers
- **PR #744**: chore(loom): resync installed Loom to v0.20.176
- **PR #737**: fix: correct the ERC supply spec annotation-key sentence
- **PR #741**: docs: list simulator disagreement as a PDK provenance error cause
- **PR #738**: fix: pass record state to the input-cmr envelope version carrier
- **PR #731**: fix: check the sidecar simulator against every batch envelope
- **Issue #735** (closed): Share one batch run identity check across the input-cmr, input-noise and slew-rate record writers
- **Issue #730** (closed): erc_supply_spec.json's _comment block names a `comment` key the file no longer has
- **Issue #733** (closed): characterization README: the error provenance status table omits simulator disagreement as a cause
- **Issue #734** (closed): main is red: input-cmr audit calls _carry_ngspice_version with the old signature (TypeError after #731)
- **Issue #726** (closed): characterization: sidecar simulator version is checked against the batch envelope only on the klt_raw path
- **PR #729**: feat: make the ICMR batch grid a selectable, auditable signoff record
- **PR #725**: chore: pin the layout to klt 0.9.0 and regenerate DRC, LVS, ERC
- **PR #724**: fix: grade schema-2 environment sidecars in PDK provenance
- **Issue #720** (closed): characterization: records.py crashes (KeyError) on a schema-2 environment sidecar after it verifies clean
- **PR #721**: fix: gate cmrr-psrr baseline comparisons on circuit identity
- **Issue #716** (closed): cmrr-psrr batch runners reject a changed circuit against the old baseline
- **PR #719**: chore: commit the first batch slew-rate record from the Spot fleet
- **PR #717**: fix: state the info-diagnostic policy in the published audit rules
- **Issue #713** (closed): Published audit-rule prose still says 'diagnostic-free' after the #709 info-diagnostic policy
- **Issue #497** (closed): characterization: let selection.json re-mint deterministic rows from batch klt sim records across a netlist change
- **PR #714**: feat: make deterministic rows re-mintable from batch klt sim evidence

### 2026-12-23

- **PR #712**: fix: admit klt info diagnostics as narration in every batch audit
- **Issue #709** (closed): Decide whether klt info-severity diagnostics are narration for every batch population, not just input-noise
- **PR #708**: feat: retain batch noise spectra as signoff audit evidence
- **Issue #502** (closed): Reproduce the input-noise spectrum audit from a batch run
- **PR #700**: Bump Repo Skills 0.29.20 -> 0.29.29

### 2026-12-22

- **PR #705**: fix(sim): record a rejected noise spectrum as one failed point
- **Issue #703** (closed): Keep the input-noise sweep running when one spectrum is truncated
- **PR #701**: chore(loom): resync installed Loom to v0.20.165
- **PR #702**: refactor: register each population pin with its validator and audit
- **PR #696**: feat: guard the ICMR replica geometry against the DUT on both runners
- **Issue #699** (closed): Register each characterization pin and its required audit together
- **Issue #691** (closed): Check ICMR replica geometry against the DUT before running either bench
- **PR #697**: chore(loom): resync installed Loom to v0.20.164

### 2026-12-21

- **PR #694**: docs: correct the README’s mismatch-inclusive CMRR bound
- **PR #690**: docs: refresh the roadmap to 2026-12-21
- **Issue #692** (closed): Correct the README status of the ratified mismatch-inclusive CMRR bound

### 2026-12-20

- **Issue #503** (closed): Reproduce the output-swing audit from batch DC sweeps

### 2026-12-17

- **PR #687**: Bump Repo Skills 0.27.8 -> 0.29.20

### 2026-12-16

- **PR #686**: chore(loom): resync installed Loom to v0.20.144
- **PR #685**: refactor(sim): share the AC-join finalize sequence across sweeps
- **PR #681**: feat(sim): collect and admit the live two-pass output-swing grid
- **PR #683**: refactor(sim): share the backend-flag assembly across bench runners
- **Issue #684** (closed): Centralize publication of environment and AC-join sidecars
- **Issue #682** (closed): Share optional backend flag assembly across six bench runners

### 2026-12-15

- **PR #680**: sim: land the 45-point input-cmr klt grid record on the batch fleet
- **Issue #325** (closed): sim: express the input-cmr (ICMR) bench as a klt sim request so the drawn-fingering re-run (#237) can run on the batch fleet

### 2026-12-14

- **PR #678**: chore(loom): resync installed Loom to v0.20.136

### 2026-12-13

- **PR #676**: chore(loom): resync installed Loom to v0.20.125

### 2026-12-10

- **PR #673**: refactor: drop test-only re-exports from characterization generate.py
- **Issue #647** (closed): signoff/characterization: drop generate.py's test-only re-exports; point test_generate.py at the defining modules
- **PR #672**: docs: add the reviewed rm-scope guard report
- **Issue #221** (closed): Auditor guard review: rm-scope-unresolved-var flags source text inside Python edits

### 2026-12-08

- **PR #669**: chore(loom): resync installed Loom to v0.20.112

### 2026-12-07

- **PR #668**: chore(loom): resync installed Loom to v0.20.108
- **PR #663**: fix(klt_envelope): report non-numeric supply_v.vdd/vinp as InputError
- **Issue #659** (closed): klt_envelope: non-numeric supply_v.vdd / vinp escape index_envelope as TypeError/ValueError instead of InputError
- **PR #666**: fix(sim): make bench runners' backend override safe on Bash 3.2
- **Issue #664** (closed): Bench klt runners still abort on Bash 3.2: BACKEND_ARGS expanded empty under set -u
- **PR #667**: ci: parallelize offline tests and deduplicate branch-push runs
- **PR #662**: fix(sim): make klt_run_common.sh safe under set -u on Bash 3.2
- **Issue #658** (closed): sim/tools/klt_run_common.sh still aborts every klt runner on Bash 3.2 (KLT_RECORD_EXTS / KLT_COMPARE_ENVELOPE_ARGS unbound)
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

