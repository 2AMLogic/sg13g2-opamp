# sim/post-layout

`klt pex --measure-command` target for T1 item 7 (issue #86). Not a new bench:
the committed open-loop AC bench as `klt sim` requests (circuit body, AC
request, OP request) is read from `../open-loop-ac/klt/`, the single source for
both the pre- and post-layout legs (issue #85 path), over the same ratified 45-point grid, CL = 2 pF), and the measure
script runs them against whatever DUT netlist `klt pex` hands it (flat
schematic, or the extracted `.SUBCKT`, instantiated as `Xdut` with pins matched
by name).

- `measure_openloop_ac.sh <netlist>` -- prints the `{"corners": [...]}` document
  (`av0_db`, `gbw_hz`, `pm_deg`, `iq_a` per corner). It never launches ngspice:
  the 45 corners are two `klt sim` requests (AC + OP) that go to the Spot batch
  fleet (`"backend": "batch"` in the requests), submitted through the shared
  `klt_run_request` helper (`sim/tools/klt_run_common.sh`, issue #629) like
  every `sim/<bench>/klt/run.sh`. A new batch submission therefore carries
  `--wait-for-capacity ${KLT_CAPACITY_WAIT_S:-600}` (issue #484): a
  vCPU-budgeted fleet refusal (`batch_no_capacity`) is retried with backoff by
  the client for up to that long, so each submission can take up to 600 s
  beyond its simulation; `KLT_CAPACITY_WAIT_S=0` is a single attempt. A
  batch submit that is still refused is a hard failure, never a local fallback.
- `klt_measure.py` -- builds the per-DUT requests and converts the two
  envelopes (AC + OP; `klt sim` runs one analysis per corner) into the
  measurement document. Both `accept` and standalone `convert` require the
  run verdict to be `pass`, `pass_partial`, `fail`, or `inconclusive`. Invalid
  corner statuses, missing or non-finite graded values, duplicates, grid
  mismatches, and non-regulating DC points exit 1 with no document.
  An `inconclusive` run must include at least one inconclusive corner, and
  carrying an inconclusive corner requires an `inconclusive` run (issue #768).
  When `fail_on_diagnostic` rejects a corner, for example after source stepping
  recovered a DC point, every row taken from that leg has `value: null` and a
  `message` naming the leg and diagnostic. `klt pex` grades these rows
  `error`. An inconclusive OP corner also
  withholds the AC rows (the DC regulation check cannot vouch for it); a
  graded OP value is kept when only AC is inconclusive. The measure script
  uses `klt_measure.py accept` to require a valid `inconclusive` envelope
  when a submission exits 4. The other leg can then run and `klt pex`
  writes its report (exit 4).
  `run_pex.sh` keeps the report and `check_bounds.py` fails it.
- `check_bounds.py <pex_report.json>` -- grades extracted values against the
  ratified `spec/target-spec.md` Sec 2 bounds.
- `test_post_layout.py` -- offline checks (no ngspice/PDK/klt); drives
  `measure_openloop_ac.sh` end to end against a stub `klt`.
- `rz_candidate.py` -- builds the `klt sim` legs of a drawn-candidate record
  (`bench`: the committed benches, with DR-0012's nine passive sections;
  `control`: diagnostic controls; `bracket`: DR-0013's extracted-leg slew
  brackets -- body-on-hub and schematic, grid plus nine sections each) and
  grades a directory of envelopes.
- `cc-sizing-430/`, `rz-nulling-430/`, `rz-layout-430/` -- the append-only
  issue #430 records: the capacitor-sizing trial, the ideal-resistor
  screening, and the drawn resistor's extraction and corner grids.
- `rz-trim-430/` -- the append-only issue #430 record closing the sizing:
  the 24.3 µm trim of the drawn candidate clears DR-0012's `cap_wcs`
  falling-slew bound on the gradeable schematic leg (7.6351 V/µs worst;
  body-on-hub control bracket 7.5844 V/µs) while every AC bound holds
  (worst passive section 61.6649°), with the extracted-leg slew row
  `ungraded` (bracket recorded) per DR-0013 clause 4 and the schematic leg
  separately gradeable per clause 5.
- `rz-solver-451/` -- the append-only issue #451 record: the extracted-leg
  slew abort named (the `rppd` body terminal's star leaf; Newton
  non-convergence), its controls and grids. Decision: DR-0013.
- Driver: `layout/opamp_core/run_pex.sh`.

Measurement method: Av0 = `vdb(out)` at 1 Hz, GBW = ngspice `.meas ... when
vdb(out)=0` (linear-in-frequency interpolation between `dec 20` sweep points,
so it reads slightly different from the log-interpolated GBW of
`sim/open-loop-ac/run_pvt_sweep.sh`; identical on both legs, so the pex delta is
unaffected), PM = 180 deg + phase at that crossing, Iq = total `-i(vdd)` at the
OP including the external 10 uA ibias.

## Status (issue #86)

**The first complete run on the drawn-fingering, 25.7 µm bare-capacitor baseline (2026-12-27) fails phase
margin on the extracted leg; item 7 stays uncited.** `bash
layout/opamp_core/run_pex.sh` from `e235e5e9` (host `klt
0.10.14.dev1248`, fleet runner `klt 0.10.0`, PDK 0.3.0) had all four of its
batch submissions admitted and wrote `layout/opamp_core/pex_report.json`:
`measurement.mode: command`, 180 `delta[]` rows over 45 corners,
`status: error` -- 176 `pass`, 0 `fail`, 4 `error`. The four client
envelopes, each with its batch job id in `environment.remote`, are under
[`records/20261227-225831-e235e5e9/`](records/20261227-225831-e235e5e9/README.md).
`python3 sim/post-layout/check_bounds.py layout/opamp_core/pex_report.json`
exits 1:

    FAIL (1 unresolved) av0_db: worst extracted 42.6763 dB at mos_fs/1.08V/125C (bound >= 37.8)
               unresolved: mos_tt/1.08V/27C (no extracted value)
    FAIL (1 unresolved) gbw_hz: worst extracted 8.17887e+06 Hz at mos_ss/1.08V/-40C (bound >= 4.74e+06)
               unresolved: mos_tt/1.08V/27C (no extracted value)
    FAIL (1 of 44 graded corners, 1 unresolved) pm_deg: worst extracted 59.8136 deg at mos_ff/1.32V/125C (bound >= 60)
               violates: mos_ff/1.32V/125C
               unresolved: mos_tt/1.08V/27C (no extracted value)
    FAIL (1 unresolved) iq_a: worst extracted 8.48472e-05 A at mos_ff/1.32V/125C (bound <= 0.0001197)
               unresolved: mos_tt/1.08V/27C (no extracted value)

Both legs use the drawn fingering (DR 0008) and the bench AC-grounds `inn`
(#241). Across the 44 graded corners, extracted gain is 0.00074 to 0.00158
dB higher, GBW is 0.60 to 0.75 % lower, phase margin is 0.45 to 0.69 deg
lower and Iq is 4.4 to 7.7 nA lower. These differences include the expanded
fingers, explicit diffusion areas and perimeters, and extracted interconnect
R/C.

| Row | Schematic worst | Extracted worst | Bound | Extracted result (44 graded + 1 unresolved corner) |
|---|---|---|---|---|
| DC gain | 42.68 dB | 42.68 dB | >= 37.8 dB | FAIL (1 unresolved); 44/44 graded corners within bound |
| GBW into 2 pF | 8.23 MHz | 8.18 MHz | >= 4.74 MHz | FAIL (1 unresolved); 44/44 graded corners within bound |
| Phase margin | 60.46 deg | **59.81 deg** | >= 60 deg | **FAIL** (1 of 44 graded corners, 1 unresolved) at `mos_ff/1.32V/125C` |
| Iq | 84.85 uA | 84.85 uA | <= 119.7 uA | FAIL (1 unresolved); 44/44 graded corners within bound |

- **Phase margin** at `mos_ff/1.32 V/125 C` is 59.81 deg extracted against
  60.46 deg schematic: the pre-layout margin there is 0.46 deg and the
  parasitics cost 0.64. The next three lowest extracted corners
  (`mos_ff/1.32 V/27 C`, `mos_sf/1.32 V/125 C`, `mos_ss/1.32 V/125 C`) are
  within 0.27 deg of the bound. [#767](https://github.com/2AMLogic/sg13g2-opamp/issues/767)
  tracks the design margin.
- **The unresolved corner**, `mos_tt/1.08 V/27 C`: ngspice recovered the DC
  point by source stepping after dynamic gmin stepping failed, on the
  extracted AC leg and again on the extracted OP leg. The bench's
  `options.fail_on_diagnostic` lists `nonconvergence`, so both legs graded
  the corner `inconclusive` and `klt sim` exited 4. The measure command
  carried the corner (#768): its four rows carry `value: null`, `klt pex`
  graded them `error`, and no number from that corner is cited. The other
  44 corners of each leg were graded.

No bound moved. Quiescent current is measured post-layout for the first time
on this netlist. `klt pex` exits 4 on the `error` rows; `run_pex.sh` keeps
the report and the exit code.

The earlier run the same day (2026-12-27 16:28, from `b24fc56e`, host `klt
0.10.14.dev890`) reached the same extracted AC result -- 43 pass, 1 fail, 1
inconclusive, same corner, 59.81 deg -- but `measure_openloop_ac.sh` was
then loud by design and produced no document for the leg, so `klt pex`
exited 1, the extracted OP leg was never submitted, no report was written,
and `run_pex.sh` restored the previous extracted netlist. Its runner
reports, job status records and staged netlist are kept under
[`records/20261227-162805-b24fc56e/`](records/20261227-162805-b24fc56e/README.md).
The extracted netlist is byte-identical between the two runs (`e1e454e5…`,
32 devices / 9 nets, no dummy columns).

The superseded #236 `pex_report.json` and `opamp_core_pex.spice` beside the
GDS were replaced by this run's; they remain in the history of those two
paths and still must not be cited.

*Earlier state, kept for the record.* The #236 run wrote
`layout/opamp_core/pex_report.json` (180 `delta[]` rows, all pass) and
`layout/opamp_core/opamp_core_pex.spice`. `check_bounds.py` grades all four
extracted rows PASS against the ratified bounds. **That run is not cited for T1
item 7.** Its schematic leg simulates lumped `ng=1` devices, while the
extracted leg simulates the drawn unit/finger devices, plus dummies. The
legs are therefore not comparable, and the large gain, GBW and Iq deltas cannot
be attributed to parasitics. The #237 probe (`sim/fingering-probe/`) has
since quantified this. The representation difference carries the Iq delta
(about -25 %) and most of the gain delta. The remaining AC deltas come from
this bench leaving `inn` AC-floating (`Lbreak` with no C to ground; fixed
by #241, `Cinn_acgnd inn vss 1` in `sim/open-loop-ac/klt/tb_openloop_ac.body.spice`; the
`pex_report.json` of #236 predates the fix and is superseded):
with `inn` AC-grounded, the parasitics move GBW -0.4 % and PM -0.8 %. See
`spec/decision-records/0008-drawn-fingering-device-representation.md` and
`signoff/README.md` (item 7).

The #236 requests declared `backend: "batch"` but the report records no
`environment.remote` or job id, and that run's `klt sim` envelopes went to
a scratch directory that was not kept.

`run_pex.sh` copies the envelopes (up to four, with `environment.remote`) to
`sim/post-layout/records/<UTC>-<sha>/` when a report lands, and restores the
previous extracted netlist if the run fails. A leg `klt pex` skipped has no
envelope and is named on stderr. `<sha>` is `HEAD` at run time, the commit the
run started from; the tree may hold uncommitted changes. Before 2026-12-27, no
run on the drawn netlist had reached a simulation: attempts on 2026-12-25 and
2026-12-26 were refused by the fleet (`batch_no_capacity`, then
`batch_concurrency_cap`; capacity waits of 600, 1500, 2400 and 4500 s) or
had no batch route in the session.

History: earlier attempts were rejected by the fleet with
`batch_runner_version_mismatch` (runner klt 0.5.0 vs client 0.7.x;
2AMLogic/2am#2193). Once that cleared, the first run failed in this harness with
klt's `outdir_locked`: `klt pex` locks the tree holding `KLT_PEX_ARTIFACTS_DIR`,
and `klt sim` defaulted its `.klt/sim` output next to the request inside it.
`measure_openloop_ac.sh` now passes `-o` to a scratch directory outside that
tree.

## Passive-section measurements for the first drawn resistor

Use the candidate's 45-corner results to identify the binding MOS section,
temperature and supply for each affected row. At nominal and at each such
point, `rz_candidate.py passives` expands that bench's standing request into
one batch request with all nine resistor/capacitor combinations. The command
prints the new path beside the source request so both resolve the same bench
and DUT. For example, to measure schematic slew at nominal into 2 pF, run

```sh
req=$(python3 sim/post-layout/rz_candidate.py passives \
    sim/slew-rate/klt/slew.request.json mos_tt 27 1.20) &&
    klt sim "$req" --backend batch --wait-for-capacity 600 \
        --report-out "${req%.json}.sim.json" --format json
```

Retain the request and returned envelope with its batch job ID and load.
Each corner ID names the MOS and both passive sections. Use the original
row limits to grade the measurements. For an extracted or body-on-hub leg,
pass the grid request built for that netlist. While the body remains on a
star leaf, report extracted slew as `ungraded` and identify the schematic
and body-on-hub measurements as controls. [DR-0012](../../spec/decision-records/0012-passive-resistor-corner-pairing.md) · [DR-0013](../../spec/decision-records/0013-extracted-resistor-body-star-solver-abort.md)

## Verifying a committed envelope's deck (issue #460)

A `klt sim` envelope records `provenance.input.content_hash` (the same value
as `environment.netlist_sha256`): the SHA-256 of the deck it ran. For these
benches that deck is the committed bench body with its one DUT `.include`
re-pointed by `klt_measure.dut_lines` -- at the DUT's **absolute** path. The
hash therefore reproduces only from the checkout that built the deck, and a
mismatch reads exactly like tampering.

- `environment.netlist_closure` lists the deck's SHA-256 first, then the
  SHA-256 of each included file as klt staged it. For these benches that is
  the DUT, and it is path-free: compare `sha256sum <dut>` with the entry
  after the deck's to prove which DUT bytes ran.
- `klt_measure.build` and `rz_screen.slew_build` report
  `deck_content_sha256`: the deck's SHA-256 with the DUT include line replaced
  by `.include "<DUT:<SHA-256 of the DUT>>"`. It is a function of the bench
  and the DUT bytes alone -- equal from any checkout and any artifacts
  directory, different when either changes. Record it next to
  `netlist_sha256` with a new leg. A leg that rewrites the deck after the
  build (`rz_candidate.py`'s `gear` legs)
  has to hash the final deck instead;
  from the repository root, with the DUT passed exactly as the deck's include
  line carries it (absolute):

      python3 -c 'import sys; sys.path.insert(0, "sim/post-layout"); \
        import klt_measure as km; \
        print(km.deck_content_sha256(open(sys.argv[1]).read(), sys.argv[2]))' \
        <deck.body.spice> "$PWD/<dut>"

  Today's generators, at `edd2a0f`, built from
  `rz-layout-430/candidate/opamp_core_pex.spice`, give
  `091ec7819d36df81b542954a1d8106ccf97df0be14025da18dc15a83b24f91a4` for the
  committed open-loop bench and
  `62601233d11f93d980ee10b976e1fdeca5cebfdc5f8090173ac4b29c0e3f4245` for the
  committed slew bench: what they build now, not what an earlier leg ran.
- No envelope under `rz-layout-430/` records a `deck_content_sha256`. The only
  way to check one against its `content_hash` is to regenerate the deck,
  substitute the author's absolute DUT path for yours, and compare. The
  envelope does not record that path. Measured on `rz-layout-430/records/`
  at `edd2a0f`: neither of its two decks (AC `630f231c...`, slew
  `36493e6b...`) regenerates to the committed hash from another checkout,
  and 42 plausible author paths reproduce neither.
- A leg whose DUT was written to a scratch directory stays unverifiable by
  that route even given the author's checkout root, because its include
  points into a directory the caller chose. Eleven envelopes under
  `rz-layout-430/controls/` are of this kind (`ctl_ideal_ss_slew`,
  `ctl_bodyhub_ss_res_typ_cap_typ_slew`, the nine `ctl_swet1_*`): their DUTs
  match no committed file, though `rz_candidate.py control` regenerates each
  byte-for-byte from the committed extraction, as their `netlist_closure`
  hashes confirm.
