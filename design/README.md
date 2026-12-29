# design/

Schematics (xschem) and netlists for the DR-0001 two-stage Miller-compensated
op-amp core (issue #9).

```
design/
  xschemrc            repo xschem config: resolves the SG13G2 PDK, adds
                       this repo's own symbol/testbench directories to the
                       library path (ported from sg13g2-bandgap's
                       design/xschemrc, same PDK, same fleet convention)
  opamp_sizing.md      gm/ID sizing pass -- W/L/Id for every device, citing
                       sim/gm-id-characterization/records/*.csv directly
  opamp_core.sch       the op-amp core schematic
  opamp_core.sym       hierarchical-instantiation symbol for the above
  netlist/             xschem-generated .spice netlists (committed --
                       reviewable in git, same convention sg13g2-bandgap
                       uses)
```

## What's here (issue #9)

- **`opamp_sizing.md`** — the gm/ID sizing pass: `W`/`L`/`Id`/mirror ratios
  for every device of the DR-0001 topology (NMOS input pair, PMOS mirror
  load, NMOS tail, PMOS output gain device, NMOS output current sink,
  Miller `Cc`), each choice citing a literal row of
  `sim/gm-id-characterization/records/20260909-063633-b402592.csv`, plus
  first-order expected `Av0`/GBW/SR/`Iq`. Read this first — the schematic
  below implements exactly what it derives.
- **`opamp_core.sch`** — the schematic itself: `sg13_lv_nmos`/`sg13_lv_pmos`
  input pair, mirror, tail, output stage, a `cap_cmim` Miller cap and, since
  #430, an `rppd` nulling resistor `Rz` in series with it on the `d2` side
  (CMOS plus PDK passives only, per `CLAUDE.md`; see `opamp_sizing.md`'s
  "Rz" section). Pins: `vdd`, `vss`, `inn`,
  `inp`, `out`, `ibias`. Full topology and polarity rationale is in the
  schematic's own header comment. **Every MOS card is written as the layout
  draws it** ([DR 0008](../spec/decision-records/0008-drawn-fingering-device-representation.md)):
  the three matched pairs as `w=<unit> ng=1 m=2` (M1/M2 `w=1.6u`, M3/M4
  `w=0.52u`, M5/Mbias `w=1.1u`), the two wide devices folded (M7
  `w=11.9u ng=7 m=1`, M6 `w=33u ng=12 m=1`). No total width differs from
  `opamp_sizing.md`'s; what changed is the device the model sees -- see
  "Drawn device representation" below.
- **`opamp_core.sym`** — hierarchical-instantiation symbol, pin order
  matching the schematic's own `iopin` list exactly.
- **`netlist/opamp_core.spice`** — the netlist this schematic regenerates
  to (see "Running xschem / regenerating the netlist" below). This is a
  **flat** netlist (xschem emits its top-level `.subckt`/`.ends` lines as
  full-line SPICE comments, `**.subckt ...`, when the schematic is
  netlisted directly rather than instantiated as a symbol elsewhere) — so
  `sim/open-loop-ac/`'s testbench `.include`s it directly rather than
  instantiating an `X...` line.

## Running xschem / regenerating the netlist

```bash
export PDK_ROOT=/path/to/ihp-open-pdk   # parent dir containing ihp-sg13g2/
export PDK=ihp-sg13g2
cd design && xschem --rcfile ./xschemrc opamp_core.sch   # interactive
```

To regenerate the committed netlist headlessly (no X server needed) — the
**one documented command** this issue's acceptance criteria names:

```bash
export PDK_ROOT=/path/to/ihp-open-pdk
export PDK=ihp-sg13g2
cd design
xschem -n -x -q -r --rcfile ./xschemrc -o ./netlist ./opamp_core.sch
```

Same fleet convention `sg13g2-bandgap/design/README.md` and
`sim/smoke_test/run_smoke_test.sh` use (`xschem -n -x -q -r`: netlist,
headless X, quiet, regenerate-existing). The netlist lands in
`design/netlist/opamp_core.spice` and is committed (reviewable in git).

On a dispatch host, netlist through `klt netlist`, never a raw `xschem` (it
forces the headless flags and kills a hung run). The committed netlist was
last written with

```bash
klt netlist design/opamp_core.sch -o design/netlist/opamp_core.spice \
    --rcfile design/xschemrc --relative-paths --no-provenance-header
klt netlist design/opamp_core.sch -o design/netlist/opamp_core.spice \
    --rcfile design/xschemrc --relative-paths --no-provenance-header --check
```

`--relative-paths` makes the `** sch_path:` comment relative to the git
toplevel and `--no-provenance-header` keeps the file byte-identical to
xschem's own export, so the same bytes regenerate from any checkout and
`--check` compares them without `--ignore-comments`.

## Drawn device representation (DR 0008)

The first post-layout run compared a lumped schematic against a drawn
layout and could not attribute its deltas. The
[`sim/fingering-probe/`](../sim/fingering-probe/) batch run settled it: the
lumped `ng=1 m=1` cards draw about 25 % more `Iq` than the drawn circuit
(mos_tt / 27 C / 1.20 V: 109.7 uA against 81.5 uA) because the bias mirrors
are set by fingers of different unit widths, and `sg13_lv_*` treats the
`ng`/`m` form exactly as it treats the separate drawn instances (within
0.4 % on every probed row, 0.00 % on `Av0` and `Iq`). The schematic therefore
carries the drawn fingering. Two things follow, and neither is a spec change:

- `layout/opamp_core/generate.py` `verify_against_netlist()` holds every
  card's `w`/`ng`/`m` to the layout's own device tables
  (`drawn_form`), and `layout/opamp_core/lvs_reference.py` expands each card
  into `m * ng` fingers of width `w / ng` -- the same 38-device reference and
  the same LVS match as before.
- The drawn circuit sits at a different operating point from the one the
  first-order currents in `opamp_sizing.md` describe. The sizing derivation
  is unchanged (no device was resized); the measured behaviour on the drawn
  netlist is `signoff/characterization`'s to report, from its own evidence.

**A resolvable SG13G2 PDK install is required** (`PDK_ROOT`/`PDK` pointing
at an `ihp-sg13g2/` open_pdks-shaped directory — see `CLAUDE.md`;
klayout-tools' own `scripts/fetch-ihp-sg13g2.sh` fetches a pinned
IHP-Open-PDK release into that shape). This repo does not vendor the PDK
itself.

## What has been verified in this environment (issue #9)

- **Netlisting**: `opamp_core.sch` was netlisted headlessly with a real,
  fetched SG13G2 PDK install (`xschem -n -x -q -r`, command above) with
  zero errors, and the resulting `design/netlist/opamp_core.spice`
  (committed) was checked device-by-device against the schematic's own
  header pin mapping — e.g. `XM1 d1 inn tail vss sg13_lv_nmos ...`, `XM3
  d1 d1 vdd vdd sg13_lv_pmos ...` (diode-connected), confirming the
  schematic is syntactically valid and wired exactly as documented, using
  only `sg13_lv_nmos`/`sg13_lv_pmos`/`cap_cmim` devices and the stated
  ports. #430 added the fourth device flavour, `XRz` (`rppd`, nodes
  `cc_rz d2 vss`), between `Cc`'s top plate and `d2`; `cc_rz` is the only
  net added since, and the port list is unchanged.
- **Full-circuit simulation**: unlike `sg13g2-bandgap`'s original issue #9
  (whose HBT-only op-point check could not exercise the PSP103 MOS models
  because no OSDI build existed in that environment), **this** repo's
  sandbox has a working OSDI build (`sim/tools/build-osdi.sh --check`
  passes) and a working `ngspice`/`xschem` install, so `opamp_core.spice`
  was actually simulated, not just netlisted — see
  `sim/open-loop-ac/README.md` for the full open-loop AC PVT-grid bench
  and its results.

## Schematic-to-netlist regeneration check (issue #190)

`check_netlist_regen.py` proves the committed `netlist/opamp_core.spice` is
still what `opamp_core.sch` netlists to (the static signoff inventory check
deliberately does not). It runs the headless command above into a **temporary
directory** (check mode never touches the committed netlist), then compares
statements: blank lines and full-line `*` comments (including the
host-specific `** sch_path:` line) are ignored, everything else — devices,
connections, models, parameters, order — must match exactly. This is the same
normalization `signoff/characterization/generate.py` uses.

```bash
export PDK_ROOT=/path/to/ihp-open-pdk PDK=ihp-sg13g2   # pinned by sim/pdk.json
python3 design/check_netlist_regen.py        # 0 match, 1 circuit diff, 2 tool failure
bash sim/tools/run-offline-tests.sh design   # offline logic tests, all design/ test_*.py
```

xschem exiting non-zero, reporting errors/missing symbols on stderr, an
unresolvable PDK, or producing no output all fail explicitly (exit 2). The
tool prints the xschem version and PDK version it used; CI (`netlist-regen`
job in `.github/workflows/signoff.yml`) builds xschem from the fleet-pinned
source tag via `.github/scripts/install-xschem` and fetches the
`release_tag` from `sim/pdk.json`. Last verified locally with
`XSCHEM V3.4.4` and ihp-sg13g2 `0.3.0`.

**Intentional refresh** after a deliberate schematic change: run
`python3 design/check_netlist_regen.py --update` (the only mode that writes
`netlist/opamp_core.spice`), review the git diff, then re-run
`python3 layout/opamp_core/lvs_reference.py --check` and follow
`signoff/README.md` for any downstream refresh. Existing `sim/` records and
signoff reports are append-only and are not edited.
