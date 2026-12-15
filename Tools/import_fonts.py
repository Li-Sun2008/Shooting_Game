"""Import the project's Chinese fonts into /Game/Fonts and report the resulting assets.

Run with:
  UnrealEditor-Cmd.exe <project>.uproject -run=pythonscript -script="<this file>" -unattended -nosplash -nullrhi -stdout
"""

import json
import os
import traceback

import unreal

SRC_DIR = r"D:\Shooting_Game\Fonts"
DEST_PATH = "/Game/Fonts"
FONT_FILES = ["NotoSansSC-Regular.otf", "NotoSansSC-Bold.otf"]

report = {"imports": [], "assets": [], "fonts": [], "errors": []}
asset_tools = unreal.AssetToolsHelpers.get_asset_tools()


def path_of(obj):
    try:
        return unreal.SystemLibrary.get_path_name(obj)
    except Exception:
        return str(obj)


def describe(obj):
    info = {"path": path_of(obj), "class": obj.get_class().get_name()}
    for prop in (
        "font_cache_type",
        "runtime_font_source",
        "legacy_font_size",
        "loading_policy",
        "source_filename",
        "hinting",
    ):
        try:
            info[prop] = str(obj.get_editor_property(prop))
        except Exception:
            pass
    return info


def import_font(filename):
    task = unreal.AssetImportTask()
    task.set_editor_property("filename", os.path.join(SRC_DIR, filename))
    task.set_editor_property("destination_path", DEST_PATH)
    task.set_editor_property("automated", True)
    task.set_editor_property("save", True)
    task.set_editor_property("replace_existing", True)
    objects = asset_tools.import_assets(task)
    return [path_of(o) for o in objects]


def list_assets():
    try:
        return list(unreal.EditorAssetLibrary.list_assets(DEST_PATH, recursive=True, include_folder=False))
    except Exception:
        report["errors"].append(traceback.format_exc())
        return []


def ensure_runtime(font):
    """A UFont must use the runtime cache to render glyphs from a font face on demand."""
    try:
        cache_type = font.get_editor_property("font_cache_type")
    except Exception:
        report["errors"].append(traceback.format_exc())
        return
    if str(cache_type).endswith("RUNTIME") or cache_type == unreal.FontCacheType.RUNTIME:
        return
    try:
        font.set_editor_property("font_cache_type", unreal.FontCacheType.RUNTIME)
        unreal.EditorAssetLibrary.save_loaded_asset(font)
        report["fonts"].append({"path": path_of(font), "switched_to_runtime": True})
    except Exception:
        report["errors"].append("runtime switch failed for %s: %s" % (path_of(font), traceback.format_exc()))


def main():
    for filename in FONT_FILES:
        full = os.path.join(SRC_DIR, filename)
        if not os.path.isfile(full):
            report["errors"].append("missing file: " + full)
            continue
        try:
            imported = import_font(filename)
            report["imports"].append({"file": filename, "objects": imported})
        except Exception:
            report["errors"].append(traceback.format_exc())

    for asset_path in list_assets():
        try:
            obj = unreal.EditorAssetLibrary.load_asset(asset_path)
        except Exception:
            report["errors"].append(traceback.format_exc())
            continue
        if obj is None:
            continue
        info = describe(obj)
        report["assets"].append(info)
        if info["class"] == "Font":
            ensure_runtime(obj)

    # Re-inspect fonts after the runtime switch so the report shows the final state.
    report["fonts_final"] = [describe(unreal.EditorAssetLibrary.load_asset(p)) for p in list_assets()
                             if unreal.EditorAssetLibrary.load_asset(p) is not None
                             and unreal.EditorAssetLibrary.load_asset(p).get_class().get_name() == "Font"]

    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "import_fonts_report.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    unreal.log("FONT_IMPORT_REPORT_BEGIN")
    unreal.log(json.dumps(report, ensure_ascii=False, indent=2))
    unreal.log("FONT_IMPORT_REPORT_END")


main()
