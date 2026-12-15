"""Lay out a LEGO model on the stud grid so that every part is held by studs (pure Python, no unreal).

A model is a list of specs (part, colour, x, y, z, yaw): x, y in studs, z in plates (a brick is 3), yaw 0 or 90,
(x, y) the footprint's min corner. Model.put refuses a part that would overlap another or that no stud holds:
it must sit on a stud of a part whose top is at its bottom, or hang on its own studs under a part above
(z == 0 is the ground). brickify covers a voxel layer with bricks that bind the bricks below, the way a real
build bonds its rows. Used by the lego_build_bricks tool (lego_tools.py); see docs/lego.md.
"""

import math
import random
from typing import Dict, Iterable, List, Optional, Tuple

import lego_studs as LS

# w (studs along x), d (along y), h (plates, stud not counted) of each part at yaw 0, as the gallery mesh lies
SIZE: Dict[int, Tuple[int, int, int]] = {
    # plates
    3024: (1, 1, 1), 6141: (1, 1, 1), 3023: (1, 2, 1), 3623: (1, 3, 1), 3710: (1, 4, 1), 3666: (1, 6, 1),
    3460: (1, 8, 1), 3022: (2, 2, 1), 4032: (2, 2, 1), 3020: (2, 4, 1), 3795: (2, 6, 1), 3034: (2, 8, 1),
    3031: (4, 4, 1), 41539: (8, 8, 1), 79491: (2, 2, 1), 30357: (3, 3, 1),
    # bricks
    3005: (1, 1, 3), 3062: (1, 1, 3), 59900: (1, 1, 3), 3004: (1, 2, 3), 3622: (1, 3, 3), 3010: (1, 4, 3),
    3009: (1, 6, 3), 3003: (2, 2, 3), 6143: (2, 2, 3), 98100: (2, 2, 3), 3002: (2, 3, 3), 3001: (2, 4, 3),
    44237: (2, 6, 3), 93888: (2, 8, 3), 87081: (4, 4, 3), 64644: (1, 1, 5), 6233: (3, 3, 6), 3943: (4, 4, 6),
}
# quarter circles 79491 / 30357: the yaw that turns the round edge toward a quadrant (sign x, sign y).
# The two parts round different corners at yaw 0 (lego_studs.QUARTER), so the table is per part.
QY_BY_PART = {p: {LS.quarter_side(p, y): y for y in (0, 90, 180, 270)} for p in LS.QUARTER}
QY = QY_BY_PART[79491]
# bricks brickify may use, biggest first: (part, w, d) at yaw 0
FILL_BRICKS = [(93888, 2, 8), (44237, 2, 6), (3001, 2, 4), (3002, 2, 3), (3009, 1, 6), (3003, 2, 2), (3010, 1, 4),
               (3622, 1, 3), (3004, 1, 2), (3062, 1, 1)]

Spec = Tuple[int, int, int, int, int, int]


class Model:
    def __init__(self):
        self.specs: List[Spec] = []
        self.occ: Dict[tuple, int] = {}      # (x, y, z plate) -> part index
        self.top: Dict[tuple, int] = {}      # (x, y, z): a part has a stud at (x, y) with its top at z
        self.bottom: Dict[tuple, int] = {}   # (x, y, z): a part's bottom at z covers (x, y)

    @staticmethod
    def geo(part: int, x: int, y: int, z: int, yaw: int):
        if part not in SIZE:
            raise ValueError(f"part {part} is not in lego_build.SIZE")
        w, d, h = SIZE[part]
        if yaw % 180:
            w, d = d, w
        cells = [(x + i, y + j) for i in range(w) for j in range(d)]
        studs = [(x + i, y + j) for (i, j) in LS.stud_cells(part, w, d, yaw)]
        return cells, studs, h

    def free(self, part, x, y, z, yaw=0) -> bool:
        cells, _, h = self.geo(part, x, y, z, yaw)
        return not any((c[0], c[1], z + k) in self.occ for c in cells for k in range(h))

    def held(self, part, x, y, z, yaw=0) -> bool:
        if z == 0:
            return True
        cells, studs, h = self.geo(part, x, y, z, yaw)
        return (any((c[0], c[1], z) in self.top for c in cells)
                or any((s[0], s[1], z + h) in self.bottom for s in studs))

    def put(self, part, color, x, y, z, yaw=0) -> bool:
        x, y, z, yaw = int(x), int(y), int(z), int(yaw) % 360
        if yaw % 90:
            raise ValueError(f"part {part}: yaw {yaw} is not a 90-degree step")
        if not self.free(part, x, y, z, yaw) or not self.held(part, x, y, z, yaw):
            return False
        self._add((int(part), int(color), x, y, z, yaw))
        return True

    def _add(self, spec: Spec):
        part, _, x, y, z, yaw = spec
        cells, studs, h = self.geo(part, x, y, z, yaw)
        i = len(self.specs)
        for c in cells:
            for k in range(h):
                self.occ[(c[0], c[1], z + k)] = i
            self.bottom[(c[0], c[1], z)] = i
        for s in studs:
            self.top[(s[0], s[1], z + h)] = i
        self.specs.append(spec)

    def check(self):
        """(indexes of unheld parts, number of stud-connected pieces), the same rule as lego_inspect_bricks."""
        parts = []
        for (part, _, x, y, z, yaw) in self.specs:
            cells, studs, h = self.geo(part, x, y, z, yaw)
            parts.append({"cells": set(cells), "z": z, "h": h, "studs": set(studs)})
        return LS.unheld(parts)

    def keep_main(self) -> int:
        """Drop every part outside the biggest stud-connected piece; returns how many were dropped."""
        n, by = len(self.specs), {}
        geo = [self.geo(p, x, y, z, yaw) + (z,) for (p, _, x, y, z, yaw) in self.specs]
        for i, (_, studs, h, z) in enumerate(geo):
            for s in studs:
                by.setdefault((s[0], s[1], z + h), []).append(i)
        adj = [set() for _ in range(n)]
        for i, (cells, _, _, z) in enumerate(geo):
            for c in cells:
                for j in by.get((c[0], c[1], z), ()):
                    adj[i].add(j)
                    adj[j].add(i)
        comp, k = [-1] * n, 0
        for s0 in range(n):
            if comp[s0] >= 0:
                continue
            stack, comp[s0] = [s0], k
            while stack:
                a = stack.pop()
                for b in adj[a]:
                    if comp[b] < 0:
                        comp[b] = k
                        stack.append(b)
            k += 1
        if k <= 1:
            return 0
        main = max(range(k), key=comp.count)
        keep = [sp for i, sp in enumerate(self.specs) if comp[i] == main]
        dropped = n - len(keep)
        self.specs, self.occ, self.top, self.bottom = [], {}, {}, {}
        for sp in keep:
            self._add(sp)
        return dropped


def brickify(m: Model, cells: Dict[tuple, int], z: int, rng: random.Random) -> Dict[tuple, int]:
    """Cover `cells` ({(x, y): colour}) at plate height z with bricks, one colour each, every brick held by
    studs. Prefers big bricks that bind several bricks below and bridge air. Returns the cells left uncovered."""
    rem = {c: col for c, col in cells.items() if (c[0], c[1], z) not in m.occ}
    while True:
        best, best_s = None, -1.0
        for (x, y), col in rem.items():
            for part, w0, d0 in FILL_BRICKS:
                for yaw in ((0, 90) if w0 != d0 else (0,)):
                    w, d = (d0, w0) if yaw else (w0, d0)
                    cs = [(x + i, y + j) for i in range(w) for j in range(d)]
                    if any(rem.get(c) != col for c in cs):
                        continue
                    if not m.held(part, x, y, z, yaw) or not m.free(part, x, y, z, yaw):
                        continue
                    below = {m.top.get((c[0], c[1], z)) for c in cs} - {None}
                    air = sum(1 for c in cs if (c[0], c[1], z) not in m.top)
                    s = len(cs) * 4 + len(below) * 7 + air * 9 + rng.random()
                    if s > best_s:
                        best, best_s = (part, x, y, yaw, col, cs), s
        if not best:
            return rem
        part, x, y, yaw, col, cs = best
        m.put(part, col, x, y, z, yaw)
        for c in cs:
            rem.pop(c, None)


def disc_cells(cx: float, cy: float, r: float, ry: Optional[float] = None) -> List[tuple]:
    """Cells whose centre lies in the ellipse around (cx, cy) with radii r (x) and ry (y)."""
    ry = ry or r
    return [(x, y)
            for x in range(int(cx - r) - 1, int(cx + r) + 2)
            for y in range(int(cy - ry) - 1, int(cy + ry) + 2)
            if ((x + 0.5 - cx) / r) ** 2 + ((y + 0.5 - cy) / ry) ** 2 <= 1.0]


def build(layers: Iterable[dict] = (), bricks: Iterable[list] = (), seed: int = 1, keep_main: bool = True) -> dict:
    """The tool's entry point.

    layers: [{"z": plates, "cells": [[x, y, colour], ...]}, ...] laid bottom-up as bricks (3 plates high).
    bricks: [[part, colour, x, y, z, yaw], ...] placed after the layers (plates, caps, details), each one
            refused if it would overlap or float.
    Returns {"bricks": specs, "uncovered": {z: n}, "refused": [...], "dropped": n, "unheld": n, "pieces": n}."""
    m, rng = Model(), random.Random(seed)
    uncovered, refused = {}, []
    for layer in sorted(layers, key=lambda L: int(L["z"])):
        z = int(layer["z"])
        cells = {}
        for c in layer.get("cells", []):
            cells[(int(c[0]), int(c[1]))] = int(c[2])
        rem = brickify(m, cells, z, rng)
        if rem:
            uncovered[z] = uncovered.get(z, 0) + len(rem)
    for b in bricks:
        part, col, x, y, z = (int(v) for v in b[:5])
        yaw = int(b[5]) if len(b) > 5 else 0
        try:
            ok = m.put(part, col, x, y, z, yaw)
        except ValueError:   # a part missing from SIZE, or a yaw off 90-degree steps
            ok = False
        if not ok:
            refused.append([part, col, x, y, z, yaw])
    dropped = m.keep_main() if keep_main else 0
    unheld, pieces = m.check()
    return {"bricks": [list(s) for s in m.specs], "uncovered": uncovered, "refused": refused,
            "dropped": dropped, "unheld": len(unheld), "pieces": pieces}


def ellipse_ring(cx: float, cy: float, rx: float, ry: float, wobble: float = 0.0, phase: float = 0.0) -> List[tuple]:
    """Cells of a lumpy ellipse (wobble 0..0.2 bends the outline), for rocks and bases."""
    out = []
    for (x, y) in disc_cells(cx, cy, rx + 1, ry + 1):
        u, v = (x + 0.5 - cx) / rx, (y + 0.5 - cy) / ry
        th = math.atan2(v, u)
        if u * u + v * v <= (1 + wobble * math.sin(3 * th + phase) + wobble * 0.5 * math.sin(5 * th + 1)) ** 2:
            out.append((x, y))
    return out
