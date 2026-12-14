"""LEGO Brick Editor tools: Kragle bricks into static meshes without the editor dialog.

The work runs in UEFN (lego_listener.py). Flow, in docs/lego.md:
1. lego_kragle (one model) or lego_kragle_batch (one model per World Outliner subfolder) kragle into a
   staging folder, check each mesh against its bricks and place a preview with a picture.
2. The user looks at the whole batch and names the models that are right.
3. lego_kragle_accept takes those names: it checks their bricks again, kragles them into the final
   folder, checks those meshes, and only then deletes their staging mesh and preview. Models still
   being fixed keep their staging; lego_kragle_discard drops the ones not wanted.
"""

import json
import time
from typing import Callable, List, Optional, Union

import lego_build
from tool_tags import experimental

RESULT_POLL_SEC = 2.0


def register(mcp, send: Callable[..., dict]) -> None:
    """Add the LEGO tools. `send(command, params, timeout, min_protocol)` is mcp_server._send_command."""

    def call(command: str, params: Optional[dict] = None, timeout: float = 60.0) -> dict:
        return send(command, params or {}, timeout, None)

    def long_call(command: str, params: dict, result_key: str, wait_sec: float) -> dict:
        """Kragle can outlast the listener's 30 s HTTP wait; the command still finishes on the editor's
        main thread and keeps its report, which lego_kragle_result returns."""
        try:
            return call(command, params, timeout=wait_sec)
        except (RuntimeError, TimeoutError) as e:
            if "timed out" not in str(e).lower():
                raise
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            time.sleep(RESULT_POLL_SEC)
            try:
                rep = call("lego_kragle_result", {"key": result_key}, timeout=40.0)
            except (RuntimeError, TimeoutError) as e:
                if "timed out" in str(e).lower():
                    continue   # the editor is still busy with the Kragle
                raise
            if not rep.get("pending"):
                return rep
        raise TimeoutError(f"{command} gave no result within {wait_sec:.0f}s; ask lego_kragle_staged later")

    @mcp.tool()
    def lego_inspect_bricks(source: str = "selected", outliner_folder: str = "",
                            labels: Optional[List[str]] = None) -> str:
        """Check Brick Editor bricks without kragling them: parts and colours used, and the problems
        that would make a bad or rejected mesh (scale other than 1, colour ids missing from the LEGO
        colour table, duplicates, rotation off 90-degree steps, off the stud grid, overlaps).

        Args:
            source: 'selected' (the editor selection), 'outliner_folder' or 'labels'.
            outliner_folder: World Outliner folder path for source='outliner_folder' (subfolders included).
            labels: Actor labels for source='labels'.
        """
        return json.dumps(call("lego_inspect_bricks", {"source": source, "outliner_folder": outliner_folder,
                                                       "labels": labels or []}), indent=2)

    @mcp.tool()
    def lego_build_bricks(outliner_folder: str, origin_cm: List[float],
                          layers: Optional[List[dict]] = None, bricks: Optional[List[List[int]]] = None,
                          shape_file: str = "", seed: int = 1, replace: bool = True, pictures: bool = True) -> str:
        """Build a LEGO model from a shape: voxel layers become bricks that bind the row below (like a real
        build), then extra parts go on top; every part is held by studs, nothing overlaps or floats. The
        bricks are placed as Brick Editor bricks in a World Outliner folder, checked like lego_inspect_bricks,
        and three pictures are taken (front, angle, back) into %TEMP%/uefn_lego. Needs one Brick Editor brick
        anywhere in the level to copy. Workflow and part sizes: docs/lego.md, "Build from a shape".

        Grid: x, y in studs (16 cm), z in plates (6.4 cm; a brick is 3). Yaw 0 or 90. (x, y) is the
        footprint's min corner. Colours must be Brick Editor presets (lego_inspect_bricks warns otherwise).

        Args:
            outliner_folder: e.g. "Trees/Oak_V1"; one folder per model (lego_kragle_batch kragles per folder).
            origin_cm: world [x, y, z] of grid (0, 0, 0).
            layers: [{"z": plates, "cells": [[x, y, colour], ...]}, ...], each filled one brick high, bottom up.
                Cells the bricks cannot cover while held are left out and counted in "uncovered".
            bricks: [[part, colour, x, y, z, yaw], ...] placed after the layers (plates, caps, leaves,
                details); one that would float or overlap is refused and listed.
            shape_file: path to a JSON file {"layers": [...], "bricks": [...], "seed": n} instead of the two
                lists (a big shape; examples/lego_tree_from_reference.py writes one).
            seed: brick choice seed; another seed gives another bond pattern of the same shape.
            replace: delete the bricks already in that folder first (only that folder).
            pictures: take the three pictures.
        """
        if shape_file:
            with open(shape_file, encoding="utf-8") as f:
                shape = json.load(f)
            layers, bricks, seed = shape.get("layers", []), shape.get("bricks", []), int(shape.get("seed", seed))
        plan = lego_build.build(layers or [], bricks or [], seed=seed)
        if not plan["bricks"]:
            return json.dumps({"ok": False, "error": "nothing to place", **plan})
        rep = call("lego_place_bricks", {"bricks": plan["bricks"], "origin": list(origin_cm),
                                         "outliner_folder": outliner_folder, "replace": replace,
                                         "pictures": pictures}, timeout=300.0)
        rep["layout"] = {k: plan[k] for k in ("uncovered", "refused", "dropped", "unheld", "pieces")}
        return json.dumps(rep, indent=2)

    @mcp.tool()
    def lego_kragle(name: str, source: str = "selected", outliner_folder: str = "",
                    labels: Optional[List[str]] = None, preview: bool = True, wait_sec: float = 600.0) -> str:
        """Kragle one set of Brick Editor bricks into /<project>/LegoKragle_Staging/SM_<name>, without the
        "Kragle As Static Mesh..." dialog. The bricks stay. The mesh is checked against them: bounds equal
        within 0.2 cm (nothing scaled, shifted or distorted), the same colours, triangles, collision.
        A preview actor LEGO_PREVIEW_SM_<name> is placed next to the bricks and `image` is a PNG of both.
        Show the result to the user; the final mesh comes from lego_kragle_accept once they approve.

        Args:
            name: Mesh name without the SM_ prefix (letters, digits, _).
            source: 'selected', 'outliner_folder' or 'labels'.
            outliner_folder: World Outliner folder path for source='outliner_folder'.
            labels: Actor labels for source='labels'.
            preview: Place the preview actor and take the picture.
            wait_sec: How long to wait for a big model.
        """
        return json.dumps(long_call("lego_kragle", {"name": name, "source": source, "outliner_folder": outliner_folder,
                                                    "labels": labels or [], "preview": preview},
                                    name[3:] if name.startswith("SM_") else name, wait_sec), indent=2)

    @mcp.tool()
    def lego_kragle_batch(parent_folder: str, preview: bool = True, wait_sec: float = 1800.0) -> str:
        """Kragle many models at once: every World Outliner subfolder of parent_folder is one model,
        staged as SM_<subfolder>. Each is checked like lego_kragle; previews go in one row beyond all
        the bricks and each has its own picture. Show the whole batch to the user, then accept the
        approved names together with lego_kragle_accept.

        Args:
            parent_folder: World Outliner folder whose subfolders hold one model each.
            preview: Place preview actors and take pictures.
            wait_sec: How long to wait for the whole batch.
        """
        return json.dumps(long_call("lego_kragle_batch", {"parent_folder": parent_folder, "preview": preview},
                                    "batch", wait_sec), indent=2)

    @mcp.tool()
    def lego_kragle_staged() -> str:
        """Models waiting for approval in the staging folder, and their preview actors."""
        return json.dumps(call("lego_kragle_staged"), indent=2)

    @mcp.tool(**experimental("Accept LEGO Kragle results"))
    def lego_kragle_accept(names: Union[List[str], str], dest_folder: str = "", overwrite: bool = False,
                           replace_bricks: bool = False, save: bool = True, wait_sec: float = 1800.0) -> str:
        """[experimental] Ask the user to confirm before each call. Make the final meshes for the models
        the user approved, then clean up their staging.

        For each name: refuse if its bricks changed since the preview or fail the brick checks; kragle
        them into dest_folder/SM_<name>; check that mesh against the bricks again (size, position,
        colours); only when it passes, save it and delete that model's staging mesh and preview actor.
        Models not named, and models that fail, keep their staging.

        Args:
            names: Approved model names (list, or a comma-separated string).
            dest_folder: Content folder for the final meshes; default /<project>/LegoKragle.
            overwrite: Rebuild an existing SM_<name> in place (actors using it update). Off = refuse.
            replace_bricks: Put the final mesh where the bricks are and delete the bricks (undoable
                with Ctrl+Z, not after a save). Off = the bricks stay.
            save: Save each final mesh asset.
            wait_sec: How long to wait.
        """
        return json.dumps(long_call("lego_kragle_accept", {"names": names, "dest_folder": dest_folder,
                                                           "overwrite": overwrite, "replace_bricks": replace_bricks,
                                                           "save": save}, "accept", wait_sec), indent=2)

    @mcp.tool(**experimental("Discard LEGO Kragle staging"))
    def lego_kragle_discard(names: Optional[Union[List[str], str]] = None) -> str:
        """[experimental] Ask the user to confirm before each call. Delete staged meshes and their
        preview actors (never final meshes or bricks).

        Args:
            names: Model names to drop; empty = every staged model.
        """
        return json.dumps(call("lego_kragle_discard", {"names": names or []}), indent=2)
