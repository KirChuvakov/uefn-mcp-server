"""Offline tests for lego_build.py: shapes laid out in bricks that are all held by studs. No UEFN.

    python tests/test_lego_build_offline.py        (pytest also collects it)
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "examples"))
import lego_build as LB  # noqa: E402


def square(n, colour, x0=0, y0=0):
    return [[x0 + i, y0 + j, colour] for i in range(n) for j in range(n)]


def test_column_of_layers_is_one_bonded_piece():
    layers = [{"z": 3 * k, "cells": square(4, 5)} for k in range(4)]
    plan = LB.build(layers)
    assert plan["uncovered"] == {} and plan["unheld"] == 0 and plan["pieces"] == 1
    # rows bond: no layer sits on exactly the same seams as the one below
    by_z = {}
    for part, col, x, y, z, yaw in plan["bricks"]:
        by_z.setdefault(z, set()).add((x, y, yaw, part))
    assert all(by_z[z] != by_z[z + 3] for z in (0, 3, 6))


def test_overhang_is_kept_only_where_studs_hold_it():
    layers = [{"z": 0, "cells": square(2, 5)},
              {"z": 3, "cells": square(4, 5)},            # wider than the layer below
              {"z": 9, "cells": square(2, 5, 10, 10)}]    # in the air, far from everything
    plan = LB.build(layers)
    assert plan["unheld"] == 0 and plan["pieces"] == 1
    assert plan["uncovered"].get(9) == 4               # the floating square is left out
    assert any(z == 3 for part, col, x, y, z, yaw in plan["bricks"])   # the overhang is built on the studs below


def test_extra_parts_are_refused_when_they_float_or_overlap():
    plan = LB.build([{"z": 0, "cells": square(2, 5)}],
                    bricks=[[3022, 37, 0, 0, 3, 0],    # 2x2 plate on top: held
                            [3022, 37, 0, 0, 3, 0],    # the same place again: overlaps
                            [3022, 37, 6, 6, 3, 0],    # nothing under it: floats
                            [98100, 119, 0, 0, 4, 0]])  # on the plate
    assert plan["refused"] == [[3022, 37, 0, 0, 3, 0], [3022, 37, 6, 6, 3, 0]]
    assert plan["unheld"] == 0 and plan["pieces"] == 1


def test_one_colour_per_brick():
    cells = [[x, 0, 5 if x < 3 else 192] for x in range(6)]
    plan = LB.build([{"z": 0, "cells": cells}])
    for part, col, x, y, z, yaw in plan["bricks"]:
        w, d, _ = LB.SIZE[part]
        if yaw % 180:
            w, d = d, w
        assert all((5 if x + i < 3 else 192) == col for i in range(w))


def test_keep_main_drops_a_separate_piece():
    m = LB.Model()
    assert m.put(3001, 5, 0, 0, 0) and m.put(3001, 5, 10, 10, 0)
    assert m.check()[1] == 2
    assert m.keep_main() == 1 and m.check()[1] == 1


def test_yaw_must_be_a_right_angle():
    try:
        LB.Model().put(3001, 5, 0, 0, 0, 45)
    except ValueError:
        return
    raise AssertionError("yaw 45 was accepted")


def test_example_trees_are_held_and_one_piece():
    import lego_tree_from_reference as T
    for variant in ("palm", "bouquet"):
        layers, bricks = T.spire(variant)
        plan = LB.build(layers, bricks, seed=T.SEEDS[variant])
        assert plan["unheld"] == 0 and plan["pieces"] == 1 and len(plan["bricks"]) > 250, variant
        assert len(plan["refused"]) <= 2, plan["refused"]   # a dome whose column top was left open


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("ok  ", t.__name__)
    print(f"{len(tests)}/{len(tests)} passed")
