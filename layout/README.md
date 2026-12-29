# layout/

The block's placed-and-routed `opamp_core` GDS, plus the SG13G2
drawing/routing **scaffold** it is drawn with.

- **`opamp_core/`** — all ten instances of
  `design/netlist/opamp_core.spice`, placed, wired and labelled, with a
  committed `klt drc --deck sg13g2` report and, since #57, a committed
  `klt lvs` request/report pair (verdict: `match`) plus the expanded
  plain-element reference netlist it compares against. This is what
  `signoff/` cites for T1 items 2, 3 and 4. Read
  ["The op-amp layout"](#the-op-amp-layout-opamp_core) below before reading
  anything into that.
- **`builder.py` / `devices.py` / `sg13g2_layers.py`** — the machinery:
  a cited SG13G2 layer table, a `klayout.db` builder with routing / via / tap
  primitives, and `klt gen` wrappers for the four device flavours the
  netlist needs.
- **Post-layout evidence.** The December 27 PEX report beside the GDS
  measures the 25.7 µm bare-capacitor baseline. Its extracted phase margin
  reached 59.81° at fast/hot, and the low-supply TT corner was inconclusive.
  The 24.3 µm layout with the nulling resistor awaits its own PEX report
  under #312. Item 7 remains uncited. The layout has no pad ring.
  [Baseline report and conditions](../sim/post-layout/README.md#status-issue-86)

## Files

The structure mirrors `2AMLogic/sg13g2-bandgap`'s: shared drawing modules at
`layout/`, and one directory per group of drawn artifacts holding its
`generate.py`, its `.gds` and its `drc_report.json`.

| Path | What it is |
|---|---|
| `sg13g2_layers.py` | The SG13G2 layer table + the curated deck's 62 rule minima (61 linear values and one area minimum), each with its provenance inline. `verify_deck_minima()` re-derives the minima from the installed `klt` and raises on drift. Counterpart of the precedent's `common.py` layer table. |
| `builder.py` | `Builder`: one `kdb.Layout` at `dbu = 0.001`, micron-valued `box`/`label`/`pr_boundary`/`route_h`/`route_v`/`cut_array`/`landing_pad`/`via`/`via_stack`, `place_stream` for importing a generator stream, and a timestamp-free `write`. Counterpart of `_klayout_builder_base.py`. |
| `devices.py` | `lv_nmos()` / `lv_pmos()` / `cmim_cap()` / `rppd_res()` — thin, validated wrappers over `klt gen mos_array` / `klt gen cap_array` / `klt gen res_array` against the `ihp-sg13g2` PDK — plus `patch_mim_bottom_plate()` and `run_drc()`, the one implementation each of the MIM.c correction and of the signoff `klt drc` run + report shaping that `opamp_core/` uses. |
| `opamp_core/floorplan.py` | Every coordinate of the block in one file: device placements, the Metal3 track ordinates and the Metal2 lanes, with the invariants they rest on asserted at import time. |
| `opamp_core/generate.py` | Places and routes the block, cross-checks itself against the netlist file, re-extracts the drawn connectivity, writes the GDS and runs DRC. Also `--check`, `--devices`, `--negative-control` and `--drc-negative-control`. |
| `opamp_core/opamp_core.gds` | **The committed layout.** |
| `opamp_core/drc_report.json` | Its committed `klt drc --deck sg13g2 --format json` report. |
| `opamp_core/lvs_reference.py` | Emits `opamp_core.lvs_reference.spice`, the plain-element LVS reference: the schematic's ten instances expanded to the 33 compared units (matched-array unit columns, folded fingers, the capacitor and the nulling resistor; the dummy columns are dropped at extraction), sourced from `generate.py`'s own tables. Also `--check` and `--negative-control`. |
| `opamp_core/lvs_request.json` | The committed `klt lvs` request: layout = the committed GDS under the curated `sg13g2` deck, reference = the expanded plain-element netlist. Paths inside resolve relative to this file's own directory. |
| `opamp_core/lvs_report.json` | The committed `klt lvs --format json` verdict (see ["The LVS verdict"](#the-lvs-verdict-opamp_corelvs_reportjson)). |
| `opamp_core/run_lvs.sh` | Regenerates `lvs_report.json` from the committed request, verdict intact whatever it is. |
| `opamp_core/erc_supply_spec.json` | **The T1 item-11 supply spec.** The `klt erc` spec document declaring the two supplies, the conductor stackup/vias they are allowed to run on, and the two well/substrate ties — every entry carrying an inline justification (see ["The ERC supply verdict"](#the-erc-supply-verdict-opamp_corerc_reportjson)). |
| `opamp_core/erc_report.json` | The committed `klt erc --deck sg13g2 --format json` envelope over the committed GDS against that spec. |
| `opamp_core/run_erc.sh` | Regenerates `erc_report.json`. Runs from the repo root on purpose — `klt signoff` re-opens the spec path the envelope echoes, resolved against *its* cwd. |
| `opamp_core/measure_area.py` | **Proposed** (not ratified, TBD-12) area measurement: the hierarchical geometry bounding box of the named `opamp_core` cell, read offline from the committed GDS with `klayout.db`. See ["Area measurement"](#area-measurement-proposed-tbd-12). |
| `opamp_core/area_measurement.json` | Its committed, deterministic output (GDS sha256, integer-DBU box, µm and mm² area). |
| `opamp_core/test_measure_area.py` | Synthetic-layout and negative-control tests for the extractor. |

## Regenerating

```sh
# From the repo root. Requires `klt` on PATH and an ihp-sg13g2 PDK install
# (found via $PDK_ROOT, else the same candidate list sim/env.sh searches).
python3 layout/opamp_core/generate.py

# Verify instead of overwrite: regenerates into a temp dir and fails on any
# drift from the committed GDS (byte-for-byte) or DRC verdict/coverage.
python3 layout/opamp_core/generate.py --check

# DRC each generated device stream on its own, before assembly. Also
# enforced in CI per push/PR (layout-regen job).
python3 layout/opamp_core/generate.py --devices

# Negative control: delete one wire and prove the connectivity self-check
# notices (and that `klt drc` does not). Writes nothing to the repo. Also
# enforced in CI per push/PR (layout-regen job).
python3 layout/opamp_core/generate.py --negative-control

# Regenerate the LVS reference netlist (after a netlist/generator change)
# and re-run the committed LVS compare. Also `--check` (byte-diff only) and
# `--negative-control` (perturb the reference, assert the compare fails;
# also enforced in CI per push/PR, signoff job).
python3 layout/opamp_core/lvs_reference.py
bash layout/opamp_core/run_lvs.sh
python3 layout/opamp_core/lvs_reference.py --check
python3 layout/opamp_core/lvs_reference.py --negative-control

# Verify a committed LVS report still matches its recorded inputs (re-hash
# only, no compare re-run). NOTE: --check resolves the report's echoed
# relative paths against the *current working directory*, not the report's
# own directory (unlike the request form) -- run it from layout/opamp_core/.
cd layout/opamp_core && klt lvs --check lvs_report.json; cd ../..

# Re-run the committed ERC supply check (T1 item 11) after any change to the
# layout or to erc_supply_spec.json. Exits 0 only on erc_status "clean".
bash layout/opamp_core/run_erc.sh

# Negative control for the DRC deck: draw three deliberately illegal shapes
# with `klt draw` and prove `klt drc --deck sg13g2` flags and attributes them.
# Writes nothing to the repo. Also enforced in CI per push/PR (layout-regen
# job).
python3 layout/opamp_core/generate.py --drc-negative-control
```

### Revisions the committed artifacts were produced with

| Thing | Value |
|---|---|
| `klt` (for `opamp_core/`) | `0.9.0` — read back from `opamp_core/drc_report.json`'s own `provenance.klt_version` rather than transcribed, so this row cannot drift from the committed bytes it describes. The LVS report records the same value. [`klt-pin.txt`](klt-pin.txt) names the `v0.9.0` tag commit (`5dbbad05ff42265c92a6f3d2f20d1bbcd2957d49`), which CI installs — in its own environment, separate from the job interpreter's `klayout` package — for the `layout-regen` regeneration gate, where a clean checkout at exactly this revision reproduces the committed bytes. It replaces the `v0.6.0` tag commit (`c622e8addb362491664d44ba4d717f354ca88bbd`), the revision through #201. |
| `klt` (for `opamp_core/erc_report.json`) | `0.9.0` — the same build as the DRC and LVS rows; that report's own `provenance.klt_version` says so. Through `v0.6.0` this row was deliberately a newer build (`0.6.0+g5265f1a27e8f`) than the DRC/LVS one, because the two `ties[]` entries need the tie-isolation fix (klayout-tools#2169 — without it a correct tie declaration reports a false `erc.supply_short` on any routed design) and the asserted-substrate form (`well_layer: null` + `well_boxes`, klayout-tools#2255) that SG13G2's undrawn p-substrate leaves as the only truthful way to declare the `vss` tie. Both ship in `0.9.0`, so one pin now produces all three reports. `0.9.0` also accepts only `_comment` as an annotation key in a supply spec: the spec's prose blocks carry that name. The ties discussion cites the LVS match on all 33 devices and 10 nets. |
| Curated `sg13g2` deck | `sha256:1c95db40596afc5412e216009bcf0b775d1d74895b32738447eccbc76336dd15`, 62 rules, `released: true` (`klt deck hash --deck sg13g2`). It replaced `sha256:894326a4e37fb24fef2f7ffc6ae1da55a0e262b0f0bc1c09adc4862909278fda` (43 rules) at `klt 0.8.0`; the 19 added rules are transcribed in `sg13g2_layers.DECK_MIN_UM` and `DECK_MIN_AREA_UM2`, and none of the 43 earlier values moved. |
| KLayout inside `klt` | `0.30.14`. The layout pin was tested with `0.30.12`, so the reports flag `provenance.klayout_version_mismatch: true`. The tool warns that counts can differ between engines. |
| KLayout used by `builder.py` | `0.30.10` (the layout-generation interpreter's `klayout` package) |
| PDK | IHP-Open-PDK `v0.3.0`, variant `ihp-sg13g2` — the release `sim/pdk.json` pins for this repo's evidence records |

**These are deliberately not `signoff/klt-pin.txt`.** That pin
(`c572046be644e0407f693f2410f3abb799d68a3a`, `klt 0.8.0`) exists so `klt
signoff --manifest`'s *T1 checklist skeleton* cannot move under the committed
verdict of record. It governs **how the register is graded**, not how the
evidence is produced, and the two are independent on purpose: the DRC, LVS
and ERC envelopes `signoff/block-manifest.json` cites for items 2, 3, 4 and
11 were produced by the `klt` in the first row, and are *graded* by the
pinned one. The layout pin was held at `v0.6.0` while the signoff pin moved
to `v0.8.0` (#311) because the 0.8.0 deck changed the rule set
`DECK_MIN_UM` is verified against; it moved to `v0.9.0` here, once those
rules were transcribed and the evidence regenerated.
`python3 signoff/check_signoff.py --run-klt` re-grades with the pinned
revision and fails on any drift from the newest committed record, so that
record is the standing statement that the two revisions agree. A future
change that makes them disagree owns reconciling the two revisions, and
must say which one moved.

## Which option was chosen, and why

Issue [#44](https://github.com/2AMLogic/sg13g2-opamp/issues/44) offered two
routes and allowed a mix. **A mix was chosen: `klt gen` generators for device
geometry (option 1), hand-drawn `klayout.db` primitives ported from the
in-fleet `2AMLogic/sg13g2-bandgap` precedent for everything else (option 2).**

**Devices via `klt gen`, because the generators genuinely work on this family
and the tool's validation is worth more than ours.** Verified on this host,
2026-09-28, against `klt 0.6.0+g9c11986ad447`: `klt gen mos_array --pdk
ihp-sg13g2` and `klt gen cap_array --pdk ihp-sg13g2` both resolve the
`ihp-sg13g2` family and draw *this* PDK's layer numbers — `mos_array` draws
`Activ` 1/0, `GatPoly` 5/0, `Cont` 6/0, `Metal1` 8/0 and, with
`flavor="pfet"`, `NWell` 31/0; `cap_array` draws `MIM` 36/0 over `Metal5` 67/0
with a `Vmim` 129/0 via to `TopMetal1` 126/0 — exactly the layers the curated
deck's `nfet` / `pfet` / `cap_cmim` device classes name (`klt deck devices
--deck sg13g2`). Each of the three streams is independently `klt drc --deck
sg13g2` clean.

> **Caveat on the tool's own help text.** `klt gen --help` on this revision
> claims "every generator except resistor_strip only supports the
> sky130/gf180mcu PDK families today (any other resolved family is an
> application error)". That is **stale** — the sg13g2 invocations above
> succeed, exit 0, and report `pdk.variant: ihp-sg13g2`. The behaviour, not
> the help text, is what this scaffold relies on, and `devices.run_gen()`
> asserts the resolved variant rather than trusting it.

**Everything else hand-drawn, because no generator covers it and the
precedent does.** Routing bars, via stacks with per-metal landing pads,
well/substrate ties, labels, PR boundary and deterministic GDS write-out are
all needed for interconnect regardless of what draws the devices.
`builder.py` follows `2AMLogic/sg13g2-bandgap`'s
`layout/_klayout_builder_base.py` + `layout/common.py` (at that repo's
`889a0d9`): same `dbu = 0.001`, same rounding `_u()`, same micron-valued
`box()`, same `gds2_write_timestamps = False` write. Three deliberate
departures:

1. `route_h`/`route_v` are **methods** here, free functions taking a
   `BuilderBase` there.
2. Every helper sizes itself from `DECK_MIN_UM` — the values `klt deck rules
   --deck sg13g2` reports — instead of a hand-entered literal (the
   precedent's `route_h`/`route_v` default to `width = 0.3`). A deck bump
   that tightens a rule this code sized against therefore fails the
   regeneration loudly via `verify_deck_minima()` instead of leaving a stale
   constant in place.
3. `Builder.via()` draws a **separate, independently sized landing pad on each
   of the two metals** it joins. SG13G2's upper via rules are strongly
   asymmetric — `metal5.enclosing.topvia1.1` is 0.10 µm while
   `topmetal1.enclosing.topvia1.1` is 0.42 µm *and* `topmetal1.width.1` is
   1.64 µm — so one shared pad sized off the lower metal violates two of the
   upper metal's rules. The bandgap precedent has no metal-to-metal `via()`
   helper to depart from; this is the SG13G2-specific part that had to be
   derived here.

The two primitives the issue identified as genuinely missing from the bandgap
repo (LV core MOS, MIM cap) are therefore supplied as **generator wrappers**
rather than as hand-drawn geometry — with one exception, below, where the
generator's output had to be corrected.

---

# The op-amp layout (`opamp_core/`)

84.0 µm × 33.2 µm (`prBoundary` 189/0 at `(-11.5, -0.7)`–`(72.5, 32.5)`),
ten instances, ten nets, six labelled ports.
`sha256:a1f1377adf7ecf40d0d92ce41572e4823f96dcb973975f832a8536120d316e23`.
Since #430 the third column also holds the nulling resistor, laid along the
capacitor's top edge.

## Floorplan

Three columns, read left to right:

| Column | Contents | x (µm) |
|---|---|---|
| 1 | Stage 1 + the bias reference, stacked bottom-to-top in signal order: tail/bias pair (XM5 + XMbias), input pair (XM1 + XM2), mirror load (XM3 + XM4) | 0 … 12.6 |
| 2 | Stage 2: output tail XM7 below, the folded gain device XM6 above | 21 … 41.4 |
| 3 | The Miller capacitor XCc, with the nulling resistor XRz along its top edge | 46 … 72.4 |

XCc's generator cell alone is 25.5 µm × 27.64 µm (a 24.3 µm square MIM plate
over a 25.5 µm square Metal5 bottom plate) — **larger than all the transistor
cells together** — which
is why it gets a column rather than a corner. The left channel (x < 0) carries
the vertical links between channels and the five left-edge port pads.

`opamp_core/floorplan.py` holds every one of those coordinates, and the two
invariants the routing rests on (`Metal2` vertical / `Metal3` horizontal; one
unique, non-crowding ordinate per horizontal track) are asserted there at
import time rather than left as prose.

## Matching: what was chosen for XM1/XM2 and XM3/XM4, and what it costs

**Both matched pairs — and the tail/bias pair XM5/XMbias, which is equally a
matched pair — are drawn as one-row interdigitated arrays in `B A A B` order
with a dummy column at each end.** Each netlist device is split into two
half-width units (`XM1` = 2 × 1.6 µm, not 1 × 3.2 µm; `XM3` = 2 × 0.52 µm;
`XM5` = 2 × 1.1 µm), and the four units are placed so both devices share one
centroid.

The order comes from `klt gen mos_array`'s own
`topology="common_centroid"` numbering, which at `rows=1, cols=4` lays the
units out `U2 U0 U1 U3`. Taking device A = `{U0, U1}` and device B =
`{U2, U3}` puts A's centroid at the mean of columns 2 and 3 and B's at the
mean of columns 1 and 4 — **the same x, the array centre**. That is the
property that matters: a linear gradient in oxide thickness, implant dose or
stress across the array shifts both devices' thresholds by the same amount,
so it cancels in the difference.

That ordering is `klt`'s behaviour, not this repo's, so **it is asserted at
build time rather than assumed**: `assert_common_centroid()` reads each
array's unit source pads back out of `klt gen`'s own port report and raises
unless the mean x of device A's columns equals device B's to within one
database unit (1 nm). Without it a future `klt` could renumber the units and
nothing else here would notice — the nets would still be wired correctly, so
DRC would still be clean and the connectivity check would still pass, and
`signoff/check_signoff.py` re-hashes the committed stream rather than
regenerating it.

The dummy columns give the two outermost *real* units the same diffusion/poly
neighbourhood the inner ones have, so the edge-of-array etch and stress
environment is not itself a mismatch term.

**Dummies are tied, not floated.** `mos_array` draws the dummy columns but
reports no ports for them, so their pads are derived geometrically
(`PlacedDevice.dummy_sites()`, from the array's own uniform column pitch) and
every one — both diffusion pads *and the gate* — is strapped to that array's
body/source rail. A floating dummy gate is not a cosmetic issue: it is an
undefined boundary condition on the very edge device the dummy exists to
protect, free to couple and to invert the diffusion under it. The
connectivity self-check below fails if any of them is left unconnected.

### What this arrangement does *not* do, stated plainly

- **It is one-dimensional.** A `rows=2, cols=2` cross-quad would also cancel
  a gradient along *y*; this cancels only along *x*. It was rejected because
  in a cross-quad each device's two units sit on opposite diagonals, so the
  two drain nets must cross each other, and with the tracks available that
  costs two extra metal levels and a pair of *unequal* drain routes — trading
  a second-order placement gradient for a first-order wiring asymmetry on the
  differential pair. On a block with no committed thermal or stress gradient
  data, that is not a trade worth making blind. If post-layout offset (T1
  item 7) comes back worse than `spec/target-spec.md` allows, the cross-quad
  is the first thing to revisit, and this paragraph is the record of why it
  was not done first.
- **`B A A B` is symmetric but not homogeneous.** Device A occupies the two
  inner columns and B the two outer ones, so while the *first* moment matches
  exactly, the second (curvature) does not. Any four-unit one-row
  interdigitation has this property; only more units, or two dimensions, fix
  it.
- **Routing asymmetry was corrected where it was largest, and not
  everywhere.** Because A is inner and B is outer, A's drain track and gate
  track are ~3 µm shorter than B's — a deliberate ~10 % capacitance imbalance
  on a differential net if left alone. `generate.py`'s "matching-driven track
  balancing" block extends the shorter track of each pair (`d1_c1`/`d2_c1`,
  `inn`/`inp`) to the longer one's span. Measured on a fresh `build()`, the
  two **drain** tracks come out exactly equal — `d1_c1` and `d2_c1` both span
  −6.300 … 7.910 µm — so the in-array drain halves do match. The two **gate**
  tracks do not, and the next bullet says why.
- **`inp` keeps 2.0 µm more Metal3 than `inn`, because of its pin pad.** The
  balancing loop runs *before* the pin loop, and `PIN_SITES`
  (`opamp_core/floorplan.py`) then places `inp`'s labelled pad at x = −10.00
  against `inn`'s at −8.00: at channel C2's 0.80 µm track pitch, two 0.60 µm
  pads on adjacent tracks at the same x would touch, and staggering x is
  cheaper than either spreading C2 (which moves every track above it) or
  shrinking the pads below legibility. Drawing the pads extends `inp`'s track
  to −10.300 while `inn` stops at −8.300, so `inp` ends up **2.000 µm (12.6 %)
  longer** — 0.8 µm² of 0.40 µm-wide Metal3, ≲0.01 fF, ~0.2 % of the pair's
  own C<sub>gs</sub> — on the two differential input gate nets. The stagger is
  preferred at that price and the residual is disclosed rather than fixed. If
  T1 item 7 ever shows it matters, the fix is to run the balancing loop *after*
  the pin loop (or fold the pad extents into it) and refresh the stream, its
  DRC report and the signoff record together.
- **The mirror's two drain tracks are not balanced at all, and are not a
  matched pair.** `d1_c2` (XM3's drains) spans −5.100 … 7.650 and `d2_c2`
  (XM4's drains) −6.300 … 18.000 — 11.550 µm apart. 1.200 µm of that is the
  vertical-lane offset (`LANE_UM` puts the `d1` and `d2` lanes 1.2 µm apart in
  the left channel); the remaining 10.350 µm is topological, because `d2_c2`
  has to reach the mid-lane at x = 18.0 to carry the stage-1 output across to
  XM6's gate and the capacitor, and `d1_c2` has nowhere to go. No balancing is
  attempted here and none is implied: `d1` is the diode-connected reference
  node (held at 1/g<sub>m3</sub>) and `d2` is the high-impedance stage-1
  output, so the two nodes are asymmetric by topology and equal wire on them
  would not make them symmetric. The ≈4.6 µm² of extra Metal3 on `d2` is of
  order 0.05 fF on the same per-area basis as above; what it does to the
  dominant pole is an item-7 question, and it is the reason the Miller
  capacitor's big plate-to-substrate parasitic is deliberately kept off this
  node (see below).
- **No device-level mismatch number is claimed here.** This section is a
  statement of *layout intent*. Whether the drawn pair actually meets the
  ratified offset and CMRR rows is T1 item 7's question, answered by
  extraction and re-simulation, and it has not been asked yet.

## The wide devices: XM6 and XM7 are folded

`XM6` (w = 33 µm) is drawn as 12 parallel fingers of 2.75 µm and `XM7`
(w = 11.9 µm) as 7 of 1.70 µm — both exact divisions, both through
`mos_array`'s `finger_topology="parallel"`, which straps alternating S/D
segments and ties every gate, i.e. draws one transistor of width
`fingers × w_um`. Unfolded, XM6 alone would be a 33 µm-tall strip taller than
the rest of the amplifier; folded it is 20.4 × 7.7 µm. Neither carries dummy
columns — they are not matched to anything, and a dummy finger on XM6 would
cost 1.8 µm of pitch to protect a device whose absolute threshold is set by
the bias loop, not by a neighbour.

## The Miller capacitor's plates are not interchangeable

The netlist writes `XCc out cc_rz`, with `XRz` from `cc_rz` to `d2` (#430;
before it the capacitor went straight to `d2`). Which terminal becomes
which plate is the layout's decision, and the layout makes it
deliberately: **the `Metal5` bottom plate carries `out`, and the `MIM` top
plate carries `cc_rz`.** The bottom plate is a 25.5 µm square sitting over
the substrate, so it has far more parasitic capacitance to ground than the
MIM plate above it; that parasitic belongs on `out`, stage 2's
low-impedance output, not on the series node behind the resistor and XM6's
gate, where it would move the dominant pole and the compensation with it.

## The nulling resistor sits between the capacitor and `d2`

`XRz` is drawn by `klt gen res_array` with `flavor="rppd"`: one straight
8.31 µm × 1.0 µm poly body (`w = 1.0 µm`, `l = 7.47 µm`, nominal
2000.6 Ω), placed at `(60.5, 28.9)` — above the capacitor's `Metal5` plate,
right of its `TopMetal1` strap. `d2` keeps its `d2_c4` track from XM6's gate
and now ends at the resistor's `R0_A` pad; the resistor's `R0_B` pad rises
on `Metal2` to a new `cc_c4` track at y = 30.6 µm, which returns to the
strap through the same `Metal3` → `TopMetal1` via stack the capacitor always
had. The capacitor shrank from 25.7 to 24.3 µm at the same time
(`design/opamp_sizing.md`, "Cc").

Two things about the resistor are taken on the generator's word and are
checked elsewhere, not here. Its body is the device, not interconnect, so
`check_connectivity()` sees two `Metal1` pads on two nets (`d2` and
`cc_rz`) and nothing between them; device recognition is `klt lvs`, where
the curated deck extracts it as class `rppd` and the reference carries the
matching card. And the curated deck carries no rule for the resistor's
identification markers (`28/0`, `111/0`, `128/0`), which
`drc_report.json` lists under `layers_in_stream_without_rules`.

## Ports and labels

All six declared ports (`vdd vss inn inp out ibias`) are labelled in the
stream. Each label is written **three times**: on `TEXT` (63/0) — the
documentation layer `Builder.label()` defaults to, and the one
`coverage.layers_in_stream_without_rules` reports below — again on
`Metal3` (30/0), the port's own conductor, kept for visual convention; and
since #57 on `Metal3.text` (30/25), the entry of the curated deck's
`EXTRACTION_DECK.metal_labels` for this routing level and therefore the one
label `klt lvs` actually reads to name the extracted net. Before the third
label existed, every port net extracted anonymously and the LVS net
correspondence had no names to pair (the measured baseline in #57). All
three texts sit on the same point of the same drawn conductor, so they
cannot disagree.

## The connectivity claim, and why it is not LVS

DRC cannot see a short (two nets touching is legal geometry) and cannot see
an open. So the generator checks connectivity itself, in two steps:

1. `verify_against_netlist()` parses `design/netlist/opamp_core.spice` and
   asserts the device table in `generate.py` matches it — every instance
   name, model, W, L and drain/gate/source/bulk net, plus `ng=1`/`m=1`, plus
   that every declared port is used. A re-netlisted schematic that moves a
   net fails the regeneration instead of silently producing a layout of the
   old circuit.
2. `check_connectivity()` re-extracts the drawn interconnect with KLayout's
   own `LayoutToNetlist` (Metal1 → TopMetal1, through Via1/2/3/4 and
   TopVia1) and asserts that **every terminal of each net lands on one
   extracted net, no two nets share one, and the stream extracts to exactly
   ten nets** — the last clause being what catches a floating conductor,
   including an untied dummy gate.

On the committed stream: **10 nets, 95 terminals, no open, no short, nothing
floating.**

**This self-check is not LVS.** No device is *recognised* from the geometry, so nothing
confirms that a drawn stack is the transistor its model card names;
extraction stops at `Metal1`, so each device's own contact-to-diffusion
connection is taken on `klt gen`'s word — and for the same reason the
extraction layer set (`_CONDUCTORS`/`_CUTS` in `opamp_core/generate.py`) omits
`MIM` (36/0) and `Vmim` (129/0), so the capacitor's own top-plate stack is
taken on `klt gen`'s word too: the `d2` probe lands on `TopMetal1`, and a
missing `Vmim` would be as invisible to this check as a missing
contact-to-diffusion stack is. No parasitics are computed.
The device-recognition compare itself is `klt lvs`, run since #57 with a
committed verdict — see ["The LVS verdict"](#the-lvs-verdict-opamp_corelvs_reportjson).
`klt extract --parasitics` (item 7) remains unrun.

### The connectivity check has been shown to fail

`python3 layout/opamp_core/generate.py --negative-control` rebuilds the block
with one Metal2 riser deleted — the one carrying `d2` from the mirror's drain
track up to XM6's gate and the capacitor — and reports:

```
negative control: klt drc on the broken block says status=clean violations=0
negative control: 2 connectivity failure(s) reported
  d2: OPEN -- its 9 terminals extract onto 2 separate nets; one terminal of each at (3.440, 14.870), (31.190, 27.220)
  FLOATING -- the stream extracts to 10 nets but the netlist declares 9; some drawn conductor is connected to nothing (a dummy gate, or a wire that missed its via)
OK: the connectivity check detects a removed wire, and names the net
```

Note the first line: **the broken block is still DRC-clean.** An amplifier
with its compensation capacitor disconnected passes `klt drc --deck sg13g2`
without a murmur. That is the exact size of the gap between "DRC clean" and
"correct", and the reason this check exists.

## What the DRC verdict is worth (`opamp_core/drc_report.json`)

`status: clean`, `violation_count: 0`, **56 of the deck's 62 rules checked**.
Per T1 item 3, a clean status from a deck with undisclosed holes is a false
claim, so the holes are disclosed here, quoted verbatim from the report's own
`coverage` block.

**`coverage.deck_scope`** — the rule families the curated deck carries at all:

```
["Act", "Cnt", "Gat", "M1", "M2", "M3", "M4", "M5", "MIM", "NW",
 "TM1", "TM2", "TV1", "TV2", "V1", "V2", "V3", "V4", "pSD"]
```

**`coverage.layers_in_stream_without_rules`** — layers the block *draws* that
the deck has **no rule of any kind** for:

```
["28/0", "30/25", "63/0", "99/50", "111/0", "128/0", "129/0", "189/0"]
```

i.e. `SalBlock` (28/0), `Metal3.text` (30/25), `TEXT` (63/0), the matched
arrays' dummy-column marker (99/50), `EXTBlock` (111/0), `PolyRes` (128/0),
`Vmim` (129/0) and `prBoundary` (189/0). Read plainly: **the clean verdict
says nothing about the nulling resistor's salicide-block, extension-block and
poly-resistor marker layers, nor about the Miller capacitor's `Vmim` cut**.
The text layers and the placement boundary are documentation layers and
legitimately carry no rules, and the dummy marker is a device-identification
layer.

What changed with the pin. At `klt 0.6.0` this list also held `nSD` (7/0),
`pSD` (14/0), `NWell` (31/0) and `MIM` (36/0): the 43-rule deck had no rule
for the two n-wells, the tap-implant bands or the capacitor plate, so its
clean verdict said nothing about them. The 62-rule deck carries `NW.*`
(fourteen rules), `pSD.*` (three) and `MIM.*` (two), and on this stream they
all ran — and one of them bites: the first regeneration under the new deck
failed `nwell.enclosing.nactiv.1` (NW.e, 0.24 µm) eight times, on the `mirror`
and `gain` guard rings, because `klt gen mos_array` through `v0.8.0` drew the
n-tap ring 0.15 µm inside `NWell`
([klayout-tools#4426](https://github.com/2AMLogic/klayout-tools/issues/4426),
fixed by klayout-tools#4427 and released in `v0.9.0`). That is the DRC verdict
diff this pin move produced: same verdict, 56 rules behind it instead of 37,
and a generator fix the new rule forced before the block could be clean
again. One well rule is still not run: `coverage.unchecked_rules` carries
`NW.b1` (1.80 µm between wells of different nets), which is net-aware and
beyond this engine — only the geometric `nwell.space.1` (0.62 µm) ran. The
stream's two wells, `NWell` (31/0) at (0.0, 22.0)–(12.8, 26.08) and
(21.0, 21.0)–(41.58, 28.85) µm, are 8.2 µm apart, clear of both numbers.

**`coverage.rules_skipped`** — 6 of the deck's 62 rules had no applicable
geometry in this stream (every one with `reason: "no_applicable_geometry"`):

```
["topmetal1.enclosing.topvia2.1", "topmetal2.enclosing.topvia2.1",
 "topmetal2.space.1", "topmetal2.width.1", "topvia2.space.1",
 "topvia2.width.1"]
```

These are the TopMetal2 level and the TopVia2 cut, which the block does not
draw — it routes on Metal1–Metal3 and reaches Metal5/TopMetal1 only for the
capacitor. They are skipped for the honest reason (no such geometry), not
because the deck lacks them.

### `klt gen mos_array` draws no source/drain implants

`mos_array`'s unit devices are drawn without any implant mask: the
generator draws `Activ`, `GatPoly`, `Cont`, `Metal1` and (for a pfet)
`NWell`, and no `nSD`/`pSD` over the source/drain diffusion itself. The
curated deck has no `nSD` rule, and its three `pSD.*` rules constrain only the
pSD shapes that are drawn (width, space, area). None requires an implant over a
device's source/drain, so `klt drc --deck sg13g2` is silent about the
omission, and both klt's and IHP's own device recognition derive
`sg13_lv_nmos`/`sg13_lv_pmos` from `Activ ∧ GatPoly ∧ ¬NWell` rather than
from the implant — so the stream extracts correctly. It is, however, not a
manufacturable mask set as `klt gen` emits it, and **no claim is made here
that it is**. This is a tool gap, filed generically upstream per this
repo's friction protocol:
[`2AMLogic/klayout-tools#2580`](https://github.com/2AMLogic/klayout-tools/issues/2580).

Since #57 the committed stream *does* carry both implant layers — but only
over the five guard rings (`generate.overlay_tap_implants`), where they are
the tap-derivation marks the deck's extraction needs, not over any device's
own source/drain. A related, distinct tool gap was filed for the rings
themselves: `mos_array`'s `add_guard_ring` ring is bare `Activ` on sg13g2,
so the deck's implant-derived tie recognition cannot see it until the
caller overlays the implant by hand — see the filing linked from #57's PR
description.

## The LVS verdict (`opamp_core/lvs_report.json`)

**`status: match`** — `error_count: 0`, `category_error_counts: {}`. Counts,
quoted from the report: nets 10 vs 10 (10 matched), devices 33 vs 33
(33 matched), pins 6 vs 0 (6 matched — the reference is a flat plain-element
netlist, so its side declares no pins; the layout's six port labels all
paired). `mismatch_count` is 2, both warning-severity
`device.geometry_not_compared`: klt `0.9.0` reports that KLayout compares a
capacitor's *primary* parameter only (`C`) and a resistor's only (`R`), so
the capacitor's `A`/`P` and the resistor's `A`/`L`/`P`/`W` did not take part
in the compare. `options.compare_parameters` is not set; the cards' `C` and
`R` are therefore what the compare saw, and the drawn geometry is
checked by DRC and by the byte-for-byte regeneration gate instead.

- **`body_verification.status: "verified"`** — every MOS body terminal in
  the layout resolved to a real drawn/derived net, i.e. the #57 baseline's
  `device.body_unverified` pair (19 NMOS bodies on the deck-synthesized
  `vsubs` global, 18 PMOS bodies on anonymous well nets) is gone. What
  closed it: `pSD` substrate-tie implants over the three NMOS arrays' guard
  rings (bodies now resolve to the `vss` rail each ring is strapped to) and
  `nSD` well-tie implants over the two PMOS arrays' rings inside their
  wells (bodies resolve to `vdd`). The two containment properties the
  derivation rests on (NMOS rings outside every `NWell`, PMOS rings inside
  their own) are asserted at generation time, not assumed.
- **`net_correspondence`** — 10 entries, one per net, no gaps: the six ports
  (`vdd`, `vss`, `inn`, `inp`, `out`, `ibias`, all `pin: true`) plus
  `tail`, `d1`, `d2` and `cc_rz` (internal, anonymous on the layout side —
  topology pairs them, which is all the compare requires).
- **The nulling resistor is recognised and paired** (since #430). The
  curated deck extracts the drawn body as class `rppd` and pairs it with
  the reference's `Rz d2 cc_rz vss 2000.6163 rppd L=7.47U W=1U`. That
  value composes the pinned deck's own terms, `260 Ω/sq × L/(W + 0.006 µm)`
  plus the end term `70 Ω·µm / W`, which is also the PDK symbol's expression
  (2000.6 Ω); `lvs_reference.py` mirrors the deck's formula the same way it
  mirrors the capacitor's, so the compare is the model agreeing with itself on
  both sides of one geometry.
- **`power_connectivity.status: "unchecked"`**, with the report's own
  reason: the reference is plain-element SPICE whose power pins already
  take part in the ordinary compare, so the gate-level-verilog-only power
  check does not apply. It is a "does not apply", not an unverified
  miswire.
- **What the reference is**: `opamp_core.lvs_reference.spice`
  (`lvs_reference.py` output) — the schematic's ten instances expanded to
  the 33 compared units. The schematic represents the interdigitated arrays
  with `m` and the folded fingers with `ng`. The extracted layout represents
  those units individually. The `options.combine_devices` setting
  cannot close that gap on this block (KLayout `combine_devices()` internal
  error on the matched-vs-dummy partial-match groups, klayout-tools #1185 —
  #57's measured finding 3). The expansion mirrors klt's own `nf` finger
  expansion (`netlist_normalize._expand_mos_fingers`); the Miller cap
  carries a real `C` derived from the PDK's own `cmim` model coefficients
  applied to the schematic's plate geometry (not the `0` placeholder the
  subckt-call converter emits — #57's finding 1). The expansion is sourced
  from `generate.py`'s tables, which `verify_against_netlist()` pins to
  `design/netlist/opamp_core.spice` — the schematic itself is read-only.
- **Provenance**: produced with `klt 0.9.0` / KLayout `0.30.14` under the
  curated `sg13g2` deck
  (`sha256:1c95db40…`, `released: true`); the report records
  `provenance.klayout_version_mismatch: true` (that `klt` build was tested
  against `klayout==0.30.12`) — same disclosure as the DRC report's row in
  the revisions table above. The report pins its layout input at
  `sha256:a1f1377a…` — the committed `opamp_core.gds` — and its reference at
  the committed `opamp_core.lvs_reference.spice` hash, which is what
  `klt lvs --check lvs_report.json` (run from `layout/opamp_core/`)
  re-hashes, and what `signoff/` pins for items 2, 3 and 4.
- **Shown to fail**: `python3 layout/opamp_core/lvs_reference.py
  --negative-control` perturbs one net in a scratch copy of the reference
  and asserts the compare flips to `mismatch` with real unmatched devices
  (at the pinned revision: `mismatch_count=6`, one `device.unmatched` entry)
  — an LVS whose reference cannot fail proves nothing.
- **What this is still not**: a foundry signoff claim. The compare runs
  klayout-tools' own curated deck and engine, not IHP's signoff LVS setup,
  and it extracts zero parasitics (item 7 remains unrun). "Match" here
  means exactly: drawn geometry and drawn connectivity are equivalent to
  the expanded reference of the committed schematic netlist, under the
  curated deck's recognition rules.

## The ERC supply verdict (`opamp_core/erc_report.json`)

**`erc_status: "clean"`, `erc_finding_count: 0`** — the structural
power-delivery read T1 item 11 asks for, computed over
`opamp_core/erc_supply_spec.json`. Gate on `erc_status`, **not** on the
envelope's `status` or on `klt erc`'s exit code: both answer the *antenna*
question, and `klt` ships an antenna-ratio limit table for sky130 only, so a
clean run on this PDK reports `status: "not_checked"` and exits 4 however
correct the design is. All 49 gate×metal-level antenna work items (7 gates ×
7 metal levels) are in `coverage.skipped` with reason `missing_antenna_pdk`,
and the 7 `gatpoly` items are `inapplicable` (`gate_reference_level`);
nothing was checked.

- **Two supplies declared, both resolving to one island.** `vdd` and `vss`,
  each `"kind": "supply"` with an explicit `islands: 1`, each reporting
  `matched_islands: 1`. No `erc.unconnected_net`, no `erc.supply_short`, no
  `erc.multiply_driven_net` against the four declared signal ports, no
  `erc.floating_gate` on any of the 7 gate nets. `erc.supply_short` itself is
  `inapplicable` here (`substrate_continuity_not_modelled`).
- **Both well/substrate ties computed, neither skipped.**
  `erc_coverage.checked` carries `erc.missing_tie:["nwell_tie_vdd"]` and
  `erc.missing_tie:["psub_tie_vss"]`; `erc_coverage.skipped` is empty.
  `ties_disclosure` is `null` — the ties are declared and answered, not
  disclosed away (the spec's `_comment` block states that decision and why
  klayout-tools#2169 no longer forces the disclosure route here).
- **The n-well tie is derived, the substrate tie is asserted.** SG13G2 draws
  no dedicated tap mask — the curated deck's `EXTRACTION_DECK.tap` is `None`
  and it derives ties from the opposite-doping implant — so both ties use
  `Activ` narrowed by an implant: `nSD` inside `NWell` for `vdd`, `pSD` for
  `vss`. The narrowing is measured, not assumed (inside the two wells, 88.55
  µm² of drawn `Activ` narrows to 34.97 µm² of tap), so neither tie is the
  degenerate form klayout-tools#2199 records as skipped work. But SG13G2
  draws **no p-substrate layer at all**, so `psub_tie_vss` has to assert its
  region (`well_layer: null` + `well_boxes`, klayout-tools#2255) as the three
  NMOS guard-ring extents, one box each. The report says so itself:
  `erc_coverage.checked_by_well_assertion` names that tie, and klt `0.9.0`
  quantifies it in `well_assertion_coverage` — of 157.45 µm² of drawn tap,
  88.55 µm² (56 %) lies outside the asserted boxes (the in-well `Activ`
  above, which no box reaches). The boxes themselves cover 158.52 µm² of the
  block's 2788.8 µm² extent: `extent_uncovered_fraction` is 0.9433, so the
  assertion leaves 94 % of the top-cell extent out. That is weaker provenance
  than the drawn `NWell` the `vdd` tie grades against.
- **What a clean `erc.unconnected_net` here does not prove.** The rule counts
  islands *carrying the declared label* (klayout-tools#2497), and
  `Router.pin` draws exactly one label per port — so a severed, unlabelled
  rail fragment is invisible to it by construction, not by luck.
  `nets[].matched_islands` in the report is that bound made explicit. The
  independent evidence against a severed rail is the LVS compare above (10/10
  nets) and `generate.py`'s own connectivity self-check, which re-extracts
  the drawn metal. The `nets[].roles` remainder measurement
  (klayout-tools#2510) is deliberately not declared: Metal1–Metal3 carry the
  signal nets too, so neither supply owns a role outright and claiming one
  would be false.
- **What is deliberately not a conductor.** `Activ` (1/0) is absent from the
  spec's `stackup`. `klt erc` does no device recognition, so declaring the
  diffusion would make every MOSFET's source, channel and drain one
  conductor and report a false `erc.supply_short` between the rails on a
  correct layout. `Activ` appears only as `stackup[0].active_layer` (the
  `poly ∩ diff` gate-area denominator) and as the `ties[]` tap layer, which
  since klayout-tools#2169 is evaluated in a second extraction that cannot
  reach the primary graph. Consequence worth stating: supply continuity here
  is proven **in metal only** — the guard rings are not allowed to stand in
  for a missing strap.
- **`erc_coverage.layers_in_stream_without_declaration` is `["63/0"]`** under
  `--deck sg13g2`: the one drawn layer the deck treats as conducting and the
  spec does not declare is `TEXT.drawing`, a documentation layer. Every
  routing layer the stream draws is declared. (Under `klt 0.6.0` this list
  was empty; klt `0.9.0` no longer filters the text layer out.)
- **The Miller capacitor is correctly an open.** The MIM top plate (36/0) and
  its `Vmim` cut (129/0) are declared nowhere, and `--deck sg13g2`'s
  device-marker auto-detection lists both in `provenance.devices` with
  `"on": null` — so `out` and `d2` cannot bridge through the cap in this DC
  connectivity model. `Metal5` stays a full conductor role on purpose: a MiM
  *bottom* plate is ordinary metal carrying the same net's real routing.

### The ERC supply check has been shown to fail

A clean verdict from a check that cannot fail is worth nothing, and a supply
spec is unusually easy to write so that it passes for the wrong reason. Three
perturbations of the committed spec were run against the committed GDS, first
at `klt 0.6.0+g5265f1a27e8f` and again at the pinned `0.9.0` when this
revision was regenerated. None is committed — reproduce them by editing a
scratch copy of `erc_supply_spec.json` and re-running `klt erc` against it:

| Perturbation | `klt 0.6.0+g5265f1a27e8f` | `klt 0.9.0` (pinned) |
|---|---|---|
| Point `nwell_tie_vdd.tap_requires` at `ThickGateOx` 44/0, a layer this stream never draws | `erc_status: "violations"`, 2 × `erc.missing_tie` — *"well/tub region has no 'nwell_tie_vdd' tap contact drawn inside it"*, one per well | the same: `"violations"`, 2 × `erc.missing_tie`, one per well |
| Drop `tap_requires` from both ties, leaving the bare `Activ` tap the docs warn against | `erc_status: "clean_partial"`, **0 findings**, both ties in `erc_coverage.skipped` with reason `degenerate_tap_declaration` — and `klt signoff` renders item 11 `unmet` / `supply_spec_incomplete` off exactly that, *not* `met` off the zero findings | the same: `"clean_partial"`, 0 findings, both ties skipped `degenerate_tap_declaration` |
| Delete the `via2` role (the Metal2↔Metal3 cut) — severs every rail at its own track | `erc_status: "violations"`, 5 × `erc.missing_tie` (every well and every asserted substrate box loses its path to the rail) | **`erc_status: "clean"`, 0 findings** — every declared net still `matched_islands: 1`, both ties still checked |

The second row is the one worth reading twice: an unfalsifiable tie
declaration produces a *finding-free* report, and the only thing standing
between that and a green item-11 row is the register's refusal to read
skipped work as a clean answer.

The third row changed with the pin, and it is a loss of demonstrated
sensitivity, not a design change. At `0.6.0` the severed rails surfaced
through the taps; at `0.9.0` the same perturbation is invisible to the ERC
supply check on this stream: neither `erc.unconnected_net` nor
`erc.missing_tie` fires. `erc.unconnected_net` was always blind to it (the
orphaned pieces carry no label — the single-label bound above); what the new
run shows is that the tie path no longer depends on the spec's `via2` role
either. Whether klt `0.9.0` takes the via stack from the deck rather than
the spec, so that deleting the role is a no-op, or whether the tie check lost
a path it had, is not determined here. Until it is, the tie-declaration rows
are the only perturbations this check has been shown to catch, and the
connectivity self-check and the LVS compare — not ERC — are what stand
behind rail continuity on this block.

---

## Curated deck vs. IHP's foundry deck — not a hypothetical gap

**This section applies to every DRC verdict in this repository**, the block's.

`klt drc --deck sg13g2` runs **klayout-tools' own curated starter deck**: 62
rules at deck content hash `sha256:1c95db40…` (43 through `klt 0.6.0`). **It
is not IHP's foundry signoff deck**, and no result in this repository is a
signoff-DRC result. IHP's signoff deck under
`$PDK_ROOT/ihp-sg13g2/libs.tech/klayout/tech/drc/rule_decks/` emits **111
distinct rule ids**, plus its templated `M2..M5` / `V2..V4` families. Whole
families the curated deck still does not carry include most of `NW.*` (it
carries `NW.a`–`NW.f` and their variants, not the net-aware `NW.b1`), `TGO.*`
(thick-gate-oxide), `Cnt.e`/`Cnt.g1`/`Cnt.g2`,
`Gat.a1`/`Gat.a2`/`Gat.g`, `M1.e`/`M1.f`/`M1.g`/`M1.i` (wide-line spacing
and 45° bends), and the antenna, density, latch-up, seal-ring and pad tables.
The deck's own `coverage.unmodeled_rules` lists the `LU.*` and `Pad.*` rules
it knows about and does not model.

**A curated-deck-clean verdict from this repo is therefore not, and must never
be reported as, signoff-clean.** That holds for `opamp_core/drc_report.json`
as for any other verdict here: 56 rules checked out of a 62-rule
starter deck is not 111 rules plus the antenna, density, latch-up, seal-ring
and pad tables.

> `klt gen cap_array --pdk ihp-sg13g2` draws `Metal5` enclosing the `MIM`
> plate by **0.50 µm**. IHP's own **`MIM.c`** requires **0.60 µm**
> (`rule_decks/beol/6_11_mim.drc`, "Rule MIM.c: Min. Metal5 enclosure of MIM
> is 0.60 um"; `drc_rules/Mim_c = 0.6` in
> `rule_decks/sg13g2_tech_default.json`). Through `klt 0.6.0` the curated
> deck carried no MIM rule and reported the shortfall as clean; since deck
> hash `1c95db40…` it checks the rule as `metal5.enclosing.mim.1`, so an
> unpatched generator stream now fails and the patched block passes it.

Rather than rely on the generator, the block widens the bottom plate itself —
`devices.patch_mim_bottom_plate()`,
against `devices.MIM_METAL5_ENCLOSURE_UM`. The patch is reported in each
generator's stdout and is a no-op (returning `None`) if a future `klt` fixes
the generator, so it cannot silently double-draw. It lives in `devices.py`,
not in either `generate.py`, precisely so that this foundry rule has exactly
one implementation: two copies would drift, and only one of the two committed
streams would clear MIM.c. **This one rule is the exception, not a general
audit**: the other uncarried rule ids have not been checked by hand, and
nothing here claims they pass.

Filed upstream per this repo's friction protocol as a generic tool gap:
[`2AMLogic/klayout-tools#2576`](https://github.com/2AMLogic/klayout-tools/issues/2576)
(generator draws below the PDK's own plate-enclosure minimum; curated deck
had no rule that could catch it). The stale `klt gen --help` family claim
quoted above is filed separately as
[`2AMLogic/klayout-tools#2577`](https://github.com/2AMLogic/klayout-tools/issues/2577).

### The DRC flow has been shown to fail

`python3 layout/opamp_core/generate.py --drc-negative-control` draws three deliberately
illegal shapes with `klt draw` (which has no PDK awareness — its own help text
says "it will happily emit rule-violating geometry") and asserts the verdict.
Result on the revisions above:

```
negative control: status=violations violations=3 rule_counts={'activ.width.1': 1, 'metal1.space.1': 1, 'metal1.width.1': 1}
OK: the DRC flow flags violations, and attributes them correctly
```

A 0.10 µm Metal1 line (`metal1.width.1` = 0.16), a 0.10 µm Metal1 gap
(`metal1.space.1` = 0.18) and a 0.10 µm Activ (`activ.width.1` = 0.15) each
come back flagged and correctly attributed, so the clean verdict on the block
is a real pass and not a silently inert check. Nothing from the
negative control is committed — it runs entirely in a temp directory, so the
byte-for-byte regeneration criterion is untouched.

### The DRC flow's negative control covers the block too

`--drc-negative-control` and `--negative-control` are different experiments
and both are needed: the former proves the *DRC deck* is not inert (it
flags illegal geometry), the latter proves the *connectivity check* is not
inert (it flags a missing wire that DRC calls clean). Neither substitutes for
the other, and neither commits anything.

---

## Determinism

The committed stream reproduces **byte-for-byte** on a clean checkout at the
same `klt` revision. `--check` automates the comparison: it
regenerates into a temp directory and fails on any difference in the GDS
bytes or in the DRC report's `status` / `violation_count` / `coverage`.

| Stream | sha256 (= its report's `provenance.input.content_hash`) |
|---|---|
| `opamp_core/opamp_core.gds` | `a1f1377adf7ecf40d0d92ce41572e4823f96dcb973975f832a8536120d316e23` |

Three things make that hold:

1. `Builder.write` sets `SaveLayoutOptions.gds2_write_timestamps = False`.
   Without it KLayout stamps wall-clock time into every `BGNLIB`/`BGNSTR`
   record and no two runs agree.
2. `klt gen`'s intermediate streams are written to a temp directory and each
   one's top cell is **flattened on import**, so neither their own timestamps
   nor their generator-internal cell names reach the committed stream. The
   result is not a fully flat stream: it has exactly two levels — the assembly
   top plus one cell per placed device, named by this repo
   (`tail_pair`, `input_pair`, `mirror`, `out_tail`, `gain`, `miller_cap`,
   `nulling_res`) —
   and no `$1`-suffixed names leak in from the generators.
3. Every coordinate is a pure function of the constants in
   `opamp_core/floorplan.py` and `opamp_core/generate.py` and
   `sg13g2_layers.py`. `params` are serialised with `sort_keys=True`, and the
   committed DRC report's `file` field is rewritten to the repo-relative GDS
   path so no host's absolute paths are embedded.

**What would legitimately change the bytes**: a different `klt` revision
(device geometry comes from its generators), or a curated-deck revision that
moves a rule minimum this code sizes against — the latter fails loudly first,
because `verify_deck_minima()` runs before anything is drawn and raises on any
drift from the 62 transcribed values (61 in `DECK_MIN_UM`, one area minimum
   in `DECK_MIN_AREA_UM2`), naming both content hashes. A *change
to the netlist* would also change the bytes, and would fail loudly first for
the same reason: `verify_against_netlist()` runs before anything is drawn.

**If the bytes change, the signoff register must be refreshed in the same
change.** `signoff/block-manifest.json` pins the GDS's sha256 for items 2 and
3, `signoff/pinned-inputs.json` names the file it is the hash of, and
`signoff/check_signoff.py` re-hashes it offline — so a regenerated layout
fails CI until the DRC report, both pins and a new graded record under
`signoff/reports/` are refreshed together. That is the intended behaviour,
not an obstacle.

### What CI actually enforces, and what it does not

**The paragraphs above are all verified, and since #201 the regeneration
itself is machine-checked.** `.github/workflows/signoff.yml` runs the
following gates over the committed stream on **every push, PR and
merge-group (merge queue) run** — the
positive checks and, since #384, the negative controls that prove each of
them can still fail:

In the `signoff` job (its own klt pin, no PDK):

- **Offline re-hash** (`signoff/check_signoff.py`):
  fails if a committed byte moves without the DRC report and the signoff
  pins moving with it — that closes "someone hand-edited the stream".
- **LVS-reference freshness** (`lvs_reference.py --check`, plus its unit
  tests): re-derives the committed reference netlist from the schematic
  netlist and the layout device tables, and diffs against the committed
  text.
- **LVS compare negative control** (`lvs_reference.py --negative-control`,
  added by #384): perturbs one net of a scratch copy of the committed
  reference, re-runs `klt lvs` against the real layout, and asserts the
  verdict flips to `mismatch` naming real unmatched devices — a compare
  that cannot fail proves nothing.

In the `layout-regen` job (the `klt-pin.txt` pin plus the pinned PDK,
deliberately independent of the `signoff` job's pin):

- **Regeneration gate** (`layout-regen` job, added by #201): provisions the
  pinned PDK (the same `sim/pdk.json` release the netlist-regen job fetches,
  via the shared `.github/actions/setup-sg13g2-pdk` composite action) and
  runs `python3 layout/opamp_core/generate.py --check`, installing exactly
  the revisions this table records — `klt` at
  [`klt-pin.txt`](klt-pin.txt)'s tag commit in its own venv, and
  `klayout==0.30.10` in the job interpreter builder.py runs under, the same
  two-environment split the committed bytes were produced with (the job
  logs both KLayout versions and the PDK release). It fails closed: a
  provisioning failure, a missing `klt`, a byte drift or a DRC-report drift
  all fail the job. It regenerates into a temp directory and never writes
  `layout/opamp_core/`.
- **Per-device DRC** (`generate.py --devices`, added by #384): DRCs each of
  the generated device streams individually, before assembly — a violation
  one device triggers but the assembled block absorbs (invisible to the
  block-level `--check` above) fails here, attributed to its stream.
- **Connectivity negative control** (`generate.py --negative-control`,
  added by #384): deletes one wire from a scratch copy of the block and
  asserts the connectivity self-check reports the break and names the net
  — while `klt drc` still reports `clean` on the broken stream, which is
  exactly why the self-check exists.
- **DRC-deck negative control** (`generate.py --drc-negative-control`,
  added by #384): draws three deliberately illegal shapes and asserts the
  curated deck flags exactly the expected rule counts
  (`activ.width.1`, `metal1.space.1`, `metal1.width.1`) — proof the deck
  can fail a bad stream and say which rule it failed on.

None of these steps carries a `continue-on-error`, an `if:` guard or a
path filter: an errored or skipped control fails its job, it is never
allowed to look like a pass — a check that cannot run must not look like a
check that passed.

**These gates are per-PR, not scheduled — by measurement, not assumption**
(decided by #384, 2026-11-15). On the Actions runners the `--check` step
itself costs ~2 s and the whole `layout-regen` job 54–61 s (≈31 s PDK fetch
+ ≈17 s toolchain install + the check), while the `signoff` job — the
workflow's actual long pole, running in parallel — takes 396–475 s. The
control steps add single-digit seconds each (measured locally on a
comparable klt: ≈1.9 s for `--drc-negative-control`, ≈0.7 s for
`lvs_reference.py --negative-control`; `--devices` and
`generate.py --negative-control` repeat the ~2 s `--check` shape: one
`build()` plus small-stream DRC runs), so the workflow's per-PR wall-clock
does not move. A nightly schedule would add a trigger and a
failure-reporting path this repo does not have, and a red daily run nobody
reads is worse than none.

The regeneration gate is the coordinate-perturbation-negative-control kind of
check: with one floorplan coordinate moved (`miller_cap` x 46.0 → 46.2 µm in
a scratch copy), `--check` exits 1 with "FAIL: regenerated GDS differs from
committed" while `klt drc` still reports `clean` on the broken stream — the
byte gate catches what the DRC verdict cannot (demonstrated on the pinned
toolchain, #201's PR description).

Item 2 of the T1 checklist accepts either "reproducibly generated" **or**
"documented provenance" (`signoff/README.md` → "What the manifest cites").
This repo's manifest cites `opamp_core/` for item 2. It rests on the
**documented-provenance** alternative — the revision table above, plus
`verify_deck_minima()` and `verify_against_netlist()` failing loudly on
drift — and, since #201, the "reproducibly generated" half is *additionally*
CI-enforced rather than only human-verified: the same pinned toolchain that
produced the committed bytes re-derives them on every push, PR and
merge-group (merge queue) run.

The `assert_common_centroid()` assumption — that `klt gen mos_array`'s unit
ordering (`U2 U0 U1 U3`) is what makes the `B A A B` interdigitation
described in
["Matching"](#matching-what-was-chosen-for-xm1xm2-and-xm3xm4-and-what-it-costs)
above actually common-centroid — is machine-checked independent of who runs
it: it is asserted at every regeneration and every `--check` run, so a
future `klt` that renumbered the units fails the very next run, including
the CI one.

The deferral recorded in [#50](https://github.com/2AMLogic/sg13g2-opamp/issues/50)
— "standing up a second CI job that installs `klt` **and** the pinned
IHP-Open-PDK release was considered and deferred" — was reversed by #201:
issue #190 had already added the PDK provisioning for the netlist-regen job,
which removed the deferred job's main cost, and the shared composite action
keeps the duplication at zero.

## Area measurement (proposed, TBD-12)

`opamp_core/measure_area.py` measures the **hierarchical geometry bounding
box** of the cell named `opamp_core` (explicitly by name, never the first top
cell) and writes `opamp_core/area_measurement.json`. Definition id
`opamp-core-hier-bbox-v1`; the decision record is
[`spec/decision-records/0007-area-definition.md`](../spec/decision-records/0007-area-definition.md),
status **proposed — not ratified**. This does not resolve TBD-12, set an area
target, or change the Area row or `spec/integrator.json`.

Inclusion rules: recursive through instances including rotation, reflection
and arrays; every layer/datatype with geometry (boxes, polygons, paths,
boundary layers); **text labels are excluded**; only geometry under the named
cell counts (sibling top cells and unreferenced cells do not). The box is in
integer database units; area is integer width x integer height, converted to
µm² (x dbu²) and mm² (/ 1 000 000) by exact decimal arithmetic, unrounded. The
JSON has no timestamps or absolute paths, so repeat runs are byte-identical.
It fails clearly on a missing cell, empty geometry, an unreadable file or a
nonpositive dbu. A geometry bounding box is not a legal placement boundary, a
pad-ring footprint, a keepout budget or an area target. Active/device and
placed-cell area are deferred (separate definitions needed).

```sh
# From the repo root. Needs only the `klayout` python module (no PDK/klt/sim).
python3 layout/opamp_core/measure_area.py            # print the measurement
python3 layout/opamp_core/measure_area.py --write    # rewrite area_measurement.json
python3 layout/opamp_core/measure_area.py --check    # re-derive + compare; never writes
python3 -m unittest discover -s layout/opamp_core -p 'test_measure_area.py' -v
```

`--check` fails on GDS-hash, definition or value drift. If the GDS bytes change
legitimately, regenerate the record (`--write`) in the same change as the
signoff pins.
