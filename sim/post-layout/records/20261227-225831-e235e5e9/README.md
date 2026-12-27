# 20261227-225831-e235e5e9 — first complete `klt pex` report on the drawn netlist

Issue #86. `bash layout/opamp_core/run_pex.sh` started 2026-12-27T22:50Z
from `e235e5e9` (main, with #770 merged), dispatch host `loom-crew-1`
(OpenCode), host `klt 0.10.14.dev1248+g3f4527183c56`, KLayout 0.30.14,
IHP-Open-PDK 0.3.0 (artifact-broker), fleet runner `klt 0.10.0`, ngspice-47,
`KLT_CAPACITY_WAIT_S=1800`. All four `klt sim` submissions were admitted, and
`klt pex` wrote `layout/opamp_core/pex_report.json`: `measurement.mode:
command`, 180 `delta[]` rows (45 corners x 4), `status: error` -- 176 `pass`,
0 `fail`, 4 `error`. This directory holds the four client-side `klt sim`
envelopes behind the report, each with its batch job id in
`environment.remote`. `run_pex.sh` copies them after a report lands; this is
the first run in which that step executed (#751).

**Item 7 is not cited.** Graded by `python3 sim/post-layout/check_bounds.py
layout/opamp_core/pex_report.json` (exit 1): the extracted leg fails the
phase-margin bound at `mos_ff/1.32 V/125 C`, and one corner carries no
extracted value. No bound moved. The design margin is tracked in #767.

## What ran (all `klt sim`, backend `batch`, image profile `sim`, spot, us-east-1)

| leg | job id | state | instance | wall | capacity wait | result |
|---|---|---|---|---|---|---|
| schematic / AC | `klt-sim-a9b53bc8d059` | done, exit 0 | `c7i.4xlarge` | 12 s | 0 s | 45/45 `pass` |
| schematic / OP | `klt-sim-3d835b441fb4` | done, exit 0 | `c6i.4xlarge` | 12 s | 0 s | 45/45 `pass` |
| extracted / AC | `klt-sim-3088a4d091e3` | failed, exit 4 | `c7i.4xlarge` | 11 s | 0 s | 43 `pass`, 1 `fail`, 1 `inconclusive` |
| extracted / OP | `klt-sim-801ea101d9c4` | failed, exit 4 | `c7i.4xlarge` | 13 s | 25 s (1 attempt) | 44 `pass`, 1 `inconclusive` |

`state: failed` on the two extracted legs is the exit-4 verdict of an
`inconclusive` run, not a runner crash or the job ceiling (each envelope's
`environment.remote.exit_reason` says so). Each leg ran as one job of 45
units, submitted sequentially by `sim/post-layout/measure_openloop_ac.sh`:
schematic AC, schematic OP, then the extracted side. No submission was
refused for capacity: the first three launched on their first attempt, and
the fourth waited 25 s on one retry (the 2026-12-27 16:28 run had waited
about 22 min on each of its first two).

Files: `{schematic,extracted}/{ac,op}.sim.json` are the `klt sim` envelopes
as the client collected them (`--format json`), carrying `provenance`,
`environment.remote` (job id, state, exit code, instance type, elapsed
seconds, capacity wait, runner klt version, the runner's staged netlist
closure and OSDI digests) and the per-corner measurements with diagnostics.

## Finding

Extrema use all 45 schematic corners and the 44 graded extracted corners.
The differences pair the 44 graded corners by `corner_id`. Both legs use the
drawn fingering (DR 0008) and the bench AC-grounds `inn` (#241), so the
differences are a parasitic-and-representation measurement: the extraction
expands the schematic's `m`/`ng` into explicit fingers, supplies explicit
diffusion areas and perimeters, and adds interconnect R/C.

| Row | Schematic worst | Extracted worst | Extracted vs schematic | Bound (DR-2) | `check_bounds.py` |
|---|---|---|---|---|---|
| `av0_db` | 42.68 dB | 42.68 dB | +0.00074 to +0.00158 dB | >= 37.8 dB | FAIL (1 unresolved); 44/44 graded corners within bound |
| `gbw_hz` | 8.23 MHz | 8.18 MHz | -0.75 to -0.60 % | >= 4.74 MHz | FAIL (1 unresolved); 44/44 graded corners within bound |
| `pm_deg` | 60.46 deg | **59.81 deg** | -0.69 to -0.45 deg | >= 60 deg | **FAIL** (1 of 44 graded corners, 1 unresolved) at `mos_ff/1.32V/125C` |
| `iq_a` | 84.85 uA | 84.85 uA | -7.7 to -4.4 nA (-0.009 to -0.006 %) | <= 119.7 uA | FAIL (1 unresolved); 44/44 graded corners within bound |

Worst corners: gain `mos_fs/1.08 V/125 C`, GBW `mos_ss/1.08 V/-40 C`, phase
margin `mos_ff/1.32 V/125 C`, Iq `mos_ff/1.32 V/125 C`, on both legs.

- **Phase-margin failure.** At `mos_ff/1.32 V/0.66 V/125 C` the extracted
  phase at unity gain is -2.09765 rad against the request's minimum of
  -2.09440 rad (margin -0.00325 rad, -0.19 deg). Phase margin is 59.8136 deg
  extracted against 60.4569 deg schematic, a difference of -0.64 deg. The
  schematic leg clears the bound there by 0.46 deg and the parasitics cost
  0.64. The next three lowest extracted corners, `mos_ff/1.32 V/27 C`
  (60.12 deg), `mos_sf/1.32 V/125 C` (60.08 deg) and `mos_ss/1.32 V/125 C`
  (60.27 deg), are within 0.27 deg of the bound. #767 tracks the margin.
- **Unresolved corner.** At `mos_tt/1.08 V/0.54 V/27 C` ngspice reported
  `nonconvergence` (dynamic gmin stepping failed) and recovered the DC point
  by source stepping, on the extracted AC leg and again on the extracted OP
  leg. `options.fail_on_diagnostic` lists `nonconvergence`, so both legs
  graded the corner `inconclusive` and exited 4. The raw extracted readings
  (45.55 dB, 10.47 MHz, 64.03 deg; Iq 78.88 uA, vout 0.5399 V) are finite and
  within their numeric limits, but they are not cited: `klt_measure.py`
  wrote the corner's four rows with `value: null`, and `klt pex` graded them
  `error` with the diagnostic in `delta[].error.message`. The schematic leg
  passed that corner (45.55 dB, 10.55 MHz, 64.62 deg, 78.88 uA). Carrying the
  corner instead of aborting is the #768 change (#770); this run is its
  first exercise on a real submission.
- **Quiescent current, measured post-layout for the first time on this
  netlist:** worst 84.847 uA at `mos_ff/1.32 V/125 C` against 119.7 uA, and
  4.4 to 7.7 nA below the schematic at every graded corner.

`klt pex` exits 4 on the four `error` rows, which `coverage.skipped` lists
as `unavailable_comparison`. Its own `fail` count is 0 because `delta[]`
carries no spec bound; the spec verdict is `check_bounds.py`'s: three rows
are within their bounds at every graded corner and fail only on the
unresolved corner; phase margin fails on both counts.

## Extraction (from the report's own blocks)

- `provenance.input.content_hash` `sha256:ab2d926e…` = the committed GDS
  (`layout/opamp_core/opamp_core.gds`). `reference_netlist_sha256`
  `6f210710…` = `design/netlist/opamp_core.spice`. Deck `sg13g2`,
  `deck.released: false` (the curated starter deck), deck content hash
  `789879d4…`.
- `extraction`: 32 devices, 9 nets, `netlist_sha256` `e1e454e5…`. The
  written netlist (`layout/opamp_core/opamp_core_pex.spice`) is byte-identical
  to the one the 2026-12-27 16:28 run staged
  (`records/20261227-162805-b24fc56e/extracted/opamp_core_pex.spice`), so the
  extraction did not move between host `klt 0.10.14.dev890` and
  `0.10.14.dev1248`. `critical_nets: []`, `distributed_rc: false`,
  `unsupported_devices: []`.
- `body_bias.status: "biased"` -- 0 unbiased devices, no unbiased nets, no
  unbiased PMOS body nets. `substrate_dc_tie`: 1e12 ohm shunt `Rvsubs_dctie`
  on `vsubs`.
- `model_mismatch.kind: "count_only"` -- both legs instantiate
  `sg13_lv_nmos`, `sg13_lv_pmos`, `cap_cmim`; counts differ by finger
  decomposition only (reference 5 / 3 / 1 cards with `m`/`ng`, extracted
  15 / 16 / 1). `instance_params_not_carried`: `m`, `ng` (`m` alone for
  `cap_cmim`). `device_delta` lists `l` and `w` as `differs` between the
  two netlists' cards and nothing else: `w` because a 33 um card is drawn
  as twelve 2.75 um fingers and an 11.9 um card as seven 1.7 um fingers,
  `l` only by letter case (`0.13u` against `0.13U`).
  `pin_count_mismatch` and `flat_dut_mismatch` are `null` by construction
  in `--measure-command` mode.
- `extraction.model`: quasi-static lumped R/C -- one frequency-independent
  R and C per net; series R from conductor sheet resistance only, **contact
  and via resistance not included** (the report's own `resistance` text says
  so for `klt 0.10.14.dev1248`, as 0.10.12.dev16 said in #751), distributed
  as a star across the net's device terminals; C net-to-ground from each
  net's own area/perimeter plus vertical-overlap coupling; lateral
  same-layer coupling only for `--critical-net` nets and none were declared;
  no distributed RC. `parasitic_integrity`: 9 nets checked, 0 findings.

## Checking the record

From the repository root:

    python3 sim/post-layout/check_bounds.py layout/opamp_core/pex_report.json
    jq '.environment.remote | {job_id, state, exit_code, instance_type, elapsed_seconds}' \
      sim/post-layout/records/20261227-225831-e235e5e9/extracted/ac.sim.json
    python3 sim/post-layout/test_post_layout.py CommandModeRecord

`CommandModeRecord` rebuilds the measurement document from the four
committed envelopes (`klt_measure.convert`) and requires all 180 report rows
to equal it, checks that every envelope names its batch job, that the
extracted netlist beside the GDS is the one the extracted jobs staged, and
that the table above matches the report.

Deck digests (issue #460). `klt sim` records the deck it ran as
`environment.netlist_sha256`; the deck carries its DUT at an absolute path,
so the value reproduces only from the checkout that built it.

| leg | deck as run | DUT bytes (`netlist_closure[1]`) | `deck_content_sha256` (path-independent) |
|---|---|---|---|
| schematic | `0c4016cc…` | `6f210710…` (`design/netlist/opamp_core.spice`) | `a2e7a53e83cfb816743ce6ce2293bc91fee0cc61619e436464e3e4c45e9bacea` |
| extracted | `42c7c65a…` | `e1e454e5…` (`layout/opamp_core/opamp_core_pex.spice`) | `b3bf0e39640b3e1a9151d91aabc9d2c633beb42518bde96a6f8cfaa928849355` |

Both decks were built from the checkout at
`.loom/worktrees/issue-86` and reproduce from it; from any other checkout,
compare the `deck_content_sha256` column, built with `klt_measure.build`.
