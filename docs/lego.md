# LEGO Brick Editor: build models and Kragle them without the dialog

`lego_tools.py` (MCP side) and `lego_listener.py` (runs in UEFN) turn Brick Editor bricks into static meshes
the way the editor's **Kragle As Static Mesh...** button does, without the modal dialog. They work in
batches: many models are staged and checked, the user approves the batch, and only then are the final meshes made
and the drafts deleted. `lego_build_bricks` builds a model from a shape (for example one drawn from a reference
picture) in bricks that are all held by studs. Verified live on UEFN 44.00 (LEGO template).

## Rules for every model (hard)

1. **Never a one-to-one copy.** A reference is for mood and shape: build your own take on it, never the same
   model part for part. Do not take real LEGO sets (released, announced, LEGO Ideas, BrickLink designer sets) or
   other people's MOCs as references at all; Epic's LEGO brand rules forbid recreating sets, and a close copy of
   someone's MOC is their work. Islands that break the brand rules are removed and lose their payouts.
2. **Only the Brick Editor's palette.** Every colour must be one of the presets UEFN offers
   (`/AtomFramework/Materials/Tools/DT_MaterialColors_AtomEditorMode`, 42 colours). Never a colour id from the wider
   LEGO table, never a new material. `lego_build_bricks` refuses such a colour before placing anything, and
   `lego_inspect_bricks` / Kragle report it as an error.
3. **Gallery parts as they are:** scale 1, turned only in 90° steps, on the stud grid, no part inside another.
4. **Held by studs, one piece:** every part sits on studs of a part below or hangs on its own studs under a part
   above, down to the lowest layer. Side contact holds nothing; nothing floats.
5. **Epic's validator passes:** before handing a level over, validate it (see "Epic's validator" below).

## Epic's validator

UEFN carries Epic's LEGO validators (`LimeAtomValidation_*`: overlap, scale, materials; `AtomActorValidator_*`).
They run on the level, not on single actors:

```python
sub = unreal.get_editor_subsystem(unreal.EditorValidatorSubsystem)
res, errors, warnings = sub.is_object_valid(unreal.EditorLevelLibrary.get_editor_world(),
                                            unreal.DataValidationUsecase.SAVE)
```

`VALID` with no messages means the LEGO checks found nothing. A deliberate overlap and a 1.5x scaled brick turn
it `INVALID` with "LEGO® ... found N issues", so the check is live. Epic's validator does **not** check colours
against the palette, and does not check that parts are held by studs: our own checks do.

## Tools

| Tool | What it does |
|---|---|
| `lego_build_bricks` | Builds a model from a shape (voxel layers plus extra parts) as Brick Editor bricks in an Outliner folder, every part held by studs; checks them and takes three pictures. See "Build from a shape". |
| `lego_inspect_bricks` | Checks bricks without kragling: parts, colours, and problems (see the checks below). |
| `lego_kragle` | One model to `/<project>/LegoKragle_Staging/SM_<name>`, checked, with a preview actor beside the bricks and a PNG. |
| `lego_kragle_batch` | One model per World Outliner subfolder of a parent folder, named after the subfolder. Previews go in one row beyond all the bricks, each with its own PNG. |
| `lego_kragle_staged` | What is waiting for approval. |
| `lego_kragle_accept` [experimental] | For the approved names: check the bricks again, kragle into the final folder (default `/<project>/LegoKragle`), check that mesh, save it, then delete that model's draft and preview. |
| `lego_kragle_discard` [experimental] | Deletes drafts and previews. Final meshes and bricks are never touched. |

Bricks are picked by `source`: `selected` (the editor selection), `outliner_folder` (a World Outliner folder,
subfolders included), or `labels`.

## Build from a shape

`lego_build_bricks` lays a shape out in bricks the way a real build bonds its rows (`lego_build.py`, pure Python):

- **Grid:** x, y in studs (16 cm), z in plates (6.4 cm; a brick is 3 plates). `(x, y)` is a part's min corner.
  Yaw 0 or 90. Footprints at yaw 0 are in `lego_build.SIZE`; most gallery bricks lie long along Y (3001 is 2 wide
  in x and 4 long in y).
- **layers:** `[{"z": plates, "cells": [[x, y, colour], ...]}]`, each filled one brick high, bottom up. A brick
  gets one colour, prefers to bind several bricks below, and is placed only where studs hold it. Cells that no
  held brick can cover are left out and counted in `uncovered`. Overhangs work one or two studs per layer.
- **bricks:** `[[part, colour, x, y, z, yaw]]` placed after the layers: plates, domes, leaves, details. One that
  would float or overlap is refused and listed in `refused`.
- **shape_file:** the same as a JSON file, for big shapes.
- Parts outside the biggest stud-connected piece are dropped (`dropped`), so the model is always one piece.
- It needs one Brick Editor brick anywhere in the level (new bricks are copies of it with mesh and colour changed).
  `replace=true` clears only the target folder; one Ctrl+Z undoes the whole build.

From a reference picture:
1. Check the reference against rule 1. Write down what makes it read: silhouette, proportions, the 2-3 main
   masses, colours mapped to the palette.
2. Write the shape as layers in a small Python script: a disc or lumpy ellipse per layer for rocks, trunks and
   columns (`lego_build.disc_cells`, `ellipse_ring`), runs that climb one layer at a time for limbs and roots (each
   layer must overlap the one below, or there is nothing to hold it). `examples/lego_tree_from_reference.py` is a
   worked example (a twisted trunk on a boulder with upright foliage columns, two variants).
3. Build it in its own folder, look at the three pictures next to the reference, change the shape, build again.
   Two or three variants side by side help the person choose.
4. When the person likes a model: `lego_inspect_bricks` at zero errors and warnings, Epic's validator clean, then
   the batch flow below.

## Flow for a batch

1. Put each model's bricks in its own World Outliner folder under one parent, e.g. `Props/Tree`, `Props/Bench`.
2. Run `lego_kragle_batch(parent_folder="Props")`. Each model gets `SM_<folder>` in the staging folder, its
   checks, a `LEGO_PREVIEW_SM_<folder>` actor and a picture.
3. The user looks at the batch and names the good ones. Run `lego_kragle_accept(names=[...])`. The models that
   still need work keep their draft. Fix their bricks and run `lego_kragle` for them again; a draft whose bricks
   changed after its preview is refused on accept until it is re-staged.
4. `lego_kragle_discard` drops drafts nobody wants.

`replace_bricks=true` on accept puts the final mesh where the bricks were and deletes the bricks. It is off
by default. The brick list is stored in the final mesh anyway (metadata `LegoKragle.Bricks`:
`[part, colour, x, y, z, roll, pitch, yaw]`, cm and degrees from the mesh origin), so the model can be rebuilt as
bricks later.

## Checks

**Before Kragle (errors block it):** each brick
- is at scale 1;
- has a colour id from the LEGO colour table (an id outside it makes Kragle fail with "Failed to combine actors");
- uses a Brick Editor preset colour (rule 2);
- has a matching AtomPrimitive part;
- is not an exact duplicate of another brick.

**Warnings** (reported, not blocking):
- rotation not in 90° steps;
- off the half-stud / plate grid;
- bricks that interpenetrate by more than a stud;
- parts not held by studs: every part must sit on studs of a part below, or hang on its own studs from a part
  above, in a chain down to the model's lowest layer. Touching from the side holds nothing. The model should also
  be one piece. Rules per part are in `lego_studs.py`:
  - tiles, cones, domes and spheres have no studs on top;
  - the 4x4 rocket step has studs only in its middle 2x2;
  - the round 4x4 brick has none in its middle 2x2;
  - quarter circles have none on the round corner.
  Only parts turned in 90° steps about the vertical are checked;
- actors that are not bricks (skipped).

**After Kragle (errors keep the draft and refuse accept):**
- the mesh bounds placed at the pivot equal the bricks' bounds within 0.2 cm (nothing scaled, shifted or distorted);
- the vertex colours hold exactly the bricks' colour ids;
- the mesh has triangles.

It also reports triangles, LODs, Nanite triangles, collision primitives and materials. The same check runs again
on the final mesh before anything is deleted.

## How it works

- **Brick:** an Actor whose StaticMeshComponent shows `/LimeBasicBrickGallery_Assets/ProcessedMeshes/SM_VX<part>_DECO`.
- **Colour:** the low 9 bits of the float bits of `custom_primitive_data[0]` hold the LEGO colour id. The editor writes `0x49742400 | id`.
- **Kragle:** `AtomModelLibrary.run_model_processors_with_options` runs
  `/AtomFramework/Editor/Processors/KragleStaticMeshProcessor` on an `AtomModel` built in memory.
  - `AtomModelPrimitive` fields are read-only from Python, so each is filled with `import_text`:
    `(Parts=((AtomPrimitive=...,Transforms=(...),PartId=...,ColorSurfaces=((ColorId=...)))),DesignId=...,UUID=...)`.
  - The output folder and name go in the model attributes `KragleSaveDirectory` and `KragleSaveName`, as the
    dialog passes them. The result is `<dir>/SM_<name>`.
- **Processor warnings:** the processor's Blueprint logs `Attempted to access missing property 'none'` (the
  editor's own Kragle does too), and Python raises that after the run. The mesh is made anyway, so the
  asset is what gets checked.
- **Kragled mesh:**
  - materials `MI_Primitive_Standard_VC_LUT_*`;
  - the colour id is baked into vertex colour R (past 255 it spills into G);
  - 6 LODs, Nanite enabled.
- **Long runs:** the listener answers HTTP within 30 s. A long Kragle finishes on the editor thread anyway, and the
  MCP tool then reads the stored report (`lego_kragle_result`).
- **Pictures:** a SceneCapture2D renders the bricks and the preview, forced to LOD0 for the shot. The PNGs go to
  `%TEMP%\uefn_lego\`.

## Limits

- Bricks only from the Brick Editor gallery (`SM_VX*_DECO`). Other actors in a folder are skipped.
- LXFML import (AtomModelFactory) is blocked in UEFN.
- Every kragled mesh is a unique asset: memory per model, copies of the same mesh are free.
