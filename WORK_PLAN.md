# Work Plan

This work plan reflects GitHub labels at the time shown below. The [roadmap](ROADMAP.md) describes the project's direction.

<!-- guide:plan-body:start -->
_Generated: 2026-12-07T02:46:11Z (snapshot; compare against live labels)_
## Operator Attention: Merge-Risk-Hold Pileup

Judge-approved PRs under a hold (`loom:blocked` or `loom:operator`) — a human merge decision, or the prerequisite shown, is missing.

- **#303**: docs: submit DR-0011 for two-key ratification (status flip) *(held: champion merge-risk hold)*

## Very Important

`loom:very-important` (one counts per workspace); every stage takes these first.

- **#300**: Open the ratification PRs for DR-0011 (#101) and then DR-0010 (#108), with both key reviews *(held)*
- **#332**: DR-0011: re-derive CMRR bound, re-check gain/swing vs market comps, restate swing headroom (PR #303 operator ruling)

## Important

`loom:important`; taken before unlabelled work.

- **#86**: signoff: first `klt pex` post-layout run on opamp_core.gds (T1 item 7) *(held)*
- **#105**: signoff: express the statistical rows as klt yield evidence for T1 item 6 (offset MC, mismatch CMRR) *(held)*
- **#108**: spec: ratify per-draw limits and target_yield for the statistical rows (offset random half, CMRR) -- needs a decision record *(held)*
- **#237**: design: reconcile schematic device representation with drawn fingering before citing post-layout (T1 item 7) *(held)*
- **#325**: sim: express the input-cmr (ICMR) bench as a klt sim request so the drawn-fingering re-run (#237) can run on the batch fleet *(held)*
- **#326**: decision: how do the offset-MC and CMRR-mismatch-MC rows follow the drawn-fingering netlist change (#237)
- **#342**: design: raise PSRR+ via bias/topology change, re-run 45 corners, carry bounds into spec (PR #303 operator ruling) *(held)*
- **#429**: post-layout: attribute the klt 0.9.0 extracted phase-margin miss (ff / 1.32 V / 125 C) and the tt / 1.08 V / 27 C non-convergence, then route #312 to a design or klt follow-up *(held)*
- **#435**: Resubmit the 1 MΩ and 1 GΩ TT substrate-tie probes and record the results on PR #431 *(held)*
- **#497**: characterization: let selection.json re-mint deterministic rows from batch klt sim records across a netlist change *(held)*
- **#502**: Reproduce the input-noise spectrum audit from a batch run *(held)*
- **#503**: Reproduce the output-swing audit from batch DC sweeps *(held)*

## Ready

Human-approved issues (`loom:issue`) ready for implementation — excluding held (`loom:blocked`/`loom:operator`/`loom:frozen`), `loom:building`, and issues with an open linked PR (native admission `OPEN_PR`; listed under Issues with Open PRs).

- **#635**: Fold summarize_klt.py's hand-rolled klt envelope gate onto sim/tools/klt_envelope.py (the last sim-side reader outside the shared kit)
- **#638**: test(sim): input-cmr klt suite re-transcribes the shared envelope refusals; mix in EnvelopeControlMixin and HarnessCsvControlMixin
- **#639**: Decode batch swing waveforms without a wrdata text round trip

## Issues with Open PRs (Not Dispatchable)

`loom:issue` issues an open linked PR already holds — native admission would refuse them (`OPEN_PR`); listed with the PR and its stage, not counted above.

- **#332**: DR-0011: re-derive CMRR bound, re-check gain/swing vs market comps, restate swing headroom (PR #303 operator ruling) — open PR #333 (approved)

## In Progress

Issues currently being built (`loom:building`).

- **#326**: decision: how do the offset-MC and CMRR-mismatch-MC rows follow the drawn-fingering netlist change (#237)
- **#626**: Share the capacity-wait policy in the schematic open-loop record runner
- **#627**: Share pinned-bound validation between input common-mode and output swing
- **#628**: characterization: keep the two Monte Carlo records as superseded lumped-netlist evidence and grade their rows UNVERIFIED across the netlist change (DR-0015)
- **#629**: Move measure_openloop_ac.sh onto klt_run_request: last batch submitter with no capacity wait and no test

## PRs Awaiting Review

PRs waiting on Judge (`loom:review-requested`).

- **#631**: fix(sim): submit measure_openloop_ac.sh through klt_run_request
- **#632**: refactor: route open-loop klt record submissions via klt_run_request
- **#641**: refactor(sim): share pinned-bound envelope validation

## Approved (Awaiting Merge)

PRs that passed review (`loom:pr`); unmarked PRs are queued for Champion auto-merge, PRs marked `*(held …)*` are not (the hold decides).

- **#303**: docs: submit DR-0011 for two-key ratification (status flip) *(held: champion merge-risk hold)*
- **#333**: docs(DR-0011): revision 5 restates swing as output range, discloses CMRR/gain gaps
- **#490**: docs: record the open TT tie measurements and replacement procedure
- **#636**: chore(loom): resync installed Loom to v0.20.101
- **#637**: docs(spec): record DR-0015 — superseded MC records, UNVERIFIED rows on the drawn netlist — closes #326

## Proposed

Issues carrying `loom:curated`.

- **#86**: signoff: first `klt pex` post-layout run on opamp_core.gds (T1 item 7) *(curated)* *(held)*
- **#105**: signoff: express the statistical rows as klt yield evidence for T1 item 6 (offset MC, mismatch CMRR) *(curated)* *(held)*
- **#108**: spec: ratify per-draw limits and target_yield for the statistical rows (offset random half, CMRR) -- needs a decision record *(curated)* *(held)*
- **#221**: Auditor guard review: rm-scope-unresolved-var flags source text inside Python edits *(curated)* *(held)*
- **#222**: Auditor guard review: worktree-write-confinement denies sweep checkpoint bookkeeping *(curated)* *(held)*
- **#300**: Open the ratification PRs for DR-0011 (#101) and then DR-0010 (#108), with both key reviews *(curated)* *(held)*
- **#312**: Move layout/klt-pin.txt to klt 0.8.0: re-transcribe DECK_MIN_UM and regenerate layout evidence *(curated)* *(held)*
- **#325**: sim: express the input-cmr (ICMR) bench as a klt sim request so the drawn-fingering re-run (#237) can run on the batch fleet *(curated)* *(held)*
- **#326**: decision: how do the offset-MC and CMRR-mismatch-MC rows follow the drawn-fingering netlist change (#237) *(curated)*
- **#332**: DR-0011: re-derive CMRR bound, re-check gain/swing vs market comps, restate swing headroom (PR #303 operator ruling) *(curated)*
- **#342**: design: raise PSRR+ via bias/topology change, re-run 45 corners, carry bounds into spec (PR #303 operator ruling) *(curated)* *(held)*
- **#429**: post-layout: attribute the klt 0.9.0 extracted phase-margin miss (ff / 1.32 V / 125 C) and the tt / 1.08 V / 27 C non-convergence, then route #312 to a design or klt follow-up *(curated)* *(held)*
- **#435**: Resubmit the 1 MΩ and 1 GΩ TT substrate-tie probes and record the results on PR #431 *(curated)* *(held)*
- **#502**: Reproduce the input-noise spectrum audit from a batch run *(curated)* *(held)*
- **#503**: Reproduce the output-swing audit from batch DC sweeps *(curated)* *(held)*
- **#628**: characterization: keep the two Monte Carlo records as superseded lumped-netlist evidence and grade their rows UNVERIFIED across the netlist change (DR-0015) *(curated)*

## Proposed (Architect / Hermit)

- **#105**: signoff: express the statistical rows as klt yield evidence for T1 item 6 (offset MC, mismatch CMRR) *(architect)* *(held)*
- **#640**: Share the common environment-sidecar verification checks *(hermit)*

## Epics

_None._

## Backlog Balance

| Bucket | Count |
|------|-------|
| Operator merge-risk holds | 1 |
| Very important | 2 |
| Important | 12 |
| Ready (`loom:issue`, net of holds/building/open-linked-PRs) | 3 |
| In Progress (`loom:building`) | 5 |
| Held, no other bucket | 5 |
| PRs awaiting review | 3 |
| Approved PRs awaiting merge | 5 |
| Curated | 16 |
| Architect / Hermit proposals | 2 |
| Active epics | 0 |
<!-- guide:plan-body:end -->
