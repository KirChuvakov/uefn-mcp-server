"""How Brick Editor parts connect: which cells of a part carry studs on top, and which parts are held.

Pure Python (no `unreal`), used by lego_listener.py and by the offline tests.

A part on the grid is a footprint of cells (studs) and a height in plates. Two parts are connected when one sits
directly on the other (its bottom at the other's top) and the upper one covers at least one cell where the lower one
has a stud. A part is held when a chain of such connections leads to the lowest layer of the model. Side contact
holds nothing.
"""
from typing import Dict, Iterable, List, Set, Tuple

# parts with a smooth top: tiles, cones, domes, spheres. Nothing can be put on them.
NO_STUDS = {
    3068, 3069, 3070, 63864, 2431, 6636, 87079, 26603, 14719, 69729, 4162, 98138, 14769, 25269, 27925, 22385,
    66857, 67095, 24246, 1748, 2412,                 # tiles
    98100, 59900, 6233, 14918, 3262, 6908, 20953,    # domes, cones, spheres (a single centre knob is not on the grid)
    24866,                                           # flower
}
# studs only on the middle 2x2 (rocket step 4x4), or all but the middle 2x2 (round 4x4 brick with a hole)
CENTRE_ONLY = {3943}
RING_ONLY = {87081}
# quarter circles: no stud on the rounded corner cell. The value is the side (sign x, sign y) the rounded corner
# faces at yaw 0, measured on the gallery meshes (UEFN 44.00): 79491 rounds toward +x+y, 30357 toward +x-y.
QUARTER = {79491: (1, 1), 30357: (1, -1)}


def quarter_side(part: int, yaw: int = 0) -> Tuple[int, int]:
    """The side (sign x, sign y) a quarter circle's rounded corner faces after a yaw (UE: +90 turns +x to +y)."""
    sx, sy = QUARTER[part]
    for _ in range(int(round(yaw / 90.0)) % 4):
        sx, sy = -sy, sx
    return sx, sy


def stud_cells(part: int, w: int, d: int, yaw: int = 0) -> Set[Tuple[int, int]]:
    """Cells (i, j) of a w x d footprint (as placed, after yaw) that carry a stud on top."""
    full = {(i, j) for i in range(w) for j in range(d)}
    if part in NO_STUDS:
        return set()
    if part in CENTRE_ONLY:
        return {(i, j) for (i, j) in full if 0 < i < w - 1 and 0 < j < d - 1}
    if part in RING_ONLY:
        return {(i, j) for (i, j) in full if not (0 < i < w - 1 and 0 < j < d - 1)}
    if part in QUARTER:
        sx, sy = quarter_side(part, yaw)
        return full - {(w - 1 if sx > 0 else 0, d - 1 if sy > 0 else 0)}
    return full


def unheld(parts: List[dict]) -> Tuple[List[int], int]:
    """parts: dicts with 'cells' (set of (x, y)), 'z' (bottom, plates), 'h' (plates), 'studs' (set of (x, y)).
    Returns the indexes of parts with no stud chain to the lowest layer, and the number of separate pieces."""
    n = len(parts)
    if not n:
        return [], 0
    z_min = min(p["z"] for p in parts)
    by_top: Dict[Tuple[int, int, int], List[int]] = {}
    for i, p in enumerate(parts):
        for c in p["studs"]:
            by_top.setdefault((c[0], c[1], p["z"] + p["h"]), []).append(i)
    adj: List[Set[int]] = [set() for _ in range(n)]
    for i, p in enumerate(parts):
        for c in p["cells"]:
            for j in by_top.get((c[0], c[1], p["z"]), ()):
                if j != i:
                    adj[i].add(j)
                    adj[j].add(i)
    comp = [-1] * n
    pieces = 0
    for s in range(n):
        if comp[s] >= 0:
            continue
        stack, comp[s] = [s], pieces
        while stack:
            k = stack.pop()
            for m in adj[k]:
                if comp[m] < 0:
                    comp[m] = pieces
                    stack.append(m)
        pieces += 1
    grounded = {comp[i] for i, p in enumerate(parts) if p["z"] == z_min}
    return [i for i in range(n) if comp[i] not in grounded], pieces


def grid_part(part: int, lo: Iterable[float], hi: Iterable[float], yaw: float, origin: Iterable[float],
              stud: float = 16.0, plate: float = 6.4) -> dict:
    """A part from its world box (cm). `origin` is a grid corner; `yaw` the part's yaw in degrees."""
    lo, hi, o = list(lo), list(hi), list(origin)
    x0, x1 = round((lo[0] - o[0]) / stud), round((hi[0] - o[0]) / stud)
    y0, y1 = round((lo[1] - o[1]) / stud), round((hi[1] - o[1]) / stud)
    x1, y1 = max(x1, x0 + 1), max(y1, y0 + 1)
    z = round((lo[2] - o[2]) / plate)
    h = max(1, round((hi[2] - lo[2]) / plate - 0.25))   # the stud on top does not count
    w, d = x1 - x0, y1 - y0
    yaw_q = int(round(yaw / 90.0)) % 4 * 90
    return {"part": part, "cells": {(x0 + i, y0 + j) for i in range(w) for j in range(d)}, "z": z, "h": h,
            "studs": {(x0 + i, y0 + j) for (i, j) in stud_cells(part, w, d, yaw_q)}}
