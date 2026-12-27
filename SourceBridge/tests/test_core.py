"""Fast checks for the CLI, archive readers and Source metadata."""

import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from archives import ModelPack, seven_zip
from bridge import create_output
from fixtures import make_vpk, tiny_model
from inputs import is_animation
from materials import Materials, VTFDecoder, parse_vmt
from qc import Plan
from source_files import VPK, Content, asset_path, inspect_mdl


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory(prefix="BridgeTests-")
        self.addCleanup(self.work.cleanup)
        # Hosted runners can report an 8.3 short temp path. The code under test resolves it.
        self.root = Path(self.work.name).resolve()

    def test_qc_vta(self):
        qc = tiny_model(self.root / "folder with spaces")
        original = qc.read_bytes()
        plan = Plan(qc).parse()
        self.assertEqual(plan.warnings, [])
        self.assertEqual(plan.meshes[0]["flex"][0]["names"], {"1": "Smile", "2": "Brow"})
        self.assertEqual([c["name"] for c in plan.clips], ["Bounce", "Pose"])
        self.assertEqual(plan.clips[0]["fps"], 24)
        self.assertTrue(plan.clips[0]["loop"])
        dest = self.root / "normalized.qc"
        plan.write_import_qc(dest, False)
        self.assertEqual(qc.read_bytes(), original)
        self.assertNotIn("flexfile", dest.read_text())
        self.assertTrue(Path(plan.meshes[0]["flex"][0]["path"]).is_file())
        self.assertNotIn("fps", dest.read_text())

    def test_nested_qc_and_variants(self):
        for file in ("a.smd", "b.smd", "c.smd", "low.smd", "hit.smd", "walk.smd"):
            (self.root / file).touch()
        qc = self.root / "test.qc"
        qc.write_text(r"""// comment
$include "head"
$bodygroup "coats" { blank studio "a" studio "b.smd" }
$cdmaterials "models\people\"
$texturegroup "skins" { { "red" "black" } { "green" "white" } }
$includemodel "anim/char.mdl"
$includemodel "ANIM\CHAR.mdl"
$sequence "Walk" { walk fps 29.97 activity ACT_WALK 1 }
$collisionjoints "hit.smd" {}
$lod 30 { replacemodel "a.smd" "low.smd" }
""")
        (self.root / "head.qci").write_text('$include "test.qc"\n$body "head" "c.smd"')
        p = Plan(qc).parse()
        self.assertEqual(p.directories, ["models/people"])
        self.assertEqual(p.skins, [["red", "black"], ["green", "white"]])
        self.assertEqual(p.includes, ["models/anim/char.mdl"])
        self.assertEqual(p.clips[0]["fps"], 29.97)
        dest = self.root / "normalized.qc"
        self.assertEqual([m["option"] for m in p.write_import_qc(dest, False)], [0, 1, 2])
        self.assertNotIn("low.smd", dest.read_text())
        self.assertEqual([m["role"] for m in p.write_import_qc(dest, True)][-2:], ["physics", "lod"])
        self.assertIn("low.smd", dest.read_text())

    def test_missing_qc_references(self):
        qc = self.root / "missing.qc"
        qc.write_text('$body "mesh" "absent.smd"\n$sequence "run" "nonexistent.smd"')
        p = Plan(qc).parse()
        self.assertEqual(len(p.warnings), 2)
        with self.assertRaisesRegex(ValueError, "absent.smd"):
            p.write_import_qc(self.root / "test.qc", False)

    def test_direct_smd(self):
        qc = tiny_model(self.root)
        p = Plan(qc.with_suffix(".smd")).parse()
        self.assertEqual(p.directories, ["models/demo"])
        self.assertEqual(len(p.meshes[0]["flex"]), 1)
        self.assertEqual(p.clips, [])
        with self.assertRaisesRegex(ValueError, "Add clips"):
            Plan(qc.parent / "bob.smd").parse()

    def test_mixed_loose_model(self):
        qc = tiny_model(self.root)
        qc.unlink()
        (self.root / "stretch.vta").rename(self.root / "face_flex.vta")
        plan = Plan(self.root / "face.smd").parse()
        self.assertEqual(Path(plan.meshes[0]["flex"][0]["path"]).name, "face_flex.vta")
        self.assertFalse(is_animation(self.root / "face.smd"))
        self.assertTrue(is_animation(self.root / "bob.smd"))
        dmx = self.root / "one.dmx"
        dmx.write_bytes(b"DmeChannelsClip\0DmeAnimationList")
        self.assertTrue(is_animation(dmx))
        dmx.write_bytes(b"DmeChannelsClip\0DmeMesh")
        self.assertFalse(is_animation(dmx))

    def test_proportions(self):
        qc = tiny_model(self.root)
        qc.write_text("""$animation "a_proportions_corrective_animation" "pose.smd" {}
$animation "a_proportions" "bob.smd" { subtract "a_proportions_corrective_animation" 0 }
$sequence "proportions" { "a_proportions" autoplay predelta }
""")
        plan = Plan(qc).parse()
        self.assertEqual([c["kind"] for c in plan.clips], ["corrective", "proportions"])
        self.assertEqual(plan.proportions, str(self.root / "bob.smd"))
        self.assertEqual(plan.clips[1]["correction"], str(self.root / "pose.smd"))

    def test_extra_layer_metadata(self):
        qc = tiny_model(self.root)
        qc.write_text("""$weightlist arms { "root" 0 "tip" 1 }
$sequence "hand" "bob.smd" { fps 24 weightlist arms }
$sequence "wave" "pose.smd" { fps 36 blendlayer hand 1 5 20 22 spline }
""")
        plan = Plan(self.root / "example.blend")
        plan.add_extras([self.root / "pose.smd", self.root / "bob.smd"])
        self.assertEqual(len(plan.clips), 2)
        self.assertEqual(plan.clips[0]["fps"], 36)
        self.assertEqual(plan.clips[1]["weights"], {"root": 0, "tip": 1})
        self.assertEqual(plan.clips[0]["layers"][0]["range"], [1, 5, 20, 22])

    def test_select_archive_members(self):
        path = self.root / "parts.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name in (
                "face.mdl",
                "face.vvd",
                "hat.mdl",
                "hat.dx90.vtx",
                "extra.mdl",
                "other.exe",
                "swatch.vtf",
            ):
                z.writestr(name, b"fixture")
        out = self.root / "extracted"
        models = ModelPack(path).extract_models(["face.mdl", "hat.mdl"], out)
        self.assertEqual([p.name for p in models], ["face.mdl", "hat.mdl"])
        self.assertEqual(
            {f.name for f in out.iterdir()}, {"face.mdl", "face.vvd", "hat.mdl", "hat.dx90.vtx", "swatch.vtf"}
        )

    def test_material_inheritance(self):
        qc = tiny_model(self.root)
        path = qc.parent / "materials/models/demo"
        (path / "child.vmt").write_text(""""patch"
        {
            include "materials/models/demo/swatch.vmt"
            replace { "$AlphaTest" "0" }
            insert { "$Phong" "1" }
        }""")
        m = Materials(Content([self.root]), ["models/demo"], self.root / "out", "", self.fail)
        material = m.material("child")
        self.assertEqual(material["shader"], "VertexLitGeneric")
        self.assertEqual(material["values"]["$alphatest"], "0")
        self.assertEqual(material["values"]["$phong"], "1")
        self.assertEqual(set(material["maps"]), {"normal", "base"})
        self.assertEqual(Path(material["maps"]["normal"]).read_bytes(), (path / "normal.tga").read_bytes())
        self.assertEqual(len(m.exports), 2)

    def test_loose_material(self):
        tiny_model(self.root)
        source = Materials(
            Content([self.root]), [], self.root / "out", "", self.fail, [self.root / "materials"]
        )
        material = source.material("swatch")
        self.assertEqual(material["vmt"], "models/demo/swatch.vmt")
        self.assertEqual(set(material["maps"]), {"base", "normal"})

    def test_vmt_no_proxy_shadowing(self):
        data = b"""VertexLitGeneric { "$basetexture" "raw/x" // comment
                  Proxies { Foo { "$basetexture" "wrong" } } }"""
        self.assertEqual(parse_vmt(data)[1]["$basetexture"], "raw/x")

    def test_vpk_versions_and_preload(self):
        files = {
            "models/folder/First.mdl": b"a payload",
            "models/folder/First.vvd": b"43",
            "models/other.mdl": b"other",
            "materials/mat.vmt": b"vertex",
        }
        for version in [1, 2]:
            for split in [False, True]:
                key = f"{version}-{split}"
                vpk = VPK(make_vpk(self.root / f"{key}_dir.vpk", files, version, split))
                self.assertEqual(len(vpk.models()), 2)
                self.assertEqual(vpk.read("models/folder/First.vvd"), b"43")
                mdl = vpk.extract_model("models/folder/First.mdl", self.root / key)
                self.assertEqual(mdl.read_bytes(), b"a payload")
                self.assertEqual(mdl.with_suffix(".vvd").read_bytes(), b"43")
                self.assertFalse((self.root / key / "models/other.mdl").exists())
                self.assertIs(Content([], [vpk]).find("materials/MAT.vmt"), vpk)

    def test_vpk_missing_part(self):
        path = make_vpk(self.root / "example_dir.vpk", {"model.mdl": b"1234"}, 1, True)
        (self.root / "example_000.vpk").unlink()
        with self.assertRaisesRegex(FileNotFoundError, "example_000"):
            VPK(path).read("model.mdl")

    def test_vpk_crc_and_malformed(self):
        path = make_vpk(self.root / "test.vpk", {"model.mdl": b"1234"})
        path.write_bytes(path.read_bytes()[:-1] + b"5")
        with self.assertRaisesRegex(ValueError, "CRC mismatch"):
            VPK(path).read("model.mdl")
        path.write_bytes(b"\x34\x12\xaa\x55" + struct.pack("<2I", 2, 9999))
        with self.assertRaisesRegex(ValueError, "directory size"):
            VPK(path)

    def test_unsafe_entries_rejected(self):
        for name in ("../outside", "/absolute", r"m\..\out", r"C:\other", "m/nul.mdl", "file:other"):
            with self.assertRaises(ValueError, msg=name):
                asset_path(name)
        with self.assertRaises(ValueError):
            VPK(make_vpk(self.root / "bad.vpk", {"../bad.mdl": b"bad"}))
        path = self.root / "bad.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("../outside.mdl", b"bad")
        with self.assertRaises(ValueError):
            ModelPack(path)

    def test_zip_extracts_only_assets(self):
        path = self.root / "test.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name in ("demo.mdl", "demo.vvd", "other.mdl", "demo.lua", "demo.exe", "demo.dx90.vtx"):
                z.writestr("models/" + name, b"test")
            z.writestr("materials/d.vtf", b"vtf")
        archive = ModelPack(path)
        self.assertEqual(len(archive.models()), 2)
        mdl = archive.extract_model("models/demo.mdl", self.root / "out")
        self.assertEqual({p.name for p in mdl.parent.iterdir()}, {"demo.mdl", "demo.vvd", "demo.dx90.vtx"})
        self.assertTrue((self.root / "out/materials/d.vtf").is_file())

    def test_7z(self):
        try:
            exe = seven_zip()
        except FileNotFoundError:
            self.skipTest("7-Zip not installed")
        qc = tiny_model(self.root / "tiny model")
        archive = self.root / "test.7z"
        subprocess.run([exe, "a", "-t7z", str(archive), str(qc.parent)], capture_output=True, check=True)
        package = ModelPack(archive)
        out = package.extract_model(package.models()[0], self.root / "out")
        self.assertEqual(out.read_bytes(), qc.read_bytes())
        self.assertEqual((out.parent / "stretch.vta").read_bytes(), (qc.parent / "stretch.vta").read_bytes())

    def test_mdl_companions(self):
        mdl = self.root / "compiled.mdl"
        data = bytearray(408)
        struct.pack_into("<4sII", data, 0, b"IDST", 49, 7)
        struct.pack_into("<I", data, 232, 1)
        mdl.write_bytes(data)
        with self.assertRaisesRegex(FileNotFoundError, "compiled.vvd.*compiled.dx90.vtx"):
            inspect_mdl(mdl)
        mdl.with_suffix(".vvd").write_bytes(b"\0" * 8 + struct.pack("<I", 7) + b" " * 12)
        vtx = mdl.with_suffix(".dx90.vtx")
        vtx.write_bytes(b"\0" * 20)
        with self.assertRaisesRegex(ValueError, "different build"):
            inspect_mdl(mdl)
        vtx.write_bytes(b"\0" * 16 + struct.pack("<I", 7))
        self.assertEqual(inspect_mdl(mdl)["version"], 49)

    def test_output_versioning(self):
        a = create_output(self.root, "face")
        (a / "face.blend").write_bytes(b"original")
        b = create_output(self.root, "face")
        self.assertEqual(b.name, "face-002")
        self.assertEqual((a / "face.blend").read_bytes(), b"original")

    def test_cli_error_json(self):
        path = self.root / "missing.mdl"
        p = subprocess.run(
            [sys.executable, "-B", HERE / "bridge.py", path, "--json-events"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(json.loads(p.stdout)["kind"], "error")

    def test_vtf_rgba_alpha(self):
        library = HERE.parent / "vtfedit/x64/VTFLib.dll"
        if not library.is_file() or os.name != "nt":
            self.skipTest("VTFEdit x64 unavailable")
        header = bytearray(80)
        struct.pack_into("<4sIIIHHIH", header, 0, b"VTF\0", 7, 2, 80, 2, 2, 0x2000, 1)
        struct.pack_into("<IBIBBH", header, 52, 0, 1, 0xFFFFFFFF, 0, 0, 1)
        pixel = bytes([11, 77, 123, 39])
        decoder = VTFDecoder(library)
        self.addCleanup(decoder.close)
        out = self.root / "alpha.tga"
        self.assertEqual(decoder.convert(bytes(header) + pixel * 4, out), 1)
        self.assertEqual(out.read_bytes()[18:], bytes([123, 77, 11, 39]) * 4)
        self.assertEqual(out.read_bytes()[17], 0x28)


if __name__ == "__main__":
    unittest.main()
