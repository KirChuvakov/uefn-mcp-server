"""Offline tests for lego_studs.py: which LEGO parts hold each other by studs. No UEFN.

    python tests/test_lego_studs_offline.py        (pytest also collects it)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lego_studs as LS  # noqa: E402


def part(pid, x, y, z, w, d, h, yaw=0):
    return {"cells": {(x + i, y + j) for i in range(w) for j in range(d)}, "z": z, "h": h,
            "studs": {(x + i, y + j) for (i, j) in LS.stud_cells(pid, w, d, yaw)}}


def test_stack_and_offset_hold():
    ps = [part(3001, 0, 0, 0, 4, 2, 3), part(3001, 2, 0, 3, 4, 2, 3), part(3024, 5, 1, 6, 1, 1, 1)]
    assert LS.unheld(ps) == ([], 1)


def test_floating_and_side_contact_do_not_hold():
    ps = [part(3001, 0, 0, 0, 4, 2, 3),
          part(3005, 4, 0, 1, 1, 1, 3),      # beside the brick, not on its studs
          part(3005, 0, 0, 5, 1, 1, 3)]      # a plate's gap above the brick
    un, pieces = LS.unheld(ps)
    assert un == [1, 2] and pieces == 3


def test_hanging_under_a_part_holds():
    ps = [part(3001, 0, 0, 0, 2, 2, 3), part(3001, 0, 0, 3, 6, 2, 3), part(3024, 5, 0, 2, 1, 1, 1)]
    assert LS.unheld(ps) == ([], 1)


def test_smooth_tops_hold_nothing():
    for pid in (3068, 98100, 59900):
        ps = [part(pid, 0, 0, 0, 2, 2, 3), part(3022, 0, 0, 3, 2, 2, 1)]
        assert LS.unheld(ps)[0] == [1], pid


def test_special_tops():
    assert LS.stud_cells(3943, 4, 4) == {(1, 1), (1, 2), (2, 1), (2, 2)}
    assert (1, 1) not in LS.stud_cells(87081, 4, 4) and len(LS.stud_cells(87081, 4, 4)) == 12
    # rounded corners as the gallery meshes have them: 79491 toward +x+y, 30357 toward +x-y at yaw 0
    assert LS.stud_cells(79491, 2, 2, 0) == {(0, 0), (1, 0), (0, 1)}
    assert LS.stud_cells(79491, 2, 2, 90) == {(0, 0), (1, 0), (1, 1)}
    assert LS.stud_cells(79491, 2, 2, 180) == {(1, 0), (0, 1), (1, 1)}
    assert LS.stud_cells(79491, 2, 2, 270) == {(0, 0), (0, 1), (1, 1)}
    assert (2, 0) not in LS.stud_cells(30357, 3, 3, 0) and len(LS.stud_cells(30357, 3, 3, 0)) == 8
    assert (2, 2) not in LS.stud_cells(30357, 3, 3, 90)


def test_quarter_yaw_table_points_outward():
    import lego_build as LB
    for part, table in LB.QY_BY_PART.items():
        for side, yaw in table.items():
            assert LS.quarter_side(part, yaw) == side, (part, side, yaw)
    # a 4x4 disc of 79491 around (2, 2): every inner cell keeps its stud, the outer corners are round
    for (sx, sy), yaw in LB.QY.items():
        studs = LS.stud_cells(79491, 2, 2, yaw)
        inner = (0 if sx > 0 else 1, 0 if sy > 0 else 1)
        assert inner in studs


def test_grid_part_from_world_box():
    p = LS.grid_part(3001, (8, 8, 100), (72, 40, 122.8), 0.0, (-8, -8, 100))
    assert p["cells"] == {(x, y) for x in range(1, 5) for y in range(1, 3)} and p["z"] == 0 and p["h"] == 3
    stick = LS.grid_part(64644, (17.6, 1.6, 106.4), (30.4, 14.4, 141.9), 0.0, (-8, -8, 100))
    assert stick["cells"] == {(2, 1)} and stick["z"] == 1 and stick["h"] == 5


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("ok  ", t.__name__)
    print(f"{len(tests)}/{len(tests)} passed")
