# opamp_sizing — gm/ID sizing pass for the DR-0001 two-stage Miller op-amp

First-cut device sizing for the topology
[`spec/decision-records/0001-topology-and-cl.md`](../spec/decision-records/0001-topology-and-cl.md)
(DR-1) fixed — NMOS input pair, PMOS mirror load, single-ended Class-A
common-source PMOS output gain device loaded by an NMOS current sink,
non-cascoded, `CL = 2 pF` — sized against
[`sim/gm-id-characterization/records/20260909-063633-b402592.csv`](../sim/gm-id-characterization/records/20260909-063633-b402592.csv)
(the "CSV" below), per `CLAUDE.md`'s "gm/ID first" rule. Every device choice
below cites a literal `(device, length, corner, vgs, ...)` row of that CSV,
the same discipline DR-1 itself used. This is a sizing **pass**, not a
verified result — `sim/open-loop-ac/` (this same issue) is the testbench
that checks whether these first-order numbers hold up in real simulation.

All CSV rows were characterized at `W = 10 um`, `Vds = 0.6 V`, 27 °C,
`Vsb = 0`. Because `gm`, `Id` and `Cgg` all scale ~linearly with `W` at
fixed `Vgs`/`Vds`/`L` (the CSV's own normalization argument, see
`sim/gm-id-characterization/README.md`), every device below is sized by
picking a CSV row (fixing `Vgs`, hence `gm/Id`, `gm/gds`, `overdrive`) and
then scaling `W` linearly to hit the target branch current. Scaled
quantities are marked "(scaled)" below; un-marked numbers are read directly
from the cited row.

## Bias scope (per issue #9 "Out of scope")

A single `ibias` pin, driven by an ideal external current source in the
`sim/open-loop-ac/` bench, is the only bias input this design accepts — no
bias generator (bandgap/PTAT reference, cascode bias tree, etc.) is
designed here. Internally, `ibias` feeds exactly one diode-connected NMOS
reference device (`Mbias`); every other current-source/sink leg that needs
a fixed gate bias (the tail `M5`, the output-stage sink `M7`) mirrors off
`Mbias`'s gate node at the *same* channel length, so each mirror ratio is a
plain `W` ratio at one shared `Vgs` — no second bias branch, cascode bias,
or beta-multiplier is introduced. This one choice (single length family for
all `ibias`-mirrored NMOS legs) does cost second-stage gain relative to
what a longer-`L` `M7` could reach — see "Output stage" below, where the
trade-off is made explicit rather than silently absorbed into a bias
generator that would be out of scope.

## Stage 1 — NMOS input pair + PMOS mirror load + NMOS tail

### M1, M2 — NMOS input pair

CSV row: `nmos,0.13u,mos_tt,0.3900,0.6000,1.560450e-05,3.452262e-04,1.809463e-05,1.355950e-14,22.123503,20.002735e-4(gm)... ,4.052100e+09,0.3598,0.0302`
(full row: `nmos,0.13u,mos_tt,0.3900,0.6000,1.560450e-05,3.452262e-04,1.809463e-05,1.355950e-14,22.123503,19.078931,4.052100e+09,0.3598,0.0302`)

- `Vgs = 0.39 V`, `Vth = 0.3598 V` → overdrive `= 0.0302 V` (moderate
  inversion, chosen over the peak-`gm/Id` deep-subthreshold points so the
  pair has margin against `Vth` shifting `+` at `mos_ss`/cold without
  falling out of saturation given the ~0.21 V tail headroom available at a
  `Vcm ≈ 0.6 V` input common mode on a 1.08 V worst-case low rail — see
  "Headroom check" below).
- `gm/Id = 22.1235 /V`, `gm/gds = 19.0789`, `Cgg = 1.35595e-14 F`,
  `fT = 4.0521e9 Hz`, all at the CSV's `W = 10 um` reference.
- **Target branch current**: `I_D1 = I_D2 = 5 uA`.
- **Sizing**: `W = 10 um * (5 uA / 15.6045 uA) = 3.20 um` → **`W1 = W2 = 3.2 um`, `L = 0.13 um`** (`sg13_lv_nmos`; the schematic draws it as `w=1.6u ng=1 m=2`, see "Device summary").
- **Scaled**: `gm1 = 22.1235/V * 5 uA = 110.6 uS`; `gds1 = gm1 / 19.0789 = 5.80 uS`;
  `Cgg1(scaled) = 1.35595e-14 F * 0.32 = 4.34 fF`.

### M3, M4 — PMOS mirror load

CSV row: `pmos,0.52u,mos_tt,0.6100,0.6000,4.790860e-05,3.572028e-04,5.267933e-06,4.779600e-14,7.455922,67.807013,1.189442e+09,0.3681,0.2419`

- `Vgs(sg) = 0.61 V`, overdrive `= 0.2419 V`, `gm/Id = 7.4559 /V`,
  `gm/gds = 67.807`, `Cgg = 4.7796e-14 F` at `W = 10 um`.
- Length `0.52 um` (not the minimum `0.13 um`, nor DR-1's `1.04 um`
  output-device class) is chosen to keep this load device's own `gds`
  small relative to `gm1` without paying `1.04 um`'s area/bias-current cost
  on a device that only needs to mirror the input pair's own modest 5 uA
  branch current — the mirror's job here is minimizing its contribution to
  the first-stage pole/output-impedance loss, not maximizing its own
  intrinsic gain the way the *output*-stage PMOS device (below) does.
- **Target branch current**: `I_D3 = I_D4 = 5 uA` (matches the input pair).
- **Sizing**: `W = 10 um * (5 uA / 47.9086 uA) = 1.045 um` → **`W3 = W4 = 1.04 um`, `L = 0.52 um`** (`sg13_lv_pmos`).
- **Scaled**: `gm3 = 7.4559/V * 5 uA = 37.28 uS`; `gds3 = 37.28 uS / 67.807 = 0.550 uS`.
- **Wiring**: `M3` diode-connected (`gate = drain = d1`, `source = vdd`);
  `M4` mirrors (`gate = d1`, `drain = d2`, `source = vdd`). `d1 = M1` drain,
  `d2 = M2` drain `= M6` gate (the first-stage output / second-stage input
  node the Miller cap lands on).

### M5 — NMOS tail current source

CSV row: `nmos,0.52u,mos_tt,0.3500,0.6000,4.560231e-05,6.097077e-04,2.221050e-05,3.897390e-14,13.370106,27.451327,2.489820e+09,0.1950,0.1550`

- `Vgs = 0.35 V`, `Vth = 0.1950 V` → overdrive `= 0.1550 V`, deliberately
  *lower* than the mirror-load or output-stage overdrives above so the tail
  device's own saturation `Vds` requirement (`≈` its overdrive, `0.155 V`)
  fits under the `≈0.21 V` of `Vds` the tail node actually gets at a
  `Vcm = 0.6 V` input common mode with the input pair's `Vgs1 = 0.39 V`
  (`0.6 - 0.39 = 0.21 V`, see "Headroom check" below) — a higher-overdrive
  tail choice (e.g. the `0.275 V`-overdrive row used for `M7`'s family
  elsewhere in this table) would not leave the tail device saturated at
  this common-mode point.
- `gm/Id = 13.3701 /V`, `gm/gds = 27.4513` at `W = 10 um`.
- **Target current**: `I_tail = 10 uA` (`= I_D1 + I_D2`).
- **Sizing**: `W = 10 um * (10 uA / 45.6023 uA) = 2.193 um` → **`W5 = 2.2 um`, `L = 0.52 um`**.
- **Scaled**: `I_D5 ≈ 45.6023 uA * 0.22 = 10.03 uA` (target hit to ~0.3%);
  `gds5 = 2.22105e-5 S * 0.22 = 4.89 uS` (`ro5 ≈ 205 kΩ`, the tail's own
  output impedance — relevant to CMRR, not scoped by this open-loop bench).
- **Wiring**: `drain = tail` (sources of `M1`/`M2`), `gate = ibias`,
  `source = vss`.

### Mbias — NMOS diode-connected bias reference

Same CSV row as `M5` (`nmos,0.52u,mos_tt,0.3500,...`), same `L = 0.52 um`,
so it shares one `Vgs` node with every NMOS leg that mirrors off it.
**Sized identically to `M5`: `W = 2.2 um`, `L = 0.52 um`, `gate = drain =
ibias`, `source = vss`.** The bench's ideal `ibias` current source is set
to **`10 uA`**, so `Mbias` reproduces exactly the CSV row above at its
design point, and `M5` (unit-matched, `1:1`) mirrors that `10 uA` into the
tail by construction — no separate tail-current calibration needed beyond
matching `W5 = Wbias`.

### Headroom check (input common mode, `Vcm = 0.6 V`, 1.08 V worst-case low rail)

- Tail node `= Vcm - Vgs1 = 0.6 - 0.39 = 0.21 V`. `M5` needs
  `Vds5 >= overdrive5 = 0.155 V` to stay saturated — `0.21 V` clears this
  with `≈55 mV` of margin at the nominal `mos_tt` point. This margin
  shrinks at `mos_ss`/cold (`Vth` up, `Vgs1` for the same `Id` up, tail
  node lower) — the `sim/open-loop-ac/` bench's per-point saturation check
  is exactly what confirms this margin actually survives the full PVT
  grid, not just this nominal hand-check.
- `d1`/`d2` node (`≈ VDD - Vsg3 = VDD - 0.61 V`): at `VDD = 1.08 V`
  (worst-case low rail) this is `≈0.47 V`, comfortably inside `M3`/`M4`'s
  saturation region (`Vsd = 0.61 V >> overdrive 0.2419 V`) and inside
  `M6`'s gate-drive range (see "Output stage" below).

### Stage 1 gain (first order)

`Av1 = gm1 / (gds1 + gds3) = 110.6 uS / (5.80 uS + 0.550 uS) = 110.6 / 6.35 ≈ 17.4`
(`≈ 24.8 dB`). This is the mirror/tail-*loaded* first-stage gain — lower
than a bare `gm1/gds1` estimate (`≈19.1`) would suggest, because `gds3`
(the mirror load's own output conductance) adds in parallel. This is the
kind of loading DR-1's own topology estimate explicitly excluded ("before
any mirror/tail loading is accounted for") and that this sizing pass now
includes.

## Stage 2 — PMOS output gain device + NMOS output current sink + compensation

### M6 — PMOS output gain device

CSV row: `pmos,1.04u,mos_tt,0.5500,0.6000,1.641100e-05,1.473258e-04,1.139920e-06,8.849680e-14,8.977259,129.242228,2.649545e+08,0.3577,0.1923`

- `L = 1.04 um` (DR-1's own candidate output-device length class — the
  longest length this repo's gm/ID study characterized, chosen because
  PMOS `gm/gds` grows sharply with length in this PDK, per DR-1's own
  citation of this same length family).
- `Vgs(sg) = 0.55 V`, overdrive `= 0.1923 V`, `gm/Id = 8.9773 /V`,
  `gm/gds = 129.242`, `Cgg = 8.8497e-14 F` at `W = 10 um`.
- **Target current, derived from the compensation budget below**:
  `I_D6 ≈ 54.2 uA`.
- **Sizing**: `W = 10 um * (54.2 uA / 16.411 uA) = 33.03 um` → **`W6 = 33 um`, `L = 1.04 um`**.
- **Scaled**: `I_D6 = 16.411 uA * 3.3 = 54.16 uA`; `gm6 = 147.3258 uS * 3.3 = 486.2 uS`;
  `gds6 = 1.13992e-6 S * 3.3 = 3.76 uS`.
- **Wiring**: `source = vdd`, `gate = d2` (stage-1 output), `drain = out`.

### M7 — NMOS output current sink

CSV row: same family as `M5`/`Mbias`, `nmos,0.52u,mos_tt,0.3500,0.6000,4.560231e-05,6.097077e-04,2.221050e-05,...,13.370106,27.451327,...,0.1950,0.1550`.

- **Deliberately kept at `L = 0.52 um`** (the tail/`Mbias` family length),
  *not* a longer `L` (e.g. the `1.04 um` NMOS row, `gm/gds = 30.72` at
  `Vgs = 0.53 V`, which would cut this device's `gds` contribution by
  ~2.4x) — see "Bias scope" above: mirroring `M7`'s gate off the same
  `ibias` node as `M5`/`Mbias` only gives an accurate current ratio when
  all three share one `L` (same `Vth`/mobility at a given `Vgs`). Using a
  second length for `M7` would need a second diode-connected bias branch
  fed some other way — a bias-generator feature explicitly out of scope
  for this pass. This is a deliberate gain-vs-bias-simplicity trade-off,
  not an oversight; see "Stage 2 gain" below for its cost, and "Follow-up
  candidates" for the fix if `sim/open-loop-ac/`'s measured `Av0` needs it.
- **Target current**: `I_D7 ≈ I_D6 = 54.2 uA` (matches the gain device's
  branch current at the shared `out` node).
- **Sizing**: `W = 10 um * (54.2 uA / 45.6023 uA) = 11.885 um` → **`W7 = 11.9 um`, `L = 0.52 um`**.
- **Scaled** (same `Vgs = 0.35 V` as `M5`/`Mbias`, so this is a `W`-ratio
  mirror off `Mbias` at ratio `11.9 / 2.2 = 5.41x` of the `10 uA` `ibias`
  reference, giving `I_D7 ≈ 54.1 uA` — matches `M6`'s target to ~0.1 uA):
  `gds7 = 2.22105e-5 S * 1.19 = 26.4 uS`.
- **Wiring**: `drain = out`, `gate = ibias`, `source = vss`.

### Stage 2 gain (first order)

`Av2 = gm6 / (gds6 + gds7) = 486.2 uS / (3.76 uS + 26.4 uS) = 486.2 / 30.2 ≈ 16.1`
(`≈ 24.1 dB`). `M7`'s `gds` (the single-length-family trade-off above)
dominates this sum — a longer-`L` `M7` would raise `Av2` to `≈33` (`≈30.4
dB`) at the cost of the bias-generator scope this pass avoids. See
"Follow-up candidates."

### Cc — Miller compensation capacitor

`cap_cmim`, connected from `out` to `cc_rz` and through `Rz` (next
section) on to `d2` (the node `M6`'s gate sits on) — the standard two-stage
Miller placement across the second (inverting, `gm6`) stage, with the
nulling resistor inserted on the `d2` side.

**Sizing target**: the classic two-stage 60° phase-margin rule of thumb —
non-dominant pole `p2 = gm6 / (2*pi*CL)` at least `2.2x` the unity-gain
frequency `GBW = gm1 / (2*pi*Cc)` — i.e. `Cc >= 2.2 * CL * (gm1/gm6)`.
Working this the other way, `Cc = 1.0 pF` (half of `CL = 2 pF` [DR-1])
requires `gm6 >= 2.2 * gm1 * (CL/Cc) = 2.2 * 110.6 uS * 2 = 486.6 uS` — this
is exactly the `gm6` target `M6`'s sizing above hits (`486.2 uS`, matched
to ~0.1%), so `Cc` and `M6`'s current were sized jointly, not independently.

**`Cc = 1.0 pF`**, `cap_cmim`, `w = l` chosen from the model's own area/
perimeter capacitance formula in `cap_cmim.sym`
(`C = m*(w*l*1.5e-3 + 2*(w+l)*40e-12)` F, `w`/`l` in meters) — solving
`1.5e-3 * w^2 + 160e-12*w - 1.0e-12 = 0` for a square plate gives
`w = l ≈ 25.7 um`. **`w = l = 25.7 um`, `m = 1`.**

**Revised for issue #430 (2026-11-22, trimmed 2026-11-24): `w = l = 24.3 um`,
`m = 1`, in series with `Rz` (next section).** The first-cut rule of thumb
above is a schematic-level estimate; on drawn devices it does not hold with
margin. The klt 0.9.0 extraction of the retained 25.7 um layout measured
**59.8136°** phase margin at `mos_ff / 1.32 V / Vinp 0.66 V / 125 °C`
against the 60° bound (PR #431), and the trials filed under #430 sized
the fix:

- Enlarging the capacitor alone does not close it. Drawn phase margin rises
  by about 0.176° per 1% of `Cc`, so clearing 60° needs about 25.84 um, but
  falling slew falls as `1/Cc` and crosses its 7.51 V/us bound at about
  25.65 um: the windows are disjoint (PR #439,
  `sim/post-layout/cc-sizing-430/README.md`).
- A nulling resistor in series with `Cc` lifts fast/hot phase margin from
  59.81° to 67.02° at 2 kΩ and leaves slew untouched (PR #445,
  `sim/post-layout/rz-nulling-430/README.md`).

With the resistor carrying the phase margin, the capacitor sizes against
slew — and DR-0012's independent passive sections set the binding number:
at 25.3 um the nine `{res} x {cap}` combinations at `mos_ss / 1.08 V /
-40 °C` passed at `cap_bcs`/`cap_typ` but read **7.0739 V/us** falling at
`cap_wcs`, 5.8 % under the 7.51 V/us bound (PR #452,
`sim/post-layout/rz-layout-430/README.md` §6). Slew scales as `1/C`, so
the square shrank one further step, to **24.3 um**: `C(24.3 um) =
1.5 * 24.3^2 + 0.16 * 24.3 = 889.62 fF`, 92.27 % of `C(25.3 um)`, which
puts the `cap_wcs` falling edge at the measured **7.6352 V/us** on the
schematic leg and 7.5846 V/us on the body-on-hub extraction control — two
controls that bracket the row without grading it. The extracted-leg slew
row itself is **ungraded**: the klt 0.9.0 extraction puts the drawn
resistor's body terminal on its own parasitic star leaf, which aborts the
committed transient bench at 37 of 45 corners, so
[DR-0013](../spec/decision-records/0013-extracted-resistor-body-star-solver-abort.md)
leaves the row ungraded until a pinned extractor release re-homes body
terminals and the grid is re-run. Phase margin reads differently at the
two scopes. The 45-corner grid's worst point is **64.6954°**
(`mos_ff / 1.32 V / Vinp 0.66 V / 125 °C`, `res_typ + cap_typ`), 4.70°
above the 60° bound; the worst of DR-0012's nine passive sections is
**61.6649°**, at `res_bcs + cap_bcs` fast/hot, 1.66° above the bound, and
that is the number that sizes the trim (the drawn candidate's grid and
every section are in `sim/post-layout/rz-trim-430/README.md`). Phase
margin still rises with `Cc` (about 0.25° per 1 %), so the trim spends
1.82° of the 25.3 um candidate's 3.49° passive-section margin and lands
with 1.66° to spare — both ratified bounds hold at one size. The bottom
plate stays on `out` and the series node `cc_rz` sits between the top
plate and `Rz`.

### Rz — nulling resistor: populated for issue #430

The issue scopes an "optional nulling Rz." The first-cut sizing left it
out: the `Cc`/`M6` joint sizing reaches `p2/GBW ≈ 2.2`, the classic 60°
rule-of-thumb ratio *without* a nulling resistor, and there was no
measurement to size one against. The post-layout measurement that followed
(59.8136° at `mos_ff / 1.32 V / 125 °C`, PR #431) is that datum, so the
candidate noted then — `Rz ≈ 1/gm6 ≈ 2.06 kΩ`, from the scaled `gm6` above
— has been screened and drawn.

**Device: PDK `rppd` poly resistor, `w = 1.0 um`, `l = 7.47 um`, `m = 1`,
`b = 0` (one straight body), from `out`-side `Cc` through `cc_rz` to `d2`.**
Nominal resistance is the `rppd` symbol's own expression,
`R = 70e-6 / w + 260 * l / (w + 6e-9)` ohm at `res_typ` (`rsh_rppd` =
260 Ω/sq, `cornerRES.lib`): 70 Ω of contact resistance plus 7.42 squares of
body, **2000.6 Ω**. Sizing rests on the measured resistance sweep of PR #445
on the extracted layout, not on the 1/gm6 estimate alone:

- Fast/hot phase margin rises monotonically with `Rz`, about 3.3–3.7° per
  kΩ at this design's `gm6`, and clears 60° from 250 Ω to 10 kΩ. At 2 kΩ
  it leaves 6.46° in hand at the 25.3 um capacitor (66.4616°) and 4.70° at
  the landed 24.3 um (64.6954°).
- The PDK's own spread is narrow against that window: `rsh_rppd` is 234
  (`res_bcs`) to 286 Ω/sq (`res_wcs`), ±10%, which moves the part only to
  about 1.8–2.2 kΩ. The nine passive combinations of DR-0012 confirm it:
  the lowest phase margin over `{res_bcs, res_typ, res_wcs} × {cap_bcs,
  cap_typ, cap_wcs}` at the binding corner is 63.49° at the 25.3 um
  capacitor (`sim/post-layout/rz-layout-430/README.md`) and 61.6649° at the
  landed 24.3 um (`sim/post-layout/rz-trim-430/README.md`), both at
  `res_bcs` with `cap_bcs`.
- The resistor costs no gain and no supply current (it sits behind a
  capacitor, so the operating point cannot move) and under 0.4% of GBW
  against the bare capacitor (PR #445).
- A 1.0 um body keeps the width-mismatch term small (`smm_w` = 0.01 um is
  1% per sigma at this width); sheet-rho mismatch (1.5% per sigma) dominates
  and is inside the window above.

The resistor's body pin is tied to `vss`, as every other body in this block
is; the layout resolves the drawn body to the same net. The extraction is
where it separates: the klt 0.9.0 extractor places the `rppd` card's body
terminal on its own parasitic star leaf (`vss__t23`), and the committed
transient slew bench aborts there at 37 of 45 corners
(`sim/post-layout/rz-solver-451/`). [DR-0013](../spec/decision-records/0013-extracted-resistor-body-star-solver-abort.md)
decides that the default solver settings stand and the extracted-leg slew
row stays `ungraded` until a pinned extractor release re-homes body
terminals and the grid is re-run. That is an extractor finding, not a
sizing one.

## First-order expected performance

| Quantity | Formula | Value |
|---|---|---|
| `Av0` (open-loop DC gain) | `Av1 * Av2 = 17.4 * 16.1` | `≈ 280` (`≈ 49.0 dB`) |
| `GBW` (into `CL = 2 pF` [DR-1]) | `gm1 / (2*pi*Cc)` | `110.6 uS / (2*pi*1 pF) ≈ 17.6 MHz` (`≈ 19.8 MHz` at the drawn 0.890 pF) |
| Non-dominant pole `p2` | `gm6 / (2*pi*CL)` | `486.2 uS / (2*pi*2 pF) ≈ 38.7 MHz` |
| `p2 / GBW` ratio | — | `≈ 2.2` at the 1 pF sizing point (`≈ 1.95` at the drawn 0.890 pF); `Rz` is populated, so this no-`Rz` rule of thumb is not the governing bound (see "Cc" and "Rz") |
| `SR` (slew rate) | `I_tail / Cc` | `10 uA / 1 pF = 10 V/us` (`11.2 V/us` at the drawn 0.890 pF) |
| `Rz` | `1 / gm6` | `≈ 2.06 kΩ` candidate; drawn `rppd` nominal 2.00 kΩ (#430) |
| `Iq`, signal-path branches | `I_tail + I_D6` | `10 uA + 54.2 uA ≈ 64.2 uA` |
| `Iq`, incl. `ibias` reference | `+ I(ibias)` | `≈ 74.2 uA` (see note below) |

**`Iq` reporting note**: the `10 uA` `ibias` reference current is, per this
issue's explicit scope, an *external* bias input, not a generator this
design owns — the same way a real chip's amplifier instance would share
one bandgap/bias-tree current across many blocks rather than each block
owning its own reference. `sim/open-loop-ac/` records **both** numbers
(total `VDD` supply current, and the signal-path-only figure above) rather
than picking one silently, so a future spec-bookkeeping pass can decide
which one a `[TBD-11]` quiescent-power row should actually cite.

**These are gm/gds-loaded, hand-computed first-order numbers, not a
simulated result.** `sim/open-loop-ac/` is the testbench that measures
`Av0`, unity-gain frequency, phase margin and gain margin directly from
`design/opamp_core.sch`'s real netlist across the full PVT grid — see that
experiment's own `README.md` and `records/` for what was actually measured
and how it compares to this table.

## Expected systematic offset (qualitative)

`M4` (mirror output) is forced by `M3`'s diode connection to carry
`≈ I_D1` at `Vsg = 0.61 V` regardless of `d2`'s voltage, while `M6`'s
target bias point independently needs `d2 ≈ VDD - 0.55 V` to source
`54.2 uA`. In a real (non-ideal-servo) closed loop, the input pair carries
a small systematic `Vgs` imbalance to reconcile this — an expected
built-in systematic input-referred offset contribution from stage-2 current
sizing, not a design defect. This is exactly the kind of second-order
effect `sim/open-loop-ac/`'s ideal-servo DC bias point (see that
experiment's `README.md`) is built to establish correctly rather than
leaving ambiguous, and exactly why a future `[TBD-7]` offset row needs its
own dedicated Monte Carlo bench (explicitly out of scope here, see below)
rather than a hand estimate.

## Device summary

| Device | Type | W | L | Branch I | CSV anchor row (`Vgs`, corner) |
|---|---|---|---|---|---|
| M1, M2 | `sg13_lv_nmos` | 3.2 um | 0.13 um | 5 uA each | `nmos,0.13u,mos_tt,0.39` |
| M3, M4 | `sg13_lv_pmos` | 1.04 um | 0.52 um | 5 uA each | `pmos,0.52u,mos_tt,0.61` |
| M5 | `sg13_lv_nmos` | 2.2 um | 0.52 um | 10 uA (tail) | `nmos,0.52u,mos_tt,0.35` |
| Mbias | `sg13_lv_nmos` | 2.2 um | 0.52 um | 10 uA (= `ibias`) | `nmos,0.52u,mos_tt,0.35` |
| M6 | `sg13_lv_pmos` | 33 um | 1.04 um | 54.2 uA | `pmos,1.04u,mos_tt,0.55` |
| M7 | `sg13_lv_nmos` | 11.9 um | 0.52 um | 54.1 uA | `nmos,0.52u,mos_tt,0.35` |
| Cc | `cap_cmim` | 24.3 um x 24.3 um | — | — | (model formula; resized for #430, see "Cc") |
| Rz | `rppd` | 1.0 um | 7.47 um | — | (resistance sweep of PR #445; nominal 2000.6 Ω, see "Rz") |

**As drawn.** The widths above are each device's total. Since
[DR 0008](../spec/decision-records/0008-drawn-fingering-device-representation.md)
the schematic and `design/netlist/opamp_core.spice` write every card as the
layout draws it, with the same totals: M1/M2 `w=1.6u l=0.13u ng=1 m=2`,
M3/M4 `w=0.52u l=0.52u ng=1 m=2`, M5/Mbias `w=1.1u l=0.52u ng=1 m=2`,
M7 `w=11.9u l=0.52u ng=7 m=1` and M6 `w=33u l=1.04u ng=12 m=1`. No sizing
decision on this page changed. The branch currents in the table are the
lumped first-order expectation; on the drawn cards the circuit settles at a
different operating point (the
[`sim/fingering-probe/`](../sim/fingering-probe/) records measure about
25 % less `Iq`), and the measured figures are the signoff characterization
report's, from its own evidence.

Pin list (matches `design/opamp_core.sym`): `vdd`, `vss`, `inn`, `inp`,
`out`, `ibias`. `inn = M1` gate (inverting), `inp = M2` gate
(non-inverting) — see `design/opamp_core.sch`'s own header for the polarity
derivation (increasing `inp` raises `out`, the opposite for `inn`).

## Out of scope (per issue #9)

No bias generator beyond the single `ibias` pin/diode-reference described
above; no slew/large-signal, noise, offset Monte Carlo, CMRR, PSRR, or
output-swing bench (each its own follow-on `sim/<slug>/`, per this issue's
own scope); no layout/DRC/LVS; no re-opening of DR-1's cascode decision
(the loaded `Av0 ≈ 49 dB` first-order estimate above is lower than DR-1's
own unloaded `≈68 dB` illustrative estimate — if `sim/open-loop-ac/`'s
*measured* `Av0` does not close against a future ratified target, that
finding belongs in this record plus a superseding decision record, per
DR-1's own "Consequences" section, not a silent topology change here).

### Noise: scoped out here, decided since (issue #19)

The "no noise bench" scoping above had a measured consequence:
`sim/input-noise/` (issue #13, merged after this pass) found the spectrum
`1/f`-dominated across the whole `100 Hz – 1 MHz` band — flicker corner
`1.15 – 1.82 MHz`, above the band top, `91.4 – 94.0 %` of in-band
mean-square noise — as the direct consequence of this pass's
`f_T`-motivated minimum-length input pair (`W/L = 3.2 µm / 0.13 µm`,
`0.416 µm²` per device, the M1/M2 rows above). Whether to re-size the pair
for that was issue #19's question, and it is now decided: **re-size
declined; the committed sizing stands**. The quantified trade (matched-`gm/Id`
lengthening at fixed current: `1.83×` area moves the corner only *to* the
band top; `8 – 20×` area buys `≈ 2.3 – 2.9×` integrated noise against a
`≈ 3.8×` thermal asymptote, at the cost of regenerating every measured
row's evidence and a two-key re-ratification), the acceptance rationale, and
the re-open trigger are in
[`spec/decision-records/0003-input-pair-flicker-noise.md`](../spec/decision-records/0003-input-pair-flicker-noise.md).
The device table above is unchanged by that decision.

## Follow-up candidates (not performed here)

- Replace `M7`'s length family with a dedicated `L = 1.04 um` bias branch
  (recovering `Av2 ≈ 33`, `Av0 ≈ 574`, `≈55.2 dB`) if the measured `Av0`
  needs the extra ~6 dB and a bias-generator follow-on issue is opened to
  own the second reference branch this would need.
- A nulling `Rz` (candidate value `≈1/gm6 ≈ 2.06 kOhm`, PDK `rppd`) if
  measured phase margin comes in short of a future target. **Done for
  #430**: see "Rz" above.
