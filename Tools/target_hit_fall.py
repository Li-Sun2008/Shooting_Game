"""Build the target's hit -> fall -> stand-up event graph.

Run inside the Unreal Editor (Tools > Execute Python Script...) or headless with
  UnrealEditor-Cmd.exe <project> -run=pythonscript -script="<this file>"

What it does on /Game/P3/target:
  * duplicates the asset once as target_BackupBeforeHitFall (safety net)
  * adds the member variables it needs (IsDown, Blend, DownStart)
  * rebuilds the EventGraph:
      Event AnyDamage  -> DownStart = now ; IsDown = true
      Event Tick       -> Blend eases 0..1 from IsDown, rotates the "Cube" plate
                          by -85 * Blend around Pitch, and after 3 s flips IsDown
                          back to false so the plate stands up again
  * compiles and saves the Blueprint
"""

import json
import os
import traceback

import unreal

TARGET_PATH = "/Game/P3/target"
BACKUP_PATH = TARGET_PATH + "_BackupBeforeHitFall"

PLATE_COMPONENT = "Cube"     # component that tips over
FALL_PITCH = -85.0           # degrees; negative pitches the plate backwards
BLEND_SPEED = 12.0           # FInterpTo speed (higher = snappier)
DOWN_SECONDS = 3.0           # how long it stays down before standing up

IN = unreal.EdGraphPinDirection.EGPD_INPUT
OUT = unreal.EdGraphPinDirection.EGPD_OUTPUT

# Localised palette names differ per editor language; try these in order.
TYPE_CANDIDATES = {
    "tick": ["事件Tick", "EventTick", "Event Tick"],
    "any_damage": ["事件AnyDamage", "EventAnyDamage", "Event Any Damage"],
    "branch": ["流程控制|分支", "FlowControl|Branch"],
    "multiply": ["运算符|乘", "Operators|Multiply", "|乘"],
    "subtract": ["运算符|减", "Operators|Subtract", "|减"],
    "gte": ["运算符|大于等于", "Operators|GreaterEqual", "GreaterEqual"],
    "and": ["布尔|ANDBoolean", "Boolean|AND", "ANDBoolean"],
    "select_float": ["浮点数|SelectFloat", "SelectFloat"],
    "finterp": ["插值|FInterpTo", "FInterpTo"],
    "make_rotator": ["旋转|MakeRotator", "MakeRotator"],
    "set_rel_rot": ["SetRelativeRotation"],
    "game_time": ["GetGameTimeinSeconds", "GetGameTimeInSeconds"],
}

report = {"steps": [], "warnings": [], "errors": []}


def step(msg):
    report["steps"].append(msg)
    unreal.log("[hit_fall] " + msg)


# --------------------------------------------------------------------------
# pin helpers
# --------------------------------------------------------------------------

def find_pin(node, name, direction):
    for p in node.list_all_pins():
        if str(p.get_pin_name()) == name and p.get_pin_direction() == direction:
            return p
    raise RuntimeError(
        "node %s has no %s pin %r; pins=%s" % (
            node.get_node_title(), "input" if direction == IN else "output", name,
            [(str(p.get_pin_name()), str(p.get_pin_direction())) for p in node.list_all_pins()]))


def exec_in(node):
    pin = node.find_execute_pin()
    if not pin.is_valid():
        raise RuntimeError("node %s has no exec input" % node.get_node_title())
    return pin


def exec_out(node):
    pin = node.find_then_pin()
    if not pin.is_valid():
        raise RuntimeError("node %s has no exec output" % node.get_node_title())
    return pin


def connect(src_node, src_pin_name, dst_node, dst_pin_name):
    out_pin = find_pin(src_node, src_pin_name, OUT)
    in_pin = find_pin(dst_node, dst_pin_name, IN)
    if not out_pin.try_create_connection(in_pin):
        raise RuntimeError("could not connect %s.%s -> %s.%s" % (
            src_node.get_node_title(), src_pin_name, dst_node.get_node_title(), dst_pin_name))


def connect_exec(src_node, dst_node):
    out_pin = exec_out(src_node)
    in_pin = exec_in(dst_node)
    if not out_pin.try_create_connection(in_pin):
        raise RuntimeError("could not connect exec %s -> %s" % (
            src_node.get_node_title(), dst_node.get_node_title()))


def set_default(node, pin_name, value):
    pin = find_pin(node, pin_name, IN)
    if not pin.set_pin_value(str(value)):
        raise RuntimeError("could not set %s.%s = %r" % (node.get_node_title(), pin_name, value))


def place(node, x, y):
    node.set_node_pos(unreal.IntPoint(int(x), int(y)))
    return node


# --------------------------------------------------------------------------
# graph helpers
# --------------------------------------------------------------------------

def available_types(be):
    return [str(n) for n in be.list_available_nodes([])]


def resolve_type(all_types, key):
    candidates = TYPE_CANDIDATES[key]
    lowered = [(t, t.lower()) for t in all_types]
    for cand in candidates:
        needle = cand.lower()
        exact = [t for t, low in lowered if low == needle]
        if exact:
            return exact[0]
        partial = [t for t, low in lowered if needle in low]
        if partial:
            return min(partial, key=len)
    raise RuntimeError("no node type found for %r (tried %s)" % (key, candidates))


def ensure_variable(be, bp, name, basic_type):
    existing = [str(n) for n in unreal.BlueprintEditorLibrary.list_member_variable_names(bp, True)]
    if name in existing:
        return False
    pin_type = unreal.BlueprintEditorLibrary.get_basic_type_by_name(basic_type)
    if not be.add_member_variable(name, pin_type):
        raise RuntimeError("could not add member variable " + name)
    step("added variable " + name)
    return True


def build(bp, be, types):
    graph = unreal.BlueprintEditorLibrary.find_event_graph(bp)

    # Fresh start: drop the old (disconnected) scaffold nodes.
    old = list(be.list_all_nodes())
    if old:
        be.remove_nodes(old)
        step("removed %d old EventGraph nodes" % len(old))

    # ---------------- Event AnyDamage ----------------
    ev_damage = place(be.create_node_from_name(types["any_damage"], unreal.Vector2D(0, 0), [], None), 0, 0)
    now_a = place(be.create_node_from_name(types["game_time"], unreal.Vector2D(0, 0), [], None), 260, -80)
    set_down_start = place(be.add_set_member_variable_node(unreal.Name("DownStart")), 560, 0)
    set_is_down_on = place(be.add_set_member_variable_node(unreal.Name("IsDown")), 860, 0)

    connect_exec(ev_damage, set_down_start)
    connect(now_a, "ReturnValue", set_down_start, "DownStart")
    connect_exec(set_down_start, set_is_down_on)
    set_default(set_is_down_on, "IsDown", "true")

    # ---------------- Event Tick ----------------
    ev_tick = place(be.create_node_from_name(types["tick"], unreal.Vector2D(0, 0), [], None), 0, 620)

    get_is_down_target = place(be.add_get_member_variable_node(unreal.Name("IsDown")), 320, 470)
    select = place(be.create_node_from_name(types["select_float"], unreal.Vector2D(0, 0), [], None), 620, 470)
    set_default(select, "A", 1.0)
    set_default(select, "B", 0.0)
    connect(get_is_down_target, "IsDown", select, "bPickA")

    get_blend_cur = place(be.add_get_member_variable_node(unreal.Name("Blend")), 320, 640)
    interp = place(be.create_node_from_name(types["finterp"], unreal.Vector2D(0, 0), [], None), 920, 620)
    connect(get_blend_cur, "Blend", interp, "Current")
    connect(select, "ReturnValue", interp, "Target")
    connect(ev_tick, "DeltaSeconds", interp, "DeltaTime")
    set_default(interp, "InterpSpeed", BLEND_SPEED)

    set_blend = place(be.add_set_member_variable_node(unreal.Name("Blend")), 1220, 620)
    connect_exec(ev_tick, set_blend)
    connect(interp, "ReturnValue", set_blend, "Blend")

    get_blend_rot = place(be.add_get_member_variable_node(unreal.Name("Blend")), 320, 900)
    mul = place(be.create_node_from_name(types["multiply"], unreal.Vector2D(0, 0), [], None), 620, 900)
    connect(get_blend_rot, "Blend", mul, "A")
    set_default(mul, "B", FALL_PITCH)

    make_rot = place(be.create_node_from_name(types["make_rotator"], unreal.Vector2D(0, 0), [], None), 920, 900)
    connect(mul, "ReturnValue", make_rot, "Pitch")

    get_plate = place(be.add_get_member_variable_node(unreal.Name(PLATE_COMPONENT)), 620, 1080)
    set_rot = place(be.create_node_from_name(types["set_rel_rot"], unreal.Vector2D(0, 0), [], None), 1220, 860)
    connect_exec(set_blend, set_rot)
    connect(get_plate, PLATE_COMPONENT, set_rot, "self")
    connect(make_rot, "ReturnValue", set_rot, "NewRotation")

    # stand-up check: IsDown && (now - DownStart) >= DOWN_SECONDS
    get_is_down_check = place(be.add_get_member_variable_node(unreal.Name("IsDown")), 320, 1300)
    now_b = place(be.create_node_from_name(types["game_time"], unreal.Vector2D(0, 0), [], None), 320, 1420)
    get_down_start = place(be.add_get_member_variable_node(unreal.Name("DownStart")), 320, 1540)
    sub = place(be.create_node_from_name(types["subtract"], unreal.Vector2D(0, 0), [], None), 620, 1420)
    connect(now_b, "ReturnValue", sub, "A")
    connect(get_down_start, "DownStart", sub, "B")

    gte = place(be.create_node_from_name(types["gte"], unreal.Vector2D(0, 0), [], None), 920, 1420)
    connect(sub, "ReturnValue", gte, "A")
    set_default(gte, "B", DOWN_SECONDS)

    and_node = place(be.create_node_from_name(types["and"], unreal.Vector2D(0, 0), [], None), 1220, 1300)
    connect(get_is_down_check, "IsDown", and_node, "A")
    connect(gte, "ReturnValue", and_node, "B")

    branch = place(be.create_node_from_name(types["branch"], unreal.Vector2D(0, 0), [], None), 1520, 1180)
    connect_exec(set_rot, branch)
    connect(and_node, "ReturnValue", branch, "Condition")

    set_is_down_off = place(be.add_set_member_variable_node(unreal.Name("IsDown")), 1820, 1260)
    connect(branch, "then", set_is_down_off, "execute")
    set_default(set_is_down_off, "IsDown", "false")

    return graph


def main():
    bp = unreal.load_asset(TARGET_PATH)
    if not isinstance(bp, unreal.Blueprint):
        raise RuntimeError("could not load %s" % TARGET_PATH)

    if unreal.EditorAssetLibrary.does_asset_exist(BACKUP_PATH):
        step("backup already exists: " + BACKUP_PATH)
    else:
        if unreal.EditorAssetLibrary.duplicate_asset(TARGET_PATH, BACKUP_PATH):
            unreal.EditorAssetLibrary.save_asset(BACKUP_PATH, only_if_is_dirty=False)
            step("backup created: " + BACKUP_PATH)
        else:
            report["warnings"].append("could not create backup asset")

    be = unreal.BlueprintGraphEditor.get_graph_editor(
        unreal.BlueprintEditorLibrary.find_event_graph(bp))

    for name, basic in (("IsDown", "bool"), ("Blend", "real"), ("DownStart", "real")):
        ensure_variable(be, bp, name, basic)

    types = {key: resolve_type(available_types(be), key) for key in TYPE_CANDIDATES}
    step("resolved node types: " + ", ".join("%s=%s" % (k, v) for k, v in sorted(types.items())))

    graph = build(bp, be, types)
    step("graph has %d nodes" % len(list(be.list_all_nodes())))

    unreal.BlueprintEditorLibrary.compile_blueprint(bp)
    bad = list(be.list_nodes_with_errors())
    if bad:
        report["warnings"].append("compile errors on nodes: %s" %
                                  [str(n.get_node_title()) for n in bad])

    unreal.EditorAssetLibrary.save_loaded_asset(bp)
    step("saved " + TARGET_PATH)

    report["status"] = str(bp.get_editor_property("status"))
    report["variables"] = [str(n) for n in
                           unreal.BlueprintEditorLibrary.list_member_variable_names(bp, True)]
    report["variable_count"] = len(report["variables"])
    report["graph_path"] = graph.get_path_name()

    try:
        cdo = unreal.get_default_object(bp.generated_class())
        tick = cdo.get_editor_property("primary_actor_tick")
        flags = {k: str(v) for k, v in tick.to_dict().items()}
        report["actor_tick"] = {k: v for k, v in flags.items()
                                if "tick" in k.lower()}
        step("actor tick flags: " + str(report["actor_tick"]))
    except Exception:
        report["warnings"].append("could not read actor tick flags: " + traceback.format_exc())

    step("RESULT " + report["status"])


try:
    main()
except Exception:
    report["errors"].append(traceback.format_exc())
    unreal.log_error("[hit_fall] FAILED\n" + traceback.format_exc())
finally:
    try:
        out_path = os.path.join(unreal.Paths.project_saved_dir(), "target_hit_fall_report.json")
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=1)
        unreal.log("[hit_fall] report written to " + out_path)
    except Exception:
        unreal.log_warning("[hit_fall] could not write report: " + traceback.format_exc())
    unreal.log("[hit_fall] DONE errors=%d warnings=%d" % (
        len(report["errors"]), len(report["warnings"])))
