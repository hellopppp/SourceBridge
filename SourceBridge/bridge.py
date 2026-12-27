"""Convert Source 1 models to Blender. Run with --help for command-line use."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from pathlib import Path

from archives import open_archive
from inputs import Inputs
from qc import Plan
from source_files import VPK, Content, discover_roots, inspect_mdl

HERE = Path(__file__).resolve().parent
HOME = HERE.parent
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def version_key(p):
    return tuple(int(s) for s in re.findall(r"\d+", str(p)))


def blender_path():
    base = Path(os.environ.get("ProgramW6432", os.environ.get("ProgramFiles", r"C:\Program Files")))
    choices = list((base / "Blender Foundation").glob("Blender */blender.exe"))
    if choices:
        return max(choices, key=version_key)
    return Path(shutil.which("blender") or HOME / "blender.exe")


def bst_path():
    return max(
        HOME.glob("blender_source_tools*.zip"), key=version_key, default=HOME / "blender_source_tools.zip"
    )


def create_output(parent, stem):
    parent.mkdir(parents=True, exist_ok=True)
    for index in range(1, 10000):
        folder = parent / (stem if index == 1 else f"{stem}-{index:03d}")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            pass
    raise ValueError(f"Choose another output folder. Too many versions of {stem}.")


def json_file(path, values):
    path.write_text(json.dumps(values, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


class Job:
    def __init__(self, args):
        self.args = args
        self.source = args.source.resolve()
        self.out = None
        self.log = None
        self.report = {"input": str(self.source), "warnings": [], "notes": [], "libraries": []}
        self.started = time.monotonic()
        self.child = None
        self.cancelled = False

    def event(self, kind, message, **fields):
        if self.args.json_events:
            print(json.dumps(dict(kind=kind, message=message, **fields)), flush=True)
        else:
            print(f"[{kind}] {message}", flush=True)
        if self.log:
            self.log.write(f"[{kind}] {message}\n")

    def step(self, percent, message):
        if self.cancelled:
            raise InterruptedError("Conversion stopped.")
        self.event("progress", message, percent=percent)

    def warn(self, message):
        if message not in self.report["warnings"]:
            self.report["warnings"].append(message)
            self.event("warning", message)

    def note(self, message):
        self.report["notes"].append(message)
        self.event("note", message)

    def decompile(self, path, folder):
        host = HERE / "CrowbarHost.exe"
        if not host.is_file() or not self.args.crowbar.is_file():
            raise FileNotFoundError(
                "Crowbar.exe and SourceBridge/CrowbarHost.exe are needed for MDL files. "
                "You can also choose a decompiled QC."
            )
        with subprocess.Popen(
            [host, self.args.crowbar.resolve(), path, folder],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        ) as result:
            self.child = result
            text = result.communicate()[0]
            self.child = None
        self.log.write(text + "\n")
        choices = list(folder.glob("*.qc"))
        errors = [
            s.strip() for s in text.splitlines() if "error:" in s.lower() or "status: error" in s.lower()
        ]
        if result.returncode or not choices:
            detail = " ".join(errors[:3]) or "No QC generated. See import.log."
            raise RuntimeError(f"Crowbar failed on {path.name}. {detail}")
        for error in errors:
            self.warn(error)
        return choices[0]

    def shared_clips(self, content, plan, output):
        queue = list(plan.includes)
        visited = set()
        missing = []
        while queue:
            name = queue.pop(0)
            if name.casefold() in visited:
                continue
            visited.add(name.casefold())
            location = content.find(name)
            info = {"name": name, "found": location is not None, "imported_files": 0}
            self.report["libraries"].append(info)
            if not location:
                missing.append(name)
                continue
            if not self.args.shared_animations:
                continue
            self.step(22, f"Reading animation library {Path(name).name}")
            try:
                base = output / "libraries" / f"{len(visited):02d}-{Path(name).stem}"
                mdl = location.extract_model(name, base / "source") if isinstance(location, VPK) else location
                inspect_mdl(mdl)
                lib = Plan(self.decompile(mdl, base / "decompiled")).parse()
                for warning in lib.warnings:
                    self.warn(warning)
                for clip in lib.clips:
                    clip["library"] = name
                    plan.clips.append(clip)
                info["imported_files"] = len(lib.clips)
                queue.extend(lib.includes)
            except (ValueError, RuntimeError, OSError) as exc:
                self.warn(f"Skipped library {name}. {exc}")
        if missing:
            self.warn("External animation models not found: " + ", ".join(missing))
        available = len(visited) - len(missing)
        if available and not self.args.shared_animations:
            self.note(
                f"{available} shared animation libraries available. Enable shared animations to include them."
            )

    def run_blender(self, config, temp):
        args = self.args
        env = dict(os.environ)
        for key in ("SCRIPTS", "CONFIG", "EXTENSIONS", "DATAFILES"):
            location = temp / key.lower()
            location.mkdir()
            env["BLENDER_USER_" + key] = str(location)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        json_file(temp / "job.json", config)
        command = [
            args.blender.resolve(),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            HERE / "blender_job.py",
            "--",
            temp / "job.json",
        ]
        failure = ""
        warnings = set()
        with subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        ) as proc:
            self.child = proc
            try:
                for line in proc.stdout:
                    if line.startswith("BRIDGE_EVENT "):
                        event = json.loads(line[len("BRIDGE_EVENT ") :])
                        if event["kind"] == "progress":
                            self.step(event["percent"], event["message"])
                        elif event["kind"] == "warning":
                            self.warn(event["message"])
                        elif event["kind"] == "error":
                            failure = event["message"]
                    else:
                        self.log.write(line)
                        if line.lstrip().lower().startswith(("error:", "warning:")):
                            warnings.add(line.strip().split(":", 1)[1].strip())
            except BaseException:
                proc.kill()
                raise
            finally:
                self.child = None
        if proc.returncode or not (temp / "result.json").is_file():
            raise RuntimeError(
                failure or f"Blender stopped (code {proc.returncode}). See {self.out / 'import.log'}"
            )
        stats = json.loads((temp / "result.json").read_text("utf-8"))
        if not Path(config["blend"]).is_file() or not stats.get("verified"):
            raise RuntimeError("Blender did not verify the saved file. See import.log.")
        for warning in sorted(warnings):
            # This SMD export limit is printed on every import, even for
            # successfully imported and independently counted bones.
            if "SMD only supports 128 bones" in warning and stats["bones"] > 128:
                self.note(
                    f"Source Tools flagged the 128-bone SMD limit. Verified {stats['bones']} bones in Blender."
                )
            else:
                self.warn(warning)
        self.report["result"] = stats
        self.report["blend"] = str(config["blend"])
        if stats["shapes"] == 0 and not config["existing"]:
            if any(m["flex"] for part in [config, *config.get("parts", [])] for m in part["meshes"]) or any(
                item.get("mdl", {}).get("flex_descriptors") for item in self.report["models"]
            ):
                self.warn(
                    "The source mentions flexes but no shape keys were imported. Check the VTA and import log."
                )
            else:
                self.note("No facial shape keys were supplied by this model.")
        if "mdl" in self.report and stats["bones"] < self.report["mdl"]["bones"]:
            self.warn(f"Imported {stats['bones']} of {self.report['mdl']['bones']} MDL bones.")
        return stats

    def prepare(self, item, path, index, multiple, packages, clips, temp):
        args = self.args
        prefix = f"{index + 1:02d}-{item.stem}"
        output = self.out if not index else self.out / "parts" / prefix
        output.mkdir(parents=True, exist_ok=True)
        roots = discover_roots(path, args.content)
        if item.member:
            roots = list(dict.fromkeys([*roots, *discover_roots(item.source, args.content)]))
        info = {"input": str(item.source), "roots": list(map(str, roots))}
        if item.member:
            info["archive_model"] = item.member
        if path.suffix.lower() == ".mdl":
            info["mdl"] = inspect_mdl(path)
            self.step(12, f"Decompiling {item.name} with Crowbar")
            path = self.decompile(path, output / "decompiled")
        self.step(20, f"Resolving meshes, flexes and animation files for {item.name}")
        existing = path.suffix.lower() == ".blend"
        plan = Plan(path).parse()
        # Without $cdmaterials, allow basename lookup only under the local
        # model pack or a folder the user selected, never every installed game.
        local_materials = []
        if not plan.directories and not existing and not args.no_textures:
            for root in roots:
                if root not in path.parents and root not in (p.resolve() for p in args.content):
                    continue
                folder = root if root.name.casefold() == "materials" else root / "materials"
                if folder.is_dir() and folder not in local_materials:
                    local_materials.append(folder)
        for warning in plan.warnings:
            self.warn(warning)
        if args.no_animations:
            plan.clear_clips()
        elif plan.includes:
            self.shared_clips(Content(roots, packages), plan, output)
        if not index:
            plan.add_extras(clips)
        info["source_files"] = {
            "model": str(path),
            "animations": len(plan.clips),
            "cdmaterials": plan.directories,
            "skin_families": plan.skins,
        }
        if not index:
            self.report.update(info)
        self.report.setdefault("models", []).append(info)
        model = temp / (prefix + ".qc")
        meshes = [] if existing else plan.write_import_qc(model, args.keep_extras)
        return {
            "name": item.stem,
            "id": prefix if multiple else item.stem,
            "output": self.out,
            "texture_subfolder": prefix if multiple else "",
            "existing": item.source if existing else None,
            "armature": args.armature,
            "source_tools": args.source_tools.resolve(),
            "model": model,
            "meshes": meshes,
            "clips": plan.clips,
            "up_axis": plan.axis,
            "proportions": plan.proportions,
            "source_axes": args.source_axes,
            "bone_display": args.bones,
            "content_roots": roots,
            "archives": [v.path for v in packages],
            "directories": plan.directories,
            "material_folders": local_materials,
            "skins": plan.skins,
            "textures": not args.no_textures,
            "vtf_lib": args.vtflib.resolve(),
            "pack": not args.no_pack,
        }

    def convert(self):
        args = self.args
        inputs = Inputs(args)
        self.step(3, "Reading source selection")
        if not args.blender.is_file():
            raise FileNotFoundError(f"Select Blender 4.1 or newer. Tried {args.blender}")
        if not args.source_tools.is_file() or not zipfile.is_zipfile(args.source_tools):
            raise FileNotFoundError("Place the Blender Source Tools ZIP beside Source Bridge.exe.")
        packages = [p for p in inputs.archives.values() if isinstance(p, VPK)]
        packages += [VPK(p) for p in args.package if p.resolve() not in inputs.archives]
        stem = inputs.items[0].stem
        if len(inputs.items) > 1:
            stem += "-scene" if args.separate_rigs else "-combined"
        self.out = create_output(args.output.resolve(), stem)
        self.log = (self.out / "import.log").open("w", encoding="utf-8", buffering=1)
        self.event("output", str(self.out))
        self.step(7, "Checking selected files and extracting any archive members")
        selected = inputs.extract(self.out)
        with tempfile.TemporaryDirectory(prefix="SourceBridge-") as work:
            temp = Path(work)
            models = [
                self.prepare(item, path, index, len(selected) > 1, packages, inputs.clips, temp)
                for index, (item, path) in enumerate(selected)
            ]
            config = models[0]
            config.update(
                blend=self.out / (stem + ".blend"), parts=models[1:], separate_rigs=args.separate_rigs
            )
            count = sum(len(m["meshes"]) for m in models)
            clips = sum(len(m["clips"]) for m in models)
            self.step(
                30,
                f"Starting Blender with {count} {'mesh' if count == 1 else 'meshes'} and {clips} {'clip' if clips == 1 else 'clips'}",
            )
            stats = self.run_blender(config, temp)
        self.report["status"] = "complete"
        counts = (
            ("bones", "bone", "bones"),
            ("meshes", "mesh", "meshes"),
            ("shapes", "flex", "flexes"),
            ("actions", "action", "actions"),
            ("images", "image", "images"),
        )
        self.step(
            100, "  •  ".join(f"{stats[k]} {one if stats[k] == 1 else many}" for k, one, many in counts)
        )

    def watch_cancel(self, path, done):
        while not done.wait(0.25):
            if path.is_file():
                self.cancelled = True
                child = self.child
                if child and child.poll() is None:
                    child.kill()

    def run(self):
        try:
            self.convert()
        # At the CLI boundary the desktop client needs a structured failure
        # for all errors, including exceptions raised by third-party readers.
        except Exception as exc:  # noqa: BLE001
            if self.log:
                traceback.print_exc(file=self.log)
            message = "Conversion stopped." if self.cancelled else str(exc)
            self.report.update(status="cancelled" if self.cancelled else "failed", error=message)
            self.event("error", message)
        finally:
            if self.log:
                self.log.close()
                self.log = None
            self.report["seconds"] = round(time.monotonic() - self.started, 2)
            if self.out:
                json_file(self.out / "report.json", self.report)
        if self.report.get("status") == "complete":
            self.event("complete", self.report["blend"], warnings=len(self.report["warnings"]))
            return 0
        return 1


def main():
    parser = argparse.ArgumentParser(
        description="Create a new Blender scene from a Source model or append clips to a copy of a .blend file."
    )
    parser.add_argument("source", type=Path, help="MDL, VPK, ZIP, 7Z, QC, SMD, DMX, or existing .blend")
    parser.add_argument(
        "-o", "--output", type=Path, default=HOME / "Blender Exports", help="Parent folder for new exports"
    )
    parser.add_argument("--list", action="store_true", help="List the models in an archive and exit")
    parser.add_argument(
        "--model", action="append", default=[], help="Model path inside the archive (repeatable)"
    )
    parser.add_argument(
        "--part",
        action="append",
        default=[],
        help="Another model in this .blend, or archive::member (repeatable)",
    )
    parser.add_argument(
        "--separate-rigs",
        action="store_true",
        help="Give each input an independent rig and place models side by side",
    )
    parser.add_argument(
        "--content",
        type=Path,
        action="append",
        default=[],
        help="Additional mod, game or materials folder (repeatable)",
    )
    parser.add_argument(
        "--package",
        type=Path,
        action="append",
        default=[],
        help="Additional VPK containing materials or animations",
    )
    parser.add_argument(
        "--animation", type=Path, action="append", default=[], help="Extra SMD or DMX action (repeatable)"
    )
    parser.add_argument("--armature", help="Name of the armature in an existing Blender file")
    parser.add_argument(
        "--shared-animations",
        action="store_true",
        help="Decompile and import available $includemodel libraries too",
    )
    parser.add_argument(
        "--no-animations", action="store_true", help="Skip QC animations, still import --animation selections"
    )
    parser.add_argument(
        "--no-textures", action="store_true", help="Keep materials without converting textures"
    )
    parser.add_argument("--no-pack", action="store_true", help="Keep textures external to the .blend")
    parser.add_argument(
        "--keep-extras", action="store_true", help="Include LOD and collision geometry in hidden collections"
    )
    parser.add_argument("--bones", type=str.upper, choices=["STICK", "OCTAHEDRAL"], default="STICK")
    parser.add_argument(
        "--source-axes", action="store_true", help="Keep original Source bone axes in Blender"
    )
    parser.add_argument("--blender", type=Path, default=blender_path())
    parser.add_argument("--crowbar", type=Path, default=HOME / "Crowbar.exe")
    parser.add_argument("--source-tools", type=Path, default=bst_path())
    parser.add_argument("--vtflib", type=Path, default=HOME / "vtfedit" / "x64" / "VTFLib.dll")
    parser.add_argument("--json-events", action="store_true", help=argparse.SUPPRESS)
    request = None
    if len(sys.argv) == 3 and sys.argv[1] == "--request":
        request = Path(sys.argv[2])
    args = parser.parse_args(json.loads(request.read_text("utf-8-sig")) if request else None)
    if args.list:
        try:
            for model in open_archive(args.source).models():
                print(json.dumps(model) if args.json_events else model)
            return 0
        except (OSError, ValueError) as e:
            print(e, file=sys.stderr)
            return 1
    job = Job(args)
    done = threading.Event()
    if request:
        stop = request.with_suffix(".stop")
        threading.Thread(target=job.watch_cancel, args=(stop, done), daemon=True).start()
    try:
        return job.run()
    finally:
        done.set()


if __name__ == "__main__":
    sys.exit(main())
