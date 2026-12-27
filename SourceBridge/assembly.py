"""Assemble independently imported model data in one Blender scene."""

from __future__ import annotations

import json

import bpy
from mathutils import Vector


def compatibility(base, part):
    """Equal names alone are not evidence of a shared bind pose."""
    if not base or not part:
        return set(), "one of the models has no armature"
    a, b = base.data.bones, part.data.bones
    common = set(a.keys()).intersection(b.keys())
    if not common:
        return common, "no common bones"
    if len(common) == 1 and min(len(a), len(b)) > 1:
        return common, "only one bone name matches"
    transform = base.matrix_world.inverted() @ part.matrix_world
    for name in sorted(common):
        x, y = a[name], b[name]
        if (x.parent.name if x.parent else "") != (y.parent.name if y.parent else ""):
            return common, f"different parents at {name}"
        other = transform @ y.matrix_local
        if (x.head_local - other.translation).length > 0.015:
            return common, f"different bind positions at {name}"
        if abs(x.matrix_local.to_quaternion().dot(other.to_quaternion())) < 0.99999:
            return common, f"different joint axes at {name}"
    return common, ""


def merge_rig(base, part, objects, activate):
    """Transfer unique bones and retain each mesh's original groups and weights."""
    names = [b.name for b in part.data.bones if b.name not in base.data.bones]
    change = base.matrix_world.inverted() @ part.matrix_world
    if names:
        activate(base)
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            for name in names:
                source = part.data.bones[name]
                bone = base.data.edit_bones.new(name)
                bone.head = change @ source.head_local
                bone.tail = change @ source.tail_local
                bone.align_roll(change.to_3x3() @ source.z_axis)
                bone.use_deform = source.use_deform
            for name in names:
                parent = part.data.bones[name].parent
                if parent:
                    base.data.edit_bones[name].parent = base.data.edit_bones[parent.name]
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    for obj in objects:
        if obj.parent == part:
            world = obj.matrix_world.copy()
            obj.parent = base
            obj.matrix_world = world
        for mod in obj.modifiers:
            if mod.type == "ARMATURE" and mod.object == part:
                mod.object = base
    data = part.data
    bpy.data.objects.remove(part, do_unlink=True)
    if not data.users:
        bpy.data.armatures.remove(data)
    return len(names)


def scope_materials(config, new_materials, links):
    # Do this before importing the next model. Two authors can both call a
    # material "eyes" while referring to entirely different VMT and VTF files.
    names = {}
    for mat in new_materials:
        original = mat.name
        mat["Source material"] = original
        mat.name = config["id"] + " / " + original
        names[original] = mat.name
    for item in links:
        item["name"] = names.get(item["name"], item["name"])
        item["model"] = config["id"]
    return [[names.get(name, name) for name in row] for row in config["skins"]]


def move_to_scene(temp, scene, config):
    """Preserve the imported child collections and per-view-layer visibility."""
    objects = list(temp.objects)
    hidden = [o for o in objects if o.hide_get()]
    group = bpy.data.collections.new(config["id"])
    scene.collection.children.link(group)
    for child in temp.collection.children:
        group.children.link(child)
    for ob in temp.collection.objects:
        group.objects.link(ob)
    for obj in objects:
        obj["Source model"] = config["id"]
    bpy.context.window.scene = scene
    bpy.data.scenes.remove(temp)
    bpy.context.view_layer.update()
    for obj in hidden:
        obj.hide_set(True)
    return objects


def spread(parts):
    """Leave the first origin unchanged. Offset only top-level objects."""
    right = None
    bpy.context.view_layer.update()
    for item in parts:
        points = [
            o.matrix_world @ Vector(corner)
            for o in item["body"]
            if not o.hide_get()
            for corner in o.bound_box
        ]
        if not points:
            continue
        low = min(p.x for p in points)
        high = max(p.x for p in points)
        spacing = max(0.1, (high - low) * 0.18)
        offset = right + spacing - low if right is not None else 0
        for obj in item["objects"]:
            if obj.parent is None:
                obj.location.x += offset
                obj["Source layout offset"] = offset
        item["report"]["offset_x"] = offset
        right = high + offset
    bpy.context.view_layer.update()


def assemble(scene, parts, separate, activate, warn):
    """Work on Source rest matrices, before orienting joints or creating actions."""
    groups = []
    for item in parts:
        cfg, rig = item["config"], item["rig"]
        record = item["report"] = {"model": cfg["id"], "meshes": [o.name for o in item["body"]]}
        host = None
        if groups and not separate and rig:
            reason = ""
            for candidate in groups:
                common, reason = compatibility(candidate["rig"], rig)
                if not reason:
                    host = candidate
                    break
            if host is None:
                record["reason"] = reason
                warn(f"{cfg['id']} kept on its own rig. {reason.capitalize()}.")
        if host is None:
            if rig:
                rig.name = cfg["name"] + " Rig"
            groups.append(
                {"config": dict(cfg, clips=list(cfg["clips"])), "rig": rig, "body": list(item["body"])}
            )
            record.update(
                rig=rig.name if rig else None, mode="separate" if separate or len(groups) > 1 else "base"
            )
            continue
        target = host["rig"]
        added = merge_rig(target, rig, item["objects"], activate)
        record.update(mode="shared", rig=target.name, shared_bones=len(common), added_bones=added)
        host["body"].extend(item["body"])
        combined = host["config"]
        if not combined.get("proportions") and cfg.get("proportions"):
            combined["proportions"] = cfg["proportions"]
        shared = {(c["library"], c["name"]) for c in combined["clips"] if c["library"]}
        for clip in cfg["clips"]:
            if clip["library"] and (clip["library"], clip["name"]) in shared:
                continue
            combined["clips"].append(clip)
    if separate:
        spread(parts)
    scene["Source assembly"] = json.dumps([i["report"] for i in parts], ensure_ascii=False)
    scene["Source model skins"] = json.dumps(
        {i["config"]["id"]: i["skins"] for i in parts}, ensure_ascii=False
    )
    return groups
