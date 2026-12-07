"""Offline test of the execute_python crash guard. No UEFN, no listener, no network.

Each REFUSED snippet is (or stands for) editor Python that killed UEFN with EXCEPTION_ACCESS_VIOLATION; the guard
must refuse it before anything is sent. Each ALLOWED snippet is a call that ran fine and must still pass.

    python tests/test_python_crash_guard_offline.py        (pytest also collects it)
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import mcp_server  # noqa: E402

REFUSED = {
    # 2026-12-07: T3D export of the selected level actors through the world
    "world export": (
        "t = unreal.AssetExportTask()\n"
        "t.set_editor_property('object', a.get_world())\n"
        "t.set_editor_property('selected', True)\n"
        "unreal.Exporter.run_asset_export_task(t)\n"),
    "editor world export": "unreal.Exporter.run_asset_export_task(make(unreal.EditorLevelLibrary.get_editor_world()))",
    "t3d file": "t = unreal.AssetExportTask(); t.filename = 'C:/x/probe.t3d'",
    # 2026-12-07, three crashes: a walk over every level actor (Python wraps the player spawner, then 0x28)
    "actor walk": "for a in actor_sub.get_all_level_actors(): a.get_actor_label()",
    "actor walk by class": "unreal.GameplayStatics.get_all_actors_of_class(w, cls)",
    # 2026-12-07: asset-registry scan over Verse classes
    "verse class scan": "f = unreal.ARFilter(class_paths=[unreal.TopLevelAssetPath('/Script/Verse', 'VerseClass')])",
    # 2026-09-30: static-mesh metadata getters
    "has_vertex_colors": "sub.has_vertex_colors(mesh)",
    "lod count": "n = sub.get_lod_count( mesh )",
    "triangles": "mesh.get_num_triangles(0)",
    "body setup export": "body.agg_geom.export_text()",
}

ALLOWED = {
    # FBX export of single assets ran fine on 2026-12-07
    "asset fbx export": (
        "t = unreal.AssetExportTask()\n"
        "t.set_editor_property('object', unreal.load_asset('/Game/Mannequin/SK_Mannequin'))\n"
        "t.set_editor_property('filename', 'C:/x/FN_Mannequin.fbx')\n"
        "unreal.Exporter.run_asset_export_task(t)\n"),
    "fbx import": "unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)",
    "skeleton query": "unreal.ARFilter(class_paths=[unreal.TopLevelAssetPath('/Script/Engine', 'Skeleton')])",
    "world name": "result = unreal.EditorLevelLibrary.get_editor_world().get_name()",
    "skeletal bounds": "b = unreal.load_asset(p).get_bounds()",
}


def test_refused():
    for name, code in REFUSED.items():
        assert mcp_server.python_crash_risk(code), f"{name} was not refused"
        out = mcp_server.execute_python(code)
        assert out.startswith("Refused, nothing was sent"), f"{name}: {out[:120]}"


def test_allowed():
    for name, code in ALLOWED.items():
        assert mcp_server.python_crash_risk(code) is None, f"{name} was refused: {mcp_server.python_crash_risk(code)}"


if __name__ == "__main__":
    test_refused()
    test_allowed()
    print(f"ok: {len(REFUSED)} refused, {len(ALLOWED)} allowed")
