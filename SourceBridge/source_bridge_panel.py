"""Optional Blender sidebar, loaded for this session by Open in Blender."""

# Blender requires bl_options on the operator class itself.
# ruff: noqa: RUF012

bl_info = {
    "name": "Source Bridge • Model controls",
    "author": "Source Bridge",
    "version": (0, 0, 1),
    "blender": (4, 1, 0),
    "location": "3D Viewport > Sidebar > Source",
    "description": "Browse imported actions, bodygroups, skin families and shape keys",
    "category": "Animation",
}

import json
import math
import sys
from pathlib import Path

import bpy
from bpy.props import CollectionProperty, EnumProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

SCRIPT_FOLDER = str(Path(__file__).resolve().parent)


def target_rig(context):
    obj = context.active_object
    if obj:
        rig = obj if obj.type == "ARMATURE" else obj.find_armature() if obj.type == "MESH" else None
        if rig:
            return rig.parent if rig.get("Source part") and rig.parent else rig
    rigs = [o for o in context.scene.objects if o.type == "ARMATURE" and not o.get("Source part")]
    return rigs[0] if len(rigs) == 1 else None


# Blender keeps pointers to the strings returned by a dynamic enum callback.
_items = []


def clip_items(_self, context):
    global _items
    rig = target_rig(context)
    _items = []
    for a in bpy.data.actions:
        if "Source file" not in a:
            continue
        if a.get("Source kind") in ("corrective", "proportions"):
            continue
        owner = a.get("Source armature")
        if rig and owner and owner != rig.name and owner in context.scene.objects:
            continue
        start, end = a.frame_range
        info = f"{round(end - start) + 1}f   {a.get('Source FPS', 30):g} fps"
        if a.get("Source kind") == "delta":
            info += "   additive"
        if a.get("Source kind") == "layered":
            info += "   gesture"
        if a.get("Source library"):
            info += "   " + Path(a["Source library"]).stem
        _items.append((a.name, f"{a.name}    ·    {info}", a["Source file"]))
    return _items


def reset_pose(rig):
    # Imported delta poses can leave unkeyed channels from the previous action.
    if rig.get("Source Bridge"):
        for bone in rig.pose.bones:
            bone.matrix_basis.identity()


class SOURCEBRIDGE_OT_action(bpy.types.Operator):
    bl_idname = "source_bridge.action"
    bl_label = "Find Source action"
    bl_description = "Choose an imported action and use its frame range and frame rate"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "clip"
    clip: EnumProperty(name="Action", items=clip_items)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def execute(self, context):
        rig = target_rig(context)
        action = bpy.data.actions.get(self.clip)
        if not rig or not action:
            self.report({"ERROR"}, "Select the target armature and an imported clip")
            return {"CANCELLED"}
        ad = rig.animation_data_create()
        if ad.action and ad.action != action and not ad.action.library:
            ad.action.use_fake_user = True
        ad.action = None
        reset_pose(rig)
        if "Source rotation" in action:
            for pb in rig.pose.bones:
                pb.rotation_mode = action["Source rotation"]
        ad.action = action
        if hasattr(ad, "action_slot") and len(action.slots) == 1:
            ad.action_slot = action.slots[0]
        scene = context.scene
        scene.frame_start = math.floor(action.frame_range[0])
        scene.frame_end = max(scene.frame_start + 1, math.ceil(action.frame_range[1] - 0.0001))
        scene.use_preview_range = False
        rate = action.get("Source FPS", 30)
        if rate > 0:
            scene.render.fps = max(1, round(rate))
            scene.render.fps_base = scene.render.fps / rate
        scene.frame_set(scene.frame_start)
        return {"FINISHED"}


class SOURCEBRIDGE_OT_rest(bpy.types.Operator):
    bl_idname = "source_bridge.rest"
    bl_label = "Rest pose"
    bl_description = "Unlink the current action and reset the imported rig"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        rig = target_rig(context)
        if not rig or not rig.get("Source Bridge"):
            return {"CANCELLED"}
        ad = rig.animation_data_create()
        if ad.action:
            ad.action.use_fake_user = True
            ad.action = None
        reset_pose(rig)
        context.scene.frame_set(context.scene.frame_start)
        return {"FINISHED"}


class SOURCEBRIDGE_OT_part(bpy.types.Operator):
    bl_idname = "source_bridge.part"
    bl_label = "Toggle bodygroup"
    bl_description = "Show this variation instead of its siblings, or click again to hide it"
    bl_options = {"REGISTER", "UNDO"}
    part: StringProperty()

    def execute(self, context):
        obj = context.scene.objects.get(self.part)
        if not obj or "Source group" not in obj:
            return {"CANCELLED"}
        hide = not obj.hide_get()
        for other in context.scene.objects:
            if other.get("Source part") != obj.get("Source part"):
                continue
            if other.get("Source model") != obj.get("Source model"):
                continue
            if other.get("Source group") != obj["Source group"]:
                continue
            if other.get("Source role") != "body" or other.name not in context.view_layer.objects:
                continue
            if other != obj and hide:
                continue
            off = hide or other["Source option"] != obj["Source option"]
            other.hide_set(off)
            other.hide_render = off
        return {"FINISHED"}


def attach_part(context, target, path):
    """Keep the accessory's skinning. Only bones with the same names follow the master."""
    if not path.is_file() or path.suffix.casefold() != ".blend":
        raise ValueError(f"Select a Blender file for {path.name}")
    if bpy.data.filepath and path.resolve() == Path(bpy.data.filepath).resolve():
        raise ValueError("Choose a separate part, not this scene.")
    with bpy.data.libraries.load(str(path), link=False) as (source, dest):
        dest.objects = list(source.objects)
    loaded = [o for o in dest.objects if o]
    rigs = [o for o in loaded if o.type == "ARMATURE" and not o.get("Source part")]
    rig = rigs[0] if len(rigs) == 1 else None
    meshes = [
        o
        for o in loaded
        if o.type == "MESH"
        and o.data.polygons
        and o.find_armature() == rig
        and o.get("Source role", "body") == "body"
    ]
    common = set(target.data.bones.keys()).intersection(rig.data.bones.keys()) if rig else set()
    if not common or not meshes:
        # These objects have just been read into memory and are not linked to any scene.
        for ob in loaded:
            if not ob.users_scene:
                bpy.data.objects.remove(ob, do_unlink=True)
        raise ValueError(f"{path.name} needs one weighted armature with matching bone names.")
    collection = bpy.data.collections.new(path.stem)
    context.scene.collection.children.link(collection)
    collection.objects.link(rig)
    rig["Source part"] = collection.name
    rig.parent = target
    if rig.animation_data:
        rig.animation_data.action = None
    for bone in rig.pose.bones:
        bone.matrix_basis.identity()
        if bone.name in common:
            constraint = bone.constraints.new("COPY_TRANSFORMS")
            constraint.name = "Follow Source rig"
            constraint.target = target
            constraint.subtarget = bone.name
            constraint.owner_space = "POSE"
            constraint.target_space = "POSE"
    for obj in meshes:
        obj["Source part"] = collection.name
        collection.objects.link(obj)
        obj.hide_set(obj.hide_render)
    rig.hide_set(True)
    context.view_layer.update()
    return len(common), len(rig.data.bones)


class SOURCEBRIDGE_OT_attach(bpy.types.Operator, ImportHelper):
    bl_idname = "source_bridge.attach"
    bl_label = "Attach converted parts"
    bl_description = "Add compatible .blend files and make matching bones follow this rig"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".blend"
    filter_glob: StringProperty(default="*.blend", options={"HIDDEN"})
    directory: StringProperty(subtype="DIR_PATH")
    files: CollectionProperty(type=bpy.types.OperatorFileListElement)

    def execute(self, context):
        target = target_rig(context)
        if not target:
            self.report({"ERROR"}, "Select the main armature first")
            return {"CANCELLED"}
        paths = [Path(self.directory) / item.name for item in self.files] or [Path(self.filepath)]
        loaded = 0
        for path in paths:
            try:
                matched, total = attach_part(context, target, path)
                self.report({"INFO"}, f"{path.stem} follows {matched} of {total} bones")
                loaded += 1
            except (ValueError, RuntimeError, OSError) as error:
                self.report({"WARNING"}, str(error))
        return {"FINISHED"} if loaded else {"CANCELLED"}


def nearby_qc():
    if not bpy.data.filepath:
        return None
    folder = Path(bpy.data.filepath).parent / "decompiled"
    choices = list(folder.glob("*.qc"))
    return choices[0] if len(choices) == 1 else None


class SOURCEBRIDGE_OT_refresh(bpy.types.Operator):
    bl_idname = "source_bridge.refresh_flexes"
    bl_label = "Restore flexes from VTA"
    bl_description = "Replace imported flex coordinates with the original VTA data beside the .blend file"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        path = nearby_qc()
        if not path:
            self.report({"WARNING"}, "The decompiled folder and one QC are required beside this file.")
            return {"CANCELLED"}
        sys.path.insert(0, SCRIPT_FOLDER)
        try:
            from flexes import import_vta
            from qc import Plan
        except ImportError:
            self.report({"ERROR"}, "Open this file with Source Bridge to restore its VTA data.")
            return {"CANCELLED"}
        finally:
            sys.path.pop(0)
        changed = 0
        messages = []
        plan = Plan(path).parse()
        for mesh in plan.meshes:
            if not mesh["flex"]:
                continue
            obj = next(
                (
                    o
                    for o in context.scene.objects
                    if o.type == "MESH"
                    and not o.get("Source part")
                    and o.get("Source group") == mesh["group"]
                    and o.get("Source option") == mesh["option"]
                ),
                None,
            )
            if obj is None:
                continue
            for flex in mesh["flex"]:
                try:
                    info = import_vta(obj, flex, plan.axis, messages.append, replace=True)
                    changed += info["shapes"]
                    obj["Source flex mapping"] = "VTA positions"
                except (OSError, ValueError) as exc:
                    messages.append(str(exc))
        if changed and not messages:
            for obj in context.scene.objects:
                if obj.name.startswith("VTA vertices") and obj.type == "MESH" and not obj.data.polygons:
                    obj.hide_set(True)
                    obj.hide_render = True
        for message in messages:
            self.report({"WARNING"}, message)
        self.report({"INFO"}, f"Restored {changed} flexes. Save a copy to keep these changes.")
        return {"FINISHED"}


def skins(scene, model=""):
    try:
        if model:
            rows = json.loads(scene.get("Source model skins", "{}")).get(model, [])
        else:
            rows = json.loads(scene.get("Source skin families", "[]"))
        return rows if rows and all(isinstance(r, list) and len(r) == len(rows[0]) for r in rows) else []
    except (TypeError, ValueError):
        return []


class SOURCEBRIDGE_OT_skin(bpy.types.Operator):
    bl_idname = "source_bridge.skin"
    bl_label = "Apply skin"
    bl_description = "Swap material assignments using the QC skin families"
    bl_options = {"REGISTER", "UNDO"}
    index: IntProperty(min=0)
    model: StringProperty()

    def execute(self, context):
        families = skins(context.scene, self.model)
        if self.index >= len(families):
            return {"CANCELLED"}
        target = families[self.index]
        if any(bpy.data.materials.get(name) is None for name in target):
            self.report({"WARNING"}, "This skin needs missing materials. Convert with Link materials on.")
            return {"CANCELLED"}
        slots = {}
        for row in families:
            slots.update((name, i) for i, name in enumerate(row))
        for obj in context.scene.objects:
            if obj.get("Source role") != "body":
                continue
            if obj.get("Source model", "") != self.model or obj.get("Source part"):
                continue
            for slot in obj.material_slots:
                if slot.material and slot.material.name in slots:
                    slot.material.use_fake_user = True
                    slot.material = bpy.data.materials[target[slots[slot.material.name]]]
        if self.model:
            state = json.loads(context.scene.get("Source active skins", "{}"))
            state[self.model] = self.index
            context.scene["Source active skins"] = json.dumps(state)
        else:
            context.scene["Source active skin"] = self.index
        return {"FINISHED"}


class SOURCEBRIDGE_OT_select(bpy.types.Operator):
    bl_idname = "source_bridge.select_rig"
    bl_label = "Select rig"
    bl_description = "Select this armature and toggle pose mode"
    bl_options = {"REGISTER", "UNDO"}
    name: StringProperty()

    def execute(self, context):
        rig = context.view_layer.objects.get(self.name)
        if not rig or rig.type != "ARMATURE":
            return {"CANCELLED"}
        leaving = context.active_object == rig and rig.mode == "POSE"
        if context.active_object and context.active_object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="DESELECT")
        rig.hide_set(False)
        rig.select_set(True)
        context.view_layer.objects.active = rig
        if not leaving:
            bpy.ops.object.mode_set(mode="POSE")
        return {"FINISHED"}


class SOURCEBRIDGE_PT_main(bpy.types.Panel):
    bl_label = "Source Bridge"
    bl_idname = "SOURCEBRIDGE_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Source"

    def draw(self, context):
        col = self.layout.column(align=True)
        rig = target_rig(context)
        rigs = [o for o in context.view_layer.objects if o.type == "ARMATURE" and not o.get("Source part")]
        if len(rigs) > 1:
            col.label(text="Pose a model")
            for item in rigs:
                col.operator(
                    "source_bridge.select_rig", text=item.name, icon="ARMATURE_DATA", depress=item == rig
                ).name = item.name
        if not rig:
            col.label(text="Select an imported armature.")
            return
        if len(rigs) <= 1:
            col.label(text=rig.name, icon="ARMATURE_DATA")
            col.operator(
                "source_bridge.select_rig",
                text="Exit pose mode" if rig.mode == "POSE" else "Pose rig",
                icon="POSE_HLT",
            ).name = rig.name
        col.prop(rig.data, "display_type", text="Bones")
        col.prop(rig, "show_in_front")
        if rig.get("Source Bridge") and len(rig.data.collections) > 1:
            group_grid = col.grid_flow(columns=2, align=True)
            for group in rig.data.collections:
                group_grid.prop(group, "is_visible", text=group.name, toggle=True)
        col.separator()
        if rig.animation_data and rig.animation_data.action:
            col.label(text=rig.animation_data.action.name, icon="ACTION")
        col.operator("source_bridge.action", text="Find action", icon="VIEWZOOM")
        row = col.row(align=True)
        playing = context.screen.is_animation_playing
        row.operator(
            "screen.animation_play", text="Pause" if playing else "Play", icon="PAUSE" if playing else "PLAY"
        )
        if rig.get("Source Bridge"):
            row.operator("source_bridge.rest", icon="LOOP_BACK")
        col.separator()
        col.operator("source_bridge.attach", text="Attach .blend part", icon="APPEND_BLEND")


class SOURCEBRIDGE_PT_parts(bpy.types.Panel):
    bl_parent_id = "SOURCEBRIDGE_PT_main"
    bl_label = "Bodygroups and skins"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Source"

    def draw(self, context):
        layout = self.layout
        objects = [
            o
            for o in context.scene.objects
            if o.get("Source role") == "body" and o.name in context.view_layer.objects
        ]
        if not objects:
            layout.label(text="No bodygroups in this scene.")
        for model in dict.fromkeys(o.get("Source model", "") for o in objects):
            if model:
                layout.label(text=model)
            families = skins(context.scene, model)
            if len(families) > 1:
                selected = (
                    json.loads(context.scene.get("Source active skins", "{}")).get(model, 0)
                    if model
                    else context.scene.get("Source active skin", 0)
                )
                grid = layout.grid_flow(columns=3, align=True)
                for i in range(len(families)):
                    button = grid.operator("source_bridge.skin", text=f"Skin {i + 1}", depress=selected == i)
                    button.index = i
                    button.model = model
                layout.separator()
            group = layout.column(align=True)
            for obj in objects:
                if obj.get("Source model", "") != model:
                    continue
                active = not obj.hide_get()
                button = group.operator(
                    "source_bridge.part",
                    text=obj.name,
                    depress=active,
                    icon="HIDE_OFF" if active else "HIDE_ON",
                )
                button.part = obj.name


class SOURCEBRIDGE_PT_shapes(bpy.types.Panel):
    bl_parent_id = "SOURCEBRIDGE_PT_main"
    bl_label = "Facial flexes"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Source"

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        meshes = [
            o
            for o in context.scene.objects
            if o.type == "MESH"
            and o.data.shape_keys
            and o.name in context.view_layer.objects
            and not o.hide_get()
        ]
        if not meshes:
            col.label(text="No shape keys on visible meshes.")
            return
        if any(o.get("Source role") and not o.get("Source flex mapping") for o in meshes) and nearby_qc():
            col.operator("source_bridge.refresh_flexes", text="Restore flexes from VTA", icon="FILE_REFRESH")
        col.prop(context.window_manager, "source_bridge_filter", text="", icon="VIEWZOOM")
        search = context.window_manager.source_bridge_filter.casefold()
        for obj in meshes:
            col.label(text=obj.name)
            for shape in list(obj.data.shape_keys.key_blocks)[1:]:
                if search in shape.name.casefold():
                    col.prop(shape, "value", text=shape.name, slider=True)


CLASSES = (
    SOURCEBRIDGE_OT_select,
    SOURCEBRIDGE_OT_action,
    SOURCEBRIDGE_OT_rest,
    SOURCEBRIDGE_OT_part,
    SOURCEBRIDGE_OT_attach,
    SOURCEBRIDGE_OT_refresh,
    SOURCEBRIDGE_OT_skin,
    SOURCEBRIDGE_PT_main,
    SOURCEBRIDGE_PT_parts,
    SOURCEBRIDGE_PT_shapes,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.source_bridge_filter = StringProperty(name="Filter flexes", options={"SKIP_SAVE"})


def unregister():
    del bpy.types.WindowManager.source_bridge_filter
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


def show_controls():
    # Defer until the UI region exists. This runs only for "Open in Blender".
    if bpy.context.screen:
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "UI"), None)
                if region and hasattr(region, "active_panel_category"):
                    try:
                        region.active_panel_category = "Source"
                    except (TypeError, RuntimeError):
                        pass


if __name__ == "__main__":
    if not hasattr(bpy.types, "SOURCEBRIDGE_PT_main"):
        register()
    if not bpy.app.background and bpy.context.screen:
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.show_region_ui = True
        bpy.app.timers.register(show_controls, first_interval=0.35)
