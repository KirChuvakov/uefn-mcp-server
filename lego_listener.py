"""LEGO Brick Editor commands for the UEFN listener: place bricks from a grid layout, check them, and Kragle
bricks into one static mesh without the dialog.

Runs inside UEFN (imported by uefn_listener.py, which passes its _register). Verified on UEFN 44.00 in a project
from the LEGO template. How it works and why, in docs/lego.md:

- A Brick Editor brick is an Actor whose StaticMeshComponent shows
  /LimeBasicBrickGallery_Assets/ProcessedMeshes/SM_VX<part:07d>_DECO. Its colour is the low 9 bits
  of custom_primitive_data[0]'s float bits (the LEGO colour id); the editor writes 0x49742400 | id.
- Kragle = the editor's KragleStaticMeshProcessor run on an AtomModel. We build that model in memory
  (AtomModelPrimitive is read-only from Python, so it is filled through import_text) and pass the
  output folder and name in the attributes KragleSaveDirectory / KragleSaveName, which is what the
  "Kragle As Static Mesh..." dialog does. The output is <dir>/SM_<name>.

Flow: lego_kragle / lego_kragle_batch make meshes in a staging folder, check them and place previews.
The user looks at the whole batch; lego_kragle_accept takes the approved names, checks their bricks
again, kragles them into the final folder, checks those meshes, and only then deletes their staging
mesh and preview. Names not approved keep their staging for the next round.
"""

import json
import math
import os
import re
import struct
import tempfile
import uuid
from typing import Callable, Dict, List, Optional

import unreal

import lego_studs

PRIM = "/LimeBasicBrickGallery_Assets/Primitives/VX{0:07d}.VX{0:07d}"
KRAGLE = "/AtomFramework/Editor/Processors/KragleStaticMeshProcessor.KragleStaticMeshProcessor_C"
COLORS_DT = "/AtomFramework/Materials/Tools/DT_MaterialColors"
PALETTE_DT = "/AtomFramework/Materials/Tools/DT_MaterialColors_AtomEditorMode"   # the Brick Editor presets
MESH_RE = re.compile(r"^SM_VX(\d{7})_DECO$")
NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")

STUD = 16.0          # cm between studs
PLATE = 6.4          # cm, one plate
STUD_HEIGHT = 3.6    # cm a stud sticks out above a brick (studs sit inside the brick above)
SIZE_TOL = 0.2       # cm allowed between the mesh bounds and the bricks' bounds
PREVIEW_TAG = "LegoKraglePreview"
META_SOURCES = "LegoKragle.Sources"
META_PIVOT = "LegoKragle.Pivot"
META_HASH = "LegoKragle.Hash"
META_BRICKS = "LegoKragle.Bricks"   # on final meshes: the brick list, for rebuilding the bricks later

_LAST: Dict[str, dict] = {}   # name / "batch" / "accept" -> last report, read after an HTTP timeout


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _actor_sub():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def _mount() -> str:
    """'/<project mount>' of the open level, e.g. /4cd2fbf2-...; the folders default under it."""
    world = unreal.EditorLevelLibrary.get_editor_world()
    return "/" + world.get_path_name().strip("/").split("/")[0]


def _clean_name(name: str) -> str:
    name = (name or "").strip()
    if name.startswith("SM_"):
        name = name[3:]
    if not NAME_RE.match(name):
        raise ValueError(f"name {name!r}: use 1-64 letters, digits or _ (the mesh becomes SM_<name>)")
    return name


def _folder(path: str, default: str) -> str:
    path = (path or default).rstrip("/")
    if not path.startswith("/"):
        raise ValueError(f"folder {path!r} must be a content path such as /<mount>/LegoKragle")
    return path


def _staging() -> str:
    return _mount() + "/LegoKragle_Staging"


def _color_id(comp) -> Optional[int]:
    data = list(comp.get_editor_property("custom_primitive_data").get_editor_property("data"))
    if not data:
        return None
    return struct.unpack("<I", struct.pack("<f", float(data[0])))[0] & 0x1FF


_VALID_COLORS: Optional[set] = None


def _valid_colors() -> set:
    global _VALID_COLORS
    if _VALID_COLORS is None:
        dt = unreal.load_asset(COLORS_DT)
        names = unreal.DataTableFunctionLibrary.get_data_table_row_names(dt) if dt else []
        _VALID_COLORS = {int(str(n)) for n in names if str(n).isdigit()}
    return _VALID_COLORS


_PALETTE: Optional[set] = None


def _palette() -> set:
    """Colour ids the Brick Editor offers. Epic's rules allow recolouring only from these presets."""
    global _PALETTE
    if not _PALETTE:   # an empty result (table not loaded) is not cached
        dt = unreal.load_asset(PALETTE_DT)
        names = unreal.DataTableFunctionLibrary.get_data_table_row_names(dt) if dt else []
        _PALETTE = {int(str(n)) for n in names if str(n).isdigit()}
    return _PALETTE


def _off_step(value: float, step: float, tol: float = 0.05) -> bool:
    r = value / step
    return abs(r - round(r)) * step > tol


def _box(a):
    org, ext = a.get_actor_bounds(False)
    return [org.x - ext.x, org.y - ext.y, org.z - ext.z], [org.x + ext.x, org.y + ext.y, org.z + ext.z]


def _union(boxes):
    lo = [min(b[0][i] for b in boxes) for i in range(3)]
    hi = [max(b[1][i] for b in boxes) for i in range(3)]
    return lo, hi


def _r(v, n=2):
    return [round(x, n) for x in v]


def _is_preview(a) -> bool:
    return PREVIEW_TAG in [str(t) for t in a.tags]


# ---------------------------------------------------------------------------
# collect and check bricks
# ---------------------------------------------------------------------------

def _source_actors(source: str, outliner_folder: str, labels: List[str]) -> list:
    sub = _actor_sub()
    if source == "selected":
        acts = list(sub.get_selected_level_actors())
    elif source == "outliner_folder":
        f = (outliner_folder or "").strip("/")
        if not f:
            raise ValueError("outliner_folder is empty")
        acts = [a for a in sub.get_all_level_actors()
                if str(a.get_folder_path()) == f or str(a.get_folder_path()).startswith(f + "/")]
    elif source == "labels":
        want = set(labels or [])
        acts = [a for a in sub.get_all_level_actors() if a.get_actor_label() in want]
    else:
        raise ValueError("source must be 'selected', 'outliner_folder' or 'labels'")
    return [a for a in acts if not _is_preview(a)]


def _inspect_bricks(actors: list) -> dict:
    """Bricks with their part, colour and world transform, plus errors that block Kragle and warnings."""
    errors, warnings, skipped, bricks = [], [], [], []
    valid, palette, off_palette = _valid_colors(), _palette(), {}
    for a in actors:
        comps = a.get_components_by_class(unreal.StaticMeshComponent)
        mesh = comps[0].static_mesh if comps else None
        m = MESH_RE.match(mesh.get_name()) if mesh else None
        if not m:
            skipped.append(a.get_actor_label())
            continue
        comp, label, part = comps[0], a.get_actor_label(), int(m.group(1))
        t = comp.get_world_transform()
        rot = t.rotation.rotator()
        b = {"actor": a, "label": label, "part": part, "color": _color_id(comp), "transform": t,
             "loc": [t.translation.x, t.translation.y, t.translation.z],
             "rot": [rot.roll, rot.pitch, rot.yaw], "box": _box(a)}
        s = t.scale3d
        if max(abs(s.x - 1), abs(s.y - 1), abs(s.z - 1)) > 1e-3:
            errors.append(f"{label}: scaled {_r([s.x, s.y, s.z], 3)} - LEGO bricks must stay at scale 1")
        if len(comps) > 1:
            warnings.append(f"{label}: {len(comps)} mesh components, only the first is used")
        if b["color"] is None:
            errors.append(f"{label}: no colour in custom primitive data")
        elif b["color"] not in valid:
            errors.append(f"{label}: colour id {b['color']} is not in the LEGO colour table (Kragle would fail)")
        elif palette and b["color"] not in palette:
            off_palette.setdefault(b["color"], []).append(label)
        if unreal.load_asset(PRIM.format(part)) is None:
            errors.append(f"{label}: part {part} has no AtomPrimitive")
        if any(_off_step(v, 90.0, 0.01) for v in b["rot"]):
            warnings.append(f"{label}: rotation {_r(b['rot'], 1)} is not in 90-degree steps")
        bricks.append(b)
    for cid, labels in sorted(off_palette.items()):   # a hard rule: only the presets UEFN offers
        errors.append(f"colour {cid} is not a Brick Editor preset (only the presets are allowed): "
                      f"{len(labels)} parts, e.g. {', '.join(labels[:5])}")
    if not bricks:
        errors.append("no Brick Editor bricks among the actors")
        return {"bricks": [], "errors": errors, "warnings": warnings, "skipped": skipped}

    # duplicates: the same part at the same place twice
    seen = {}
    for b in bricks:
        key = (b["part"], tuple(_r(b["loc"], 1)), tuple(_r(b["rot"], 0)))
        if key in seen:
            errors.append(f"{b['label']} duplicates {seen[key]} (same part, same place)")
        else:
            seen[key] = b["label"]

    # grid: offsets from the first brick in half studs and plates
    x0, y0, z0 = bricks[0]["loc"]
    off_grid = [b["label"] for b in bricks
                if _off_step(b["loc"][0] - x0, STUD / 2) or _off_step(b["loc"][1] - y0, STUD / 2)
                or _off_step(b["loc"][2] - z0, PLATE)]
    if off_grid:
        warnings.append(f"off the stud/plate grid: {', '.join(off_grid[:10])}" + (" ..." if len(off_grid) > 10 else ""))

    # overlaps: boxes that interpenetrate more than a stud does (sweep along x)
    straight = sorted([b for b in bricks if not any(_off_step(v, 90.0, 0.01) for v in b["rot"])],
                      key=lambda b: b["box"][0][0])
    overlaps = []
    for i, p in enumerate(straight):
        for q in straight[i + 1:]:
            if q["box"][0][0] >= p["box"][1][0] - 0.5:
                break
            d = [min(p["box"][1][k], q["box"][1][k]) - max(p["box"][0][k], q["box"][0][k]) for k in range(3)]
            if d[0] > 0.5 and d[1] > 0.5 and d[2] > STUD_HEIGHT + 0.5:
                overlaps.append(f"{p['label']} / {q['label']} ({_r(d, 1)} cm)")
    if overlaps:
        warnings.append(f"bricks overlap: {'; '.join(overlaps[:10])}" + (" ..." if len(overlaps) > 10 else ""))

    # studs: every part must sit on studs (or hang on them) in a chain down to the lowest layer
    lo, hi = _union([b["box"] for b in bricks])
    unheld_labels, pieces = _stud_check(straight, lo)
    if unheld_labels:
        warnings.append(f"not held by studs ({len(unheld_labels)} parts float or touch only from the side): "
                        f"{', '.join(unheld_labels[:15])}" + (" ..." if len(unheld_labels) > 15 else ""))
    if pieces > 1:
        warnings.append(f"the bricks make {pieces} separate pieces, not one model")
    pivot = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]]
    return {"bricks": bricks, "errors": errors, "warnings": warnings, "skipped": skipped,
            "bounds": [lo, hi], "pivot": pivot, "unheld": unheld_labels, "pieces": pieces}


def _stud_check(straight: list, lo: list):
    """Parts not held by a stud chain to the lowest layer, and the number of separate pieces.
    Only parts turned in 90-degree steps about the vertical are checked."""
    flat = [b for b in straight if abs(b["rot"][0]) < 1 and abs(b["rot"][1]) < 1]
    if not flat:
        return [], 0
    # grid corner: a whole-stud box edge of a full-size part, moved a stud past the lowest corner
    def whole(b):
        return all(abs((b["box"][1][k] - b["box"][0][k]) / STUD - round((b["box"][1][k] - b["box"][0][k]) / STUD)) < 0.02
                   for k in (0, 1))
    ref = next((b for b in flat if whole(b)), flat[0])["box"][0]
    origin = [ref[k] - STUD * (math.floor((ref[k] - lo[k]) / STUD + 0.01) + 1) for k in (0, 1)] + [lo[2]]
    parts = [lego_studs.grid_part(b["part"], b["box"][0], b["box"][1], b["rot"][2], origin) for b in flat]
    idx, pieces = lego_studs.unheld(parts)
    return [flat[i]["label"] for i in idx], pieces


def _hash(bricks: list) -> str:
    rows = sorted((b["part"], b["color"], *_r(b["loc"], 1), *_r(b["rot"], 0)) for b in bricks)
    return uuid.uuid5(uuid.NAMESPACE_OID, json.dumps(rows)).hex


# ---------------------------------------------------------------------------
# kragle and check the mesh
# ---------------------------------------------------------------------------

def _kragle(bricks: list, pivot: list, folder: str, name: str):
    model = unreal.new_object(unreal.AtomModel)
    prims, ids = [], []
    pv = unreal.Vector(*pivot)
    for b in bricks:
        t = b["transform"]
        rel = unreal.Transform(location=t.translation - pv, rotation=t.rotation.rotator(), scale=unreal.Vector(1, 1, 1))
        g = uuid.uuid4().hex.upper()
        ids.append(g)
        txt = ('(Parts=((AtomPrimitive="%s",Transforms=(%s),PartId=%d,ColorSurfaces=((ColorId=%d)))),'
               'DesignId=%d,UUID=%s,DesignName="%d")') % (PRIM.format(b["part"]), rel.export_text(),
                                                          b["part"], b["color"], b["part"], g, b["part"])
        mp = unreal.AtomModelPrimitive()
        if not mp.import_text(txt):
            raise RuntimeError(f"could not describe {b['label']} to the Atom model")
        prims.append(mp)
    model.set_editor_property("primitives", prims)
    grp = unreal.AtomModelConfigurationGroup()
    grp.import_text('(Id=%s,Name="Group",PrimitiveIds=(%s))' % (uuid.uuid4().hex.upper(), ",".join(ids)))
    model.set_editor_property("groups", [grp])
    pi = unreal.AtomModelProcessorInstance()
    pi.set_editor_property("processor", unreal.new_object(unreal.load_class(None, KRAGLE), outer=model))
    model.set_editor_property("model_processor_instances", [pi])
    model.set_editor_property("attributes", {"KragleSaveDirectory": folder, "KragleSaveName": name})
    opts = unreal.AtomRunModelProcessorsOptions()
    opts.set_editor_property("show_content_browser", unreal.AtomRunModelProcessorsShowContentBrowser.DONT_SHOW)
    try:
        unreal.AtomModelLibrary.run_model_processors_with_options(model, opts)
    except Exception as e:
        # The processor's own Blueprint logs "Attempted to access missing property 'none'" warnings
        # (the editor's Kragle button logs them too); Python turns them into an exception after the
        # run. The mesh is made anyway: the caller checks the asset.
        if "missing property" not in str(e):
            raise
    return unreal.load_asset(f"{folder}/SM_{name}")


def _mesh_stats(path: str) -> dict:
    reg = unreal.AssetRegistryHelpers.get_asset_registry()
    ad = reg.get_asset_by_object_path(path)
    out = {}
    for tag in ("Triangles", "Vertices", "LODs", "NaniteTriangles", "CollisionPrims", "Materials"):
        v = str(ad.get_tag_value(tag)) if ad else ""
        out[tag] = int(v) if v.isdigit() else v
    return out


def _vertex_color_ids(sm) -> set:
    dm = unreal.DynamicMesh()
    dm, _ = unreal.GeometryScript_AssetUtils.copy_mesh_from_static_mesh(
        sm, dm, unreal.GeometryScriptCopyMeshFromAssetOptions(), unreal.GeometryScriptMeshReadLOD())
    res = unreal.GeometryScript_VertexColors.get_mesh_per_vertex_colors(dm)
    cols = [x for x in res if type(x).__name__ == "GeometryScriptColorList"][0]
    # Kragle writes the colour id into R, spilling past 255 into G (368 -> R 255, G 113).
    return {round(c.r * 255) + round(c.g * 255) for c in unreal.GeometryScriptColorList.convert_color_list_to_array(cols)}


def _check_mesh(sm, info: dict) -> dict:
    """Errors if the mesh is not the bricks: size, position, scale, colours."""
    errors, warnings = [], []
    if sm is None:
        return {"errors": ["Kragle made no mesh"], "warnings": [], "stats": {}}
    stats = _mesh_stats(sm.get_path_name())
    if not stats.get("Triangles"):
        errors.append("the mesh has no triangles")
    box = sm.get_bounding_box()
    p = info["pivot"]
    mlo = [box.min.x + p[0], box.min.y + p[1], box.min.z + p[2]]
    mhi = [box.max.x + p[0], box.max.y + p[1], box.max.z + p[2]]
    lo, hi = info["bounds"]
    worst = max(max(abs(a - b) for a, b in zip(mlo, lo)), max(abs(a - b) for a, b in zip(mhi, hi)))
    if not all(math.isfinite(v) for v in mlo + mhi):
        errors.append("the mesh bounds are not finite numbers")
    elif worst > SIZE_TOL:
        errors.append(f"size/position differ from the bricks by up to {worst:.2f} cm "
                      f"(mesh {_r(mlo)} - {_r(mhi)}, bricks {_r(lo)} - {_r(hi)}): distorted or scaled")
    size_mesh = [b - a for a, b in zip(mlo, mhi)]
    size_bricks = [b - a for a, b in zip(lo, hi)]
    want = {b["color"] for b in info["bricks"]}
    try:
        got = _vertex_color_ids(sm)
        if got != want:
            errors.append(f"colours in the mesh {sorted(got)} differ from the bricks {sorted(want)}")
    except Exception as e:
        warnings.append(f"could not read vertex colours: {str(e)[:120]}")
        got = set()
    mats = [m.material_interface.get_name() if m.material_interface else None for m in sm.static_materials]
    if any(not (n or "").startswith("MI_Primitive_Standard_VC_LUT") for n in mats):
        warnings.append(f"unexpected materials {mats}")
    if not stats.get("CollisionPrims"):
        warnings.append("the mesh has no simple collision")
    return {"errors": errors, "warnings": warnings, "stats": stats, "materials": mats,
            "size_cm": {"mesh": _r(size_mesh, 1), "bricks": _r(size_bricks, 1), "max_diff": round(worst, 3)},
            "colors": sorted(got)}


# ---------------------------------------------------------------------------
# preview, picture, cleanup
# ---------------------------------------------------------------------------

def _preview_actors(name: str = "") -> list:
    return [a for a in _actor_sub().get_all_level_actors()
            if _is_preview(a) and (not name or a.get_actor_label() == f"LEGO_PREVIEW_SM_{name}")]


def _place_preview(sm, name: str, info: dict, row_y: float):
    """Spawn the mesh with its near (-Y) edge at row_y, same X and Z as the bricks; return (actor, dy)."""
    for a in _preview_actors(name):
        _actor_sub().destroy_actor(a)
    lo, hi = info["bounds"]
    dy = row_y - lo[1]
    a = _actor_sub().spawn_actor_from_object(sm, unreal.Vector(info["pivot"][0], info["pivot"][1] + dy, info["pivot"][2]))
    a.set_actor_label(f"LEGO_PREVIEW_SM_{name}")
    a.set_folder_path("LegoKragle_Preview")
    a.tags = [PREVIEW_TAG]
    return a, dy


def _capture(name: str, info: dict, dy: float, with_bricks: bool, preview_actor=None) -> str:
    """The preview mesh (and, with_bricks, the bricks to its left) from the front, as a PNG in the temp folder.

    The bricks and the preview are drawn at LOD0 for the picture (then set back), so the picture
    shows the full detail instead of whatever distance LOD the capture camera would pick."""
    forced = [b["actor"].get_components_by_class(unreal.StaticMeshComponent)[0] for b in info["bricks"]] if with_bricks else []
    if preview_actor is not None:
        forced += list(preview_actor.get_components_by_class(unreal.StaticMeshComponent))
    for c in forced:
        c.set_forced_lod_model(1)   # 1 = LOD0, 0 = automatic
    try:
        return _capture_frame(name, info, dy, with_bricks)
    finally:
        for c in forced:
            c.set_forced_lod_model(0)


def _capture_frame(name: str, info: dict, dy: float, with_bricks: bool) -> str:
    lo, hi = info["bounds"]
    ylo = lo[1] if with_bricks else lo[1] + dy
    yhi = hi[1] + dy
    cx, cy, cz = (lo[0] + hi[0]) / 2, (ylo + yhi) / 2, (lo[2] + hi[2]) / 2
    span = max(hi[0] - lo[0], yhi - ylo, hi[2] - lo[2])
    dist = span * 1.6 + 100
    world = unreal.EditorLevelLibrary.get_editor_world()
    cap = _actor_sub().spawn_actor_from_class(unreal.SceneCapture2D, unreal.Vector(0, 0, 0))
    try:
        cc = cap.get_component_by_class(unreal.SceneCaptureComponent2D)
        cc.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)
        cc.set_editor_property("fov_angle", 50.0)
        rt = unreal.RenderingLibrary.create_render_target2d(world, 1280, 720, unreal.TextureRenderTargetFormat.RTF_RGBA8_SRGB)
        cc.set_editor_property("texture_target", rt)
        cap.set_actor_location_and_rotation(unreal.Vector(cx + dist * 0.94, cy, cz + dist * 0.34),
                                            unreal.Rotator(roll=0, pitch=-20, yaw=180), False, False)
        cc.capture_scene()
        folder = os.path.join(tempfile.gettempdir(), "uefn_lego")
        os.makedirs(folder, exist_ok=True)
        unreal.RenderingLibrary.export_render_target(world, rt, folder, f"{name}.png")
        return os.path.join(folder, f"{name}.png")
    finally:
        _actor_sub().destroy_actor(cap)


def _staged_names() -> list:
    eal = unreal.EditorAssetLibrary
    st = _staging()
    if not eal.does_directory_exist(st):
        return []
    out = []
    for p in eal.list_assets(st, recursive=True):
        base = p.split(".")[0].split("/")[-1]
        if base.startswith("SM_"):
            out.append(base[3:])
    return sorted(out)


def _delete_staging(name: str) -> list:
    """Delete the preview actor(s) and staging mesh of name; name empty = all of them."""
    removed = []
    for a in _preview_actors(name):
        removed.append(a.get_actor_label())
        _actor_sub().destroy_actor(a)
    eal = unreal.EditorAssetLibrary
    st = _staging()
    for n in ([name] if name else _staged_names()):
        p = f"{st}/SM_{n}"
        if eal.does_asset_exist(p) and eal.delete_asset(p):
            removed.append(p)
    if eal.does_directory_exist(st) and not eal.list_assets(st, recursive=True):
        eal.delete_directory(st)
    return removed


def _report(info: dict, extra: dict) -> dict:
    out = {"bricks": len(info.get("bricks", [])), "skipped_actors": info.get("skipped", []),
           "brick_errors": info.get("errors", []), "brick_warnings": info.get("warnings", [])}
    if info.get("pivot"):
        out["pivot"] = _r(info["pivot"])
    out.update(extra)
    return out


def _names(names) -> list:
    if isinstance(names, str):
        names = [n for n in re.split(r"[,;\s]+", names) if n]
    return [_clean_name(n) for n in (names or [])]


# ---------------------------------------------------------------------------
# stage / accept one model
# ---------------------------------------------------------------------------

def _stage_one(name: str, actors: list, preview: bool, row_y: Optional[float] = None) -> dict:
    """Kragle into staging and check. The preview goes at row_y (its -Y edge) or, by default, beside
    the bricks; a batch passes a row beyond all its bricks so previews never land on other models."""
    info = _inspect_bricks(actors)
    if info["errors"]:
        return _report(info, {"name": name, "ok": False, "stage": "bricks"})
    with unreal.ScopedEditorTransaction(f"LEGO Kragle preview {name}"):
        sm = _kragle(info["bricks"], info["pivot"], _staging(), name)
        check = _check_mesh(sm, info)
        extra = {"name": name, "ok": not check["errors"], "stage": "staged",
                 "staged_mesh": sm.get_path_name() if sm else None,
                 "mesh_errors": check["errors"], "mesh_warnings": check["warnings"], "stats": check["stats"],
                 "size_cm": check.get("size_cm"), "colors": check.get("colors"), "materials": check.get("materials")}
        if sm:
            eal = unreal.EditorAssetLibrary
            eal.set_metadata_tag(sm, META_SOURCES, ";".join(b["actor"].get_path_name() for b in info["bricks"]))
            eal.set_metadata_tag(sm, META_PIVOT, ",".join(str(v) for v in info["pivot"]))
            eal.set_metadata_tag(sm, META_HASH, _hash(info["bricks"]))
            if preview:
                beside = row_y is None
                a, dy = _place_preview(sm, name, info, info["bounds"][1][1] + 4 * STUD if beside else row_y)
                extra["preview_actor"] = a.get_actor_label()
                try:
                    extra["image"] = _capture(name, info, dy, with_bricks=beside, preview_actor=a)
                except Exception as e:
                    extra["image_error"] = str(e)[:200]
    return _report(info, extra)


def _accept_one(name: str, dest: str, overwrite: bool, replace_bricks: bool, save: bool) -> dict:
    eal = unreal.EditorAssetLibrary
    staged_path = f"{_staging()}/SM_{name}"
    staged = unreal.load_asset(staged_path) if eal.does_asset_exist(staged_path) else None
    if staged is None:
        return {"name": name, "ok": False, "stage": "staged", "error": "nothing staged under this name: run lego_kragle"}
    final_path = f"{dest}/SM_{name}"
    if eal.does_asset_exist(final_path) and not overwrite:
        return {"name": name, "ok": False, "stage": "final_mesh",
                "error": f"{final_path} exists: pass overwrite=true to rebuild it in place (actors using it update)"}
    sources = set((eal.get_metadata_tag(staged, META_SOURCES) or "").split(";")) - {""}
    actors = [a for a in _actor_sub().get_all_level_actors() if a.get_path_name() in sources]
    if len(actors) != len(sources):
        return {"name": name, "ok": False, "stage": "bricks",
                "error": f"{len(sources) - len(actors)} of the staged bricks are gone: run lego_kragle again"}
    info = _inspect_bricks(actors)
    if info["errors"]:
        return _report(info, {"name": name, "ok": False, "stage": "bricks"})
    if _hash(info["bricks"]) != eal.get_metadata_tag(staged, META_HASH):
        return {"name": name, "ok": False, "stage": "bricks",
                "error": "the bricks changed after the preview: run lego_kragle again and look at the new preview"}
    with unreal.ScopedEditorTransaction(f"LEGO Kragle {name}"):
        sm = _kragle(info["bricks"], info["pivot"], dest, name)
        check = _check_mesh(sm, info)
        extra = {"name": name, "mesh": sm.get_path_name() if sm else None, "mesh_errors": check["errors"],
                 "mesh_warnings": check["warnings"], "stats": check["stats"], "size_cm": check.get("size_cm"),
                 "colors": check.get("colors")}
        if check["errors"]:
            extra.update({"ok": False, "stage": "final_mesh",
                          "note": "the staging mesh and preview are kept; the final mesh failed its check"})
            return _report(info, extra)
        # The brick list rides along in the mesh, so the model can be rebuilt as bricks later even
        # after the bricks are gone: [part, colour, x, y, z (cm from the mesh origin), roll, pitch, yaw].
        pv = info["pivot"]
        eal.set_metadata_tag(sm, META_BRICKS, json.dumps(
            [[b["part"], b["color"], *_r([b["loc"][k] - pv[k] for k in range(3)], 2), *_r(b["rot"], 2)]
             for b in info["bricks"]], separators=(",", ":")))
        if replace_bricks:
            a = _actor_sub().spawn_actor_from_object(sm, unreal.Vector(*info["pivot"]))
            a.set_actor_label(f"SM_{name}")
            for b in info["bricks"]:
                _actor_sub().destroy_actor(b["actor"])
            extra["placed_actor"] = a.get_actor_label()
            extra["removed_bricks"] = len(info["bricks"])
    if save:
        extra["saved"] = bool(eal.save_asset(final_path, only_if_is_dirty=False))
    extra["deleted_staging"] = _delete_staging(name)
    extra.update({"ok": True, "stage": "accepted"})
    return _report(info, extra)


# ---------------------------------------------------------------------------
# place bricks from a grid layout (lego_build.py)
# ---------------------------------------------------------------------------

GALLERY_MESH = "/LimeBasicBrickGallery_Assets/ProcessedMeshes/SM_VX{0:07d}_DECO.SM_VX{0:07d}_DECO"
COLOR_BITS = 0x49742400   # what the Brick Editor writes: float bits 0x49742400 | colour id
_MESH_BOX: Dict[int, tuple] = {}


def _gallery_mesh(part: int):
    if part not in _MESH_BOX:
        m = unreal.load_asset(GALLERY_MESH.format(part))
        if m is None:
            raise ValueError(f"part {part} has no gallery mesh")
        bb = m.get_bounding_box()
        _MESH_BOX[part] = (m, [bb.min.x, bb.min.y, bb.min.z], [bb.max.x, bb.max.y, bb.max.z])
    return _MESH_BOX[part]


def _yaw_box(part: int, yaw: float):
    """The mesh's local box turned by yaw (90-degree steps)."""
    _, lo, hi = _gallery_mesh(part)
    c, s = round(math.cos(math.radians(yaw))), round(math.sin(math.radians(yaw)))
    xs = [x * c - y * s for x in (lo[0], hi[0]) for y in (lo[1], hi[1])]
    ys = [x * s + y * c for x in (lo[0], hi[0]) for y in (lo[1], hi[1])]
    return [min(xs), min(ys), lo[2]], [max(xs), max(ys), hi[2]]


def _is_brick(a) -> bool:
    """A Brick Editor brick: an Atom primitive component showing a gallery mesh (not a preview)."""
    if _is_preview(a) or not hasattr(unreal, "AtomPrimitiveStaticMeshComponent"):
        return False
    comps = a.get_components_by_class(unreal.AtomPrimitiveStaticMeshComponent)
    return bool(comps and comps[0].static_mesh and MESH_RE.match(comps[0].static_mesh.get_name()))


def _brick_template(avoid_folder: str = ""):
    """A Brick Editor brick of the level to copy (a new brick is a copy with its mesh and colour changed),
    preferably one outside avoid_folder, whose bricks may be replaced."""
    fallback = None
    for a in _actor_sub().get_all_level_actors():
        if not _is_brick(a):
            continue
        if str(a.get_folder_path()) != avoid_folder:
            return a
        fallback = fallback or a
    if fallback is not None:
        return fallback
    raise ValueError("no Brick Editor brick in the level to copy: place any one brick with the Brick Editor first")


def _place_bricks(specs: list, origin: list, folder: str, prefix: str, tpl) -> list:
    """Place specs [part, colour, x, y, z, yaw] (studs, studs, plates) with their box corner at origin + grid,
    as copies of the brick tpl. The caller holds the editor transaction. On an error the bricks placed so far
    are removed again."""
    sub, actors = _actor_sub(), []
    o = unreal.Vector(*origin)
    try:
        _place_into(sub, tpl, specs, o, folder, prefix, actors)
    except Exception:
        for a in actors:
            sub.destroy_actor(a)
        raise
    return actors


def _place_into(sub, tpl, specs, o, folder, prefix, actors):
    for n, (part, color, x, y, z, yaw) in enumerate(specs, 1):
        mesh = _gallery_mesh(part)[0]
        lo, _ = _yaw_box(part, yaw)
        # the box corner snapped to the half-stud grid, so a slightly undersized mesh stays on the grid
        loc = o + unreal.Vector(x * STUD - round(lo[0] / 8) * 8, y * STUD - round(lo[1] / 8) * 8, z * PLATE - lo[2])
        a = sub.duplicate_actor(tpl)
        c = a.get_components_by_class(unreal.StaticMeshComponent)[0]
        c.set_static_mesh(mesh)
        cpd = unreal.CustomPrimitiveData()
        cpd.set_editor_property("data", [struct.unpack("<f", struct.pack("<I", COLOR_BITS | int(color)))[0]])
        c.set_editor_property("custom_primitive_data", cpd)
        a.set_actor_location_and_rotation(loc, unreal.Rotator(roll=0, pitch=0, yaw=float(yaw)), False, False)
        a.set_actor_scale3d(unreal.Vector(1, 1, 1))
        a.set_actor_label(f"{prefix}_{n:04d}_{part}")
        a.set_folder_path(folder)
        actors.append(a)


def _view(fname: str, actors: list, yaw: float, pitch: float) -> str:
    """A picture of the actors from yaw/pitch (degrees), framed on their bounds, at LOD0."""
    lo, hi = _union([_box(a) for a in actors])
    centre = unreal.Vector((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)
    dist = max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) * 1.9 + 150
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    loc = centre - unreal.Vector(cy * cp * dist, sy * cp * dist, sp * dist)
    comps = [a.get_components_by_class(unreal.StaticMeshComponent)[0] for a in actors]
    for c in comps:
        c.set_forced_lod_model(1)
    world = unreal.EditorLevelLibrary.get_editor_world()
    cap = _actor_sub().spawn_actor_from_class(unreal.SceneCapture2D, unreal.Vector(0, 0, 0))
    try:
        cc = cap.get_component_by_class(unreal.SceneCaptureComponent2D)
        cc.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)
        cc.set_editor_property("fov_angle", 40.0)
        rt = unreal.RenderingLibrary.create_render_target2d(world, 1024, 1024, unreal.TextureRenderTargetFormat.RTF_RGBA8_SRGB)
        cc.set_editor_property("texture_target", rt)
        cap.set_actor_location_and_rotation(loc, unreal.Rotator(roll=0, pitch=pitch, yaw=yaw), False, False)
        cc.capture_scene()
        folder = os.path.join(tempfile.gettempdir(), "uefn_lego")
        os.makedirs(folder, exist_ok=True)
        unreal.RenderingLibrary.export_render_target(world, rt, folder, fname)
        return os.path.join(folder, fname)
    finally:
        _actor_sub().destroy_actor(cap)
        for c in comps:
            c.set_forced_lod_model(0)


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------

def install(register: Callable) -> None:
    """Register the LEGO commands on the listener (register = uefn_listener._register)."""

    @register("lego_inspect_bricks")
    def _cmd_lego_inspect_bricks(source: str = "selected", outliner_folder: str = "",
                                 labels: Optional[List[str]] = None) -> dict:
        """Check bricks without kragling: parts, colours, scale, rotation, grid, overlaps."""
        info = _inspect_bricks(_source_actors(source, outliner_folder, labels or []))
        parts: Dict[int, int] = {}
        for b in info["bricks"]:
            parts[b["part"]] = parts.get(b["part"], 0) + 1
        return _report(info, {"ok": not info["errors"], "parts": parts,
                              "colors": sorted({b["color"] for b in info["bricks"] if b["color"] is not None}),
                              "bounds_cm": [_r(v, 1) for v in info["bounds"]] if info.get("bounds") else None})

    @register("lego_kragle")
    def _cmd_lego_kragle(name: str, source: str = "selected", outliner_folder: str = "",
                         labels: Optional[List[str]] = None, preview: bool = True) -> dict:
        """Kragle one set of bricks into <staging>/SM_<name>, check it, place a preview, take a picture."""
        name = _clean_name(name)
        _LAST.pop(name, None)
        rep = _stage_one(name, _source_actors(source, outliner_folder, labels or []), preview)
        _LAST[name] = rep
        return rep

    @register("lego_kragle_batch")
    def _cmd_lego_kragle_batch(parent_folder: str, preview: bool = True) -> dict:
        """One staged mesh per World Outliner subfolder of parent_folder, named after the subfolder."""
        _LAST.pop("batch", None)
        parent = (parent_folder or "").strip("/")
        if not parent:
            raise ValueError("parent_folder is empty")
        groups: Dict[str, list] = {}
        for a in _actor_sub().get_all_level_actors():
            fp = str(a.get_folder_path())
            if fp.startswith(parent + "/") and not _is_preview(a):
                groups.setdefault(fp[len(parent) + 1:].split("/")[0], []).append(a)
        if not groups:
            raise ValueError(f"no subfolders with actors under {parent!r}")
        # previews in one row beyond every brick of the batch (+Y), each model's width plus 4 studs apart
        row = _union([_box(a) for acts in groups.values() for a in acts])[1][1] + 8 * STUD
        results = []
        for sub in sorted(groups):
            try:
                rep = _stage_one(_clean_name(sub), groups[sub], preview, row)
                results.append(rep)
                if rep.get("size_cm"):
                    row += rep["size_cm"]["bricks"][1] + 4 * STUD
            except Exception as e:
                results.append({"name": sub, "ok": False, "error": str(e)[:300]})
        rep = {"ok": all(r.get("ok") for r in results), "models": results,
               "staged": [r["name"] for r in results if r.get("staged_mesh")],
               "failed": [r["name"] for r in results if not r.get("ok")]}
        _LAST["batch"] = rep
        return rep

    @register("lego_kragle_staged")
    def _cmd_lego_kragle_staged() -> dict:
        """Names waiting for approval in the staging folder, with their preview actors."""
        return {"staging_folder": _staging(), "staged": _staged_names(),
                "previews": [a.get_actor_label() for a in _preview_actors()]}

    @register("lego_kragle_accept")
    def _cmd_lego_kragle_accept(names, dest_folder: str = "", overwrite: bool = False,
                                replace_bricks: bool = False, save: bool = True) -> dict:
        """For each approved name: re-check the bricks, kragle into dest_folder, check that mesh, then delete
        its staging mesh and preview. Names not listed, and names that fail, keep their staging."""
        _LAST.pop("accept", None)
        dest = _folder(dest_folder, _mount() + "/LegoKragle")
        results = []
        for n in _names(names):
            try:
                results.append(_accept_one(n, dest, overwrite, replace_bricks, save))
            except Exception as e:
                results.append({"name": n, "ok": False, "error": str(e)[:300]})
        rep = {"ok": all(r.get("ok") for r in results), "models": results,
               "accepted": [r["name"] for r in results if r.get("ok")],
               "kept_in_staging": _staged_names()}
        _LAST["accept"] = rep
        return rep

    @register("lego_kragle_discard")
    def _cmd_lego_kragle_discard(names=None) -> dict:
        """Delete staged meshes and their preview actors; no names = every staged result."""
        deleted = []
        for n in (_names(names) or [""]):
            deleted += _delete_staging(n)
        return {"deleted": deleted, "kept_in_staging": _staged_names()}

    @register("lego_place_bricks")
    def _cmd_lego_place_bricks(bricks: list, origin: list, outliner_folder: str, replace: bool = True,
                               pictures: bool = True) -> dict:
        """Place a grid layout (from lego_build) as Brick Editor bricks in an Outliner folder, check them and
        take pictures. replace=True first deletes the bricks already in that exact folder."""
        folder = (outliner_folder or "").strip("/")
        if not folder:
            raise ValueError("outliner_folder is empty")
        if len(origin) != 3:
            raise ValueError("origin must be [x, y, z] in cm")
        specs = [[int(v) for v in b[:5]] + [int(b[5]) if len(b) > 5 else 0] for b in bricks]
        for p in sorted({sp[0] for sp in specs}):
            _gallery_mesh(p)   # fail before anything is placed
        palette = _palette()
        off = sorted({sp[1] for sp in specs} - palette) if palette else []
        if off:
            raise ValueError(f"colours {off} are not Brick Editor presets; use only these: {sorted(_palette())}")
        prefix = re.sub(r"[^A-Za-z0-9_]", "_", folder.split("/")[-1])
        tpl = _brick_template(avoid_folder=folder)
        # only bricks are replaced; other actors in the folder stay. The old ones go after the new ones are in.
        old = [a for a in _actor_sub().get_all_level_actors()
               if replace and str(a.get_folder_path()) == folder and _is_brick(a)]
        with unreal.ScopedEditorTransaction(f"LEGO build {folder}"):   # one Ctrl+Z undoes the whole build
            actors = _place_bricks(specs, [float(v) for v in origin], folder, prefix, tpl)
            for a in old:
                _actor_sub().destroy_actor(a)
        removed = len(old)
        info = _inspect_bricks(actors)
        rep = _report(info, {"ok": not info["errors"] and not info["warnings"], "placed": len(actors),
                             "removed": removed, "unheld": len(info.get("unheld", [])),
                             "pieces": info.get("pieces")})
        if pictures and actors:
            try:
                rep["pictures"] = [_view(f"{prefix}_{tag}.png", actors, yaw, pitch)
                                   for tag, yaw, pitch in (("front", 90, -12), ("angle", 50, -24), ("back", -90, -12))]
            except Exception as e:   # the bricks are in; keep the report
                rep["pictures_error"] = str(e)[:300]
        return rep

    @register("lego_kragle_result")
    def _cmd_lego_kragle_result(key: str) -> dict:
        """The last report for a name, 'batch' or 'accept': read it when the HTTP request timed out."""
        return _LAST.get(key) or {"pending": True}
