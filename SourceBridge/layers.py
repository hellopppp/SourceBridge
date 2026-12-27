"""Bake timed, weighted QC gesture layers into ordinary quaternion actions."""

from __future__ import annotations

from array import array

from mathutils import Quaternion, Vector


def envelope(layer, frame):
    start, peak, tail, end = layer["range"]
    if frame < start or frame > end:
        return None
    weight = 1.0
    if frame < peak:
        weight = (frame - start) / (peak - start)
    elif frame > tail:
        weight = (end - frame) / (end - tail)
    if layer["spline"]:
        weight = weight * weight * (3.0 - 2.0 * weight)
    # A crossfade keeps the outgoing pose while the next absolute layer
    # approaches full influence, rather than fading through the bind pose.
    if layer["xfade"] and frame > tail and weight > 0:
        weight = 1.0
    phase = (frame - start) / max(end - start, 0.00001)
    return phase, weight


def tracks(action, curves):
    channels = {}
    for fc in curves(action):
        if not fc.group:
            continue
        name = fc.group.name
        if fc.data_path.endswith(".rotation_quaternion"):
            index = 3 + fc.array_index
        elif fc.data_path.endswith(".location"):
            index = fc.array_index
        else:
            continue
        channels.setdefault(name, [None] * 7)[index] = fc
    return {key: values for key, values in channels.items() if all(values)}


def write_track(channel, values):
    for index, curve in enumerate(channel):
        keys = curve.keyframe_points
        if len(keys) != len(values):
            keys.clear()
            keys.add(len(values))
        coords = array("f")
        for frame, row in enumerate(values):
            coords.extend((frame, row[index]))
        keys.foreach_set("co", coords)
        curve.update()


def bake_gestures(imports, curves, progress, warn):
    # Each layer is sampled on its own time axis. These are Blender local
    # pose-space channels, already corrected for the target model's skeleton.
    sources = {c["path"]: (c, action) for c, action in imports}
    controllers = [(c, a) for c, a in imports if c.get("kind") == "layered"]
    for index, (clip, action) in enumerate(controllers):
        if index % 5 == 0:
            progress(70, f"Baking gesture {index + 1} of {len(controllers)}  •  {action.name}")
        layers = []
        for layer in clip["layers"]:
            source = sources.get(layer.get("source"))
            if not source:
                warn(f"{action.name} needs missing layer {layer['target']}.")
                continue
            info, sub = source
            if sub == action or info.get("kind") == "layered":
                warn(f"Skipped nested gesture layer {sub.name} in {action.name}.")
                continue
            layers.append((layer, info, sub.frame_range.copy(), tracks(sub, curves)))
        count = clip["frame_count"]
        output = tracks(action, curves)
        if not layers or not output:
            warn(f"No usable layers for {action.name}. Kept the timing on a neutral pose.")
            continue
        times = []
        for frame in range(count):
            active = []
            for layer, info, span, source in layers:
                value = envelope(layer, frame)
                if not value:
                    continue
                phase, weight = value
                if weight:
                    active.append(
                        (
                            source,
                            span[0] + phase * (span[1] - span[0]),
                            weight,
                            info.get("weights", {}),
                            info.get("kind") == "delta",
                        )
                    )
            times.append(active)
        for name, dest in output.items():
            values = []
            previous = None
            for active in times:
                pos, rotation = Vector((0, 0, 0)), Quaternion()
                for source, sample, amount, mask, delta in active:
                    weight = amount * mask.get(name, 1.0)
                    channel = source.get(name)
                    if not weight or not channel:
                        continue
                    location = Vector(tuple(c.evaluate(sample) for c in channel[:3]))
                    turn = Quaternion(tuple(c.evaluate(sample) for c in channel[3:])).normalized()
                    if delta:
                        pos += location * weight
                        rotation = rotation @ Quaternion().slerp(turn, weight)
                    else:
                        pos = pos.lerp(location, weight)
                        rotation = rotation.slerp(turn, weight)
                if previous is not None and rotation.dot(previous) < 0:
                    rotation.negate()
                previous = rotation
                values.append((*pos, *rotation))
            write_track(dest, values)
        action["Source layers"] = ", ".join(layer["target"] for layer in clip["layers"])
