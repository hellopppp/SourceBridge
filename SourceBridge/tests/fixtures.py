"""Small original fixtures. No game installation or third-party model is needed."""

import struct
import zlib
from pathlib import Path


def tiny_model(folder):
    folder.mkdir(parents=True, exist_ok=True)
    header = 'version 1\nnodes\n0 "root" -1\n1 "tip" 0\nend\nskeleton\ntime 0\n'
    pose = "0 0 0 0 0 0 0\n1 0 0 1 0 0 0\n"
    triangles = """triangles
swatch
0 -1 0 0 0 -1 0 0 0 1 0 1
0 1 0 0 0 -1 0 1 0 1 0 1
1 0 0 2 0 -1 0 .5 1 1 1 1
end
"""
    (folder / "face.smd").write_text(header + pose + "end\n" + triangles)
    (folder / "stretch.vta").write_text("""version 1
nodes
0 "root" -1
1 "tip" 0
end
skeleton
time 0
time 1
time 2
end
vertexanimation
time 0
0 -1 0 0 0 -1 0
1 1 0 0 0 -1 0
2 0 0 2 0 -1 0
time 1
2 .5 0 2 0 -1 0
time 2
2 0 0 2.25 0 -1 0
end
""")
    (folder / "bob.smd").write_text(
        header + pose + "time 1\n0 0 0 0 0 0 0\n1 0 0 1.3 0 0 .5\ntime 2\n" + pose + "end\n"
    )
    (folder / "pose.smd").write_text(header + pose + "end\n")
    (folder / "face.qc").write_text("""$modelname "demo/face.mdl"
$model "Face" "face.smd" {
    flexfile "stretch.vta"
    {
        defaultflex frame 0
        flex "Smile" frame 1
        flexpair "Brow" 1.0 frame 2
    }
}
$sequence "Bounce" { "bob.smd" fps 24 loop }
$animation "Pose" "pose.smd"
$cdmaterials "models/demo/"
""")
    materials = folder / "materials" / "models" / "demo"
    materials.mkdir(parents=True, exist_ok=True)
    (materials / "swatch.vmt").write_text(
        '"VertexLitGeneric" { "$baseTexture" "models/demo/color" "$alphaTest" "1" '
        '"$bumpmap" "models/demo/normal" }'
    )
    tga = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, 2, 2, 32, 40)
    (materials / "color.tga").write_bytes(tga + bytes([25, 198, 146, 255] * 3 + [11, 23, 5, 0]))
    (materials / "normal.tga").write_bytes(tga + bytes([255, 128, 128, 255]) * 4)
    return folder / "face.qc"


def make_vpk(path: Path, entries, version=2, split=False):
    """Write miniature VPKs with preload bytes and optional numbered data files."""
    tree, data, groups = bytearray(), bytearray(), {}
    for name, payload in entries.items():
        directory, _, filename = name.replace("\\", "/").rpartition("/")
        stem, ext = filename.rsplit(".", 1)
        groups.setdefault(ext, {}).setdefault(directory or " ", {})[stem] = payload
    for ext, folders in groups.items():
        tree += ext.encode() + b"\0"
        for directory, files in folders.items():
            tree += directory.encode() + b"\0"
            for stem, payload in files.items():
                preload = min(3, len(payload))
                tree += (
                    stem.encode()
                    + b"\0"
                    + struct.pack(
                        "<IHHIIH",
                        zlib.crc32(payload),
                        preload,
                        0 if split else 32767,
                        len(data),
                        len(payload) - preload,
                        65535,
                    )
                    + payload[:preload]
                )
                data += payload[preload:]
            tree += b"\0"
        tree += b"\0"
    tree += b"\0"
    header = struct.pack("<III", 0x55AA1234, version, len(tree))
    if version == 2:
        header += struct.pack("<IIII", 0 if split else len(data), 0, 0, 0)
    if split:
        path.with_name(path.stem.removesuffix("_dir") + "_000.vpk").write_bytes(data)
    path.write_bytes(header + tree + (b"" if split else data))
    return path
