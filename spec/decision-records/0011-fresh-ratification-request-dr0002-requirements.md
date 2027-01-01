# 0011: Fresh ratification request for the DR-0002 requirements, as revised (issue #101)

- **Status**: **Held for redesign. Ratification pending.** On PR #303 at
  `c569844c` the EE key approved the six submitted rows and the market key
  found PSRR+ uncompetitive. The operator sent the design back on 2026-11-08
  (r9-q17) and retained the hold on 2026-12-03 and 2027-01-01. Keep #303
  open until the replacement topology (#332) and its measurements (#342)
  support a fresh submission. The proposed 26.9 dB floor remains unratified.
  This request changes no working limit, comparison rule, grade or evidence.
- **Review history**:
  **Revision 2** (operator send-back after the two-key review of head
  `44d9e7ec`, round 20261031-r5): the three rows whose own records fail their
  working limit (noise, systematic offset, tracking span) are no longer
  submitted as bounds, only as measured values with status; the PSRR+ row
  cites the current record; and the record states what the block is for at
  these numbers. Both keys reviewed that revision.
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
  of ratification. [Revision 5 note on swing, CMRR and gain](../../signoff/characterization/notes/2026-11-22-dr-0011-revision-5.md)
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
six rows remain measured values only. The 1.87 dB DR-0002 floor continues
to govern existing checks. Neither passing that floor nor clearing the
26.9 dB proposal establishes catalog competitiveness.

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

The EE key found that the DR-0002 noise, offset and span limits are
rounded for display from the very extremum that fails them,
with no derivation independent of the measurement. Revision 4 adds open-loop
DC gain, mismatch-inclusive CMRR and the swing headroom rows, which the
operator sent back (r5-q75, r5-q89) pending restatement. This record
therefore does **not** ask either key to ratify a bound for any of these
rows. They are
presented as measured values with their status; they stay unratified
working limits (`[P]`) until the DR-0009 design-margin path
([`design/margin-plan.md`](../../design/margin-plan.md)) or a separate
restated-bound record reviewed on its own selects a bound with margin. This
record picks no margin amount, tolerance or rounding convention and relaxes
nothing: the DR-0002 working limits and the literal comparison rule are
untouched.

| Row | Measured worst case | Status |
|---|---|---|
| Open-loop DC gain | 38.2293 dB (`mos_fs_125C_1.08V`) | PASS against the 37.8 dB working limit. Bound withdrawn. Remeasure on the #332 topology. |
| CMRR, mismatch-inclusive (+3 sigma of Acm, linear; DR-0004) | 26.6826 dB (`mos_ss_-40C_1.08V`) | Meets the 26.68 dB working limit by 0.0026 dB. Bound withdrawn. Remeasure on the #332 topology. |
| Output swing, headroom from VDD / VSS | Largest distances from the rails are 319.059800 mV / 223.073866 mV (both at `mos_ss_125C_1.32V`) | The minima of 251.491128 mV (`mos_fs_-40C_1.08V`) and 141.167273 mV (`mos_ff_-40C_1.08V`) PASS the historical DR-0002 ≥ 251 / ≥ 141 mV working limits. Bounds withdrawn. |
| Input-referred noise, 100 Hz - 1 MHz | 108.949 uVrms (`mos_fs_125C_1.08V`) | FAIL against the 108.9 uVrms working limit; no bound submitted |
| Input offset, systematic | 21.9273527 mV (`mos_fs_125C_1.08V`) | FAIL against the 21.9 mV working limit; no bound submitted |
| Output swing, tracking span | 0.570957773 V (`mos_ss_125C_1.08V`) | FAIL against the 0.571 V working limit; no bound submitted |

All of these remain unratified working limits (`[P]`) with no ratified bound.

At CL = 2 pF with no resistive load, the DR-0001 output ranges common to all
15 process/temperature corners at each supply are 0.2069–0.7722 V at 1.08 V
(span 0.5653 V), 0.2151–0.8893 V at 1.20 V (0.6742 V) and 0.2231–1.0009 V
at 1.32 V (0.7778 V). The lower endpoint rounds up and the upper endpoint
rounds down. The EE key owns the range definition.

The measured CMRR and gain fall below the TLV9001 datasheet minima and
the unverified comparison figures in the revision 5 note. The three-sigma
mismatch term exceeds systematic common-mode gain at 11 of 45 points.
At the binding CMRR point, the mean accounts for 56.5%
of the mean plus three sigma. At `mos_fs_125C_1.08V`, systematic gain alone
exceeds the budget for 50 dB CMRR by a factor of 9.172 at the Av0 the
mismatch record carries — which is *joined*, not re-measured, from the
pre-#241 floating-`inn` open-loop record `20260910-221601-22feaba.csv`, so
Av0 and Acm come from one consistent deck. On the corrected #241 record
`20261015-103057-895d555.csv` the same ratio is 8.711 and the worst
mismatch-inclusive CMRR is 26.9025 dB rather than the 26.6826 dB restated in
r8 above. The joined figures are the basis of record and are not recomputed:
[DR-0014](0014-psrr-cmrr-evidence-reconciliation.md) Finding 4 owns the
re-join and places it out of scope pending separate authorization, and
[DR-0015](0015-mc-rows-superseded-evidence-across-netlist-change.md)
Decision 1 pins the mismatch record with nothing "recomputed against a new
`Av0`". The conclusion holds on either basis.
The grid covers one sizing. Predicting
Av0 and systematic gain after a resize requires new evidence. Ruling r5-q96
selected a replacement topology. [Issue #332](https://github.com/2AMLogic/sg13g2-opamp/issues/332)

## PSRR+ evidence by circuit

The floating-`inn` bench (`707b34c`, #241) produced the apparent 1.5 Hz
supply zero. On the reviewed circuit at `mos_fs_125C_1.08V`, the corrected
`sim/cmrr-psrr/klt/records/20261015-103521-0f41068.compare.json` gives
26.90102966011 dB worst case using rounded open-loop gain. The direct bench
`20261027-011449-f8ef0ba.direct.compare.json` gives 26.9010753234 dB
directly and 26.9010753681 dB by joining the gains at that same corner.
Both methods clear the proposal by about 0.001 dB.

The later 45-point batch at main commit `9098f428` used a changed circuit.
Its worst case was **43.2641753 dB** in
`sim/cmrr-psrr/records/20261224-224019-47ee3d29.csv`
at `mos_ss_-40C_1.08V` at the 10 mHz shelf. The bench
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

The three failures below come from the reviewed circuit’s characterization report,
`signoff/characterization/reports/20261020-052800-9a4a35d.{md,json}` (PR
#292), which grades raw values against the literal bounds with no rounding
or tolerance. As recorded there:

| Row | Literal limit | Raw worst case | Binding point | Grade |
|---|---|---|---|---|
| Input-referred noise | <= 108.9 uVrms | 108.949 uVrms | `mos_fs_125C_1.08V` | **FAIL** |
| Input offset, systematic | <= 21.9 mV | 21.9273527 mV | `mos_fs_125C_1.08V` | **FAIL** |
| Output swing, tracking span | >= 0.571 V | 0.570957773 V | `mos_ss_125C_1.08V` | **FAIL** |

The report's overall verdict is **FAIL** (3 FAIL, 5 MEASURED, 10 PASS,
1 PENDING; 9 of 12 ratified bounds PASS).

**Change since DR-0009.** DR-0009 listed four failing rows. The open-loop DC
gain row now grades PASS (minimum 38.2293 dB against >= 37.8 dB at
`mos_fs_125C_1.08V`) only because the report was re-minted from
`sim/open-loop-ac/records/20261015-103057-895d555.csv`, the grounded-`inn`
record that explicitly supersedes the AC-floating-`inn` record
`20260910-221601-22feaba` (bench defect fixed under #241). The threshold did
not move and no rounding was applied; the prior report with the 37.7812 dB
FAIL remains in `signoff/characterization/reports/` unedited. The same
re-selection also moves the GBW, phase-margin and quiescent-current readings
(now 8.06239 MHz, 61.9872 deg, 119.655 uA), all of which still clear their
bounds. This is a change of evidence, not of requirement.

The three remaining FAILs stay FAIL and, per the section above, are not
submitted as bounds (nor are the PASSing gain, CMRR and headroom rows). No display-rounding convention is
proposed here; the raw worst cases round onto the bounds, but that is not a
pass under the literal comparison rule, and choosing a convention would be a
spec change that needs its own review.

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
5. **Design margin.** The three FAIL rows have no design fix. The
   coordinated plan is [`design/margin-plan.md`](../../design/margin-plan.md);
   it selects no circuit change.
6. **PSRR carry-through (#342).** Once the new design has a defensible
   bound, reconcile `spec/target-spec.md`, `spec/integrator.json`,
   `signoff/characterization/selection.json` and a newly generated report
   with the same circuit and limit. The October report grades the original
   circuit against 1.87 dB using the superseded bench.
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
- If either key concludes that the submitted requirements or the three
  disclosed FAILs need an operator tradeoff (for example a restated bound or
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
