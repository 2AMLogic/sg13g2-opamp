#!/usr/bin/env python3
"""Offline controls for replica_geometry.py, the ICMR replica-geometry guard (issue #691).

    python3 -m unittest discover -s sim/input-cmr -p 'test_replica_geometry.py'

The ICMR bench infers its lower bound from a replica of the tail device and
its upper bound from a replica of the input pair. Each runner carries those
replicas as literal cards -- the local harness in
testbench/tb_cmr_mech.spice.tmpl, the `klt sim` deck in klt/tb_cmr.body.spice
-- so a DUT that is redrawn or resized leaves them stale, and a stale replica
measures another device's saturation edge. The guard reads the cards a runner
will actually simulate and compares each with the DUT card it stands in for.
These tests pin what it must do, on both decks:

* the committed geometry passes;
* one parameter changed on one side only -- multiplicity, finger count,
  width, length, model -- is refused, naming the DUT device and the parameter;
* a matching change of form on both sides passes, and keeps the pair
  replica's constant-current criterion where the committed geometry has it;
* the klt deck's servo current follows the pair geometry it is evaluated at;
* values are compared as SPICE numbers, and a card that cannot be read is
  reported as such rather than passed.

Nothing here needs ngspice, a PDK or klt. The synthetic decks below are the
committed files with one card swapped; none of them is evidence about the
circuit -- the records are.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import replica_geometry as G  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
GUARD = os.path.join(HERE, "replica_geometry.py")
DUT = os.path.join(REPO, "design", "netlist", "opamp_core.spice")
MECH = os.path.join(HERE, "testbench", "tb_cmr_mech.spice.tmpl")
DECK = os.path.join(HERE, "klt", "tb_cmr.body.spice")
REQUEST = os.path.join(HERE, "klt", "icmr.request.json")

# The cards, as committed: DR-0008's drawn form (issue #237). The replica
# cards read the same in both decks.
XM1 = "XM1 d1 inn tail vss sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
XM2 = "XM2 d2 inp tail vss sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
XM5 = "XM5 tail ibias vss vss sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
XMBIAS = "XMbias ibias ibias vss vss sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
R_PAIR = "XMpairr pdn gpv psn 0 sg13_lv_nmos w=1.6u l=0.13u ng=1 m=2"
R_TAIL = "XM5r p5 rbx 0 0 sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
R_BIAS = "XMbiasr rbx rbx 0 0 sg13_lv_nmos w=1.1u l=0.52u ng=1 m=2"
SERVO = "Bsv 0 vthp i = 1e8 * (2.4615384615e-6 - i(Vsn))"

# The lumped form DR-0008's drawn cards replaced: the same totals in one
# unit. A fixture, not the committed netlist.
LUMPED = {XM1: XM1.replace("w=1.6u l=0.13u ng=1 m=2", "w=3.2u l=0.13u ng=1 m=1"),
          XM2: XM2.replace("w=1.6u l=0.13u ng=1 m=2", "w=3.2u l=0.13u ng=1 m=1"),
          XM5: XM5.replace("w=1.1u l=0.52u ng=1 m=2", "w=2.2u l=0.52u ng=1 m=1"),
          XMBIAS: XMBIAS.replace("w=1.1u l=0.52u ng=1 m=2", "w=2.2u l=0.52u ng=1 m=1"),
          R_PAIR: R_PAIR.replace("w=1.6u l=0.13u ng=1 m=2", "w=3.2u l=0.13u ng=1 m=1"),
          R_TAIL: R_TAIL.replace("w=1.1u l=0.52u ng=1 m=2", "w=2.2u l=0.52u ng=1 m=1"),
          R_BIAS: R_BIAS.replace("w=1.1u l=0.52u ng=1 m=2", "w=2.2u l=0.52u ng=1 m=1")}

# 100 nA * m*W/L at the committed pair: two 1.6 um units are the 3.2 um of
# the lumped card they replaced, so this number did not move with DR-0008.
COMMITTED_CC = 100e-9 * (2 * 1.6 / 0.13)


def _text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _swap(text, old, new):
    """Replace the one occurrence of a card in a deck's text."""
    if text.count(old) != 1:
        raise AssertionError(f"{text.count(old)} occurrences of {old!r}")
    return text.replace(old, new)


def _where(path, card):
    """<path>:<line> of the line carrying <card> (matched by instance name)."""
    name = card.split()[0] + " "
    line = next(n for n, ln in enumerate(_text(path).splitlines(), 1) if ln.startswith(name))
    return f"{path}:{line}"


def _cli(*args):
    return subprocess.run([sys.executable, "-I", GUARD, *args], check=False,
                          capture_output=True, text=True, timeout=30)


class Scratch(unittest.TestCase):
    """A scratch tree holding the DUT and both replica decks, each with a
    list of (old, new) card swaps applied to the committed text."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def deck(self, dut=(), mech=(), deck=()):
        def stage(rel, src, swaps):
            text = _text(src)
            for old, new in swaps:
                text = _swap(text, old, new)
            dst = Path(self.tmp) / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(text, encoding="utf-8")
            return str(dst)
        return (stage("design/netlist/opamp_core.spice", DUT, dut),
                stage("sim/input-cmr/testbench/tb_cmr_mech.spice.tmpl", MECH, mech),
                stage("sim/input-cmr/klt/tb_cmr.body.spice", DECK, deck))


class CommittedGeometry(unittest.TestCase):
    def test_both_runners_replicas_match_the_dut(self):
        for deck in (MECH, DECK):
            with self.subTest(deck=os.path.basename(deck)):
                self.assertEqual(G.check(DUT, deck), [])

    def test_cli_check_accepts_a_replica_deck_and_a_request(self):
        for flag, arg in (("--replica", MECH), ("--request", REQUEST)):
            with self.subTest(flag=flag):
                r = _cli("check", "--dut", DUT, flag, arg)
                self.assertEqual((r.returncode, r.stderr), (0, ""), r.stderr)

    def test_cli_check_accepts_the_committed_deck_with_its_servo(self):
        r = _cli("check", "--dut", DUT, "--replica", DECK, "--servo-current")
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stderr)

    def test_pair_criterion_is_100na_times_w_over_l_at_the_committed_pair(self):
        self.assertEqual(G.pair_cc_current(G.read_cards(DUT, ["XM1"])), COMMITTED_CC)
        r = _cli("pair-cc-current", "--dut", DUT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(float(r.stdout), COMMITTED_CC)


class OneSidedChange(Scratch):
    """Change exactly one parameter on exactly one side: refuse, and name
    the DUT device and the parameter, on each runner's own deck."""

    BOTH = ("mech", "deck")

    def check(self, side, *swaps):
        """[(messages, deck)] for the mech deck and for the klt deck, each
        staged with the swaps applied to the one side named."""
        dut, mech, deck = self.deck(dut=list(swaps) if side == "dut" else (),
                                    mech=list(swaps) if side == "replica" else (),
                                    deck=list(swaps) if side == "replica" else ())
        return [(G.check(dut, path), path) for path in (mech, deck)]

    def test_dut_multiplicity_only(self):
        # One multiplicity changed on the DUT alone: XM2 m=2 -> m=1, both
        # probes left as shipped.
        for msgs, path in self.check("dut", (XM2, XM2.replace("m=2", "m=1"))):
            with self.subTest(deck=os.path.basename(path)):
                self.assertEqual(msgs, [f"XM2 m: DUT m=1, replica XMpairr m=2 ({_where(path, R_PAIR)})"])

    def test_every_parameter_of_every_device(self):
        # (side, card, old fragment -> new fragment, message without the
        #  location, the replica card the location is taken from)
        cases = (
            ("dut", XM1, "w=1.6u", "w=4u", "XM1 w: DUT w=4u, replica XMpairr w=1.6u", R_PAIR),
            ("dut", XM1, "l=0.13u", "l=0.15u", "XM1 l: DUT l=0.15u, replica XMpairr l=0.13u", R_PAIR),
            ("dut", XM1, "ng=1", "ng=2", "XM1 ng: DUT ng=2, replica XMpairr ng=1", R_PAIR),
            ("dut", XM2, "m=2", "m=1", "XM2 m: DUT m=1, replica XMpairr m=2", R_PAIR),
            ("dut", XM5, "w=1.1u", "w=1.4u", "XM5 w: DUT w=1.4u, replica XM5r w=1.1u", R_TAIL),
            ("dut", XM5, "l=0.52u", "l=0.6u", "XM5 l: DUT l=0.6u, replica XM5r l=0.52u", R_TAIL),
            ("dut", XM5, "ng=1", "ng=3", "XM5 ng: DUT ng=3, replica XM5r ng=1", R_TAIL),
            ("dut", XM5, "m=2", "m=3", "XM5 m: DUT m=3, replica XM5r m=2", R_TAIL),
            ("dut", XM5, "sg13_lv_nmos", "sg13_lv_pmos",
             "XM5 model: DUT sg13_lv_pmos, replica XM5r sg13_lv_nmos", R_TAIL),
            ("dut", XMBIAS, "w=1.1u", "w=1.0u", "XMbias w: DUT w=1.0u, replica XMbiasr w=1.1u", R_BIAS),
            ("dut", XMBIAS, "l=0.52u", "l=1.04u", "XMbias l: DUT l=1.04u, replica XMbiasr l=0.52u", R_BIAS),
            ("dut", XMBIAS, "ng=1", "ng=4", "XMbias ng: DUT ng=4, replica XMbiasr ng=1", R_BIAS),
            ("dut", XMBIAS, "m=2", "m=3", "XMbias m: DUT m=3, replica XMbiasr m=2", R_BIAS),
            ("replica", R_TAIL, "w=1.1u", "w=1.2u", "XM5 w: DUT w=1.1u, replica XM5r w=1.2u", R_TAIL),
            ("replica", R_BIAS, "w=1.1u", "w=1.6u", "XMbias w: DUT w=1.1u, replica XMbiasr w=1.6u", R_BIAS),
            ("replica", R_TAIL, "l=0.52u", "l=0.45u", "XM5 l: DUT l=0.52u, replica XM5r l=0.45u", R_TAIL),
            ("replica", R_BIAS, "m=2", "m=1.5", "XMbias m: DUT m=2, replica XMbiasr m=1.5", R_BIAS),
            # Only the tail replica's finger count, then only its multiplicity.
            ("replica", R_TAIL, "ng=1", "ng=2", "XM5 ng: DUT ng=1, replica XM5r ng=2", R_TAIL),
            ("replica", R_TAIL, "m=2", "m=1", "XM5 m: DUT m=2, replica XM5r m=1", R_TAIL),
            ("replica", R_BIAS, "sg13_lv_nmos", "sg13_lv_pmos",
             "XMbias model: DUT sg13_lv_nmos, replica XMbiasr sg13_lv_pmos", R_BIAS),
        )
        for side, card, old, new, needle, rcard in cases:
            for msgs, path in self.check(side, (card, card.replace(old, new))):
                with self.subTest(side=side, card=card.split()[0], new=new, deck=os.path.basename(path)):
                    self.assertEqual(msgs, [f"{needle} ({_where(path, rcard)})"])

    def test_one_pair_replica_serves_both_input_devices(self):
        # A pair replica with another length is stale for XM1 and for XM2:
        # one message per DUT device, not one per card.
        for side, cards in (("dut", (XM1, XM2)), ("replica", (R_PAIR,))):
            dut_l, r_l = ("l=0.15u", "l=0.13u") if side == "dut" else ("l=0.13u", "l=0.15u")
            for msgs, path in self.check(side, *((c, c.replace("l=0.13u", "l=0.15u")) for c in cards)):
                with self.subTest(side=side, deck=os.path.basename(path)):
                    where = f"({_where(path, R_PAIR)})"
                    self.assertEqual(msgs, [f"XM1 l: DUT {dut_l}, replica XMpairr {r_l} {where}",
                                            f"XM2 l: DUT {dut_l}, replica XMpairr {r_l} {where}"])

    def test_all_differences_on_a_card_are_reported_not_only_the_first(self):
        swap = (R_TAIL, R_TAIL.replace("w=1.1u", "w=1.2u").replace("ng=1", "ng=2"))
        for msgs, path in self.check("replica", swap):
            with self.subTest(deck=os.path.basename(path)):
                where = f"({_where(path, R_TAIL)})"
                self.assertEqual(msgs, [f"XM5 w: DUT w=1.1u, replica XM5r w=1.2u {where}",
                                        f"XM5 ng: DUT ng=1, replica XM5r ng=2 {where}"])

    def test_cli_exits_1_and_prints_each_differing_parameter(self):
        dut, _, deck = self.deck(dut=[(XM2, XM2.replace("m=2", "m=1"))])
        r = _cli("check", "--dut", dut, "--replica", deck)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stderr.splitlines(),
                         [f"replica_geometry.py: XM2 m: DUT m=1, replica XMpairr m=2 ({_where(deck, R_PAIR)})"])


class MatchingOtherForm(Scratch):
    """The committed geometry is DR-0008's drawn form; the lumped cards it
    replaced are the fixture here. Both runners must follow the DUT into
    EITHER form, and the pair criterion is m*W/L, so it does not move."""

    def lumped(self, **only):
        swaps = {name: [(c, LUMPED[c]) for c in cards]
                 for name, cards in (("dut", (XM1, XM2, XM5, XMBIAS)),
                                     ("mech", (R_PAIR, R_TAIL, R_BIAS)),
                                     ("deck", (R_PAIR, R_TAIL, R_BIAS)))}
        return self.deck(**{name: swaps[name] for name in (only or swaps)})

    def test_lumped_form_on_both_sides_passes_both_decks(self):
        dut, mech, deck = self.lumped()
        self.assertEqual(G.check(dut, mech), [])
        self.assertEqual(G.check(dut, deck), [])

    def test_the_lumped_pair_keeps_the_committed_criterion_and_servo_literal(self):
        # m units of width w carry 100 nA * w/L apiece: the committed
        # 2 x 1.6 um is the 3.2 um of the lumped card, so neither the
        # threshold nor the shipped servo literal moves between the forms.
        dut, _, deck = self.lumped()
        self.assertTrue(math.isclose(G.pair_cc_current(G.read_cards(dut, ["XM1"])), COMMITTED_CC, rel_tol=1e-15))
        self.assertEqual(G.check(dut, deck, servo=True), [])

    def test_one_side_left_lumped_is_refused(self):
        # A DUT still on the lumped cards against the committed (drawn) decks.
        dut, mech, _ = self.lumped(dut=True)
        self.assertEqual([m.split(" (")[0] for m in G.check(dut, mech)],
                         ["XM1 w: DUT w=3.2u, replica XMpairr w=1.6u",
                          "XM1 m: DUT m=1, replica XMpairr m=2",
                          "XM2 w: DUT w=3.2u, replica XMpairr w=1.6u",
                          "XM2 m: DUT m=1, replica XMpairr m=2",
                          "XM5 w: DUT w=2.2u, replica XM5r w=1.1u",
                          "XM5 m: DUT m=1, replica XM5r m=2",
                          "XMbias w: DUT w=2.2u, replica XMbiasr w=1.1u",
                          "XMbias m: DUT m=1, replica XMbiasr m=2"])


class ServoCurrent(Scratch):
    """The klt deck drives the pair replica's gate until its current is
    100 nA * m*W/L, written as a literal in the Bsv card. A resized pair
    moves that number, so the deck is held to the pair geometry the guard
    just matched it to."""

    RESIZED_DUT = [(c, c.replace("w=1.6u", "w=4u")) for c in (XM1, XM2)]
    RESIZED_PAIR = (R_PAIR, R_PAIR.replace("w=1.6u", "w=4u"))

    def test_resized_pair_with_the_shipped_servo_literal_is_refused(self):
        dut, _, deck = self.deck(dut=self.RESIZED_DUT, deck=[self.RESIZED_PAIR])
        msgs = G.check(dut, deck, servo=True)
        self.assertEqual(msgs,
                         ["Bsv: servo current 2.4615384615e-6 A, but 100 nA * m*W/L at XM1 "
                          f"(w=4u l=0.13u m=2) is {100e-9 * (2 * 4 / 0.13)!r} A ({_where(deck, SERVO)})"])

    def test_matching_geometry_alone_does_not_pass_the_servo_check(self):
        dut, _, deck = self.deck(dut=self.RESIZED_DUT, deck=[self.RESIZED_PAIR])
        self.assertEqual(G.check(dut, deck), [])
        r = _cli("check", "--dut", dut, "--replica", deck, "--servo-current")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("replica_geometry.py: Bsv: servo current", r.stderr)

    def test_updated_servo_literal_passes(self):
        updated = SERVO.replace("2.4615384615e-6", repr(100e-9 * (2 * 4 / 0.13)))
        dut, _, deck = self.deck(dut=self.RESIZED_DUT, deck=[self.RESIZED_PAIR, (SERVO, updated)])
        self.assertEqual(G.check(dut, deck, servo=True), [])

    def test_the_lumped_multiplicity_keeps_the_criterion(self):
        # One 3.2 um unit draws the same 100 nA * W/L as the committed two
        # 1.6 um units, which is the shipped literal again.
        dut, _, deck = self.deck(dut=[(c, LUMPED[c]) for c in (XM1, XM2)], deck=[(R_PAIR, LUMPED[R_PAIR])])
        self.assertTrue(math.isclose(G.pair_cc_current(G.read_cards(dut, ["XM1"])), COMMITTED_CC, rel_tol=1e-15))
        self.assertEqual(G.check(dut, deck, servo=True), [])

    def test_a_deck_without_the_servo_card_cannot_be_checked_for_it(self):
        with self.assertRaises(G.GeometryError) as cm:
            G.check(DUT, MECH, servo=True)
        self.assertEqual(str(cm.exception), f"Bsv: no card in {MECH}")

    def test_a_servo_card_of_another_shape_cannot_be_checked(self):
        _, _, deck = self.deck(deck=[(SERVO, "Bsv 0 vthp i = 1e8 * (i(Vsn) - 2.4615384615e-6)")])
        with self.assertRaises(G.GeometryError) as cm:
            G.check(DUT, deck, servo=True)
        self.assertEqual(str(cm.exception), f"{_where(deck, SERVO)}: Bsv is not the expected servo "
                        "`i = <gain> * (<current> - i(Vsn))`")

    def test_the_geometry_is_reported_before_the_servo_is_judged(self):
        # With the pair geometry in dispute the criterion has no single
        # value: the differing cards are the message.
        dut, _, deck = self.deck(dut=self.RESIZED_DUT)
        self.assertEqual([m.split(" (")[0] for m in G.check(dut, deck, servo=True)],
                         ["XM1 w: DUT w=4u, replica XMpairr w=1.6u",
                          "XM2 w: DUT w=4u, replica XMpairr w=1.6u"])


class ReadingCards(Scratch):
    def test_values_are_compared_as_spice_numbers(self):
        for old, new in (("w=1.6u", "w=1.60u"), ("w=1.6u", "w=1.6e-6"), ("w=1.6u", "w=1600n"),
                         ("l=0.13u", "l=130n"), ("l=0.13u", "l=1.3e-7"), ("m=2", "m=2.0"),
                         ("ng=1", "NG=1"), ("m=2", "M=02")):
            with self.subTest(new=new):
                dut, mech, _ = self.deck(mech=[(R_PAIR, R_PAIR.replace(old, new))])
                self.assertEqual(G.check(dut, mech), [])

    def test_assignment_whitespace_and_comments_on_both_sides(self):
        for form in ("m = 1", "m= 1", "m =1", "m=1 ; was m=2",
                     "m=1 $ was m=2", "m=1 // was m=2",
                     "m=1 ; was m=2\n+ $ still a comment", "m=2\n+$ was m=1"):
            for side in ("dut", "mech", "deck"):
                with self.subTest(form=form, side=side):
                    card = XM5 if side == "dut" else R_TAIL
                    dut, mech, deck = self.deck(**{side: [(card, card.replace("m=2", form))]})
                    path = deck if side == "deck" else mech
                    dv, rv = (1, 2) if side == "dut" else (2, 1)
                    self.assertEqual(G.check(dut, path), [
                        f"XM5 m: DUT m={dv}, replica XM5r m={rv} ({_where(path, R_TAIL)})"])

    def test_comment_before_continuation_leaves_active_assignments(self):
        dut, mech, _ = self.deck(mech=[(R_TAIL, R_TAIL.replace(
            " ng=1 m=2", " ; old m=1\n+ ng = 1 m = 2 ; old ng=3"))])
        self.assertEqual(G.check(dut, mech), [])

    def test_a_bare_number_is_not_the_suffixed_one(self):
        # SPICE reads a bare `1.6` as 1.6 (metres, for a width), not 1.6u.
        dut, mech, _ = self.deck(mech=[(R_PAIR, R_PAIR.replace("w=1.6u", "w=1.6"))])
        self.assertEqual([m.split(" (")[0] for m in G.check(dut, mech)],
                         ["XM1 w: DUT w=1.6u, replica XMpairr w=1.6",
                          "XM2 w: DUT w=1.6u, replica XMpairr w=1.6"])

    def test_a_resize_smaller_than_one_percent_is_still_a_resize(self):
        dut, mech, _ = self.deck(mech=[(R_PAIR, R_PAIR.replace("w=1.6u", "w=1.59u"))])
        self.assertEqual(len(G.check(dut, mech)), 2)

    def test_omitted_ng_or_m_is_the_simulator_default(self):
        dut, mech, _ = self.deck(mech=[(R_TAIL, "XM5r p5 rbx 0 0 sg13_lv_nmos w=1.1u l=0.52u")])
        self.assertEqual([m.split(" (")[0] for m in G.check(dut, mech)],
                         ["XM5 m: DUT m=2, replica XM5r m=1"])
        dut, mech, _ = self.deck(dut=[(XM5, XM5.replace(" m=2", ""))], mech=[(R_TAIL, R_TAIL.replace(" m=2", ""))])
        self.assertEqual(G.check(dut, mech), [])
        dut, mech, _ = self.deck(dut=[(XM5, XM5.replace(" m=2", ""))], mech=[(R_TAIL, R_TAIL.replace(" m=2", " m=3"))])
        self.assertEqual([m.split(" (")[0] for m in G.check(dut, mech)],
                         ["XM5 m: DUT m=1, replica XM5r m=3"])

    def test_omitted_w_or_l_is_refused_on_either_side(self):
        for dut_swaps, mech_swaps, needle in (
                ((), [(R_TAIL, R_TAIL.replace(" w=1.1u", ""))], "XM5 w: DUT w=1.1u, replica XM5r has no w"),
                ([(XM5, XM5.replace(" l=0.52u", ""))], (), "XM5 l: DUT has no l, replica XM5r l=0.52u"),
                ([(XM5, XM5.replace(" l=0.52u", ""))], [(R_TAIL, R_TAIL.replace(" l=0.52u", ""))],
                 "XM5 l: DUT has no l, replica XM5r has no l")):
            with self.subTest(needle=needle):
                dut, mech, _ = self.deck(dut=list(dut_swaps), mech=list(mech_swaps))
                self.assertEqual(G.check(dut, mech), [f"{needle} ({_where(mech, R_TAIL)})"])

    def test_a_value_that_is_not_a_spice_number_cannot_be_checked(self):
        dut, mech, _ = self.deck(mech=[(R_TAIL, R_TAIL.replace("ng=1", "ng=two"))])
        with self.assertRaises(G.GeometryError) as cm:
            G.check(dut, mech)
        self.assertEqual(str(cm.exception), f"replica XM5r ng=two is not a SPICE number ({_where(mech, R_TAIL)})")
        dut, mech, _ = self.deck(dut=[(XM5, XM5.replace("l=0.52u", "l='0.52u'"))])
        with self.assertRaises(G.GeometryError) as cm:
            G.check(dut, mech)
        self.assertEqual(str(cm.exception), f"DUT XM5 l='0.52u' is not a SPICE number ({_where(dut, XM5)})")

    def test_a_missing_or_duplicate_card_cannot_be_checked(self):
        for swaps, message in (
                ({"mech": [(R_TAIL, "* " + R_TAIL)]}, "XM5r: no card in {mech}"),
                ({"deck": [(R_BIAS, R_BIAS + "\n" + R_BIAS)]}, "XMbiasr: two cards in {deck}"),
                ({"dut": [(XM2, "* " + XM2)]}, "XM2: no card in {dut}")):
            with self.subTest(message=message):
                paths = self.deck(**swaps)
                dut, mech, deck = paths
                with self.assertRaises(G.GeometryError) as cm:
                    G.check(dut, mech)
                    G.check(dut, deck)
                self.assertEqual(str(cm.exception),
                                 message.format(dut=dut, mech=mech, deck=deck))

    def test_an_unreadable_file_cannot_be_checked(self):
        missing = os.path.join(self.tmp, "no-{0}.spice")
        for dut, deck in ((missing.format("dut"), MECH), (DUT, missing.format("deck"))):
            with self.subTest(dut=dut, deck=deck):
                with self.assertRaises(G.GeometryError) as cm:
                    G.check(dut, deck)
                self.assertIn(": cannot read", str(cm.exception))

    def test_a_continuation_line_joins_its_card(self):
        dut, mech, _ = self.deck(mech=[(R_PAIR, R_PAIR.replace(" l=0.13u ng=1 m=1", "\n+ l=0.13u ng=1 m=1"))])
        self.assertEqual(G.check(dut, mech), [])
        self.assertEqual(G.read_cards(mech, ["XMpairr"])["XMPAIRR"].where, _where(mech, R_PAIR))

    def test_cards_are_found_by_name_whatever_their_line_or_case(self):
        dut, mech, _ = self.deck(mech=[(R_TAIL, R_TAIL.replace("w=1.1u", "w=1.2u"))])
        lines = _text(mech).splitlines()
        card = lines.pop(next(i for i, ln in enumerate(lines) if ln.startswith("XM5r ")))
        Path(mech).write_text("\n".join(["* moved to the top", card, *lines]) + "\n", encoding="utf-8")
        self.assertEqual(G.check(dut, mech), [f"XM5 w: DUT w=1.1u, replica XM5r w=1.2u ({mech}:2)"])

    def test_instance_and_model_names_match_case_insensitively(self):
        dut, mech, _ = self.deck(dut=[(XM5, XM5.replace("sg13_lv_nmos", "SG13_LV_NMOS"))],
                                 mech=[(R_TAIL, R_TAIL.replace("XM5r", "xm5r"))])
        self.assertEqual(G.check(dut, mech), [])


class RequestDeck(Scratch):
    """`--request` checks the deck klt will run: the request's own netlist,
    resolved beside the request file."""

    def test_the_request_netlist_is_checked_in_place(self):
        dut, _, deck = self.deck(deck=[(R_TAIL, R_TAIL.replace("ng=1", "ng=2"))])
        request = os.path.join(os.path.dirname(deck), "icmr.request.json")
        shutil.copyfile(REQUEST, request)
        r = _cli("check", "--dut", dut, "--request", request)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stderr.splitlines(),
                         [f"replica_geometry.py: XM5 ng: DUT ng=1, replica XM5r ng=2 ({_where(deck, R_TAIL)})"])

    def test_a_quoted_relative_include_resolves_to_the_dut(self):
        dut, _, deck = self.deck(deck=[(".include ../../../design/netlist/opamp_core.spice",
                                       '.include "../../../design/netlist/./opamp_core.spice" ; comment')])
        request = os.path.join(os.path.dirname(deck), "icmr.request.json")
        shutil.copyfile(REQUEST, request)
        r = _cli("check", "--dut", dut, "--request", request, "--servo-current")
        self.assertEqual((r.returncode, r.stderr), (0, ""), r.stderr)

    def test_missing_or_multiple_includes_are_refused(self):
        include = ".include ../../../design/netlist/opamp_core.spice"
        for replacement in ("* " + include, include + "\n" + include):
            with self.subTest(replacement=replacement):
                dut, _, deck = self.deck(deck=[(include, replacement)])
                request = os.path.join(os.path.dirname(deck), "icmr.request.json")
                shutil.copyfile(REQUEST, request)
                r = _cli("check", "--dut", dut, "--request", request)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("exactly one DUT .include", r.stderr)

    def test_a_request_without_a_netlist_cannot_be_checked(self):
        request = os.path.join(self.tmp, "bare.request.json")
        Path(request).write_text('{"engine": "ngspice"}\n', encoding="utf-8")
        r = _cli("check", "--dut", DUT, "--request", request)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(r.stderr.splitlines(), [f'replica_geometry.py: {request}: no "netlist" to check'])

    def test_an_unreadable_input_exits_2_with_one_line(self):
        r = _cli("check", "--dut", DUT, "--replica", os.path.join(self.tmp, "no-deck.spice"))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        self.assertTrue(r.stderr.startswith("replica_geometry.py: "), r.stderr)

    def test_exactly_one_deck_is_required(self):
        for args in ((), ("--replica", MECH, "--request", REQUEST)):
            with self.subTest(args=args):
                self.assertEqual(_cli("check", "--dut", DUT, *args).returncode, 2)


if __name__ == "__main__":
    unittest.main()
