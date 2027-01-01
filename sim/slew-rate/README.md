# slew-rate

Large-signal step (slew-rate) characterization of `design/opamp_core.sch`'s
two-stage Miller-compensated op-amp (issue #12), across the full PVT grid,
into `CL = 2 pF` [DR-1]. This is the bench behind `spec/target-spec.md`'s
slew-rate row, which was `[TBD-5]` — no measurement existed — until this
experiment landed. It is deliberately the same shape as
[`../open-loop-ac/`](../open-loop-ac/): same DUT netlist, same 45-point PVT
grid, same DC-bias trick, same per-point DC sanity rule, same append-only
record layout. Only the stimulus (a large-signal step instead of a small AC
signal) and the post-processing (`dV/dt` instead of a Bode read) differ.

## What this bench measures

For every point on the `cornerMOSlv.lib` `mos_tt/ss/ff/sf/fs` [DR-1] x
temperature `{-40, 27, 125} °C` x supply `{1.08, 1.20, 1.32} V` grid
(45 points):

- **`SR+` (rising slew rate)** and **`SR-` (falling slew rate)** — `dV/dt`
  of the output, measured over a fixed `VDD/2 ± 0.15 V` window on a
  full-swing transition, into `CL = 2 pF` [DR-1], at a fixed input common
  mode `Vcm = VDD/2`.
- **Inner-window cross-check** (`VDD/2 ± 0.075 V`) — the same edge measured
  over half the window. If the output is genuinely slew-limited (a constant
  slope) the two agree; a settling tail or a small-signal exponential would
  not. Across all 45 points the two agree to within **0.44 %**.
- **DC operating point** (`vout_dc_v`, `vd1_dc_v`, `vd2_dc_v`,
  `vtail_dc_v`, `vibias_dc_v`) and the per-point `op_pass` sanity flag —
  the identical rule `../open-loop-ac/` applies.
- **Iq** — total DC current drawn from `Vdd` (`ivdd_total_a`), and the same
  figure minus the fixed `10 uA` `ibias` reference (`ivdd_signal_path_a`),
  per `design/opamp_sizing.md`'s "Iq reporting note".

## Method

### DC bias: the same large-inductor trick `../open-loop-ac/` uses

`testbench/tb_slew.spice.tmpl` re-uses `../open-loop-ac/`'s ideal-inductor
DC feedback (`Lbreak = 1e18 H` from `inn` to `out`): a dead short at DC, so
the loop settles at a unity-gain-buffer-like bias point
(`Vout(dc) ≈ Vcm = VDD/2`), and an open circuit on this bench's nanosecond
timescale (`dI/dt = V/L ≈ 1e-18 A/s` for a 1 V swing — the inductor current,
and therefore the charge it can deliver to `inn`, is frozen for the entire
transient). The output is therefore **open-loop** during each step: it slews
all the way to a rail, and the measurement window sits in the linear ramp
between the rails, clear of both the step edge and the soft approach to
either rail.

### Why an antiphase differential drive

Both inputs are stepped **antiphase** by `±0.3 V` each (`inp` directly,
`inn` through `Cinj = 1 uF` from an antiphase source so the `Lbreak` DC
servo still sets `inn`'s bias). The differential input is therefore
`±0.6 V` while the **input common mode stays fixed at `VDD/2`**.

This is not cosmetic. `design/opamp_sizing.md`'s "Headroom check" notes the
NMOS tail device `M5` has only `≈0.21 V` of `Vds` at `Vcm ≈ 0.6 V`
nominally, and less at the slow/cold corner — so the tail *current*, which
is exactly the quantity a slew measurement reads, moves with the input
common mode. A single-ended step (into a unity-gain buffer, or into this
same open-loop bias arrangement) moves the common mode by half the step and
therefore corrupts the measurement. Measured during this bench's
development at `mos_ss / -40 °C / 1.08 V`:

| Drive | Differential input | `SR+` | `SR-` | Asymmetry |
|---|---|---|---|---|
| Single-ended `±0.15 V` step at `inp` | `±0.15 V` | 6.6 V/µs | 2.5 V/µs | **2.6x** |
| Antiphase `±0.075 V` per input (same differential drive) | `±0.15 V` | 5.30 V/µs | 5.15 V/µs | 2.9 % |
| Antiphase `±0.3 V` per input (this bench's committed drive) | `±0.60 V` | 7.54 V/µs | 7.51 V/µs | 0.3 % |

At a *matched* differential drive the antiphase construction is symmetric
and the single-ended one is not: the 2.6x "asymmetry" is an artifact of the
single-ended drive's own common-mode excursion, not a property of the
amplifier. Across the full committed grid the antiphase drive's rise/fall
asymmetry is **≤ 3.6 %**.

### Choosing the drive amplitude

Full tail-current steering needs only `|Vid| > √2·Vov ≈ 43 mV` at the
nominal corner, but the measured slew rate keeps creeping up past that,
because a larger drive raises the tail node (the conducting input device
acts as a source follower) and so recovers a little more tail current from
the limited `Vds` headroom described above. Dev-time amplitude sweep at
`mos_ss / -40 °C / 1.08 V`, identical construction and measurement window
to the committed bench:

| Per-input step | Differential drive | `SR+` | `SR-` |
|---|---|---|---|
| ±0.075 V | ±0.15 V | 5.30 | 5.15 |
| ±0.125 V | ±0.25 V | 6.49 | 6.33 |
| ±0.20 V | ±0.40 V | 7.13 | 6.99 |
| **±0.30 V** | **±0.60 V** | **7.54** | **7.51** |
| ±0.40 V | ±0.80 V | 7.66 | 7.95 |
| ±0.50 V | ±1.00 V | 7.69 | 8.14 |

`±0.3 V` per input is the committed choice: within ~2 % of the large-drive
asymptote of `SR+`, still symmetric between edges, and it keeps both input
pins inside the rails at the worst-case low supply (`0.24 V` / `0.84 V` on
a 1.08 V rail). The amplitude is a **stated bench condition**, recorded in
every record's `vstep_v` column — not a free parameter a later re-run may
silently change.

### Measurement window

`SR` is read between the interpolated crossings of `VDD/2 - 0.15 V` and
`VDD/2 + 0.15 V` on a full-swing edge (`0.3 V / Δt`). The window is fixed
relative to mid-rail rather than to the achieved rail-to-rail swing, so it
sits inside the linear ramp at every corner: across the committed record
the output reaches `-0.012…-0.006 V` at the low rail and `0.969…1.251 V`
at the high rail, both well outside the window at their own supply.

The committed per-point waveform (`corners/<record-id>/<point>_tran.csv`,
written on a uniform 1 ns grid via `.options interp`) **is** the data each
recorded slew number was measured from — `run_slew_sweep.sh` re-reads that
file; nothing is computed from discarded internal timesteps.

### Per-point sanity checks

Every point carries four flags in the record CSV; `run_slew_sweep.sh`
reports any failure in the record's summary and in
`corners/<record-id>/sanity_checks.txt`:

- **`op_pass`** — `|Vout(dc) - Vcm| ≤ 0.15·VDD`, and `Vd1`, `Vd2`,
  `Vtail`, `Vout` each strictly between `0.02·VDD` and `0.98·VDD`. The
  identical rule (and the identical honest scope) as
  [`../open-loop-ac/README.md`](../open-loop-ac/README.md) "Per-point
  sanity checks": this OSDI/PSP103 build exposes no queryable per-device
  operating-point parameters, so it is a *necessary, not sufficient*,
  proxy for "every device is really in saturation".
- **`linearity_pass`** — inner and outer measurement windows agree to 2 %
  on both edges (the output really was on a constant-slope ramp).
- **`traverse_pass`** — the output had parked *below* the window before the
  rising edge and *above* it before the falling edge, so each measured
  window lies inside one full-swing transition.
- **`drive_pass`** — `inn`'s excursion through `Cinj` is `2·vstep` peak-to-
  peak (within 2 %) and centred on its own DC bias (within 10 mV), i.e. the
  antiphase drive arrived undistorted and the coupling capacitor did not
  shape the waveform.

All 45 points of the committed record pass all four.

## Cold-start invocation

```bash
export PDK_ROOT=/path/to/ihp-open-pdk   # parent dir containing ihp-sg13g2/
export PDK=ihp-sg13g2
sim/tools/build-osdi.sh                 # one-time; idempotent (--check to verify only)
sim/slew-rate/run_slew_sweep.sh
```

Requires `ngspice` on `PATH` (developed and run against `ngspice-46`) plus
the OSDI models `sim/tools/build-osdi.sh` builds; does **not** require
`xschem` at run time — `design/netlist/opamp_core.spice` is a committed,
pre-netlisted artifact. The full 45-point grid takes roughly 8 minutes on a
modern laptop (each point is an 800 ns transient at a 50 ps maximum
timestep). Writes a new, timestamped, append-only record under
`netlist-snapshots/<record-id>/`, `corners/<record-id>/` and
`records/<record-id>.{csv,md}` — never overwriting a prior run.

## What was actually measured (this repo's committed record)

Record [`20260918-210216-90844d2`](records/20260918-210216-90844d2.md) —
all 45 points converged, all 45 passed every per-point check:

| Metric | Range across all 45 points | Worst point |
|---|---|---|
| `SR+` (rising) | 7.54 - 10.27 V/µs | 7.54 V/µs at `mos_ss_-40C_1.08V` |
| `SR-` (falling) | 7.51 - 9.91 V/µs | 7.51 V/µs at `mos_ss_-40C_1.08V` |
| `SR` (worse edge of each point) | 7.51 - 9.91 V/µs | **7.51 V/µs at `mos_ss_-40C_1.08V`** |
| Iq (total, incl. `ibias`) | 99.9 - 119.7 uA | 119.7 uA at `mos_ss_-40C_1.32V` |

Full per-point data: [`records/20260918-210216-90844d2.csv`](records/20260918-210216-90844d2.csv).
Raw per-point ngspice logs and output waveforms:
[`corners/20260918-210216-90844d2/`](corners/20260918-210216-90844d2/).
Frozen DUT netlist this record ran against:
[`netlist-snapshots/20260918-210216-90844d2/opamp_core.spice`](netlist-snapshots/20260918-210216-90844d2/opamp_core.spice).

The `Iq` column reproduces `../open-loop-ac/`'s record point-for-point
(99.9 - 119.7 uA, same worst point `mos_ss_-40C_1.32V`) — expected, since
both benches establish the same DC bias by the same means, and a useful
cross-check that this bench's DC start point is the one the AC bench
characterized.

### Measured vs. predicted binding corner (honest comparison)

`spec/target-spec.md` §2's "Binding corner (predicted)" column predicted
**`SS / -40 °C / low VDD`** ("lowest tail-current headroom") for the
slew-rate row. **The measurement confirms it**: `mos_ss_-40C_1.08V` is the
worst point on both edges. Slew rate rises monotonically with temperature
in this design (`mos_tt` at 1.20 V: 8.61 / 8.90 / 9.30 V/µs rising at
`-40 / 27 / 125 °C`) and with supply — so the coldest, slowest, lowest-rail
corner is worst on all three axes at once.

This is the opposite outcome from the DC-gain and GBW rows, where
`../open-loop-ac/` **corrected** the same pre-schematic prediction to
`FS / 125 °C / 1.08 V`. Both outcomes are recorded as measured; neither
prediction was adjusted after the fact.

### Measured vs. `design/opamp_sizing.md`'s first-order estimate

That sizing pass predicted `SR ≈ I_tail / Cc = 10 uA / 1 pF = 10 V/µs`
(explicitly "not measured by this AC-only bench"). The measured nominal
point (`mos_tt_27C_1.20V`) is **8.90 V/µs rising, 8.71 V/µs falling** —
about 11 % below the hand estimate, and the worst corner is 25 % below it.
Two first-order reasons, both consistent with this bench's own data:

- The slewing node carries more capacitance than `Cc` alone — `M6`'s gate
  capacitance (`Cgg ≈ 88.5 fF` at the CSV's `W = 10 um` reference, i.e.
  `≈ 0.29 pF` at `M6`'s `W = 33 um`) and the `d2`/`out` drain parasitics sit
  alongside the `1.0 pF` `Cc` the hand estimate divided by.
- The tail current at `Vcm = VDD/2` is itself slightly below the nominal
  `10 uA` where `M5`'s `Vds` headroom is tight — directly visible in the
  drive-amplitude sweep above, where raising the drive (and with it the
  tail node) recovers measurable slew rate.

Unlike `Av0`/GBW — which came in ~7 dB and ~3x under their hand estimates —
the slew estimate held up to within ~11 %, which is the accuracy the
`I_tail/Cc` rule of thumb is usually credited with.

## What this bench does not claim

- **Not a ratified spec claim.** `spec/target-spec.md`'s slew-rate row is
  updated from this record with a `[P]` (proposal) tag, not `[DR-n]`;
  ratification is a separate, still-open piece of work (see that file's
  Status, still `DRAFT`).
- **Not settling time, overshoot or small-signal step response.** This
  bench deliberately drives the amplifier open-loop into both rails, so it
  measures the slewing ramp and nothing about closed-loop settling. A
  unity-gain-buffer step-response bench would be its own experiment.
- **Not an input common-mode range (ICMR) characterization.** The drive
  amplitude's residual effect on the measured slew rate is a *symptom* of
  the tail device's limited `Vds` headroom, recorded here honestly; it is
  not a measurement of where the input common-mode range actually ends.
  Filed as its own follow-on (see issue #12's PR for the link) rather than
  guessed at here.
- **Not noise, offset, CMRR, PSRR or output swing.** Each remains its own
  follow-on `sim/<slug>/`, per `design/opamp_sizing.md`'s "Out of scope".
- **Not proof the input pair/output stage are in saturation at a
  device-by-device level** — see "Per-point sanity checks" above for the
  honest scope of what is actually checked.

## The `klt sim` path (issue #95)

[`klt/`](klt/) expresses this same bench as a `klt sim` request, because T1
item 5 ("full corner verification vs a ratified spec") accepts only a `klt
sim` envelope (see `signoff/README.md`, "Item 5 envelope coverage, per
ratified row"). It is a second measurement path for the same circuit, not a
new bench. It follows the pattern of `../open-loop-ac/klt/` (issue #85).

| File | What it is |
|---|---|
| [`klt/tb_slew.body.spice`](klt/tb_slew.body.spice) | The test circuit as a `klt sim` circuit body: the circuit in `testbench/tb_slew.spice.tmpl` (flat DUT include, `Lbreak = 1e18 H`, `Cinj = 1 µF`, `CL = 2 pF`, 10 µA `ibias`, the same antiphase schedule, `.options interp`), with exactly one `.include` of `design/netlist/opamp_core.spice` and no `.control` block. One deliberate re-expression of the `inp` drive, below. |
| [`klt/slew.request.json`](klt/slew.request.json) | The request: `tran 1n 800n 0 0.05n` (the template's own print step, stop time and max step) over the 45-point grid; one slew measurement per edge carrying the ratified bound, plus the harness's integrity checks as tool-graded measurements. |
| [`klt/run.sh`](klt/run.sh) | Runs the request, gates the envelope, writes it unmodified to `klt/records/<UTC>-<sha>.sim.json`, then derives the summary record `records/<UTC>-<sha>.{csv,md}` + `netlist-snapshots/<UTC>-<sha>/opamp_core.spice` + the selection entry `klt/records/<UTC>-<sha>.record.json` from it through [`slew_post.py`](slew_post.py) (issue #497), and only then writes the comparison `klt/records/<UTC>-<sha>.compare.json`. |
| [`klt/compare.py`](klt/compare.py) | The validation gate and the comparison against this bench's harness record; tests in [`klt/test_compare.py`](klt/test_compare.py). |

### How the two paths relate, and which one is the record of evidence

The harness record
[`records/20260918-210216-90844d2.csv`](records/20260918-210216-90844d2.csv)
stays the **record of evidence** for the slew-rate row. It is what DR-0002
ratified the bound on, and nothing in `klt/` edits or replaces it. A `klt
sim` envelope under `klt/records/` is the **gradable form** of the same
measurement: the tool assigns the row's pass/fail verdict and binding corner
against the ratified bound, and the `compare.json` written beside it ties the
two together point by point. Where they disagree beyond the stated tolerance,
the disagreement is reported in that file and must be explained here before
the envelope is cited anywhere.

**A real 45-corner envelope is committed**:
`klt/records/20261015-063443-80878d7.sim.json` (batch job `klt-sim-9649fa050398`, runner and
client both klt 0.7.0, 45 unique points, status `pass`, nothing skipped),
with `20261015-063443-80878d7.compare.json` joining it to the harness record. See "Status"
below for the result and how the run got unblocked.

### The summary record a batch run mints (issue #497)

The envelope is the gradable form for T1 item 5, but the characterization
report (item 8) could not select it: a `selection.json` entry needs a `csv`,
an `md` and a `netlist_snapshot`, and nothing wrote them from a batch run. A
dispatch worker may not re-run the local harness, so after a netlist change
the slew row had no re-mintable evidence. `klt/run.sh` now closes that gap
with `slew_post.py write-record`, which derives, from the envelope alone:

- both edge rates and the inner rates from the four measured window-crossing
  intervals (`klt_rates`: `span / t * 1e-6`, the request's own `param`
  definitions), and the worse of the two edges;
- the four validity flags (`op_pass`, `linearity_pass`, `traverse_pass`,
  `drive_pass`) from the reported integrity quantities and the **request's**
  limits (`klt_flags`) -- the harness's per-point sanity checks, re-expressed
  on what the envelope reports, so a limit miss is a `0`, never a refusal;
- the DC node voltages `vout_dc_v`, `vd1_dc_v`, `vd2_dc_v`, `vtail_dc_v`,
  `vibias_dc_v` verbatim, at printf %.9g.

These are the same two functions `signoff/characterization`'s `slew_klt_audit`
applies, so the bench writer and the audit cannot diverge. The record is
published **before** the harness comparison runs: a changed DUT whose numbers
disagree with the old harness record still gets its record, and that
disagreement is the comparison's exit 5, reported after the fact. The CSV
carries no waveform extrema, window limits or supply currents (the envelope
cannot derive them; `slew_raw` evidence would), and the Markdown names no
simulator -- the envelope's environment block does. The writer refuses what
the audit would refuse (an undecided, missing or duplicate corner, a corner
carrying a diagnostic other than klt's `info` narration, a non-positive
crossing interval, a reported rate off its own crossings, a request without a flag's limits, a DUT or bench body that is not
the one the envelope simulated), and `run.sh` then publishes nothing (exit 4).

Applied offline to the 2026-10-15 envelope, the writer's record reproduces
the harness record's four flags at all 45 points and its rates within
`compare.py`'s 2e-3 tolerance; `signoff/characterization`'s `SlewKltAudit`
selects that record in a fixture copy.

`klt/run.sh` takes the batch identity path of its siblings (issue #428): on
the batch backend the submitting host needs neither built OSDI models nor
ngspice, only the PDK path klt resolves models through, and the record's
PDK/OSDI identity is the fleet runner's own report in the envelope.

### Status (2026-12-24): the first batch slew record is committed

`klt/run.sh` ran on the Spot fleet and exited 0: job `klt-sim-a754b7d89e9b`
(c7i.4xlarge spot, runner klt 0.10.0, ngspice-47; client klt 0.10.11;
capacity wait 150 s over 3 launch attempts; 106 s on the runner). It
published record `20261224-015657-817c55fb`, unmodified:

- the envelope
  [`klt/records/20261224-015657-817c55fb.sim.json`](klt/records/20261224-015657-817c55fb.sim.json)
  (45 corners, all decided and `pass`) with its `.env.json` identity
  sidecar;
- the summary record
  [`records/20261224-015657-817c55fb.csv`](records/20261224-015657-817c55fb.csv)
  and [`.md`](records/20261224-015657-817c55fb.md), with the DUT snapshot
  [`netlist-snapshots/20261224-015657-817c55fb/opamp_core.spice`](netlist-snapshots/20261224-015657-817c55fb/opamp_core.spice),
  which is byte-identical to `design/netlist/opamp_core.spice`;
- the selection entry
  [`klt/records/20261224-015657-817c55fb.record.json`](klt/records/20261224-015657-817c55fb.record.json);
- the join to the harness record,
  [`klt/records/20261224-015657-817c55fb.compare.json`](klt/records/20261224-015657-817c55fb.compare.json).

What the record shows:

- **Ratified row:** both edges pass at all 45 corners. Worst is the falling
  edge at `mos_ss_-40C_1.08V`, 7.51441 V/µs against ≥ 7.51 (margin 0.0044;
  the rising edge is 7.53777 V/µs there): the harness record's binding
  corner. All four validity flags are `1` at all 45 points.
- **Against the harness record:** `compare.json` reports 45 points, status
  `agree`, no out-of-tolerance point and no bound-verdict disagreement. The
  four flags agree at all 45 points. Of the 45 x 17 numeric cells the two
  CSVs share, 111 differ, none by more than 2.3 units in the harness CSV's
  sixth significant digit: the largest relative difference is 4.7e-6
  (`vtail_dc_v` at `mos_tt_27C_1.08V`) and the rates differ by at most
  2.6e-6, against the 2e-3 tolerance.
- **Against the 2026-10-15 envelope** (runner klt 0.7.0, ngspice-46, an
  m7i instance): all 45 x 26 reported measurement values are identical.
- **Diagnostics:** 44 corners carry klt's `info` `dc_homotopy_recovery`
  narration, which the writer admits (issue #709); no corner carries an
  error- or warning-severity record. The envelope carries the fleet's
  standing `batch_ngspice_init_unverified` warning, as every committed
  ngspice-47 fleet envelope does.

Two submissions on 2026-12-23 (jobs `klt-sim-5d25891befd1` and
`klt-sim-568491a73514`) were refused `batch_no_capacity` for their whole
`--wait-for-capacity 600` wait, so `run.sh` exited 4 and published nothing:
the runner's contract, not a defect. No local grid was run then, or for this
record.

**Not selected yet.** The default `selection.json` still selects the harness
record, so the committed report is unchanged. Selecting the batch record is a
two-file edit: paste the `record` object of the `.record.json` under
`records` in `signoff/characterization/selection.json`, and repoint the
`Slew rate (CL = 2 pF)` line of `signoff/evidence/testbenches.txt` at the new
CSV. Checked on a scratch copy: with only the selection changed,
`generate.py --selection <copy>` audits the record with no error (45 of 45
points valid, `slew_klt` verified) but holds the row at `ERROR`, because the
item 9 inventory still names the harness CSV. With both files changed, the
row is `PASS` and the overall verdict stays `FAIL`: the three rows that miss
their bounds are unchanged.

### Grid encoding

- Process: one `corners.process` bundle per `cornerMOSlv.lib` section
  (`mos_tt/ss/ff/sf/fs`), each also selecting
  `cornerCAP.lib` `cap_typ` and `cornerRES.lib` `res_typ` (DR-0012), as in
  the template.
- Supply: `corners.supply_v` sweeps `vdd` `{1.08, 1.20, 1.32}` and `vinp`
  `{0.54, 0.60, 0.66}` together by index, so `Vcm = VDD/2` at every corner.
  `compare.py validate` asserts it on every corner of the envelope.
- Temperature: `.temp` per corner (−40, 27, 125 °C), `tnom = 27`.
- Solver tolerance: ngspice defaults, no `reltol`/`abstol`/`vntol` override
  (DR-0005). `options.ngspice_init` sets only `measureprec`/`numdgt`, the
  digits ngspice prints. `options.fail_on_diagnostic` grades a corner that
  needed gmin/source stepping `inconclusive`, never `pass`, mirroring the
  harness's broken-simulation detector.

### The one re-expression: the `inp` drive

The template writes the `inp` drive as one pwl source whose levels are the
literal `Vcm ± 0.3 V` of that corner. `klt sim` `alter`s a source's DC value
per corner but cannot rewrite pwl levels (and refuses to `alter` a source that
carries a waveform; klayout-tools#2964). The body therefore splits the source
in series: `Vinp inp na dc <Vcm>` (altered per corner, tracking `VDD/2`) plus
`Vdrvp na 0 pwl(...)` carrying only the corner-independent offsets
`0 / −0.3 / +0.3 / −0.3 V` on the template's schedule. `v(inp) = Vcm +
offset(t)` is the template's waveform sample for sample. The `inn`-side source
(`Vstepn`) is corner-independent in the template and is copied verbatim.
Because `Vcm` and the window centre are both `VDD/2`, the body also defines
`orel = v(out) − VDD/2`, so one literal `.meas` level (±0.15 V, ±0.075 V)
serves every corner.

### How "the worse of two edges" is graded

The ratified row is **≥ 7.51 V/µs, the worse of the rising and falling
edge at each point**. The request carries one measurement per edge,
`sr_rise_v_per_us` and `sr_fall_v_per_us`, **each with the same ratified
bound** `min 7.51`. Since `min(rise, fall) ≥ B` holds if and only if `rise ≥ B`
and `fall ≥ B`, the pair passes at a corner if and only if the worse edge
passes there, and the row's verdict is the conjunction of the two measurement
verdicts. No combined "worst" value is invented: a `.meas` result is not
visible to an `expr` (checked while building #85; klayout-tools#2826), so the
tool cannot compute `min(rise, fall)` itself. The worse edge at each corner is
read off the two reported values, and `compare.py` reports
`min(rise, fall)` against the harness's `sr_worst_v_per_us`. The tool's
per-measurement `worst_case` is the binding corner of that edge; the row's
binding corner is whichever edge has the smaller margin.

### Measurement method

| Quantity | Envelope measurement | Same as the harness? |
|---|---|---|
| Rising slew | `sr_rise_v_per_us`: `.meas tran … trig v(orel) val=-0.15 rise=1 td=250n targ v(orel) val=0.15 rise=1 td=250n`, then `param = 0.3 / dt · 1e-6` | Yes, in method. The harness takes the first linearly interpolated crossing of `Vcm ± 0.15 V` inside `[T2, T3]` of its committed 1 ns waveform. `td = 250 ns` starts the search 50 ns before the 300 ns edge (the output is parked below the window by then; the traverse check below asserts it). `.options interp` makes the `.meas` read the same uniform 1 ns samples. |
| Falling slew | `sr_fall_v_per_us`: same with `fall=1`, `td=500n` | Yes (harness window `[T3, T_STOP]`, edge at 550 ns). |
| Ramp linearity | `lin_{rise,fall}_ratio` = inner-window slew (±0.075 V) / outer-window slew, within `[0.98, 1.02]` | Yes. The harness's `close()` rule is `|inner − outer| ≤ 2 %` of the outer. |
| Full-swing traverse | `pre_rise_orel_v ≤ −0.15` at 299 ns, `pre_fall_orel_v ≥ 0.15` at 549 ns | Yes. The harness checks `v(out)` one grid step before each edge. |
| Drive integrity | `drive_pp_v` within `0.6 V ± 2 %`, `drive_centre_err_v ≤ 10 mV` (`inn` excursion vs the DC output) | Yes. Same rule on `max/min v(inn)`. |
| DC sanity | `op_*` fractions at `t = 0` (the operating-point solution) | Yes. `|Vout − VDD/2| ≤ 0.15·VDD`; `Vout, Vd1, Vd2, Vtail` within `[0.02, 0.98]·VDD`. |

**Method equivalence is checked, not assumed.** `compare.py` re-derives the
`.meas` algorithm (first crossing after `td`, linear interpolation between
samples) on the harness's own committed waveforms,
`corners/20260918-210216-90844d2/*_tran.csv`, for all 45 points × 4 slew
columns, and requires it to equal the CSV value to 1e-5 relative. The observed
maximum is **3.3e-6**, which is the CSV's `%.6g` print quantisation. So any
difference between the envelope and the harness is solver/host, not method.

### Comparison tolerance

Per-metric tolerances in `compare.py`'s `TOLERANCES`. A comparison tolerance
never loosens a ratified bound or a solver tolerance. A tool verdict on the far
side of the bound from the harness verdict is reported in
`bound_verdict_disagreements` even when the two values agree within tolerance.

| Metric | Tolerance | Why |
|---|---|---|
| `sr_*_v_per_us` (rise, fall, worst, inner windows) | 2e-3 relative | Slew ≈ `Itail/Cc` moves with the tail current. The harness ran on macOS/aarch64 ngspice-46 and the envelope runs wherever `klt sim` does; DR-0005 measured 9.9e-4 relative drain-current difference between that host and a Linux/x86_64 default-tolerance record of this PDK. 2e-3 is that figure doubled. Same host, default vs `reltol = 1e-6`, DR-0005 found the slew columns move by ≤ 3.4e-6: the transient number is converged, so the allowance is for host-dependent solver paths, not for this bench. |
| DC node voltages | 1e-3 relative + 1 µV | Same basis (`reltol`, `vntol`). |
| `.meas`-vs-harness method check | 1e-5 relative | The observed 3.3e-6 print quantisation, with margin. |

Integrity flags (op sanity, linearity, traverse, drive) must agree exactly
with the harness's own per-point flags.

**Bound proximity, stated in advance:** the harness's worst is **7.51441 V/µs
at `mos_ss_-40C_1.08V`**, 5.9e-4 relative above the 7.51 V/µs bound and
inside the 2e-3 tolerance. A tool value just under 7.51 at that corner would
therefore agree with the harness within tolerance yet flip the verdict.
`compare.py` lists such a flip as an *explained* disagreement; it does not
hide it, and the verdict of record is the envelope's, unrounded. The rising
edge at that corner (7.538 V/µs) is 3.7e-3 clear.

### Transient length vs `options.timeout_s`

`timeout_s` is 300 s per corner. The template's 800 ns window at a 0.05 ns
maximum step is at least 16 000 timepoints, and the harness ran the whole
45-point grid in roughly 8 minutes (about 10 s per corner), so 300 s is about
30× headroom. `klt sim --fail-fast-probe` applies to the `local` backends only;
on the batch fleet the per-corner timeout is the guard, and a timed-out corner
is graded `error`, which `run.sh` and `compare.py` refuse as evidence.

### Status (2026-10-15): the real run is done

The envelope `klt/records/20261015-063443-80878d7.sim.json` was produced on the batch fleet
(job `klt-sim-9649fa050398`, m7i.4xlarge spot, runner klt 0.7.0, submitted by
a client with `klt --version` 0.7.0 via
`KLT="uvx --from klayout-tools==0.7.0 klt" sim/slew-rate/klt/run.sh`). It has
45 unique points, no errored or inconclusive corner, and nothing skipped.

- **Ratified row (slew rate ≥ 7.51 V/µs, worse of the two edges):** both
  per-edge measurements pass. The binding corner for both is `mos_ss`,
  −40 °C, VDD = 1.08 V: rising 7.5378 V/µs (margin 0.0278), falling
  7.5144 V/µs (margin 0.0044). The falling-edge margin is thin and is the
  row's worst case; it is a pass, not a rounding of one.
- **Comparison with the harness record:** `20261015-063443-80878d7.compare.json` reports 45
  points compared, status `agree`, no point out of tolerance, no bound-verdict
  disagreement. The harness's own worst point is the same corner
  (`mos_ss_-40C_1.08V`, 7.51441 V/µs).

How the run got unblocked (the 2026-10-09 blockers):

1. The fleet runner pin moved to klt 0.7.0 (2AMLogic/2am#2193, closed
   2026-10-15), so a 0.7.0 client is accepted (`runner_compatibility: match`).
2. The host now has ngspice-46, and `sim/tools/build-osdi.sh` was run once, so
   the `run.sh` preflight passes.
3. **A new blocker, found on the first fleet attempt (job
   `klt-sim-135fd62274ef`, c7i.8xlarge): every one of the 45 corners hit the
   300 s per-corner timeout** and came back `error` (`timeout`), although a
   single corner takes about 2.4 s locally. The cause is on the tool/runner
   side, tracked in 2AMLogic/klayout-tools#2970: each ngspice worker runs its
   own OpenMP thread team and the fleet instance is oversubscribed.
   `tb_slew.body.spice` now carries a body-level
   `.control` / `set num_threads=1` / `.endc` block, the workaround reported
   there. It changes scheduling only, not the solution; that tracker's A/B
   showed bit-identical `.meas` values. The first attempt's envelope was
   rejected by `run.sh` (exit 4) and nothing was written to `records/`.
   The 300 s `options.timeout_s` is unchanged.

No grid was run locally. The only local run was one debug corner
(`mos_tt`, 27 °C, 1.20 V; 2.4 s, slew 8.90/8.71 V/µs), used to confirm the
bench itself was healthy; it is not evidence and was not committed.

Checks made before the real run, kept for the record:

- The request mechanics were checked on a behavioural stand-in DUT (a
  slew-limited gm stage with rail clamps) over three supply corners, locally,
  one temperature: `alter` of `vdd`/`vinp` tracks (`Vcm = VDD/2`), the series
  `Vinp`/`Vdrvp` split reproduces the drive, every `.meas` card evaluates and
  each limit grades as intended. Mechanics only, not evidence about this
  circuit.
- `compare.py`'s `.meas`-style algorithm reproduces the committed harness
  record from its own waveforms, and `test_compare.py` carries its offline
  negative controls (reordered, missing, duplicate, extra and off-grid
  points, null and non-finite values, errored/inconclusive/skipped coverage,
  a mis-biased `Vcm`, perturbations outside tolerance, integrity-flag
  disagreements, bound flips on either edge).
- `run.sh` exits 3 on a failed preflight and, by construction, writes nothing
  to `records/` unless the envelope passes `validate`.

What the real run settled: the PSP-based DUT's transient converges at default
tolerance under `klt sim`'s generated deck at all 45 corners.


## Re-run on the drawn netlist (DR 0008, issue #237)

`klt/run.sh` ran the 45-point grid on the drawn `design/netlist/opamp_core.spice`
on 2026-12-24 and derived the batch record before the harness comparison:
`records/20261224-223520-47ee3d29.{csv,md}`, `netlist-snapshots/20261224-223520-47ee3d29/`,
`klt/records/20261224-223520-47ee3d29.sim.json` (job `klt-sim-2f232679ca44`, runner
klt 0.10.0, ngspice-47, 45 of 45 pass) and its selection entry
`klt/records/20261224-223520-47ee3d29.record.json` (`slew_klt`, audited by
`slew_klt_audit`). The report selects it.

Worst edge 7.513191 V/us at `mos_ss` / -40 C / 1.08 V against >= 7.51 V/us; all
four validity flags are 1 at every point. `klt/records/20261224-223520-47ee3d29.compare.json`
reports `disagree` against the harness record `20260918-210216-90844d2` (424
comparisons out of tolerance, the largest `vd2_dc_v` at 125 C): that record
simulated the lumped netlist, a different operating point (Iq about 25 % higher).
No bound verdict disagrees.
