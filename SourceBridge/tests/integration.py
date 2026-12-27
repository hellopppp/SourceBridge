"""Reproducible Blender checks using the original two-bone fixture."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from bridge import blender_path
from fixtures import make_vpk, tiny_model
from source_files import find_game


def compile_face(folder, compiler):
    qc = tiny_model(folder)
    (folder / "gameinfo.txt").write_text(""""GameInfo"
{
    game "Source Bridge tests"
    FileSystem
    {
        SteamAppId 1840
        ToolsAppId 1840
        SearchPaths
        {
            Game |gameinfo_path|.
            Game hl2
        }
    }
}
""")
    qc.write_text("""$modelname "bridge_tests/face.mdl"
$model "Face" "face.smd" {
    flexfile "stretch.vta"
    {
        defaultflex frame 0
        flex "Smile" frame 1
        flex "Brow" frame 2
    }
    flexcontroller face range 0 1 "Smile" "Brow"
    %Smile = Smile
    %Brow = Brow
}
$sequence "Bounce" "bob.smd" fps 24 loop
$sequence "Pose" "pose.smd"
$cdmaterials "models/demo/"
$surfaceprop "metal"
""")
    subprocess.run(
        [compiler, "-nop4", "-game", folder, qc], cwd=folder, check=True, stdout=subprocess.DEVNULL
    )
    return folder / "models/bridge_tests/face.mdl"


def run_blender(file, *commands):
    """Run scene checks. Output is captured so concurrent groups stay readable."""
    result = subprocess.run(
        [
            args.blender,
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            file,
            "--python-exit-code",
            "1",
            "-P",
            HERE / "source_bridge_panel.py",
            "-P",
            HERE / "tests/scene_checks.py",
            "--",
            *commands,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    if result.returncode:
        raise RuntimeError(f"Scene check {commands} failed on {file}\n{result.stdout}")
    passed = [line for line in result.stdout.splitlines() if line.startswith("PASS")]
    if passed:
        print("\n".join(passed), flush=True)


def convert(source, output, *flags):
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-B",
            HERE / "bridge.py",
            source,
            "--output",
            output,
            "--blender",
            args.blender,
            "--bones",
            "OCTAHEDRAL",
            "--json-events",
            *flags,
        ],
        capture_output=True,
        check=False,
        encoding="utf-8",
    )
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    last = json.loads(result.stdout.splitlines()[-1])
    assert last["kind"] == "complete" and last["warnings"] == 0, result.stdout
    return Path(last["message"])


def check_layers(root):
    qc = tiny_model(root / "layers")
    zero = "0 0 0 0 0 0 0\n1 0 0 0 0 0 0\n"
    duration = 'version 1\nnodes\n0 "root" -1\n1 "tip" 0\nend\nskeleton\n'
    (qc.parent / "gesture.smd").write_text(
        duration + "".join(f"time {n}\n" + zero for n in range(3)) + "end\n"
    )
    qc.write_text("""$model "Body" "face.smd"
$weightlist "upper" { "root" 0 "tip" 1 }
$sequence "Gesture" "gesture.smd" { fps 30 blendlayer Motion 0 0 2 2 spline }
$sequence "Motion" "bob.smd" { fps 24 weightlist "upper" }
""")
    out = convert(qc, root / "out", "--no-textures")
    run_blender(out, "gesture")


def check_models(root):
    first = tiny_model(root / "first")
    second = tiny_model(root / "second")
    tex = second.parent / "materials/models/demo/color.tga"
    data = bytearray(tex.read_bytes())
    data[18] = 117
    tex.write_bytes(data)
    pair = convert(first, root / "out", "--part", second, "--separate-rigs")
    run_blender(pair, "separate")

    loose = root / "no qc"
    loose.mkdir()
    smd = first.with_suffix(".smd").read_text()
    (loose / "face.smd").write_text(smd)
    (loose / "face.vta").write_bytes((first.parent / "stretch.vta").read_bytes())
    (loose / "hat.smd").write_text(
        smd.replace('1 "tip" 0', '1 "tip" 0\n2 "accessory" 1')
        .replace("1 0 0 1 0 0 0\n", "1 0 0 1 0 0 0\n2 0 0 1 0 0 0\n")
        .replace("1 0 0 2 0 -1 0 .5 1 1 1 1", "2 0 0 3 0 -1 0 .5 1 1 2 1")
    )
    one = convert(
        loose / "face.smd",
        root / "out",
        "--part",
        loose / "hat.smd",
        "--part",
        first.parent / "bob.smd",
        "--no-textures",
    )
    run_blender(one, "combined")
    archive = root / "models.zip"
    with zipfile.ZipFile(archive, "w") as output:
        for file in loose.iterdir():
            output.write(file, file.name)
        output.write(first.parent / "bob.smd", "walk.smd")
    both = convert(
        archive,
        root / "out",
        "--model",
        "face.smd",
        "--model",
        "hat.smd",
        "--model",
        "walk.smd",
        "--no-textures",
    )
    run_blender(both, "combined")


def check_scene(root):
    qc = tiny_model(root / "tiny model")
    scene = convert(qc, root / "out")
    run_blender(scene, "inspect")
    example = root / "existing scene.blend"
    run_blender(scene, "prepare", example)
    initial = example.read_bytes()
    copy = convert(example, root / "out", "--animation", qc.parent / "bob.smd")
    assert initial == example.read_bytes()
    run_blender(copy, "appended")
    run_blender(scene, "attach", example)
    print("PASS • added a third clip, preserved original file, pose, selection and timeline")


def check_compiled(root):
    game = find_game()
    if not game or not (game / "bin/studiomdl.exe").is_file():
        raise FileNotFoundError("This test requires Source Filmmaker's studiomdl.exe.")
    compiled = root / "compiled"
    compile_face(compiled, game / "bin/studiomdl.exe")
    files = {
        f.relative_to(compiled).as_posix(): f.read_bytes()
        for f in compiled.rglob("*")
        if f.is_file() and f.relative_to(compiled).parts[0] in ("models", "materials")
    }
    make_vpk(root / "tiny_dir.vpk", files, split=True)
    packed = convert(root / "tiny_dir.vpk", root / "out")
    run_blender(packed, "restore")
    print("PASS • split VPK → MDL → Crowbar → Blender, using only the test fixture")


def main():
    groups = [check_scene, check_models, check_layers]
    if args.compiled:
        groups.append(check_compiled)
    failed = False
    with tempfile.TemporaryDirectory(prefix="SourceBridgeIntegration-") as temp:
        # Each group has its own folder and Blender processes, so they can overlap.
        with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            jobs = {}
            for group in groups:
                folder = Path(temp) / group.__name__
                folder.mkdir()
                jobs[group.__name__] = pool.submit(group, folder)
            if args.mina:
                jobs["check_mina"] = pool.submit(run_blender, args.mina, "mina")
        for name, job in jobs.items():
            if job.exception():
                failed = True
                print(f"FAIL • {name}: {job.exception()!r}\n{job.exception()}", file=sys.stderr)
    if failed:
        return 1
    print(f"PASS • all {len(jobs)} integration groups")
    return 0


if __name__ == "__main__":
    # Redirected Windows output defaults to a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--blender", type=Path, default=blender_path())
    parser.add_argument(
        "--compiled", action="store_true", help="Also compile the fixture in a private temporary game folder"
    )
    parser.add_argument(
        "--mina", type=Path, help="Additionally check a converted Mina scene (not distributed)"
    )
    parser.add_argument("--jobs", type=int, default=4, help="Number of test groups to run at once")
    args = parser.parse_args()
    sys.exit(main())
