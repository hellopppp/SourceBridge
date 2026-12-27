"""Run under Blender with the Source panel loaded."""

import re
import sys
from collections import defaultdict
from pathlib import Path

import bpy
import numpy as np
from mathutils import Euler, Vector


def positions(mesh, evaluated=True):
    if evaluated:
        mesh = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
    points = np.empty(len(mesh.data.vertices) * 3, dtype="f")
    mesh.data.vertices.foreach_get("co", points)
    return points.reshape(-1, 3)


def test_joints(rig):
    for side in ("L", "R"):
        for name in ("Calf", "Foot", "Forearm", "Hand"):
            bone = rig.pose.bones[f"ValveBiped.Bip01_{side}_{name}"]
            assert (bone.head - bone.parent.tail).length < 0.01, bone.name


def check_assembly(mode):
    scene = bpy.context.scene
    rigs = [o for o in scene.objects if o.type == "ARMATURE"]
    meshes = [o for o in scene.objects if o.type == "MESH"]
    assert len(bpy.data.scenes) == 1 and len(meshes) == 2
    if mode == "separate":
        assert len(rigs) == 2 and meshes[0].find_armature() != meshes[1].find_armature()
        assert abs(meshes[0].matrix_world.translation.x - meshes[1].matrix_world.translation.x) > 2
        imgs = [
            next(
                n.image
                for n in ob.data.materials[0].node_tree.nodes
                if n.type == "TEX_IMAGE" and n.label == "Base color"
            )
            for ob in meshes
        ]
        assert imgs[0].packed_file.data[18] != imgs[1].packed_file.data[18]
        for rig in rigs:
            assert bpy.ops.source_bridge.select_rig(name=rig.name) == {"FINISHED"}
            assert bpy.context.active_object == rig and rig.mode == "POSE"
            own = next(a for a in bpy.data.actions if a.get("Source armature") == rig.name)
            bpy.ops.source_bridge.action(clip=own.name)
            assert rig.animation_data.action == own
            bpy.ops.source_bridge.select_rig(name=rig.name)
        bpy.ops.source_bridge.part(part=meshes[0].name)
        assert meshes[0].hide_get() and not meshes[1].hide_get()
    else:
        assert len(rigs) == 1 and len(rigs[0].data.bones) == 3
        assert all(m.find_armature() == rigs[0] for m in meshes)
        assert rigs[0].data.bones["accessory"].parent.name == "tip"
        assert len(bpy.data.objects["face"].data.shape_keys.key_blocks) == 3
        scene.frame_set(0)
        before = [positions(m) for m in meshes]
        scene.frame_set(1)
        for m, base in zip(meshes, before):
            assert np.max(np.linalg.norm(positions(m) - base, axis=1)) > 0.24, m.name
        bpy.ops.source_bridge.rest()
    print("PASS • two model inputs in one file", mode)


def inspect_scene(after_append):
    scene = bpy.context.scene
    rig = next(o for o in scene.objects if o.type == "ARMATURE")
    mesh = next(o for o in scene.objects if o.type == "MESH")
    assert len(rig.data.bones) == 2 and mesh.find_armature() == rig
    assert len(bpy.data.actions) == (3 if after_append else 2)
    assert rig.animation_data.action.name == "Bounce"
    assert scene.render.fps == 24
    assert len([im for im in bpy.data.images if im.packed_file]) == 2
    mat = mesh.data.materials[0]
    nodes = mat.node_tree.nodes
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    for key in ("Base Color", "Normal", "Alpha"):
        assert bsdf.inputs[key].is_linked, key
    assert any(n.type == "TEX_IMAGE" and n.image.colorspace_settings.name == "Non-Color" for n in nodes)
    assert rig.data.display_type == "OCTAHEDRAL"

    if after_append:
        assert scene.frame_start == 0 and scene.frame_end == 36 and scene.frame_current == 1
        assert bpy.context.active_object == mesh
        assert rig.pose.bones["tip"].scale.x > 1.19
    assert bpy.ops.source_bridge.action(clip="Bounce") == {"FINISHED"}
    assert scene.frame_start == 0 and scene.frame_end == 2
    keys = mesh.data.shape_keys.key_blocks
    assert keys.get("Smile") and keys.get("Brow")
    assert not mesh.show_only_shape_key
    if not after_append:
        assert all(k.value == 0 for k in list(keys)[1:])
    tip_index = max(range(len(mesh.data.vertices)), key=lambda i: mesh.data.vertices[i].co.z)

    def point(frame):
        scene.frame_set(frame)
        ob = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
        return ob.data.vertices[tip_index].co.copy()

    a, b = point(0), point(1)
    assert (a - b).length > 0.25, (a, b)
    keys["Smile"].value = 1.0
    smile = point(0)
    assert (smile - a).length > 0.49, (smile, a)
    keys["Smile"].value = 0.0
    keys["Brow"].value = 1.0
    assert (point(0) - a).length > 0.24
    print("PASS • rig, active clip, deformation, flexes, shader links and alpha")
    assert bpy.ops.source_bridge.rest() == {"FINISHED"}
    assert rig.animation_data.action is None


def prepare_existing(path):
    scene = bpy.context.scene
    rig = next(o for o in scene.objects if o.type == "ARMATURE")
    mesh = next(o for o in scene.objects if o.type == "MESH")
    scene.frame_set(1)
    scene.frame_end = 36
    rig.pose.bones["tip"].scale.x = 1.2
    bpy.ops.object.select_all(action="DESELECT")
    mesh.select_set(True)
    bpy.context.view_layer.objects.active = mesh
    bpy.ops.wm.save_as_mainfile(filepath=path)


def check_attachment(path):
    rig = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
    before = len(bpy.context.scene.objects)
    assert bpy.ops.source_bridge.attach(filepath=path) == {"FINISHED"}
    assert len(bpy.context.scene.objects) == before + 2
    part = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE" and o.get("Source part"))
    assert len(part.pose.bones["tip"].constraints) == 1
    bpy.ops.source_bridge.action(clip="Bounce")
    for frame in (0, 1, 2):
        bpy.context.scene.frame_set(frame)
        assert (rig.pose.bones["tip"].head - part.pose.bones["tip"].head).length < 0.0001
    print("PASS • separate part followed the main rig")


def check_skin_weights(meshes):
    """Check every saved vertex against the source, allowing split UV seams."""
    folder = Path(bpy.data.filepath).parent / "decompiled"
    total = 0
    for obj in meshes:
        smd = folder / (obj.name + ".smd")
        if not smd.exists():
            print("No adjacent SMD available for", obj.name)
            continue
        points = defaultdict(set)
        names = {}
        with smd.open(encoding="utf-8-sig") as stream:
            for line in stream:
                if line.strip() == "triangles":
                    break
                match = re.match(r'\s*(\d+)\s+"([^"]+)"\s+-?\d+', line)
                if match:
                    names[int(match[1])] = match[2]
            for line in stream:
                row = line.split()
                if len(row) < 9 or not row[0].isdigit():
                    continue
                xyz = tuple(Vector(tuple(map(float, row[1:4]))))
                count = int(row[9]) if len(row) > 9 else 0
                links = tuple((names[int(row[i])], float(row[i + 1])) for i in range(10, 10 + count * 2, 2))
                points[xyz].add(links or ((names[int(row[0])], 1.0),))
        for vertex in obj.data.vertices:
            weights = {obj.vertex_groups[g.group].name: g.weight for g in vertex.groups}

            def matching(candidate, weights=weights):
                source = dict(candidate)
                return all(
                    abs(weights.get(n, 0) - source.get(n, 0)) < 0.00015
                    for n in source.keys() | weights.keys()
                )

            assert any(matching(c) for c in points[tuple(vertex.co)]), (obj.name, vertex.index)
            total += 1
    if total:
        print(f"PASS • {total:,} saved positions and bone weights match the reference SMDs")


def check_mina():
    scene = bpy.context.scene
    rig = next(o for o in scene.objects if o.type == "ARMATURE")
    assert len(rig.data.bones) == 154
    check_skin_weights([m for m in scene.objects if m.type == "MESH"])
    assert rig.get("Source aligned") and rig.get("Source proportions")
    assert not rig.animation_data or not rig.animation_data.action
    assert rig.data.collections["Body"].is_visible and not rig.data.collections["Props"].is_visible
    assert bpy.ops.source_bridge.select_rig(name=rig.name) == {"FINISHED"}
    assert rig.mode == "POSE"
    test_joints(rig)
    body = bpy.data.objects["body"]
    raw, rest = positions(body, False), positions(body)
    assert np.max(np.linalg.norm(rest - raw, axis=1)) < 0.001
    for name in ("L_Forearm", "L_Calf", "R_UpperArm", "R_Thigh"):
        bone = rig.pose.bones["ValveBiped.Bip01_" + name]
        bone.rotation_quaternion = Euler((0.52, 0, 0)).to_quaternion()
        bpy.context.view_layer.update()
        test_joints(rig)
        names = {bone.name, *(c.name for c in bone.children_recursive)}
        groups = {g.index for g in body.vertex_groups if g.name in names}
        weights = np.array([sum(g.weight for g in v.groups if g.group in groups) for v in body.data.vertices])
        travel = np.linalg.norm(positions(body) - rest, axis=1)
        assert travel[weights > 0.999].max() > 0.5 and travel[weights == 0].max() < 0.001
        bpy.ops.source_bridge.rest()
    bpy.ops.source_bridge.select_rig(name=rig.name)
    bpy.ops.source_bridge.action(clip="reference")
    assert np.max(np.linalg.norm(positions(body) - rest, axis=1)) < 0.005
    print("PASS • connected limb positions, manual posing, isolated weights and reference proportions")
    assert len([o for o in scene.objects if o.type == "MESH" and o.find_armature() == rig]) == 8
    assert len([i for i in bpy.data.images if i.packed_file]) == 13
    assert bpy.data.objects["umbrella"].hide_get()
    bpy.ops.source_bridge.part(part="umbrella")
    assert not bpy.data.objects["umbrella"].hide_get() and not bpy.data.objects["umbrella"].hide_render
    bpy.ops.source_bridge.skin(index=1)
    mesh = bpy.data.objects["mina"]
    assert any("head_ui_color" in m.name for m in mesh.data.materials)
    bpy.ops.source_bridge.skin(index=0)
    assert any("head_material" in m.name for m in mesh.data.materials)
    if "idle_angry" in bpy.data.actions:
        bpy.ops.source_bridge.action(clip="idle_angry")
        assert scene.frame_end == 279 and scene.render.fps == 30

        def point(frame):
            scene.frame_set(frame)
            test_joints(rig)
            return mesh.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices[0].co.copy()

        assert (point(1) - point(50)).length > 0.1
        gestures = [a for a in bpy.data.actions if a.get("Source kind") == "layered"]
        assert len(gestures) == 60
        assert all("Source layers" in a for a in gestures)
        bpy.ops.source_bridge.action(clip="gesture_reload_smg1")
        neutral = positions(body)
        assert np.max(np.linalg.norm(neutral - rest, axis=1)) < 0.005
        scene.frame_set(52)
        assert np.max(np.linalg.norm(positions(body) - neutral, axis=1)) > 2
        test_joints(rig)
    print(f"PASS • {len(bpy.data.actions)} actions, skin changes, visibility, rig and textures")
    bpy.ops.source_bridge.rest()


args = sys.argv[sys.argv.index("--") + 1 :]
if args[0] == "prepare":
    prepare_existing(args[1])
elif args[0] == "mina":
    check_mina()
elif args[0] in ("combined", "separate"):
    check_assembly(args[0])
elif args[0] == "gesture":
    rig = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
    mesh = next(o for o in bpy.context.scene.objects if o.type == "MESH")
    bpy.ops.source_bridge.action(clip="Gesture")
    assert rig.animation_data.action["Source kind"] == "layered"
    assert rig.animation_data.action["Source layers"] == "Motion"
    a = positions(mesh)
    assert np.max(np.abs(a - positions(mesh, False))) < 0.001
    bpy.context.scene.frame_set(1)
    assert np.max(np.linalg.norm(positions(mesh) - a, axis=1)) > 0.25
    print("PASS • rebuilt a zero-valued gesture from its weighted QC layer")
elif args[0] == "attach":
    check_attachment(args[1])
elif args[0] == "restore":
    mesh = next(o for o in bpy.context.scene.objects if o.type == "MESH")
    mesh.data.shape_keys.key_blocks["Smile"].data[2].co.x = 99
    assert bpy.ops.source_bridge.refresh_flexes() == {"FINISHED"}
    assert all(abs(point.co.x) < 2 for point in mesh.data.shape_keys.key_blocks["Smile"].data)
    inspect_scene(False)
else:
    inspect_scene(args[0] == "appended")
