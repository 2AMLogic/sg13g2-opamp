#!/usr/bin/env python3
"""ICMR replica-geometry guard: the replica cards a runner simulates, against the DUT (issue #691).

    replica_geometry.py check --dut <DUT netlist> (--replica <deck> | --request <request.json>) [--servo-current]
    replica_geometry.py pair-cc-current --dut <DUT netlist>

The input-CMR bench infers its lower bound from a replica of the tail device
(M5) and its upper bound from a replica of the input pair (M1/M2);
sim/input-cmr/README.md "The saturation-edge probes" says why the bounds are
read off replicas rather than assumed. Both ways to run the bench carry those
replicas as literal cards beside the DUT it simulates:

    sim/input-cmr/run_cmr_sweep.sh   testbench/tb_cmr_mech.spice.tmpl   rendered per probe run
    sim/input-cmr/klt/run.sh         klt/tb_cmr.body.spice              the request's netlist

so a DUT that is redrawn (#237: unit width with ng and m) or resized (#332)
leaves them stale, and a stale replica measures another device's saturation
edge -- silently, because every per-point check compares the DUT with the
replica, not either with the schematic. `check` reads the cards the runner
will actually simulate and compares each with the DUT card it stands in for:

    XMpairr    XM1, XM2     one replica serves both input devices
    XM5r       XM5
    XMbiasr    XMbias

on model, w, l, ng and m. Values are compared as SPICE numbers (3.2u, 3.20u
and 3.2e-6 agree; a bare 3.2 is not 3.2u), and a card that omits ng or m gets
the simulator's default of 1. With --servo-current the deck's `Bsv` card is
held to the pair geometry too: the klt deck drives the pair replica's gate
until it carries the gm/ID constant-current criterion, 100 nA * W/L
(sim/gm-id-characterization), through all m parallel units of width w, and
writes that current as a literal.

Exit status of `check`: 0 every card matches; 1 at least one parameter
differs -- one stderr line per DUT device and parameter, with both values and
the replica card's file:line, so the bench owner knows which card to update;
2 a file or card could not be read, so nothing was checked. With --request
the deck must also include the intended DUT exactly once, resolved relative
to that deck. With --copy-from REPO the runner reads the request, its named
deck and the DUT into a private working directory at their repository-relative
paths and checks those copies. With --sweep-template the local sweep must
include its @@DUT_NETLIST@@ snapshot placeholder exactly once. The DUT
terminals must match the connections assumed by the local voltage probes.

`pair-cc-current` prints that criterion at the DUT's XM1, which is the local
runner's own threshold: neither runner keeps a second hand-written copy of the
pair's dimensions.

Offline and stdlib-only: no simulator, PDK or klt.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence, Tuple

SELF = os.path.basename(__file__)

# replica instance -> the DUT instances whose drawn geometry it carries
REPLICAS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("XMpairr", ("XM1", "XM2")),
    ("XM5r", ("XM5",)),
    ("XMbiasr", ("XMbias",)),
)
# Drain, gate, source and bulk nodes assumed by the local sweep's probes.
LOCAL_DUT_TERMINALS = {
    "XM1": "d1 inn tail vss",
    "XM2": "d2 inp tail vss",
    "XM5": "tail ibias vss vss",
    "XMbias": "ibias ibias vss vss",
}
PARAMS = ("w", "l", "ng", "m")
# What the simulator assumes for a card that omits them: the model's own
# sg13_lv_nmos defaults. Its defaults for w and l are placeholder values
# (0.35u, 0.34u), never the DUT's, so a card without either is a difference.
DEFAULTS = {"ng": 1.0, "m": 1.0}
# Two values are one dimension below this relative difference. Every
# formatting difference is exact and no redraw or resize is this small.
REL_TOL = 1e-9

# The gm/ID constant-current Vth criterion (sim/gm-id-characterization):
# Id = 100 nA * W/L through the whole replica, so m parallel units of width
# w carry m times one unit's current. ng does not enter: the model takes an
# instance's w as the total over its ng fingers (nf='ng').
CC_CURRENT_A = 100e-9
PAIR = "XM1"
SERVO = "Bsv"
_SERVO_EXPR = re.compile(r"\(\s*(\S+?)\s*-\s*i\s*\(\s*Vsn\s*\)", re.IGNORECASE)

_SI = {"t": 1e12, "g": 1e9, "k": 1e3, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
_NUMBER = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)([A-Za-z]*)$")


class GeometryError(Exception):
    """A file or card that could not be read, so could not be checked."""


class Card:
    """One instance card: its name, terminals and model as written, its parameters
    (lower-cased key -> value as written), the card's text and its
    file:line."""

    def __init__(self, line: str, where: str):
        # SPICE accepts whitespace on either side of an assignment's '='.
        tokens = re.sub(r"\s*=\s*", "=", line).split()
        self.name = tokens[0]
        self.text = line
        self.params: Dict[str, str] = {}
        positional: List[str] = []
        for token in tokens[1:]:
            if "=" in token:
                key, value = token.split("=", 1)
                self.params[key.lower()] = value
            elif not self.params:
                positional.append(token)
        if positional and positional[-1].lower() == "params:":
            positional.pop()
        self.terminals = " ".join(positional[:-1])
        self.model = positional[-1] if positional else ""
        self.where = where


def _mantissa_scale(text: str) -> Tuple[float, float]:
    """A SPICE number as (mantissa, scale): an optional scale letter, which
    the simulator lets carry unit letters after it (`1u`, `3.2e-6`,
    `10kOhm`)."""
    m = _NUMBER.match(text)
    if not m:
        raise ValueError(text)
    suffix = m.group(2).lower()
    if suffix.startswith("mil"):
        scale = 25.4e-6
    elif suffix.startswith("meg"):
        scale = 1e6
    elif suffix[:1] in _SI:
        scale = _SI[suffix[:1]]
    elif not suffix:
        scale = 1.0
    else:
        raise ValueError(text)
    return float(m.group(1)), scale


def _number(text: str) -> float:
    mantissa, scale = _mantissa_scale(text)
    return mantissa * scale


# ngspice supports ';' and '//' inline comments, and '$' at a token
# boundary. Preserve quoted text, including paths in .include directives.
_INLINE_COMMENT = re.compile(r"""("[^"]*"|'[^']*')|(?:;|//|(?<!\S)\$).*""")
_INCLUDE = re.compile(r"""\.(?:include|inc)\s+(?:"([^"]+)"|'([^']+)'|([^\s"']+))""",
                      re.IGNORECASE)


def _logical_lines(path: str) -> Iterator[Tuple[int, str]]:
    """Join SPICE continuation lines, retaining the first physical line number."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except (OSError, UnicodeError) as e:
        raise GeometryError(f"{path}: cannot read ({e})") from None
    current = ""
    first = 0
    for n, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        line = _INLINE_COMMENT.sub(lambda m: m.group(1) or "", line).strip()
        if not line:
            continue
        if line.startswith("+"):
            if not current:
                raise GeometryError(f"{path}:{n}: continuation line without a card")
            tail = line[1:].strip()
            if tail:
                current += " " + tail
            continue
        if current:
            yield first, current
        first, current = n, line
    if current:
        yield first, current


def read_cards(path: str, names: Sequence[str]) -> Dict[str, Card]:
    """The cards named in `names` (case-insensitively) in the deck at
    `path`, keyed by upper-case name. A name with no card, or with two, is
    an error: the deck is not the one the caller meant to check."""
    spell = {n.upper(): n for n in names}
    want = set(spell)
    cards: Dict[str, Card] = {}
    for first, line in _logical_lines(path):
        key = line.split()[0].upper()
        if key in want:
            if key in cards:
                raise GeometryError(f"{spell[key]}: two cards in {path}")
            cards[key] = Card(line, f"{path}:{first}")
    missing = sorted(want - cards.keys())
    if missing:
        raise GeometryError(f"{spell[missing[0]]}: no card in {path}")
    return cards


def _value(card: Card, param: str, side: str) -> Tuple[Optional[float], str]:
    """(the parameter as a number or None when the card has none, the
    parameter as the report shows it)."""
    raw = card.params.get(param)
    if raw is None:
        return (DEFAULTS[param], f"{param}={DEFAULTS[param]:g}") if param in DEFAULTS else (None, f"has no {param}")
    try:
        return _number(raw), f"{param}={raw}"
    except ValueError:
        raise GeometryError(f"{side} {card.name} {param}={raw} is not a SPICE number ({card.where})") from None


def _require_model(card: Card) -> None:
    if not card.model:
        raise GeometryError(f"{card.name}: no model name ({card.where})")


def compare(dut: Dict[str, Card], replica: Dict[str, Card]) -> List[str]:
    """[] when every replica card carries its DUT devices' geometry; else
    one line per DUT device and differing parameter, in a fixed order."""
    msgs: List[str] = []
    for rname, dnames in REPLICAS:
        r = replica[rname.upper()]
        for dname in dnames:
            d = dut[dname.upper()]
            if d.model.lower() != r.model.lower():
                msgs.append(f"{d.name} model: DUT {d.model}, replica {r.name} {r.model} ({r.where})")
            for param in PARAMS:
                dv, d_shown = _value(d, param, "DUT")
                rv, r_shown = _value(r, param, "replica")
                if dv is not None and rv is not None and math.isclose(dv, rv, rel_tol=REL_TOL, abs_tol=0.0):
                    continue
                msgs.append(f"{d.name} {param}: DUT {d_shown}, replica {r.name} {r_shown} ({r.where})")
    return msgs


def _w_over_l(d: Card) -> float:
    """w/l of a card as the ratio of the mantissas times the ratio of the
    scales: 3.2u/0.13u is then the 3.2/0.13 the local runner has always
    computed, to the last bit."""
    parts = []
    for param in ("w", "l"):
        raw = d.params.get(param)
        if raw is None:
            raise GeometryError(f"DUT {d.name}: no {param}, so no constant-current criterion ({d.where})")
        try:
            parts.append(_mantissa_scale(raw))
        except ValueError:
            raise GeometryError(f"DUT {d.name} {param}={raw} is not a SPICE number ({d.where})") from None
    (wm, ws), (lm, ls) = parts
    return (wm / lm) * (ws / ls)


def pair_cc_current(dut: Dict[str, Card]) -> float:
    """The constant-current criterion through the pair replica: 100 nA * W/L
    over all m parallel units of the DUT's XM1."""
    d = dut[PAIR]
    return CC_CURRENT_A * (_value(d, "m", "DUT")[0] * _w_over_l(d))


def servo_messages(dut: Dict[str, Card], deck: str) -> List[str]:
    """[] when the deck's `Bsv` servo card drives the pair replica at the
    criterion for the DUT pair; else the shipped literal and the expected
    one."""
    card = read_cards(deck, [SERVO])[SERVO.upper()]
    m = _SERVO_EXPR.search(card.text)
    if not m:
        raise GeometryError(f"{card.where}: {SERVO} is not the expected servo "
                            "`i = <gain> * (<current> - i(Vsn))`")
    try:
        current = _number(m.group(1))
    except ValueError:
        raise GeometryError(f"{card.where}: {SERVO} current {m.group(1)} is not a SPICE number") from None
    expected = pair_cc_current(dut)
    if math.isclose(current, expected, rel_tol=REL_TOL, abs_tol=0.0):
        return []
    d = dut[PAIR]
    geometry = " ".join(_value(d, param, "DUT")[1] for param in ("w", "l", "m"))
    return [f"{SERVO}: servo current {m.group(1)} A, but 100 nA * m*W/L at {d.name} "
            f"({geometry}) is {expected!r} A ({card.where})"]


def check(dut_path: str, replica_path: str, servo: bool = False, *,
          sweep_template: Optional[str] = None) -> List[str]:
    """Return differences between the DUT and its replicas. A local sweep
    template also requires the expected DUT include and terminal connections.
    Check the servo criterion only when the device cards agree."""
    dut = read_cards(dut_path, [d for _, dnames in REPLICAS for d in dnames])
    replica = read_cards(replica_path, [r for r, _ in REPLICAS])
    for card in (*dut.values(), *replica.values()):
        _require_model(card)
    msgs = compare(dut, replica)
    if sweep_template is not None:
        n, target = _dut_include(sweep_template)
        if target != "@@DUT_NETLIST@@":
            raise GeometryError(f"{sweep_template}:{n}: DUT .include must name @@DUT_NETLIST@@")
        for name, expected in LOCAL_DUT_TERMINALS.items():
            card = dut[name.upper()]
            if card.terminals.lower() != expected:
                msgs.append(f"{card.name} terminals (drain gate source bulk): DUT [{card.terminals}], "
                            f"local probes expect [{expected}] ({card.where})")
    if servo and not msgs:
        msgs += servo_messages(dut, replica_path)
    return msgs


def _request_netlist(request: str) -> str:
    """The deck a `klt sim` request names, resolved beside the request."""
    try:
        with open(request, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as e:
        raise GeometryError(f"{request}: cannot read ({e})") from None
    netlist = data.get("netlist") if isinstance(data, dict) else None
    if not isinstance(netlist, str) or not netlist:
        raise GeometryError(f'{request}: no "netlist" to check')
    return os.path.normpath(os.path.join(os.path.dirname(request), netlist))


def _dut_include(deck: str) -> Tuple[int, str]:
    """Read the sole DUT include in a sweep template or klt circuit body."""
    includes = [(n, line) for n, line in _logical_lines(deck)
                if line.split()[0].lower() in (".include", ".inc")]
    if len(includes) != 1:
        raise GeometryError(f"{deck}: expected exactly one DUT .include, found {len(includes)}")
    n, line = includes[0]
    match = _INCLUDE.fullmatch(line)
    if not match:
        raise GeometryError(f"{deck}:{n}: cannot read DUT .include path")
    return n, next(value for value in match.groups() if value is not None)


def _require_dut_include(deck: str, dut: str) -> None:
    n, target = _dut_include(deck)
    included = os.path.realpath(os.path.join(os.path.dirname(deck), target))
    if included != os.path.realpath(dut):
        raise GeometryError(f"{deck}:{n}: DUT .include resolves to {included}, expected {dut}")


def _copy_input(source_root: str, path: str) -> None:
    """Copy one checkout-relative input into the private tree (our cwd)."""
    target = Path(path).resolve()
    try:
        relative = target.relative_to(Path.cwd())
    except ValueError:
        raise GeometryError(f"{path}: input must resolve inside the private snapshot") from None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with (Path(source_root) / relative).open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    except OSError as e:
        raise GeometryError(f"cannot snapshot {relative}: {e}") from None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog=SELF, description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="compare a deck's replica cards with the DUT they stand in for")
    c.add_argument("--dut", required=True, help="the DUT netlist (design/netlist/opamp_core.spice)")
    deck = c.add_mutually_exclusive_group(required=True)
    deck.add_argument("--replica", help="the deck carrying the replica cards")
    deck.add_argument("--request", help='a klt sim request; its "netlist" is checked')
    c.add_argument("--copy-from", metavar="REPO",
                   help="copy request inputs from REPO to the private working directory before checking them")
    c.add_argument("--sweep-template", help="check the local sweep's DUT include and probe connections")
    c.add_argument("--servo-current", action="store_true",
                   help="also hold the deck's Bsv card to the criterion at the DUT pair")
    p = sub.add_parser("pair-cc-current", help="print the pair replica's constant-current criterion in A")
    p.add_argument("--dut", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            dut, replica = args.dut, args.replica
            if args.copy_from:
                if not args.request:
                    parser.error("--copy-from requires --request")
                _copy_input(args.copy_from, args.request)
                _copy_input(args.copy_from, dut)
            if args.request:
                replica = _request_netlist(args.request)
                if args.copy_from:
                    _copy_input(args.copy_from, replica)
                _require_dut_include(replica, dut)
            msgs = check(dut, replica, args.servo_current, sweep_template=args.sweep_template)
        else:
            print(repr(pair_cc_current(read_cards(args.dut, [PAIR]))))
            return 0
    except GeometryError as e:
        print(f"{SELF}: {e}", file=sys.stderr)
        return 2
    for msg in msgs:
        print(f"{SELF}: {msg}", file=sys.stderr)
    return 1 if msgs else 0


if __name__ == "__main__":
    sys.exit(main())
