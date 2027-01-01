# 0011: Fresh ratification request for the DR-0002 requirements, as revised (issue #101)

- **Status**: **Held for redesign. Ratification pending.** On PR #303 at
  `c569844c` the EE key approved the six submitted rows and the market key
  found PSRR+ uncompetitive. The operator sent the design back on 2026-11-08
  (r9-q17) and retained the hold on 2026-12-03 and 2027-01-01. Keep #303
  open until the replacement topology (#332) and its measurements (#342)
  support a fresh submission. The proposed 26.9 dB floor remains unratified.
  This request changes no working limit, comparison rule, grade or evidence.
- **Review history**:
  **Revision 2** followed the operator send-back after both keys reviewed
  `44d9e7ec` (round 20261031-r5). It withdrew the three bounds that failed
  on the lumped netlist (noise, systematic offset and tracking span),
  updated the PSRR+ citation and described the intended use of the block.
  Both keys reviewed that revision.
  **Revision 3** (operator ruling r5-q75 option 3 on the market-key
  escalation at head `e14ccdc2`: restate the bounds): the PSRR+ row is
  restated to >= 26.9 dB and the two documentation fixes land. The CMRR,
  gain and swing rows are **not yet restated**; they need re-derivation or a
  design change and are tracked separately. Both keys reviewed that revision.
  **Revision 4** (operator send-back r5-q89 option 2, items A-C): open-loop
  DC gain (>= 37.8 dB), mismatch-inclusive CMRR (>= 26.68 dB) and the swing
  headroom rows (>= 251 / >= 141 mV) are moved out of the submitted table
  into "Rows not submitted as bounds", as Revision 2 did for noise, offset
  and span.
  **Revision 5** records the market rejection and the evidence needed for
  resubmission. The six candidate bounds below stay on hold together.
  Under r5-q99, #333 can record the DR-0001 output ranges independently
  of ratification. The 2027-01-01 update uses the drawn-device records.
  [Revision 5 note on swing, CMRR and gain](../../signoff/characterization/notes/2026-11-22-dr-0011-revision-5.md)
- **Date**: 2026-10-20
- **Decided by**: operator direction (attended fleet-decide 2026-10-19,
  option 1: prepare a focused documentation-only fresh-ratification PR,
  recorded in the comments of #101); prepared by Builder agent, issue #101.
  The direction authorizes preparation only. It is not a key and approves no
  target value.
- **Related**: #101 (stays open; this PR is `Part of #101`, never
  `Closes`), PR #27 (carried DR-0002), [DR-0002](0002-target-spec-ratification.md),
  [DR-0009](0009-literal-limits-design-margin-direction.md) (the completed
  PR #27 search and the literal-limit direction),
  [DR-0004](0004-cmrr-mismatch-inclusive-ratification.md),
  [DR-0010](0010-statistical-row-yield-requirements-proposal.md),
  PR #292 (corrected open-loop evidence report),
  [DR-0014](0014-psrr-cmrr-evidence-reconciliation.md) (Finding 4: the CMRR
  mismatch record's joined `Av0`),
  [DR-0015](0015-mc-rows-superseded-evidence-across-netlist-change.md)
  (Decision 1: superseded MC records are not recomputed),
  [`design/margin-plan.md`](../../design/margin-plan.md),
  `ratification/ee-key/`, `ratification/market-key/`

## Context

DR-0002 states that its bounds bind only when PR #27 is ratified by an EE
key and a market key, each posted as a PR review verdict by someone who is
neither the PR author nor the design author. DR-0009 recorded the search for
that trail (PR #27 reviews, timeline, repository and upstream-epic searches)
and found **no** key verdict: PR #27 has zero formal reviews and was merged
by the fleet bot. DR-0009 did not claim authority is absent everywhere, and
this record does not either.

This record does **not** reconstruct, infer or backdate any approval. It
does not cite the PR #27 merge, the Judge evaluation or the operator
direction as a key. It asks for new, real verdicts on the requirements
as revised here.

## What is submitted for review

The table preserves the six proposals reviewed at Revision 4. The other
six rows are shown for evidence and status only. The 1.87 dB DR-0002
floor continues to govern existing checks. Neither passing that floor nor
clearing the 26.9 dB proposal establishes catalog competitiveness.

| Row | Requirement | Source |
|---|---|---|
| GBW (CL = 2 pF) | >= 4.74 MHz worst case | DR-0002 |
| Phase margin | >= 60 deg | DR-0002 |
| Slew rate (CL = 2 pF) | >= 7.51 V/us worst edge | DR-0002 |
| PSRR+ (DC shelf) | >= 26.9 dB worst case (held after market review) | Revision 3, r5-q75 option 3 |
| Quiescent power | <= 119.7 uA total VDD current | DR-0002 |
| Supply / temperature | 1.2 V +/-10 %, -40...+125 C | DR-0002 |

The reviewers should also see the operating conditions, loads and the
45-point `mos_tt/ss/ff/sf/fs` x `{-40, 27, 125} C` x `{1.08, 1.2, 1.32} V`
grid exactly as DR-0002 states them.

## Rows not submitted as bounds (measured value and status only)

The EE key found that the original noise, systematic offset and span
limits came from rounding the failing extrema on the lumped netlist.
The withdrawals in revisions 2 and 4 apply only to this fresh request.
The [target spec](../target-spec.md) still marks gain, noise and swing
`Ratified [DR-2]`, offset `Ratified, systematic only [DR-2]` and CMRR
`Ratified, mismatch-inclusive [DR-4]`. [Gap 1](#unresolved-evidence-and-authority-gaps)
covers the unresolved approval trail.

The [December 24 characterization report](../../signoff/characterization/reports/20261224-230059-47ee3d2.md)
grades the [selected evidence](../../signoff/characterization/selection.json)
for the DR-0001 topology with [DR-0008 drawn fingering](0008-drawn-fingering-device-representation.md).
Total device widths and lengths are unchanged. The table separates the
two rail checks and uses the literal limits on raw values. All deterministic
measurements cover the 45-point grid with CL = 2 pF and no resistive load.

| Row | Literal limit | Drawn worst case | Binding point | Status |
|---|---|---|---|---|
| Open-loop DC gain | ≥ 37.8 dB | 42.6755 dB | `mos_fs_125C_1.08V` | PASS |
| CMRR, mismatch-inclusive (linear Acm mean + 3 sigma) | ≥ 26.68 dB | No drawn mismatch grid | — | UNVERIFIED |
| Headroom from VDD | ≥ 251 mV | 200.342314 mV | `mos_ff_-40C_1.08V` | **FAIL** |
| Headroom from VSS | ≥ 141 mV | 125.805897 mV | `mos_fs_-40C_1.08V` | **FAIL** |
| Input-referred noise, 100 Hz to 1 MHz | ≤ 108.9 µVrms | 105.5331515876 µVrms | `mos_fs_125C_1.08V` | PASS |
| Input offset, systematic | ≤ 21.9 mV | 2.81117681 mV | `mos_ss_-40C_1.08V` | PASS |
| Tracking span, single corner | ≥ 0.571 V | 0.633473102 V | `mos_ss_125C_1.08V` | PASS |

### Output swing

The [drawn swing record](../../sim/output-swing/records/20261224-223555-47ee3d29.csv)
uses the −6 dB incremental-gain criterion (half the corner's peak), nominal
devices without mismatch, CL = 2 pF and no resistive load. Each range
intersects the 15 process/temperature windows at that supply. The lower
endpoint rounds up and the upper endpoint down before subtraction. The EE
key owns the range definition.

| VDD | Common Vout tracking range | Span |
|---|---|---|
| 1.08 V | 0.1910–0.8236 V | 0.6326 V |
| 1.20 V | 0.1990–0.9353 V | 0.7363 V |
| 1.32 V | 0.2069–1.0477 V | 0.8408 V |

Worst rail reach corresponds to the **largest** distances,
272.279314 mV from VDD at `mos_ss_125C_1.32V` and
206.840519 mV from VSS at `mos_sf_125C_1.32V`. The literal ≥ limits
grade the **smallest** distances, as shown in the status table. The
0.571 V limit applies to each individual corner's tracking span.

### Gain and common-mode rejection

The [drawn DC gain](../../sim/open-loop-ac/records/20261224-224038-47ee3d29.csv)
trails the lowest carried comparison (about 83.5 dB, unverified) by about
41 dB. The [drawn systematic CMRR](../../sim/cmrr-psrr/records/20261224-224019-47ee3d29.csv)
falls to **27.5859 dB** at `mos_ss_-40C_1.08V`. Systematic common-mode
gain alone reaches **13.204×** the budget for 50 dB CMRR at that point.
This comparison uses nominal devices. Under
[DR-0015](0015-mc-rows-superseded-evidence-across-netlist-change.md)
Decisions 1 and 2, the mismatch record stays pinned to the superseded
lumped netlist and cannot grade the drawn netlist.

**Lumped history only.** The [mismatch record](../../sim/cmrr-mismatch/records/20260921-172304-65f5fb4.csv)
joined Av0 from the floating-`inn` record `20260910-221601-22feaba.csv`.
Its mismatch-inclusive minimum was 26.6826 dB. Systematic gain alone
reached 9.172× the 50 dB budget at `mos_fs_125C_1.08V`. For comparison
only, the corrected #241 Av0 (`20261015-103057-895d555.csv`) gives
26.9025 dB and 8.711× on that same lumped grid. [DR-0014](0014-psrr-cmrr-evidence-reconciliation.md)
Finding 4 leaves a re-join out of scope. Predicting Av0 and systematic
gain after a resize requires new measurements. Ruling r5-q96 on
[#332](https://github.com/2AMLogic/sg13g2-opamp/issues/332) selected a
replacement topology.

## PSRR+ evidence by circuit

The floating-`inn` bench (`707b34c`, #241) produced the apparent 1.5 Hz
supply zero. On the lumped netlist at `mos_fs_125C_1.08V`, the corrected
`sim/cmrr-psrr/klt/records/20261015-103521-0f41068.compare.json` gives
26.90102966011 dB worst case using rounded open-loop gain. The direct bench
`20261027-011449-f8ef0ba.direct.compare.json` gives 26.9010753234 dB
directly and 26.9010753681 dB by joining the gains at that same corner.
Both methods clear the proposal by about 0.001 dB.

The [selected drawn-netlist batch](../../sim/cmrr-psrr/records/20261224-224019-47ee3d29.csv)
gives **43.2641753 dB** worst case at `mos_ss_-40C_1.08V` on the
10 mHz shelf across 45 points. The bench
checks the plateau at 0.1 Hz. It supplies neither the 100 Hz to 10 kHz
response nor evidence for the replacement topology in #332.

## What the block is for at these numbers

The amplifier targets embedded loads of 2 pF on a shared 1.2 V core rail.
At 26.9 dB, a 10 mV supply disturbance on the DC shelf produces about
452 uV of input-referred error. The [market review](https://github.com/2AMLogic/sg13g2-opamp/pull/303)
compared the proposal with these guaranteed minima at 25 C. The parts use higher
supplies and different loads, so the comparison concerns supply rejection
and does not establish operation at 1.08 V.

| Part | DC PSRR minimum | Gap to 26.9 dB proposal | Gap to December worst case |
|---|---:|---:|---:|
| TI LMV321A (SBOS923I) | 78 dB | 51.1 dB | 34.7 dB |
| TI TLV9001 (SBOS833R) | 80 dB | 53.1 dB | 36.7 dB |
| TI TLV9061 (SBOS839N) | 81.9 dB (80 uV/V maximum) | 55.0 dB | 38.6 dB |

Under r5-q75 the amplifier must earn catalog standing on its own performance.
Even the December result falls short of all three minima. The operator
requires a circuit improvement before resubmission. The comparison values
are benchmarks. Setting a new limit from the measured minimum would leave
the market finding unresolved.

## Disclosed failures (raw values against the literal limits)

The drawn report grades **FAIL** overall. Of 12 binding bounds, nine
pass, two fail and one is unverified. Headroom from VDD falls below
251 mV at 30 of 45 points and headroom from VSS falls below 141 mV at
15 of 45. The report's third FAIL compares systematic CMRR with the
superseded 30.75 dB floor, retained for context only. The binding
mismatch-inclusive CMRR row and both statistical offset rows are
`UNVERIFIED` under DR-0015.

**Change since DR-0009.** On the superseded lumped netlist, correcting
the floating-`inn` bench (#241) moved gain from 37.7812 dB to 38.2293 dB.
The [October report](../../signoff/characterization/reports/20261020-052800-9a4a35d.md)
then passed gain and still failed noise, systematic offset and tracking
span. All four pass on the December drawn netlist. Neither the limits
nor the grading rule changed. The drawn grid also gives 8.22819 MHz
minimum GBW, 60.4569° minimum phase margin, 7.51319133 V/µs worst-edge
slew and 84.8524 µA maximum quiescent current. All four clear their
existing limits.

## Unresolved evidence and authority gaps

These are stated so the reviewers do not mistake this request for closure:

1. **PR #27 approval trail** — still not located (DR-0009). This request is
   the remedy the operator chose; it does not declare PR #27 validly
   ratified, and DR-0004 (which builds on DR-0002) inherits the same open
   question.
2. **Downstream consumers of the re-selected record.** The historical
   CMRR/PSRR records and other results derived from the old Av0 keep their
   actual provenance. They were not recomputed against the corrected record.
   Any dependency that needs new evidence requires separately authorized
   simulation; none is authorized or run here.
3. **Offset statistical basis (DR-0002 residual (b)).** The systematic offset
   limit is not submitted (measured value with status only, see "Rows not
   submitted as bounds"); the statistical basis is outstanding and is the
   subject of the DR-0010 proposal, which is itself unratified.
4. **Other DR-0002 residuals**: Area (`[TBD-12]`, needs layout), loaded
   output swing, and the HV stretch row remain un-ratified and out of scope.
5. **Design margin.** Both drawn headroom minima miss their literal
   limits. The [margin plan](../../design/margin-plan.md) covers the
   earlier lumped failures. The replacement design needs fresh measurements
   of both rails and the tracking windows.
6. **PSRR carry-through (#342).** Once the new design has a defensible
   bound, reconcile `spec/target-spec.md`, `spec/integrator.json`,
   `signoff/characterization/selection.json` and a newly generated report
   with the same circuit and limit. The December report grades the drawn
   circuit against 1.87 dB. The 26.9 dB proposal remains on hold.
7. **No new simulation.** Everything above is offline reading of committed
   records. No bench was re-run for this request.

## What the reviewers are asked to do

Before requesting both keys again, re-run every row on the #332 design
across all 45 points, including output swing and 300 mismatch trials per
point for CMRR (r5-q99). Report the binding PSRR+ corner, the DC shelf and
100 Hz to 10 kHz rejection (#342), and any trade in GBW, phase margin,
slew or supply current at the specified loads and rails. If the design
cannot close the gap, document the evidence and seek an operator ruling.
Keep the hold through Judge review.

On the revised head of #303 carrying that evidence, request fresh independent
verdicts through `ratification/ee-key/` and `ratification/market-key/`.

- The **EE key** assesses whether the submitted requirements are supported
  by the cited evidence, including the corrected open-loop record and the
  current PSRR record, and the measured-value-only rows.
- The **market key** assesses whether the submitted requirements are
  competitive; per DR-0002 and #372, any bound weaker than a previously
  ratified one is found competitive or escalated.
- Each reviewer must be independent of the other, the author of #303 and the design's author.
- If either key concludes that the submitted requirements or the
  disclosed failures need an operator tradeoff (for example a restated bound or
  a rounding convention), it follows the protocol's escalation path to the
  operator. A requirement change is a new proposal reviewed on its own, not
  an edit to this record.

## Decision

Ratification pending. Both independent keys must approve the same revised
head of #303 under [#372](https://github.com/2AMLogic/2am/issues/372).
The operator then ratifies and the merge commit records the decision.
The prior EE approval applies only to its reviewed head. The PR #27
provenance gap stays open until ratification.

## Out of scope

- Supplying either key, or treating the operator direction, the Judge, the
  Champion or the fleet bot as a key.
- Changing any limit, the comparison
  rule, rounding, or any grade.
- Editing or regenerating any historical report, record or FAIL.
- Any simulation, EDA campaign, spending, provisioning, circuit change,
  merge authority or closure of #101.
