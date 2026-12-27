"""Map VTA coordinates to Blender Source Tools meshes in their neutral pose."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree


def frames(path):
    """Read one sparse VTA frame at a time. Names can occur in either section."""
    names = {}
    current = None
    vertices = {}
    section = ""
    with Path(path).open("r", encoding="utf-8-sig", errors="replace") as file:
        for line in file:
            fields = line.split(None, 4)
            if not fields:
                continue
            key = fields[0].lower()
            if key in {"skeleton", "vertexanimation"}:
                section = key
            elif key == "end":
                if section == "vertexanimation":
                    break
                section = ""
            elif key == "time":
                number = int(fields[1])
                comment = re.search(r"(?:#|;|//)\s*(.+)", line)
                if comment:
                    names[number] = comment[1].strip()
                if section == "vertexanimation":
                    if current is not None:
                        yield current, names.get(current), vertices
                    current = number
                    vertices = {}
            elif section == "vertexanimation" and key.isdigit():
                vertices[int(key)] = tuple(Vector(tuple(map(float, fields[1:4]))))
    if current is not None:
        yield current, names.get(current), vertices


def import_vta(obj, flex, axis, warn, replace=False):
    """Build relative shape keys from absolute VTA positions.

    Crowbar writes a global vertex table, often spanning unrelated bodygroups.
    Resolve IDs only when a frame uses them. A position can map to multiple
    Blender vertices at a seam. Apply identical offsets to the full set.
    """
    import math

    path = Path(flex["path"])
    source = frames(path)
    first, _, base = next(source, (None, None, None))
    if first != 0 or not base:
        raise ValueError(f"{path.name} has no time 0 basis.")
    if not obj.data.shape_keys:
        obj.shape_key_add(name="Basis", from_mix=False)
    keys = obj.data.shape_keys.key_blocks
    coords = defaultdict(list)
    for i, point in enumerate(keys[0].data):
        coords[tuple(point.co)].append(i)
    rotate = Matrix.Rotation(math.pi / 2, 3, "X") if axis == "Y" else None

    def transform(co):
        return tuple(rotate @ Vector(co)) if rotate else co

    # Exact float32 coordinates match ordinary decompiled SMD/VTA pairs.
    # Build a spatial index only if the author rounded one file differently.
    tree = None
    positions = {}
    unmatched = set()
    rounded = set()
    conflicts = set()

    def lookup(vid):
        nonlocal tree
        if vid not in positions:
            co = transform(base[vid]) if vid in base else None
            if co is not None and co not in coords:
                if tree is None:
                    tree = KDTree(len(coords))
                    for index, pos in enumerate(coords):
                        tree.insert(pos, index)
                    tree.balance()
                near, _, distance = tree.find(co)
                if near is not None and distance <= 0.001:
                    co = tuple(near)
                    rounded.add(vid)
                else:
                    co = None
            if co is None:
                unmatched.add(vid)
            positions[vid] = co
        return positions[vid]

    sets = 0
    written = 0
    expanded = 0
    for frame, comment, deltas in source:
        name = flex["names"].get(str(frame)) or comment or str(frame)
        block = keys.get(name) if replace else None
        if block is None:
            block = obj.shape_key_add(name=name, from_mix=False)
            block.value = 0.0
        mapped = {}
        for vid, point in deltas.items():
            location = lookup(vid)
            if location is None:
                continue
            point = transform(point)
            if location in mapped and mapped[location] != point:
                previous = mapped[location]
                if previous is None or (Vector(previous) - Vector(point)).length > 0.0001:
                    conflicts.add(location)
                    mapped[location] = None
                    continue
            mapped[location] = point
        for location, point in mapped.items():
            if point is None:
                continue
            indices = coords[location]
            for index in indices:
                block.data[index].co = point
            written += len(indices)
            expanded += len(indices) - 1
        sets += 1
    if unmatched:
        warn(
            f"{path.name} has {len(unmatched)} animated vertex IDs without a matching base position on {obj.name}."
        )
    if conflicts:
        warn(
            f"{path.name} has conflicting seam offsets at {len(conflicts)} positions. "
            "Ambiguous positions were left unchanged."
        )
    if not sets:
        warn(f"{path.name} contains no flex frames after its basis.")
    obj.active_shape_key_index = 0
    obj.show_only_shape_key = False
    obj.data.update()
    return {
        "mesh": obj.name,
        "vta": path.name,
        "shapes": sets,
        "position_writes": written,
        "seam_writes": expanded,
        "used_ids": len(positions),
        "rounded_ids": len(rounded),
        "unmatched_ids": len(unmatched),
        "ambiguous_positions": len(conflicts),
    }
