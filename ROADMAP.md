# Roadmap

A two-stage Miller-compensated op-amp on IHP SG13G2 (CMOS devices only), the
SiGe-PDK leg of a three-foundry twin with the gf180 and sky130 op-amps, with
every spec row carried on recorded PVT evidence. It is driving toward T1
sim-validated: all 11 items of the klayout-tools design-evidence checklist
graded `met` in the record under `signoff/reports/`, against a spec ratified
by both keys. Since 2026-11-04 that means on a replacement topology whose
CMRR, gain and PSRR+ stand against catalog parts, not on the DR-0001 circuit
measured so far.

Status as of 2026-12-21, `main` @ `7d2c3b8`.

This file orders the work. [`WORK_PLAN.md`](WORK_PLAN.md) is the generated
label snapshot and the newest record under [`signoff/reports/`](signoff/reports/)
is the verdict of record; where they disagree with this file, this file is
stale.

## Where it stands

The graded register (`signoff/reports/20261127-060754-47d6403.signoff.json`,
graded at the klayout-tools revision in `signoff/klt-pin.txt`, v0.8.0) marks
**7 of 11 T1 items met**. Tracker: [#3](https://github.com/2AMLogic/sg13g2-opamp/issues/3).

| T1 item | Verdict | Evidence, or what is missing |
|---|---|---|
| 1 Design sources | met | `design/opamp_core.sch`, `design/netlist/opamp_core.spice` |
| 2 Layout | met | `layout/opamp_core/opamp_core.gds`, generator `layout/opamp_core/generate.py` |
| 3 DRC clean | met | `layout/opamp_core/drc_report.json` (coverage gaps quoted in `layout/README.md`) |
| 4 LVS clean | met | `layout/opamp_core/lvs_report.json`, `match` |
| 5 Corner verification | unmet, `check_failed` | Of seven cited `klt sim` envelopes, noise, systematic offset and swing miss their bounds. The register also lists `cmrr_mismatch` in `detail.declared_gaps`. |
| 6 Monte Carlo evidence | unmet, `no_evidence` | offset and CMRR campaigns exist as harness records; no `klt yield` report, and no ratified per-draw limit or target yield |
| 7 Post-layout | unmet, `no_evidence` | The `klt pex` report on the drawn netlist (2026-12-27, #86) fails phase margin on the extracted leg at `mos_ff/1.32 V/125 C` (59.81 deg vs 60) and carries one unresolved corner (`mos_tt/1.08 V/27 C`, inconclusive on both extracted legs); report `layout/opamp_core/pex_report.json`, envelopes in `sim/post-layout/records/20261227-225831-e235e5e9/`, follow-up #767 (design) (`signoff/README.md`, "Item 7") |
| 8 Characterization report | unmet, `check_failed` | `signoff/characterization/reports/20261127-060706-47d6403.md` is FAIL: 9 of 12 ratified bounds pass, `input_noise`, `offset_systematic` and `swing_span` miss as written |
| 9 Testbenches shipped | met | `signoff/evidence/testbenches.json` |
| 10 Repo hygiene | met | `signoff/evidence/hygiene.json` |
| 11 Power delivery | met | `layout/opamp_core/erc_report.json` plus the item 4 LVS report |

Spec: `spec/target-spec.md` is ratified in part (DR-0002, DR-0004). The literal
limits stand and the raw FAILs stand (DR-0009). Area stays `[TBD-12]` (DR-0007
is `proposed`). DR-0010 (statistical-row yield requirements) and DR-0011
(fresh ratification request) are on `main` unratified.

**The direction changed on 2026-11-04 and has not moved since.** The ruling on
[#332](https://github.com/2AMLogic/sg13g2-opamp/issues/332): open a topology
decision record that supersedes DR-0001, re-run every row on it, and ratify
DR-0011 once on the new design. PSRR+ is to be raised through the design, not
the spec ([#342](https://github.com/2AMLogic/sg13g2-opamp/issues/342)), and PR
[#303](https://github.com/2AMLogic/sg13g2-opamp/pull/303) is held until it is
(ruling of 2026-12-03 on that PR). No topology record is on `main`:
DR-0012 to DR-0015 decide other things, and the next free number is 0016.

What landed since the last roadmap, all on the DR-0001 circuit:

- **Batch evidence.** The open-loop, slew, offset, CMRR/PSRR, ICMR and
  output-swing benches now reproduce on the batch fleet (#500, #501, #504,
  #505, #325, #503). Input noise is the one left ([#502](https://github.com/2AMLogic/sg13g2-opamp/issues/502)).
- **Compensation study** (`sim/post-layout/cc-sizing-430/`, `rz-nulling-430/`,
  `rz-layout-430/`, [`rz-trim-430/`](sim/post-layout/rz-trim-430/README.md)).
  The retained layout misses phase margin at fast/hot on the newer extraction.
  With a 2 kΩ `rppd` nulling resistor and a 24.3 µm Miller capacitor, the
  candidate meets the extracted phase-margin and schematic slew bounds. Only
  7 of 45 extracted slew corners completed, so DR-0013 leaves that row
  `ungraded`. These measurements inform sizing for #332.
- **Decision records**: DR-0012 (typical passives on the standing grid, and a
  nine-section sweep when a drawn resistor lands), DR-0013 (extracted-leg
  slew requires a rerun with the resistor body tied to the rail hub), DR-0014
  (CMRR/PSRR evidence citations, no bound moved), DR-0015 (the two Monte
  Carlo records become historical and their rows `UNVERIFIED` when #237
  adopts the drawn fingering).

## Now

1. **Topology decision record for the CMRR / gain / PSRR+ redesign**
   ([#332](https://github.com/2AMLogic/sg13g2-opamp/issues/332)).
   Done when `spec/decision-records/0016-*.md` is on `main` with status
   `proposed`, a first-order derivation of mismatch-inclusive CMRR, gain and
   PSRR+ that cites `sim/gm-id-characterization/` for every sizing choice, the
   compensation constraints from the #430 study, and the DR-0001 rows it
   supersedes. Slew and quiescent current are re-derived, not inherited. The
   45-corner re-runs are Next. The topology decision record can proceed while
   #497 is pending.

`WORK_PLAN.md` lists nothing as ready today: #332 is held by its own open PR
[#333](https://github.com/2AMLogic/sg13g2-opamp/pull/333), which is stacked on
the held branch of PR #303. See the first open question.

## Next

- **Schematic, netlist and benches on the new topology**
  ([#332](https://github.com/2AMLogic/sg13g2-opamp/issues/332),
  [#342](https://github.com/2AMLogic/sg13g2-opamp/issues/342)). After Now 1 is
  ratified: `design/opamp_core.sch`, the regenerated netlist, and new
  append-only 45-corner `klt sim` records for every row. #342 then measures
  PSRR+, adds a bias or cascode change only if the worst case is still short,
  and carries the restated bounds into `spec/`. Landing a changed schematic
  netlist for either issue requires #497 and refreshing the six deterministic
  characterization records against that netlist. The Monte Carlo CMRR grid's
  budget is stated on #332 before it is launched.
- **Deterministic characterization across a netlist change**
  ([#497](https://github.com/2AMLogic/sg13g2-opamp/issues/497)). Refresh
  six records from batch evidence on the changed netlist. They cover open-loop
  AC with DC continuity, slew, input noise, output swing, systematic input
  offset and CMRR/PSRR. Input noise (#502) is the last open bench. #237 owns
  ICMR selection and the coordinated report on the drawn netlist.
- **DR-0011 prose and review hygiene**
  ([#344](https://github.com/2AMLogic/sg13g2-opamp/issues/344),
  [#343](https://github.com/2AMLogic/sg13g2-opamp/issues/343)), after #332 and
  #342 fix the numbers they refer to.

## Later

- **Drawn-fingering netlist** (DR-0008 step 3,
  [#237](https://github.com/2AMLogic/sg13g2-opamp/issues/237)), after #497.
  Verify the regenerated `ng`/`m` netlist with `design/check_netlist_regen.py`.
  Run `bash layout/opamp_core/run_lvs.sh` against the expanded reference and
  match all 38 devices with zero mismatches. Select the drawn-netlist ICMR
  batch result for item 8. Under DR-0015 the two Monte Carlo records stay
  pinned to the lumped netlist as historical evidence. Mint and reproduce the
  drawn-netlist report with their three rows graded `UNVERIFIED`.
- **Post-layout citation, T1 item 7**
  ([#86](https://github.com/2AMLogic/sg13g2-opamp/issues/86)). The 2026-12-27
  runs used the drawn fingering on both legs. The complete command-mode
  report (180 rows, four client envelopes with batch job IDs) is committed:
  the extracted leg failed phase margin at `mos_ff/1.32 V/125 C` (#767), and
  `mos_tt/1.08 V/27 C` is unresolved (inconclusive on both extracted legs;
  #768 made the harness carry it instead of aborting, #770). Item 7 stays
  uncited. Citation requires a run whose extracted leg clears every bound
  at every graded corner.
- **Statistical rows as `klt yield` evidence, T1 item 6**
  ([#105](https://github.com/2AMLogic/sg13g2-opamp/issues/105)), after #108,
  on the drawn netlist (DR-0015 step 4).
- **Layout of the new topology, and items 2 to 4, 7 and 11 re-earned on it.**
- **Area row**, once DR-0007's definition is ratified.

## Blocked and waiting

- **Ratification of DR-0011 and DR-0010**
  ([#300](https://github.com/2AMLogic/sg13g2-opamp/issues/300),
  [#108](https://github.com/2AMLogic/sg13g2-opamp/issues/108); PR #303).
  Agents do not ratify. PR #303 is held and waits on the design fix in #342.
  Items 5 and 8 cannot turn `met` until bounds are ratified on the new design.
- **Input-noise spectrum from a batch run**
  ([#502](https://github.com/2AMLogic/sg13g2-opamp/issues/502)): spectrum
  export shipped in [klayout-tools v0.10.0](https://github.com/2AMLogic/klayout-tools/releases/tag/v0.10.0)
  on December 5. Confirm that the deployed batch runner returns the spectrum
  ([klayout-tools#7872](https://github.com/2AMLogic/klayout-tools/issues/7872)),
  select the matching client through `KLT` in `sim/input-noise/klt/run.sh`,
  and capture and pin the log and 81-point spectrum for each of the 45 corners
  for the independent noise audit. #502 holds #497, which gates the #312
  candidate, #237, and changed schematic netlists for #332 and #342. The
  post-layout citation (#86) follows #237.
- **Layout pin move**
  ([#312](https://github.com/2AMLogic/sg13g2-opamp/issues/312)): `layout/klt-pin.txt`
  is still v0.6.0. Regenerated at a newer klayout-tools, the layout returned
  one phase-margin miss and one non-convergent corner out of 45 post-layout
  ([#429](https://github.com/2AMLogic/sg13g2-opamp/issues/429)). The miss is
  attributed (PR #431); the convergence finding waits on two probe runs that
  need a worker able to submit batch jobs
  ([#435](https://github.com/2AMLogic/sg13g2-opamp/issues/435), PR #490).
  Landing the 24.3 µm candidate also changes the schematic netlist, so #312
  needs #497 to refresh its deterministic characterization evidence.
- **Extracted-leg slew with a drawn PDK resistor** (DR-0013).
  [klayout-tools#7346](https://github.com/2AMLogic/klayout-tools/pull/7346)
  closed [#7317](https://github.com/2AMLogic/klayout-tools/issues/7317) on
  November 23. Pin a revision carrying the fix, regenerate the extraction with
  the opt-in `drop-r-body` variant for the resistor body net, and rerun the
  45-corner extracted slew grid on the committed bench to grade the row.
- **Upstream:** source/drain implants are not drawn by `klt gen mos_array`
  ([klayout-tools#2580](https://github.com/2AMLogic/klayout-tools/issues/2580)),
  so the committed stream is not a manufacturable mask set.

## Not planned

- Relaxing a ratified bound, or adopting a rounding convention, to make a row
  pass (`CLAUDE.md`, DR-0009).
- Setting the PSRR+ bound to whatever the current design achieves (#342).
- A `klt sim` form of the mismatch-CMRR Monte Carlo (#98, closed not planned).
- HBT-input and 3.3 V variants, unless a decision record opens one
  (`spec/target-spec.md`).

## Open direction questions

1. #332 is held by its stacked PR #333. Retargeting #333 directly to `main`
   would also bring in #303's `submitted for ratification` status for DR-0011
   and its proposed PSRR+ bound of ≥ 26.9 dB. The [December 3 ruling](https://github.com/2AMLogic/sg13g2-opamp/pull/303#issuecomment-7385500722)
   holds that submission until #342 produces new measurements on the #332
   redesign. Should #333's DR-0001 swing evidence be extracted into a
   standalone PR against `main`, or should the topology decision record get
   its own issue?
2. Should the remaining DR-0001 work (drawn fingering #237, the layout pin move
   #312 with the 24.3 µm + 2 kΩ compensation candidate, post-layout #86) be
   finished before the topology is replaced, or stopped because the new
   topology re-earns those items anyway?
3. Which release should grade the T1 register when the v0.8.0 revision in
   `signoff/klt-pin.txt` is next updated, and is that bump approved? Updating
   this pin requires regenerating the signoff report.
4. Are DR-0010's per-draw limits and target yield (#108) ratified now on the
   DR-0001 circuit, or folded into the new topology as DR-0011 was?
5. Which area definition does DR-0007 ratify, and is the area measured on the
   current layout or only on the new topology's?
