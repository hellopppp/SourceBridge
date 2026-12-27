"""Isolated Blender worker. Entry point for bridge.py, never the live session."""

from __future__ import annotations

import json
import math
import re
import sys
import traceback
from pathlib import Path

import bpy
from mathutils import Quaternion, Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from assembly import assemble, move_to_scene, scope_materials
from flexes import import_vta
from layers import bake_gestures
from rigging import clip_space, connect_joints, setup_skeleton
from shaders import connect_materials


def emit(kind, message, **fields):
    print("BRIDGE_EVENT " + json.dumps(dict(kind=kind, message=message, **fields)), flush=True)


_progress_window = None


def progress(pct, message):
    if _progress_window:
        start, width, prefix = _progress_window
        pct = round(start + width * min(1, max(0, (pct - 35) / 55)))
        message = prefix + message
    emit("progress", message, percent=pct)


def warn(message):
    emit("warning", message)


def activate(ob):
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    ob.hide_set(False)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob


def install_tools(archive):
    if bpy.app.version < (4, 1, 0):
        raise RuntimeError("Choose Blender 4.1 or later for Blender Source Tools 3.4.3.")
    progress(33, f"Loading Blender Source Tools in Blender {bpy.app.version_string}")
    if "FINISHED" not in bpy.ops.preferences.addon_install(filepath=archive):
        raise RuntimeError("Could not install Blender Source Tools from the selected ZIP.")
    if "FINISHED" not in bpy.ops.preferences.addon_enable(module="io_scene_valvesource"):
        raise RuntimeError("Blender Source Tools could not be enabled. Check the Blender version.")


def read_dmx(file, animation=False):
    from io_scene_valvesource import datamodel

    try:
        dm = datamodel.load(str(file))
        if "skeleton" not in dm.root:
            raise ValueError("Expected a model or skeletal animation, not a full SFM session.")
        if animation:
            if not dm.root.get("animationList") or dm.root.get("model"):
                raise ValueError("Choose a skeletal animation exported as DMX.")
            clips = dm.root["animationList"]["animations"]
            if len(clips) > 1:
                warn(f"{file.name} contains multiple takes. Blender Source Tools imports the first.")
            return float(clips[0].get("frameRate", 30))
        if not dm.root.get("model"):
            raise ValueError("Use Add clips with a reference model or .blend for animation-only DMX files.")
        return [
            elem.get("mtlName") for elem in dm.elements if elem.type == "DmeMaterial" and elem.get("mtlName")
        ]
    except Exception as error:
        raise ValueError(f"Cannot read {file.name}. {error}") from error


def choose_rig(config):
    rigs = [ob for ob in bpy.context.scene.objects if ob.type == "ARMATURE"]
    if config["armature"]:
        for ob in rigs:
            if ob.name == config["armature"]:
                return ob
        raise ValueError("Armature not found. Available names: " + ", ".join(o.name for o in rigs))
    if len(rigs) == 1:
        return rigs[0]
    if not rigs:
        return None
    current = bpy.context.active_object
    if current in rigs and current.select_get():
        return current
    raise ValueError(
        "Choose the target armature by name. Available names: " + ", ".join(o.name for o in rigs)
    )


def organize(config):
    """Separate non-default bodygroups and extras without removing editable geometry."""
    scene = bpy.context.scene
    groups = {}
    body = []
    all_meshes = [o for o in scene.objects if o.type == "MESH" and o.data.polygons]
    used = set()

    def collection(name):
        if name not in groups:
            group = bpy.data.collections.new(f"{len(groups) + 1:02}  {name}")
            scene.collection.children.link(group)
            groups[name] = group
        return groups[name]

    for mesh in config["meshes"]:
        stem = Path(mesh["path"]).stem
        candidates = [
            o
            for o in all_meshes
            if o not in used
            and (
                o.name.casefold() == stem.casefold()
                or re.sub(r"\.\d{3,}$", "", o.name).casefold() == stem.casefold()
                or any(c.name.casefold() == stem.casefold() for c in o.users_collection)
            )
        ]
        if not candidates:
            # A DMX may contain meshes whose names differ from its file name.
            if mesh["path"].lower().endswith(".smd"):
                warn(f"Could not identify mesh {stem} in Blender. Review the import log.")
            continue
        for obj in candidates:
            used.add(obj)
            group = collection(mesh["group"])
            for c in list(obj.users_collection):
                c.objects.unlink(obj)
            group.objects.link(obj)
            hidden = mesh["option"] != 0 or mesh["role"] != "body"
            obj["Source group"] = mesh["group"]
            obj["Source option"] = mesh["option"]
            obj["Source role"] = mesh["role"]
            obj.hide_render = hidden
            obj.hide_set(hidden)
            if mesh["role"] == "body":
                body.append(obj)
            else:
                obj.display_type = "WIRE"
            for flex in mesh["flex"]:
                stats = import_vta(obj, flex, config["up_axis"], warn)
                config.setdefault("flex_maps", []).append(stats)
                obj["Source flex mapping"] = "VTA positions"
    for obj in all_meshes:
        if obj not in used:
            body.append(obj)
            obj["Source group"] = obj.name
            obj["Source option"] = 0
            obj["Source role"] = "body"
        if obj.data.shape_keys:
            # Blender 5.2 creates new keys at 1.0. Never open a converted
            # model with every expression applied at once.
            obj.show_only_shape_key = False
            obj.active_shape_key_index = 0
            for key in list(obj.data.shape_keys.key_blocks)[1:]:
                key.value = 0.0
    for group in list(scene.collection.children):
        if not group.objects and not group.children:
            bpy.data.collections.remove(group)
    if not body:
        raise RuntimeError(
            "Blender Source Tools did not load any mesh faces. Check the QC and reference SMD/DMX files."
        )
    if not any(not obj.hide_get() for obj in body):
        body[0].hide_set(False)
        body[0].hide_render = False
    return body


def setup_rig(rig, config, body):
    if not rig.get("Source model"):
        rig.name = config["name"] + " Rig"
    rig.data.name = rig.name
    activate(rig)
    setup_skeleton(rig, config, body)


def curves(action):
    if hasattr(action, "slots") and len(action.slots):
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    yield from bag.fcurves
    elif hasattr(action, "fcurves"):
        yield from action.fcurves


def smd_bones(path):
    names = set()
    with open(path, encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            if line.strip().lower() == "skeleton":
                break
            match = re.match(r'^\s*\d+\s+"(.+)"\s+-?\d+', line)
            if match:
                names.add(match[1])
        if any(line.strip().lower() in ("triangles", "vertexanimation") for line in stream):
            raise ValueError("Choose a skeletal animation SMD, not a mesh or VTA.")
    return names


def assign_action(rig, action):
    ad = rig.animation_data_create()
    ad.action = action
    if action and hasattr(ad, "action_slot") and len(action.slots) == 1:
        ad.action_slot = action.slots[0]


def import_clips(rig, config):
    clips = config["clips"]
    if not clips:
        return []
    if not rig:
        raise ValueError("No armature was found for the selected animation clips.")
    scene = bpy.context.scene
    timeline = (scene.frame_start, scene.frame_end, scene.frame_current)
    previous = rig.animation_data.action if rig.animation_data else None
    previous_slot = getattr(rig.animation_data, "action_slot", None)
    previous_modes = {pb.name: pb.rotation_mode for pb in rig.pose.bones}
    preserved_pose = {pb.name: pb.matrix_basis.copy() for pb in rig.pose.bones} if config["existing"] else {}
    selection = list(bpy.context.selected_objects)
    active = bpy.context.view_layer.objects.active
    mode = active.mode if active else None
    was_hidden = rig.hide_get()
    original_fps = (scene.render.fps, scene.render.fps_base)
    original_subframe = scene.frame_subframe
    bones = set(rig.data.bones.keys())
    results = []
    partial = set()
    actions = []
    imports = []
    for index, clip in enumerate(clips):
        file = Path(clip["path"])
        if len(clips) <= 50 or index % max(1, len(clips) // 80) == 0:
            progress(
                45 + int(index / len(clips) * 25),
                f"Loading action {index + 1} of {len(clips)}  •  {file.stem}",
            )
        try:
            if file.suffix.lower() == ".smd":
                names = smd_bones(file)
                if names and not bones.intersection(names):
                    raise ValueError("No bone names match this rig.")
                if names - bones:
                    partial.update(names - bones)
            elif file.suffix.lower() == ".dmx":
                clip["fps"] = read_dmx(file, animation=True)
            activate(rig)
            # BST 3.4.3 otherwise adds every clip as another slot on a single action.
            assign_action(rig, None)
            rotation = "QUATERNION"
            if config["existing"] and sum(v == "XYZ" for v in previous_modes.values()) > len(bones) / 2:
                rotation = "XYZ"
            with clip_space(rig, clip):
                result = bpy.ops.import_scene.smd(
                    filepath=str(file),
                    append="VALIDATE",
                    boneMode="NONE",
                    rotMode=rotation,
                    upAxis=rig.get("Source up", config["up_axis"]),
                )
            action = rig.animation_data.action
            if "FINISHED" not in result or not action or not any(curves(action)):
                raise ValueError("No animation curves matched the target rig.")
            action.name = clip["name"]
            action.use_fake_user = True
            action["Source file"] = str(file)
            action["Source armature"] = rig.name
            action["Source rotation"] = rotation
            action["Source FPS"] = float(clip["fps"])
            action["Source loop"] = clip["loop"]
            action["Source kind"] = clip.get("kind", "absolute")
            action["Source proportions"] = clip.get("adjusted", False)
            if clip["library"]:
                action["Source library"] = clip["library"]
            actions.append(action)
            imports.append((clip, action))
            results.append(
                {
                    "name": action.name,
                    "source": str(file),
                    "frames": list(action.frame_range),
                    "fps": clip["fps"],
                    "library": clip["library"],
                    "kind": action["Source kind"],
                    "adjusted": action["Source proportions"],
                }
            )
        except (OSError, RuntimeError, ValueError) as exc:
            warn(f"Skipped animation {file.name}. {exc}")
    bake_gestures(imports, curves, progress, warn)
    for record, action in zip(results, actions):
        if "Source layers" in action:
            record["layers"] = action["Source layers"]
            record["frames"] = list(action.frame_range)
    if partial:
        warn(
            f"Some clips referenced {len(partial)} unmapped bones, including "
            + ", ".join(sorted(partial)[:4])
        )
    if config["existing"]:
        assign_action(rig, previous)
        if previous_slot:
            rig.animation_data.action_slot = previous_slot
        for pb in rig.pose.bones:
            pb.rotation_mode = previous_modes[pb.name]
            pb.matrix_basis = preserved_pose[pb.name]
        scene.frame_start, scene.frame_end = timeline[:2]
        scene.render.fps, scene.render.fps_base = original_fps
        scene.frame_set(timeline[2], subframe=original_subframe)
        bpy.ops.object.select_all(action="DESELECT")
        rig.hide_set(was_hidden)
        for ob in selection:
            ob.select_set(True)
        bpy.context.view_layer.objects.active = active
        if mode and mode != "OBJECT" and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode=mode)
        if not results:
            raise ValueError("No usable animations were imported. Select skeletal clips for this armature.")
    elif actions:
        # Poses and layers should not override the bind pose at startup.
        choices = [a for a in actions if "Source library" not in a and a["Source kind"] == "absolute"]
        preferred = next(
            (a for a in choices if a.name.lower().startswith("idle") and a.frame_range[1] > 1), None
        )
        preferred = preferred or next((a for a in choices if a.frame_range[1] > 1), None)
        assign_action(rig, preferred)
        for pb in rig.pose.bones:
            pb.matrix_basis.identity()
        if preferred:
            rate = preferred["Source FPS"]
            if preferred.frame_range[1] > 1:
                scene.render.fps = max(1, round(rate))
                scene.render.fps_base = scene.render.fps / rate
            scene.frame_start = int(preferred.frame_range[0])
            scene.frame_end = max(1, math.ceil(preferred.frame_range[1]))
        else:
            scene.frame_start, scene.frame_end = 0, 250
        scene.frame_set(scene.frame_start)
    return results


def frame_view(body):
    """Set up a front view that fits the visible model in all 3D workspaces."""
    bpy.context.view_layer.update()
    points = [ob.matrix_world @ Vector(corner) for ob in body if not ob.hide_get() for corner in ob.bound_box]
    low = Vector([min(p[i] for p in points) for i in range(3)])
    high = Vector([max(p[i] for p in points) for i in range(3)])
    span = max(high - low) or 1.0
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            view = area.spaces.active
            view.clip_end = max(1000, 15 * span)
            view.clip_start = max(0.001, span * 0.0001)
            view.overlay.show_relationship_lines = False
            view.overlay.show_extras = False
            view.overlay.show_cursor = False
            view.overlay.show_floor = False
            view.shading.type = "SOLID"
            view.shading.color_type = "TEXTURE"
            view.shading.light = "STUDIO"
            view.shading.show_specular_highlight = False
            rv = view.region_3d
            rv.view_location = (low + high) / 2
            rv.view_rotation = Quaternion((1, 0, 0), math.radians(87))
            rv.view_perspective = "ORTHO"
            aspect = max(1.0, area.width / max(1, area.height))
            rv.view_distance = max(span, (high.z - low.z) * min(aspect, 2.0)) * 0.77


def snapshot():
    objects = list(bpy.context.scene.objects)
    meshes = [ob for ob in objects if ob.type == "MESH" and ob.data.polygons]
    rigs = [ob for ob in objects if ob.type == "ARMATURE"]
    shapes = {
        ob.name: [k.name for k in ob.data.shape_keys.key_blocks][1:] for ob in meshes if ob.data.shape_keys
    }
    images = [im for im in bpy.data.images if im.source == "FILE" and im.users]
    return {
        "bones": sum(len(ob.data.bones) for ob in rigs),
        "meshes": len(meshes),
        "vertices": sum(len(ob.data.vertices) for ob in meshes),
        "faces": sum(len(ob.data.polygons) for ob in meshes),
        "weighted_meshes": sum(bool(ob.find_armature() and ob.vertex_groups) for ob in meshes),
        "mesh_names": [ob.name for ob in meshes],
        "armatures": {ob.name: len(ob.data.bones) for ob in rigs},
        "aligned": [ob.name for ob in rigs if ob.get("Source aligned")],
        "proportions": [ob.name for ob in rigs if ob.get("Source proportions")],
        "shapes": sum(map(len, shapes.values())),
        "shape_keys": shapes,
        "actions": sum(1 for a in bpy.data.actions if a.users > 0),
        "images": len(images),
        "packed_images": sum(bool(im.packed_file) for im in images),
        "materials": sum(bool(mat.users) for mat in bpy.data.materials),
    }


def save_and_verify(config, actions, materials):
    progress(91, "Saving the Blender file")
    before = snapshot()
    path = config["blend"]
    if Path(path).exists():
        raise FileExistsError(f"Refusing to overwrite {path}")
    bpy.context.preferences.filepaths.save_version = 0
    result = bpy.ops.wm.save_as_mainfile(
        filepath=path, compress=True, relative_remap=bool(config["existing"])
    )
    if "FINISHED" not in result:
        raise RuntimeError(f"Could not save {path}")
    progress(96, "Reopening the file and verifying the import")
    bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
    after = snapshot()
    for key in ("bones", "meshes", "faces", "vertices", "shapes", "weighted_meshes", "packed_images"):
        if before[key] != after[key]:
            raise ValueError(
                f"Save verification failed for {key}: {before[key]} before save, {after[key]} after."
            )
    for clip in actions:
        action = bpy.data.actions.get(clip["name"])
        if not action or not any(curves(action)):
            raise ValueError(f"Animation {clip['name']} was not preserved after saving.")
    if not config["existing"]:
        if config["pack"] and after["images"] != after["packed_images"]:
            raise ValueError("One or more images were not packed in the saved scene.")
        for image in bpy.data.images:
            if (
                image.users
                and image.source == "FILE"
                and not image.packed_file
                and not Path(bpy.path.abspath(image.filepath)).is_file()
            ):
                raise ValueError(f"Broken image link after saving: {image.name}")
    after.update(
        verified=True,
        blender=bpy.app.version_string,
        imported_actions=actions,
        material_links=materials,
        flex_maps=config.get("flex_maps", []),
        assembly=json.loads(bpy.context.scene.get("Source assembly", "[]")),
    )
    return after


def load_body(config):
    for mesh in config["meshes"]:
        path = Path(mesh["path"])
        if path.suffix.lower() == ".dmx":
            for material in read_dmx(path):
                directory = material.replace("\\", "/").rpartition("/")[0].strip("/")
                if directory and directory not in config["directories"]:
                    config["directories"].append(directory)
    result = bpy.ops.import_scene.smd(
        filepath=config["model"], doAnim=False, boneMode="NONE", createCollections=True, rotMode="QUATERNION"
    )
    if "FINISHED" not in result:
        raise RuntimeError(f"Blender Source Tools did not finish importing {config['name']}.")
    return organize(config)


def load_assembly(config, scene):
    global _progress_window
    models = [config, *config["parts"]]
    parts, materials, actions, body = [], [], [], []
    for i, cfg in enumerate(models):
        prefix = f"{i + 1}/{len(models)}  •  {cfg['name']}  •  "
        _progress_window = (35 + 30 * i / len(models), 30 / len(models), prefix)
        progress(35, "Importing meshes and flexes")
        # The add-on searches the entire active scene for a skeleton. Give
        # each independent input its own scene until compatibility is known.
        temp = bpy.data.scenes.new(cfg["id"])
        bpy.context.window.scene = temp
        known = set(bpy.data.materials)
        meshes = load_body(cfg)
        rig = choose_rig(cfg)
        if rig:
            rig.name = cfg["id"] + " input"
        links = connect_materials(cfg, meshes, progress, warn) if config["textures"] else []
        skins = scope_materials(cfg, set(bpy.data.materials) - known, links)
        objects = move_to_scene(temp, scene, cfg)
        parts.append({"config": cfg, "rig": rig, "body": meshes, "objects": objects, "skins": skins})
        body.extend(meshes)
        materials.extend(links)
        if i:
            config.setdefault("flex_maps", []).extend(cfg.get("flex_maps", []))
    _progress_window = None
    progress(65, "Matching joint positions and assembling models")
    groups = assemble(scene, parts, config["separate_rigs"], activate, warn)
    for i, group in enumerate(groups):
        cfg, rig = group["config"], group["rig"]
        if rig:
            setup_rig(rig, cfg, group["body"])
        _progress_window = (66 + 24 * i / len(groups), 24 / len(groups), cfg["name"] + "  •  ")
        # Other armatures have their own actions. Keep the main model's playback settings.
        timeline = (
            scene.frame_start,
            scene.frame_end,
            scene.frame_current,
            scene.render.fps,
            scene.render.fps_base,
        )
        actions.extend(import_clips(rig, cfg))
        if rig:
            activate(rig)
            connect_joints(rig)
        if i:
            scene.frame_start, scene.frame_end, frame, scene.render.fps, scene.render.fps_base = timeline
            scene.frame_set(frame)
    _progress_window = None
    activate(groups[0]["rig"] or body[0])
    frame_view(body)
    return actions, materials


def main(job_file):
    config = json.loads(job_file.read_text(encoding="utf-8"))
    if config["existing"]:
        bpy.ops.wm.open_mainfile(filepath=config["existing"], use_scripts=False)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.preferences.edit.use_global_undo = False
    install_tools(config["source_tools"])
    materials = []
    if config["existing"]:
        actions = import_clips(choose_rig(config), config)
    else:
        scene = bpy.context.scene
        scene.name = config["name"]
        scene.render.fps = 30
        scene.view_settings.view_transform = "Standard"
        if config.get("parts"):
            actions, materials = load_assembly(config, scene)
        else:
            progress(38, "Importing the armature, mesh weights and flexes")
            body = load_body(config)
            scene["Source skin families"] = json.dumps(config["skins"], ensure_ascii=False)
            rig = choose_rig(config)
            if rig:
                setup_rig(rig, config, body)
            progress(44, "Checking action files")
            actions = import_clips(rig, config)
            if rig:
                activate(rig)
                connect_joints(rig)
            if config["textures"]:
                progress(71, "Resolving VMTs and converting VTF textures")
                materials = connect_materials(config, body, progress, warn)
            activate(rig or body[0])
            frame_view(body)
    stats = save_and_verify(config, actions, materials)
    (job_file.parent / "result.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[sys.argv.index("--") + 1]))
    except Exception as exc:
        emit("error", str(exc))
        traceback.print_exc()
        raise
