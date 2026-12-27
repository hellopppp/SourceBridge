"""Build editable Principled materials. Executed only inside Blender."""

import json
import math
from pathlib import Path

import bpy
from materials import Materials, enabled
from source_files import Content


def number(text, default):
    try:
        value = float(text)
        return value if math.isfinite(value) else default
    except (ValueError, TypeError):
        return default


def build_shader(mat, info, images, pack, output):
    maps = info["maps"]
    values = info["values"]
    if not maps:
        return
    mat["Source VMT"] = info["vmt"] or ""
    mat["Source shader"] = info["shader"]
    mat["Source parameters"] = json.dumps(values, ensure_ascii=False)
    if not mat.use_nodes:
        mat.use_nodes = True
    nodes = mat.node_tree.nodes
    link = mat.node_tree.links.new
    nodes.clear()

    def node(kind, label, x, y):
        item = nodes.new("ShaderNode" + kind)
        item.label = label
        item.location = (x, y)
        return item

    out = node("OutputMaterial", "Surface", 440, 250)
    bsdf = node("BsdfPrincipled", "", 80, 250)
    link(bsdf.outputs[0], out.inputs["Surface"])
    bsdf.inputs["Roughness"].default_value = 0.55
    if enabled(values.get("$phong")):
        # A starting point for Source's specular lobe, not shader emulation.
        power = max(0, number(values.get("$phongexponent"), 16))
        bsdf.inputs["Roughness"].default_value = (2 / (power + 2)) ** 0.25
        bsdf.inputs["Specular IOR Level"].default_value = min(
            1, max(0, number(values.get("$phongboost"), 0.5))
        )

    def texture(role, label, y):
        path = Path(maps[role])
        key = (str(path).casefold(), role == "base")
        if key not in images:
            image = bpy.data.images.load(str(path), check_existing=False)
            if not image.size[0]:
                raise ValueError(f"Cannot read {path.name}")
            image.colorspace_settings.name = "sRGB" if role == "base" else "Non-Color"
            # A Source alpha channel may hold a specular mask independently of RGB.
            image.alpha_mode = "CHANNEL_PACKED"
            if pack:
                image.pack()
            image.filepath = "//" + path.relative_to(output).as_posix()
            images[key] = image
        tex = node("TexImage", label, -880, y)
        tex.image = images[key]
        tex.width = 270
        return tex

    base = texture("base", "Base color", 360) if "base" in maps else None
    normal = texture("normal", "Normal  •  Source", -10) if "normal" in maps else None
    if base:
        link(base.outputs["Color"], bsdf.inputs["Base Color"])
        if enabled(values.get("$translucent")) or enabled(values.get("$alphatest")):
            alpha = base.outputs["Alpha"]
            if enabled(values.get("$alphatest")):
                threshold = node("Math", "Alpha test", -430, 225)
                threshold.operation = "GREATER_THAN"
                threshold.inputs[1].default_value = number(values.get("$alphatestreference"), 0.5)
                link(alpha, threshold.inputs[0])
                alpha = threshold.outputs[0]
            link(alpha, bsdf.inputs["Alpha"])
            if hasattr(mat, "surface_render_method"):
                mat.surface_render_method = "DITHERED"
            elif hasattr(mat, "blend_method"):
                mat.blend_method = "HASHED"
        if enabled(values.get("$selfillum")) or info["shader"].lower() == "unlitgeneric":
            link(base.outputs["Color"], bsdf.inputs["Emission Color"])
            if "emission" in maps:
                emit = texture("emission", "Emission mask", -1120)
                link(emit.outputs[0], bsdf.inputs["Emission Strength"])
            elif enabled(values.get("$selfillum")):
                link(base.outputs["Alpha"], bsdf.inputs["Emission Strength"])
            else:
                bsdf.inputs["Emission Strength"].default_value = 1.0
    if normal:
        green = node("VectorMath", "Flip green  •  DirectX to OpenGL", -515, -95)
        green.operation = "MULTIPLY_ADD"
        green.width = 200
        green.inputs[1].default_value = (1, -1, 1)
        green.inputs[2].default_value = (0, 1, 0)
        link(normal.outputs[0], green.inputs[0])
        normal_map = node("NormalMap", "Tangent space", -235, -105)
        link(green.outputs[0], normal_map.inputs["Color"])
        link(normal_map.outputs["Normal"], bsdf.inputs["Normal"])
    if "exponent" in maps:
        exponent = texture("exponent", "Phong exponent", -390)
        split = node("SeparateColor", "Exponent in red", -520, -430)
        link(exponent.outputs[0], split.inputs[0])
        inv = node("Math", "Approximate roughness", -250, -435)
        inv.operation = "SUBTRACT"
        inv.inputs[0].default_value = 1.0
        link(split.outputs[0], inv.inputs[1])
        link(inv.outputs[0], bsdf.inputs["Roughness"])
    mask = None
    if "specular" in maps:
        mask = texture("specular", "Environment mask", -755).outputs["Color"]
    elif base and enabled(values.get("$basemapalphaphongmask")):
        mask = base.outputs["Alpha"]
    elif normal and (enabled(values.get("$normalmapalphaenvmapmask")) or enabled(values.get("$phong"))):
        mask = normal.outputs["Alpha"]
    if mask is not None:
        strength = node("Math", "Specular mask", -230, -700)
        strength.operation = "MULTIPLY"
        strength.inputs[1].default_value = bsdf.inputs["Specular IOR Level"].default_value
        link(mask, strength.inputs[0])
        link(strength.outputs[0], bsdf.inputs["Specular IOR Level"])
    if base:
        nodes.active = base
    mat.use_backface_culling = not enabled(values.get("$nocull"))


def connect_materials(config, body, progress, warn):
    output = Path(config["output"])
    source = Materials(
        Content(config["content_roots"], config["archives"]),
        config["directories"],
        output / "textures" / config.get("texture_subfolder", ""),
        config["vtf_lib"],
        warn,
        config.get("material_folders", []),
    )
    assigned = {mat for obj in body for mat in obj.data.materials if mat}
    # Extra skin family variants remain switchable in Material Properties.
    for row in config["skins"][1:]:
        for name in row:
            if name and not bpy.data.materials.get(name):
                mat = bpy.data.materials.new(name)
                mat.use_fake_user = True
                assigned.add(mat)
    records, images = [], {}
    try:
        for i, mat in enumerate(sorted(assigned, key=lambda m: m.name)):
            progress(
                72 + round(17 * i / len(assigned)),
                f"Linking material {i + 1} of {len(assigned)}  •  {mat.name}",
            )
            try:
                info = source.material(mat.name)
                build_shader(mat, info, images, config["pack"], output)
                records.append({"name": mat.name, "vmt": info["vmt"], "maps": info["maps"]})
            except (ValueError, OSError, RuntimeError, AttributeError, KeyError) as exc:
                warn(f"Could not finish material {mat.name}. {exc}")
    finally:
        source.close()
    return records
