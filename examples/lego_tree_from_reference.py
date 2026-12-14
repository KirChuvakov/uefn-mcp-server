"""A LEGO tree from a reference picture: an example shape for lego_build_bricks.

The reference: a stylised tree with a massive twisted trunk, roots sprawling over a pale boulder, limbs going up
and out like a hand, and the foliage as upright light-green columns with darker feet. The shape is written as
voxel layers (one brick high each) plus a few parts on top; lego_build lays the layers out in bonded bricks that
are all held by studs. Built and tuned with an artist; see docs/lego.md, "Build from a shape".

How a shape is put together, so you can write your own:
- Rock or base first, from the ground (z 0) up, each layer a little smaller (ellipse_ring with some wobble).
- Roots one layer above the rock, only over rock cells: a root over bare ground would have nothing to sit on.
- Trunk: a disc per layer whose centre wanders a little (lean) and whose colour streaks turn with height (twist).
- Limbs: from the trunk top to each column's foot, one layer up at a time, the disc smeared along the way so
  each layer overlaps the one below (that overlap is what the studs hold).
- Columns: a disc per layer, the foot in a darker green, a 98100 dome on top.
- Colours: Brick Editor presets only (lego_inspect_bricks warns otherwise).

Usage:
    python examples/lego_tree_from_reference.py palm    shape_palm.json
    python examples/lego_tree_from_reference.py bouquet shape_bouquet.json
then lego_build_bricks(outliner_folder="Trees/Spire_Palm", origin_cm=[x, y, z], shape_file=".../shape_palm.json").
"""
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lego_build as LB  # noqa: E402

# Brick Editor preset colours used here
TAN, LIGHT_NOUGAT, MEDIUM_NOUGAT = 5, 283, 312
DARK_BROWN, REDDISH_BROWN, DARK_ORANGE, NOUGAT = 308, 192, 38, 18
LIME, OLIVE = 119, 330

# limbs: (dx, dy from the trunk top in studs, layer the limb ends on, column height in layers, column radius)
LIMBS = {
    # wide columns at least 5 studs apart, thin ones in the gaps: an open hand
    "palm": [(-9, 0, 14, 4, 1.6), (-4, -1, 16, 6, 1.6), (1, 1, 18, 6, 1.6), (6, -1, 16, 5, 1.6), (10, 1, 14, 4, 1.6),
             (-7, 3, 14, 3, 1.2), (-2, 4, 15, 4, 1.2), (4, 4, 15, 3, 1.2), (-1, -4, 15, 4, 1.2), (8, -4, 13, 3, 1.2)],
    # tighter and taller: a bouquet
    "bouquet": [(-5, 1, 15, 6, 1.6), (0, -2, 17, 7, 1.6), (5, 1, 16, 6, 1.6), (-1, 4, 16, 5, 1.6),
                (-3, -3, 14, 4, 1.2), (3, -4, 15, 5, 1.2), (-8, -2, 13, 4, 1.2), (8, -1, 13, 3, 1.2),
                (3, 5, 14, 4, 1.2)],
}
LEAN = {"palm": (0.6, 0.5), "bouquet": (1.0, 0.4)}
SEEDS = {"palm": 21, "bouquet": 23}


def spire(variant: str = "palm"):
    """(layers, bricks) for lego_build.build."""
    rng = random.Random(SEEDS[variant])
    cx, cy = 12, 10
    grid = {}   # layer index -> {(x, y): colour}

    def put(L, c, col):
        grid.setdefault(L, {})[c] = col

    # rock: four layers, light stone in patches, a darker rim on the two bottom layers
    top = {}
    for L, (rx, ry, ox, oy) in enumerate([(8.5, 6.5, 0, 0), (8.5, 6.5, 0, 0), (7.2, 5.6, 0.4, 0.2), (5.6, 4.4, 0.5, 0.2)]):
        for c in LB.ellipse_ring(cx + ox, cy + oy, rx, ry, wobble=0.13, phase=L * 1.3):
            u, v = (c[0] + 0.5 - cx - ox) / rx, (c[1] + 0.5 - cy - oy) / ry
            col = TAN if (c[0] // 3 + c[1] // 2 + L) % 3 == 0 else LIGHT_NOUGAT
            put(L, c, MEDIUM_NOUGAT if L < 2 and u * u + v * v > 0.7 else col)
            top[c] = L
    # roots: thick near the trunk, sprawling to the rock's edge
    for i in range(7):
        a = 2 * math.pi * i / 7 + rng.uniform(-0.3, 0.3)
        end, r, col = rng.uniform(8.5, 10.5), 2.0, DARK_BROWN if i % 2 else REDDISH_BROWN
        while r < end:
            c = (int(math.floor(cx + r * math.cos(a))), int(math.floor(cy + r * math.sin(a) * 0.85)))
            if c not in top:
                break
            put(top[c] + 1, c, col)
            if r < 4.5:
                side = (int(math.floor(cx + r * math.cos(a) - 0.9 * math.sin(a))),
                        int(math.floor(cy + r * math.sin(a) * 0.85 + 0.9 * math.cos(a))))
                if side in top:
                    put(top[side] + 1, side, col)
            r += 0.45
    # trunk: twisted, streaks of browns turning with height
    streaks = (DARK_BROWN, REDDISH_BROWN, DARK_BROWN, DARK_ORANGE, NOUGAT)
    lean = LEAN[variant]
    for k, L in enumerate(range(4, 11)):
        rr = (3.3, 2.9, 2.6, 2.4, 2.4, 2.6, 2.9)[k]
        tcx, tcy = cx + lean[0] * math.sin(k * 0.9), cy + lean[1] * math.cos(k * 0.7)
        for c in LB.disc_cells(tcx, tcy, rr):
            ang = math.atan2(c[1] + 0.5 - tcy, c[0] + 0.5 - tcx) + k * 0.55
            put(L, c, streaks[int((ang + math.pi) / (2 * math.pi) * 5) % 5])
    tx, ty = tcx, tcy
    # limbs and columns
    caps = []
    for (dx, dy, end_layer, height, radius) in LIMBS[variant]:
        n, col = end_layer - 10, rng.choice((DARK_BROWN, REDDISH_BROWN))
        for s in range(1, n + 1):
            for q in range(5):
                t = (s - 1 + q / 4) / n
                for c in LB.disc_cells(tx + dx * t, ty + dy * t, 1.0):
                    put(10 + s, c, col)
        ccx, ccy = round(tx + dx), round(ty + dy)   # column centred on a stud corner
        for j in range(height):
            r = radius if 0 < j < height - 1 else 1.2
            for c in LB.disc_cells(ccx, ccy, r):
                put(end_layer + 1 + j, c, OLIVE if j == 0 else LIME)
        caps.append([98100, LIME, ccx - 1, ccy - 1, 3 * (end_layer + 1 + height), 0])
    layers = [{"z": 3 * L, "cells": [[x, y, col] for (x, y), col in sorted(cells.items())]}
              for L, cells in sorted(grid.items())]
    return layers, caps


if __name__ == "__main__":
    variant = sys.argv[1] if len(sys.argv) > 1 else "palm"
    layers, bricks = spire(variant)
    plan = LB.build(layers, bricks, seed=SEEDS[variant])
    print(f"{variant}: {len(plan['bricks'])} parts, uncovered {sum(plan['uncovered'].values())}, "
          f"refused {len(plan['refused'])}, dropped {plan['dropped']}, unheld {plan['unheld']}, pieces {plan['pieces']}")
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            json.dump({"layers": layers, "bricks": bricks, "seed": SEEDS[variant]}, f)
        print("shape written to", os.path.abspath(sys.argv[2]))
