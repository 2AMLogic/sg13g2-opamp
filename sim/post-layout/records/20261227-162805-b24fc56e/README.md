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

Per-corner comparison of the two AC reports (same bench, same grid, both legs
on the drawn fingering, DR 0008):

| row | schematic worst | extracted worst | delta (extracted vs schematic) | bound (DR-2) | extracted verdict |
|---|---|---|---|---|---|
| `av0_db` | 42.68 dB | 42.68 dB | +0.002 .. +0.003 % | >= 37.8 dB | PASS |
| `gbw_hz` | 8.23 MHz | 8.18 MHz | -0.75 .. -0.60 % | >= 4.74 MHz | PASS |
| `pm_deg` | 60.46 deg | **59.81 deg** | -0.69 .. -0.45 deg | >= 60 deg | **FAIL** at `mos_ff/vdd=1.320_vinp=0.660V/125C` |
| `iq_a` | 84.85 uA | not run | — | <= 119.7 uA | unmeasured post-layout |

- **PM fail.** `mos_ff/1.32 V/0.66 V/125 C`: extracted `phase_at_ugf_rad`
  -2.09765 rad (-120.19 deg) against the request's `min -2.0944 rad`, margin
  -0.00325 rad. Schematic at the same corner 60.46 deg: the pre-layout margin
  is 0.46 deg and the parasitics cost 0.64 deg. Design follow-up: #767.
- **Inconclusive corner.** `mos_tt/1.08 V/0.54 V/27 C`: `nonconvergence`
  ("Dynamic gmin stepping failed"), then `dc_homotopy_recovery` via
  `source_stepping`. ngspice exit 0; the three values are finite, within
  limits and match the schematic leg (45.55 / 10.47 MHz / 64.03 deg). The
  request's `options.fail_on_diagnostic` lists `nonconvergence`, so the
  corner is `inconclusive`, `klt sim` exits 4, and the leg aborts. Harness
  follow-up: #768.

`pm_deg` here is 180 deg + `phase_at_ugf_rad` in degrees, as
`klt_measure.py convert` derives it; it is read from the two runner reports,
not from a `delta[]` row.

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

## Reproducing the per-corner table

    python3 - <<'PY'
    import json, math
    R = "sim/post-layout/records/20261227-162805-b24fc56e"
    s = json.load(open(f"{R}/schematic/ac.runner-report.json"))
    x = json.load(open(f"{R}/extracted/ac.runner-report.json"))
    for c in x["corners"]:
        if c["status"] != "pass":
            print(c["corner_id"], c["status"],
                  [m["value"] for m in c["measurements"]],
                  [d["code"] for d in c["diagnostics"]])
    pm = lambda d: 180 + math.degrees(d["measurements"][2]["value"])
    print(min(pm(c) for c in s["corners"]), min(pm(c) for c in x["corners"]))
    PY
