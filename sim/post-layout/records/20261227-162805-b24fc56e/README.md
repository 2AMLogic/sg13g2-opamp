# 20261227-162805-b24fc56e — first `klt pex` run on the drawn netlist (aborted, no pex envelope)

Issue #86. `bash layout/opamp_core/run_pex.sh` started 2026-12-27T16:28:05Z
from `b24fc56e`, host `klt 0.10.14.dev890+g7f510ae0cc2a`, KLayout 0.30.14,
IHP-Open-PDK 0.3.0 (artifact-broker), fleet runner `klt 0.10.0`,
`KLT_CAPACITY_WAIT_S=1800`. **This is not a `klt pex` report and cites
nothing.** The run produced no `pex_report.json`: the extracted-side AC leg
graded one corner `inconclusive`, `measure_openloop_ac.sh` is loud by design
(no measurement document for a leg with a non-`pass`/`fail` corner), and
`klt pex` exited 1 (`klt-pex.stderr.txt`). `run_pex.sh` then restored the
previous `layout/opamp_core/opamp_core_pex.spice` and wrote nothing else.
This directory keeps what the fleet ran, so the finding is evidence and not
a comment.

## What ran (all `klt sim`, backend `batch`, image profile `sim`, `m6i.4xlarge` spot, us-east-1b)

| leg | job id | state | wall | result |
|---|---|---|---|---|
| schematic / AC | `klt-sim-1a5eb7f3d0a6` | done, exit 0 | 13 s (admitted after ~22 min of `batch_no_capacity`) | 45/45 `pass` |
| schematic / OP | `klt-sim-16a27089f456` | done, exit 0 | 22 s (~22 min wait) | 45/45 `pass` |
| extracted / AC | `klt-sim-f44e6a665093` | **failed, exit 4** | 12 s | 43 `pass`, 1 `fail`, 1 `inconclusive` |
| extracted / OP | — | never submitted | — | — |

Files: `schematic/{ac,op}.runner-report.json` and
`extracted/ac.runner-report.json` are the runner's own `outputs/report.json`
(copied from the job prefix `s3://2am-batch-jobs-221082181346/jobs/<job id>/`
after the run), not the client-side `klt sim` envelopes -- those lived in the
driver's scratch `--outdir` and are gone. So they carry `provenance` but no
`environment.remote`; the job identity is in `jobs/<job id>.status.json`
(instance id, state, exit code, start, elapsed).

## Finding

The AC extrema use all 45 schematic corners and the 44 gradable extracted
corners. The differences pair all 45 raw AC readings by `corner_id`,
including the inconclusive corner. Only the schematic leg completed the
OP check for DC regulation.

| Row | Schematic worst | Extracted worst | Extracted vs schematic | Bound (DR-2) | Extracted result |
|---|---|---|---|---|---|
| `av0_db` | 42.68 dB | 42.68 dB | +0.00074 to +0.00158 dB | >= 37.8 dB | inconclusive (44/44 gradable corners within bounds) |
| `gbw_hz` | 8.23 MHz | 8.18 MHz | -0.75 to -0.60 % | >= 4.74 MHz | inconclusive (44/44 gradable corners within bounds) |
| `pm_deg` | 60.46 deg | **59.81 deg** | -0.69 to -0.45 deg | >= 60 deg | **FAIL** at `mos_ff/vdd=1.320_vinp=0.660V/125C` |
| `iq_a` | 84.85 uA | not run | — | <= 119.7 uA | unmeasured post-layout |

- **Phase-margin failure.** At `mos_ff/1.32 V/0.66 V/125 C`, the extracted
  phase at unity gain is -2.09765 rad against the request's minimum of
  -2.09440 rad. Phase margin fell from 60.4569 to 59.8136 deg, a measured
  schematic-to-extracted difference of -0.64 deg. Both legs use the drawn
  fingering. The extraction expands the schematic's `m`/`ng`, supplies
  explicit diffusion areas and perimeters, and adds interconnect R/C.
  Separating the R/C contribution would need a stripped control at this
  corner. #767 tracks the design margin.
- **Inconclusive corner.** At `mos_tt/1.08 V/0.54 V/27 C`, ngspice recovered
  the DC point by source stepping after dynamic gmin stepping failed. The raw
  extracted readings (45.55 dB, 10.47 MHz, 64.03 deg) meet their numeric
  limits. Because `options.fail_on_diagnostic` lists `nonconvergence`, the
  corner and all three full-grid AC measurements have status `inconclusive`.
  The fast/hot phase-margin failure still stands. #768 tracks the harness
  change, and #86 remains open for the complete command-mode report and
  client envelopes.

Phase margin is 180 deg plus `phase_at_ugf_rad` converted to degrees,
as in `klt_measure.py convert`.

## Extraction (from `extracted/pex.extract-only.report.json`)

`klt pex --extract-only` with the same deck/PDK/`--reference-netlist` flags,
run on the host after the aborted run: it reproduces the exact netlist the
fleet job staged (`netlist_sha256 e1e454e5…`, 32 devices, 9 nets;
`extracted/opamp_core_pex.spice` is the staged copy, byte-identical). That
report is a native `pex` envelope with `measurement.mode: extract-only` and
`delta: []` -- it can never render item 7, and is kept for its disclosures:

- `body_bias.status: "biased"` -- 0 unbiased devices, no unbiased nets, no
  unbiased PMOS body nets.
- `model_mismatch.kind: "count_only"` -- both legs instantiate
  `sg13_lv_nmos`, `sg13_lv_pmos`, `cap_cmim`; counts differ by finger
  decomposition only (reference 5 / 3 / 1 cards with `m`/`ng`, extracted
  15 / 16 / 1), not a `model_set` divergence. `instance_params_not_carried`:
  `m`, `ng` (the extracted cards list the fingers explicitly).
- `extraction.model`: quasi-static lumped R/C -- one frequency-independent
  R and C per net; series R from conductor sheet resistance only, **contact
  and via resistance not included**; C net-to-ground from each net's own
  area/perimeter plus vertical-overlap coupling; lateral same-layer coupling
  only for `--critical-net` nets and none were declared; no distributed RC.
  `parasitic_integrity`: 9 nets checked, 0 findings.
- `provenance.input.content_hash` `sha256:ab2d926e…` = the committed GDS
  (`layout/opamp_core/opamp_core.gds`). Deck `sg13g2`,
  `deck.released: false` (the curated starter deck).

## Checking the AC results

From the repository root, print the extracted corner counts and full-grid
measurement statuses from the runner report. The offline test checks the
gain and GBW grades, the paired gain difference in dB and the fast/hot
phase-margin failure in the table above.

    jq '{passed, failed, inconclusive, measurements: [.measurements[] | {name, status, worst_case}]}' \
      sim/post-layout/records/20261227-162805-b24fc56e/extracted/ac.runner-report.json
    python3 sim/post-layout/test_post_layout.py DrawnRunRecord
