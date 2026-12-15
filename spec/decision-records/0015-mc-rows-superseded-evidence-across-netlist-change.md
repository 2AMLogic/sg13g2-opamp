# 0015 — Offset-MC and CMRR-mismatch-MC evidence across the drawn-fingering netlist change: superseded lumped-netlist records, `UNVERIFIED` on the drawn netlist

- **Status**: decided — operator ruling, option `a`. This record sets no
  spec value, moves no ratified bound and redefines no statistic. It decides
  what evidence three characterization rows may rest on once #237 moves the
  design netlist to the drawn fingering
  ([0008](0008-drawn-fingering-device-representation.md)), and orders the work
  that follows. Implementation is staged; see "Sequencing".
- **Date**: 2026-12-06
- **Decided by**: operator ruling (attended `/fleet:decide` round
  `20261206-r27`, question `r27-slates-J-K`, option `a`; recorded in the
  comments of #326); recorded by Builder agent, issue #326
- **Related**: #326 (the issue this decides), #628 (the characterization
  changes this decision needs; filed for the PR carrying this record),
  #237 (the netlist change this governs; blocked on #628),
  [0008](0008-drawn-fingering-device-representation.md) (the drawn fingering;
  its "Consequences" states the gate answered here),
  [0004](0004-cmrr-mismatch-inclusive-ratification.md) (the CMRR bound and
  statistic kept in force),
  [0002](0002-target-spec-ratification.md) (the offset row: its ratified
  systematic bound and residual (b)),
  [0014](0014-psrr-cmrr-evidence-reconciliation.md) (leaves `cmrr-mismatch`
  on its joined `Av0`), #105 (the release condition), #497 (the deterministic
  records), #98, #107, #108

## Context

[0008](0008-drawn-fingering-device-representation.md) decides that the
schematic carries the drawn fingering, and that the netlist change and the
re-runs of every pre-layout bench land together: the characterization report
(`signoff/characterization/generate.py`, gated in CI by
`signoff/check_signoff.py`) rejects any selected record whose simulated
netlist is not the committed design netlist.

Two of the benches that read `design/netlist/opamp_core.spice` are local
Monte Carlo grids that cannot be re-run that way:

- `sim/input-offset/run_offset_mc.sh`: the device-mismatch offset campaign
  behind the `input-offset-mc` record
  (`sim/input-offset/records/mc-20260921-174056-0a509fb.{csv,md}` and its
  `-draws.csv`). It supplies the offset row's mismatch-driven 3σ figures,
  which are measured `[P]` and not ratified.
- `sim/cmrr-mismatch/run_cmrr_mismatch_mc.sh`: the mismatch-inclusive CMRR
  campaign behind the `cmrr-mismatch` record
  (`sim/cmrr-mismatch/records/20260921-172304-65f5fb4.{csv,md}`). It is the
  entire measured basis of the ratified CMRR bound, ≥ 26.68 dB worst-case
  [DR-4].

Neither has a `klt sim` form and none is planned. #98 asked for one and was
closed as not planned on 2026-10-10, because DR-0004's value is a cross-sample
statistic that belongs to T1 item 6 (#105). #105 is blocked on #108 (its park
record of 2026-10-09; #107 closed 2026-10-10). A dispatch worker may not run
either grid locally, so after #237 no existing path pairs these two records
with fresh evidence.

**What the reader does today.** At `cc8b9b60` (2026-12-06),
`signoff/characterization/records.py:252-258` holds every selected record to
one rule with no exemption: the normalized hash of its `netlist_snapshot`
(comments and blank lines dropped) must equal that of
`design/netlist/opamp_core.spice`, or the record "characterizes a different
circuit" and every row that reads it grades `ERROR`. Reproduction, with
nothing in the repository written: a scratch `git archive` export of
`cc8b9b60`, with only `design/netlist/opamp_core.spice` rewritten to 0008's
as-drawn table, makes `generate.py` exit 1 with overall `ERROR` (18 of 19
rows `ERROR`; the 19th is Area, `PENDING`) and `--mint` refuses.
`input-offset-mc` and `cmrr-mismatch` are among the nine records reporting a
different circuit. On main the three affected rows read `PASS`
(`cmrr_mismatch`, 26.6826 dB at `mos_ss_-40C_1.08V`, a raw margin of 0.0026 dB
over the bound) and `MEASURED` (`offset_mc_3sigma` 27.3996487 mV,
`offset_mc_total` 46.6868332 mV), and the report's overall verdict is `FAIL`
for three unrelated literal-bound misses.

**The precedent, and how far it reaches.** `open-loop-ac-floating-inn` (#241;
`signoff/characterization/README.md`, "Corrected open-loop record") is kept
selected and hash-pinned beside the record that superseded it, with a caveat
saying exactly what it still stands for: the `Av0` join of the CMRR mismatch
summary. That is the pattern the operator chose. It has not met a netlist
change yet. Both open-loop records describe the same netlist, so the
same-netlist rule never had to tell a superseded record from a foreign one.
Here the superseded records describe the lumped circuit (normalized hash
`sha256:c7134728…` at `cc8b9b60`), and the drawn circuit is a different
operating point: 0008 measures Iq at 81.5 µA against 109.7 µA at `mos_tt` /
27 °C / 1.20 V. Their figures are not evidence about it.

## Decision

**The operator's option `a`:** "Keep the two MC records pinned to the lumped
netlist as explicitly superseded, caveated evidence; grade those rows
UNVERIFIED on the drawn netlist until #105 produces klt yield evidence."

1. **The records stay.** `input-offset-mc` and `cmrr-mismatch` remain in
   `signoff/characterization/selection.json`, selected and pinned by sha256
   exactly as committed, together with the populations behind them (the
   offset draws, the 45 CMRR sample files) and the `Av0` join they were
   measured against (`open-loop-ac-floating-inn`). They are superseded as
   evidence for the design netlist and are described as what they are:
   audited measurements of the lumped circuit. Nothing is re-stamped,
   recomputed against a new `Av0`, or deleted; `sim/` stays append-only.
2. **On the drawn netlist the rows read `UNVERIFIED`.** That grade is a
   non-passing one. No value measured on the lumped circuit is compared with
   a bound on behalf of the drawn circuit, so `cmrr_mismatch` is neither
   `PASS` nor `FAIL`, and the two offset figures are not published as
   `MEASURED` for the drawn circuit. Each row keeps its class and, where it
   has one, its bound copied verbatim from the spec, and carries its
   historical figures labelled with the netlist they describe and this record.
   While any ratified row is `UNVERIFIED`, the report's overall verdict is
   not `PASS`.
3. **No bound moves; the statistic is unchanged.** The CMRR bound stays
   ≥ 26.68 dB worst-case [DR-4], with the definition that is part of it: per
   grid point, the CMRR of the +3σ part of the 300-draw common-mode-gain
   distribution, mean + 3σ in the linear domain under the joined open-loop
   `Av0`
   ([0004](0004-cmrr-mismatch-inclusive-ratification.md)). The offset row
   keeps its ratified systematic bound (+21.9 mV worst-case [DR-2]) and its
   `[P]` mismatch figures
   ([0002](0002-target-spec-ratification.md), residual (b)). No limit, tag or
   status vocabulary in `spec/target-spec.md` changes.
4. **What releases the rows.** Statistical evidence simulated on the drawn
   netlist, selected deliberately. #105's `klt yield` form is the path the
   ruling names. Two consequences follow from items 1–3 and are fixed here so
   the release cannot be misread:
   - The existing draws and samples cannot release a drawn-netlist row,
     whatever verdict they earn. They are lumped-netlist evidence.
   - A yield verdict against per-draw limits (#108) is item 6 evidence. It
     does not by itself re-grade the DR-0004 aggregate, which is not a
     per-draw limit (#107's note on the statistic). `cmrr_mismatch` is
     re-graded from the same campaign's per-draw population, with the
     unchanged statistic and bound.
5. **The characterization changes are one follow-up.** The reader cannot yet
   express items 1–2: it has no declaration for a record of another circuit
   and no `UNVERIFIED` verdict. That work is #628, filed at `loom:triage` by
   the PR carrying this record, and #237 is blocked on it. #628 carries a
   negative control proving that a historical record cannot pass a
   drawn-netlist row. #497 covers the deterministic records separately.

### Which rows are graded on which netlist after #237 lands

| Report row | Class and bound | Evidence record | Circuit the evidence describes | Grade until item 4 |
|---|---|---|---|---|
| `cmrr_mismatch` | ratified, binding: ≥ 26.68 dB worst-case [DR-4] | `cmrr-mismatch`, its `mc_samples`, and `av0_join: open-loop-ac-floating-inn` | lumped | `UNVERIFIED` |
| `offset_mc_3sigma` | measured `[P]`, no bound | `input-offset-mc` and its `draws_csv` | lumped | `UNVERIFIED` |
| `offset_mc_total` | measured `[P]`, no bound | `input-offset-mc` and its `draws_csv` | lumped | `UNVERIFIED` |
| the fifteen other graded rows: eleven ratified deterministic rows, the superseded `cmrr_systematic` floor, three ICMR rows | unchanged | deterministic records | drawn, once #237 re-runs them (batch forms per #497 and #325) | as on main: `PASS`, `FAIL`, `INCOMPLETE` or `MEASURED` |
| Area | pending, unratified (`[TBD-12]`) | none | n/a (not simulated on either netlist) | `PENDING`, as on main |

This record decides only the three Monte Carlo rows. The deterministic rows
are re-run, not reinterpreted, and a re-run row that misses its bound is
reported and goes through `spec/` (0008, "Consequences").

### Alternatives, as the operator ranked them

- **`b`: hold the netlist change in #237 until #105 delivers drawn-netlist
  yield evidence for both rows.** Full evidence on one netlist at the end, but
  it ties item 7 to the item 6 chain (#108, #105), which has no date.
- **`c`: authorize a named simulation host to run the two existing Monte
  Carlo grids once on the drawn netlist.** Drawn-netlist evidence soonest, but
  it gives up batch-fleet provenance for those two records, and a human must
  name the host and grant the permission, which no agent can.
- **`a`** lets #237 and the item 7 chain proceed on the batch fleet now and
  relaxes no bound. Its cost, in the operator's words: two ratified
  statistical rows have no passing evidence on the drawn circuit until item 6
  lands.

## What this record does not decide

- **`spec/target-spec.md` text.** None changes here. The CMRR row and the
  offset row cite the lumped-netlist Monte Carlo records as their measured
  envelopes, and remain true descriptions of those records. Annotating that
  prose for the drawn netlist is a spec edit; it belongs to the review of the
  #237 landing, not to this record.
- **How the reader represents a superseded record or `UNVERIFIED`**: the
  selection fields, the verdict's rank beside `INCOMPLETE`, the rendering.
  That is #628's, under the contract stated there.
- **T1 items 5 and 6.** Both are unchanged. `cmrr_mismatch` is already a
  declared item 5 gap and item 6 is `unmet` (`signoff/README.md` at
  `cc8b9b60`); this record makes the item 8 report say what the manifest
  already says.
- **Yield limits and `target_yield` (#108), the deterministic records (#497,
  #325), and post-layout item 7 (#86).**

## Sequencing

1. Done by the PR carrying this record: this decision, #628 filed, #237
   blocked on #628.
2. **#628**: the reader, the selection schema, the report and the negative
   controls. The committed selection and the committed report
   `20261127-060706-47d6403` do not change, because the design netlist is
   still the lumped one and nothing is historical yet. #497, which changes
   `open-loop-ac-floating-inn`'s other consumer (open-loop DC continuity),
   keeps that record selected and pinned whichever of the two lands first.
3. **#237**, after #628 and #325: the netlist change, the deterministic
   re-runs and re-selections, and the declarations for `input-offset-mc`,
   `cmrr-mismatch` and `open-loop-ac-floating-inn`, in one change. Then a new
   report is minted. It carries three `UNVERIFIED` rows and its overall
   verdict is not `PASS`.
4. **#105**, after #108: statistical evidence on the drawn netlist. A
   deliberate re-selection then re-grades the three rows.
