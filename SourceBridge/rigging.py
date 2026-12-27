"""Orient the actual Blender joints while preserving Source skinning and clip space."""

from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector


def _label(name):
    return name.lower().split("bip01_")[-1]


def bone_group(name):
    name = _label(name)
    if re.search(r"twist|helper|attach|forward|^ik[._]|_meta_", name):
        return "Helpers"
    if re.search(r"finger|thumb|index|pinky|ring[._]|middle[._]", name):
        return "Fingers"
    if re.search(r"eye|lid|brow|jaw|lip|cheek|nose|face|tongue|mouth|chin", name):
        return "Face"
    if re.search(r"hair|bang|ponytail|braid", name):
        return "Hair"
    if re.search(r"weapon|umbrella|^rib_|gun|prop[._]", name):
        return "Props"
    if re.search(r"skirt|dress|cloth|coat|bag|purse|ribbon|scarf|cape", name):
        return "Clothing"
    if re.search(
        r"pelvis|hips?|spine|clavicle|head|neck|chest|shoulder|arm|elbow|wrist|hand|thigh|leg|calf|knee|foot|toe|ankle|^root$",
        name,
    ):
        return "Body"
    return "Other"


def continuation(bone, children):
    """Prefer anatomical continuations over twist, attachment and accessory branches."""
    name = _label(bone.name)
    if name in ("head", "head1") or name.endswith(("_head", ".head")):
        return None
    targets = {
        "pelvis": "spine",
        "hips": "spine",
        "spine": "spine|neck",
        "neck": "head",
        "clavicle": "upperarm",
        "upperarm": "forearm|lowerarm",
        "forearm": "hand",
        "lowerarm": "hand",
        "hand": r"finger2$|middle",
        "thigh": "calf|shin|lowerleg",
        "calf": "foot",
        "shin": "foot",
        "foot": "toe",
    }
    for start, pattern in targets.items():
        if start in name:
            found = [
                c for c in children if re.search(pattern, _label(c.name)) and bone_group(c.name) != "Helpers"
            ]
            if found:
                return found[0]
    common = [c for c in children if bone_group(c.name) == bone_group(bone.name)]
    if len(common) == 1:
        return common[0]
    if len(children) == 1 and bone_group(children[0].name) not in ("Props", "Helpers"):
        return children[0]
    return None


def _tail(bone, size):
    name = _label(bone.name)
    children = [c for c in bone.children if (c.head - bone.head).length > 0.0001]
    child = continuation(bone, children)
    if child is not None:
        return child.head.copy()
    # Studio biped head, toe and fingertip bones continue along Source X.
    if "bip01_" in bone.name.lower():
        if name in ("head", "head1"):
            return bone.head + bone.x_axis.normalized() * size * 0.08
        if "finger" in name or "toe" in name:
            length = (bone.head - bone.parent.head).length if bone.parent else size * 0.02
            return bone.head + bone.x_axis.normalized() * min(size * 0.04, length * 0.75)
    # For loose controls and other terminal bones the original local direction
    # is meaningful. Give them visible handles without stretching off the mesh.
    return bone.head + bone.y_axis.normalized() * max(size * 0.014, 0.001)


def source_pose(path):
    """First local SMD frame keyed by name, even for sparse Crowbar corrections."""
    if not path or Path(path).suffix.lower() != ".smd":
        return {}
    names, result = {}, {}
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        for line in handle:
            if line.strip().lower() == "skeleton":
                break
            match = re.match(r'^\s*(\d+)\s+"(.+)"\s+-?\d+', line)
            if match:
                names[int(match[1])] = match[2]
        for line in handle:
            fields = line.split()
            if not fields:
                continue
            if fields[0].lower() in ("end", "time") and result:
                break
            if len(fields) >= 7 and fields[0].isdigit() and int(fields[0]) in names:
                rotation = Euler(tuple(map(float, fields[4:7]))).to_matrix().to_4x4()
                rotation.translation = Vector(map(float, fields[1:4]))
                result[names[int(fields[0])]] = rotation
    return result


def setup_skeleton(rig, config, meshes):
    rig["Source Bridge"] = True
    rig["Source up"] = config["up_axis"]
    rig.data.display_type = config["bone_display"]
    rig.show_in_front = True
    visible = [obj for obj in meshes if not obj.hide_get()] or meshes
    size = max(max(o.dimensions) for o in visible) or 1
    original = {b.name: b.matrix_local.copy() for b in rig.data.bones}
    attached = {o: o.matrix_world.copy() for o in rig.children if o.parent_type == "BONE"}
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        for bone in rig.data.edit_bones:
            if bone.use_connect or any(c.use_connect for c in bone.children):
                continue
            if config.get("source_axes"):
                bone.length = max(bone.length, size * 0.018)
                continue
            end = _tail(bone, size)
            turn = bone.y_axis.rotation_difference(end - bone.head)
            roll = turn @ bone.z_axis
            bone.tail = end
            bone.align_roll(roll)
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    groups = {}
    primary = sum(bone_group(b.name) == "Body" for b in rig.data.bones) >= 5
    proportion = source_pose(config.get("proportions"))
    for pb in rig.pose.bones:
        pb.custom_shape = None
        pb.rotation_mode = "QUATERNION"
        bone = pb.bone
        # C maps aligned bone coordinates into the original Source coordinates.
        # Storing it on the bone also allows appending clips to this saved file.
        change = original[bone.name].to_quaternion().inverted() @ bone.matrix_local.to_quaternion()
        bone["Source axes"] = list(change.normalized())
        if bone.name in proportion:
            bone["Source offset"] = list(proportion[bone.name].translation)
        if (original[bone.name].translation - bone.head_local).length > 0.0001:
            raise ValueError(f"Alignment moved the bind position of {bone.name}")
        label = bone_group(bone.name)
        if label not in groups:
            group = rig.data.collections.new(label)
            group.is_visible = not primary or label in ("Body", "Fingers")
            groups[label] = group
        groups[label].assign(bone)
    bpy.context.view_layer.update()
    for obj, matrix in attached.items():
        obj.matrix_world = matrix
    rig["Source aligned"] = not config.get("source_axes")
    rig["Source proportions"] = bool(proportion)


def _frames(rig, clip, frames, up):
    """Change the basis of each local pose before Source Tools creates F-curves.

    P_aligned = C_parent^-1 P_source C_bone. The rest change cancels in the
    skinning matrix, so a rotated handle still drives its original vertices.
    """
    corrections = source_pose(clip.get("correction"))
    kind = clip.get("kind", "absolute")
    shared = bool(clip.get("library"))
    reference = clip["name"].casefold() in ("reference", "ref")
    auto = rig.get("Source proportions", False)
    if kind == "absolute" and clip.get("layers"):
        children = [keys[0].matrix for pb, keys in frames.items() if pb.parent and keys]
        if children and all(m.translation.length < 0.0001 for m in children):
            # The controller SMD is just a duration. Start with neutral
            # channels and bake its QC layers once their actions are present.
            clip["kind"] = "layered"
            for pb, keys in frames.items():
                bone = pb.bone
                basis = bone.parent.matrix_local.inverted() if bone.parent else up.inverted()
                rest = basis @ bone.matrix_local
                for key in keys:
                    key.matrix = rest.copy()
            return

    def axes(bone):
        if not bone or "Source axes" not in bone:
            return Matrix.Identity(4)
        return Quaternion(bone["Source axes"]).normalized().to_matrix().to_4x4()

    if auto and not shared and not reference and kind == "absolute":
        # A manually selected animation can belong to the same stock library
        # as an $includemodel clip. Detect its skeleton from non-root offsets,
        # so a clip authored directly for the model isn't corrected twice.
        candidates = matches = 0
        for pb, keys in frames.items():
            bone = pb.bone
            if not keys or not bone.parent or "Source offset" not in bone:
                continue
            offset = Vector(bone["Source offset"])
            if offset.length < 0.1:
                continue
            pos = next((k.matrix.translation for k in keys if k.pos), None)
            if pos is None:
                continue
            rest = axes(bone.parent) @ (bone.parent.matrix_local.inverted() @ bone.head_local)
            candidates += 1
            if (pos + offset - rest).length < max(0.035, offset.length * 0.1):
                matches += 1
        shared = matches >= 3 and matches > candidates / 2
    if auto and (shared or reference) and kind == "absolute":
        clip["adjusted"] = True
    for pb, keys in frames.items():
        if not keys:
            continue
        bone = pb.bone
        parent = bone.parent
        child_basis = axes(bone)
        parent_basis = axes(parent)
        local = (
            parent.matrix_local.inverted() @ bone.matrix_local
            if parent
            else up.inverted() @ bone.matrix_local
        )
        bind = parent_basis @ local @ child_basis.inverted()
        left = parent_basis.inverted()
        inverse_parent = left
        shift = Vector((0, 0, 0))
        correction = corrections.get(pb.name, Matrix.Identity(4))
        first = keys[0].matrix.translation
        if kind == "corrective":
            correction = keys[0].matrix.copy()
        if kind in ("delta", "corrective", "proportions"):
            # Sparse additive layers are previewed relative to the mesh bind.
            # A proportions layer has already been applied to this bind pose.
            left = left @ bind @ correction.inverted()
            shift = bind.translation - correction.translation
            if kind == "proportions":
                shift = bind.translation - first
        elif auto and (reference or shared):
            if reference:
                shift = bind.translation - first
            elif parent and bone_group(pb.name) in ("Body", "Fingers", "Helpers"):
                # A shared clip uses the game skeleton's bone lengths. Retain
                # any animated translation relative to its starting location.
                shift = bind.translation - first
            elif not parent and "Source offset" in bone:
                shift = Vector(bone["Source offset"])
        elif shared and parent and "bip01_" in bone.name.lower():
            shift = bind.translation - first
        track_motion = bool(parent and "bip01_" in bone.name.lower() and not bone.get("Source slides"))
        for key in keys:
            source = key.matrix
            result = left @ source @ child_basis
            if key.pos:
                result.translation = inverse_parent @ (source.translation + shift)
                if track_motion and (result.translation - local.translation).length > 0.005:
                    bone["Source slides"] = True
                    track_motion = False
            key.matrix = result


@contextmanager
def clip_space(rig, clip):
    """Adapt BST 3.4's local SMD/DMX keys in this isolated worker only."""
    if not rig.get("Source Bridge") or not any("Source axes" in b for b in rig.data.bones):
        yield
        return
    from io_scene_valvesource.import_smd import SmdImporter, getUpAxisMat

    original = SmdImporter.applyFrames

    def apply(importer, frames, count):
        clip["frame_count"] = count
        _frames(rig, clip, frames, getUpAxisMat(importer.smd.upAxis))
        return original(importer, frames, count)

    SmdImporter.applyFrames = apply
    try:
        yield
    finally:
        SmdImporter.applyFrames = original


def connect_joints(rig):
    """Connect stationary ValveBiped pivots, never suppress a translational channel."""
    if not rig.get("Source aligned"):
        return
    links = [
        bone.name
        for bone in rig.data.bones
        if bone.parent
        and "bip01_" in bone.name.lower()
        and bone_group(bone.name) in ("Body", "Fingers")
        and not bone.get("Source slides")
        and (bone.head_local - bone.parent.tail_local).length < 0.0001
    ]
    if not links:
        return
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        for name in links:
            rig.data.edit_bones[name].use_connect = True
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
