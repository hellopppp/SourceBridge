"""Selective extraction for model packs, with no executable files or shell calls."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from source_files import COMPANIONS, VPK, asset_path

ARCHIVE_TYPES = (".vpk", ".zip", ".7z")
MATERIALS = (".vmt", ".vtf", ".tga", ".png", ".jpg")
SOURCE = (".qc", ".qci", ".vta", ".smd", ".dmx")


def open_archive(path):
    return VPK(path) if path.suffix.lower() == ".vpk" else ModelPack(path)


def seven_zip():
    for folder in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        exe = Path(os.environ.get(folder, r"C:\Program Files")) / "7-Zip" / "7z.exe"
        if exe.is_file():
            return exe
    exe = shutil.which("7z")
    if not exe:
        raise FileNotFoundError("Install 7-Zip or extract the pack first and select its MDL.")
    return exe


@dataclass
class Member:
    name: str
    original: str
    size: int
    crc: int


class ModelPack:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.files = {}
        self.zip = self.path.suffix.lower() == ".zip"
        if self.zip:
            if not zipfile.is_zipfile(path):
                raise ValueError(f"{self.path.name} is not a complete ZIP archive.")
            with zipfile.ZipFile(path) as package:
                for item in package.infolist():
                    if not item.is_dir():
                        self.add(item.filename, item.file_size, item.CRC)
        else:
            self.exe = seven_zip()
            result = subprocess.run(
                [self.exe, "l", "-slt", "-ba", "-sccUTF-8", "-p-", "--", self.path],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode:
                raise ValueError(
                    f"7-Zip cannot list {self.path.name}. Check the download or extract it first."
                )
            for record in result.stdout.strip().split("\n\n"):
                fields = dict(line.split(" = ", 1) for line in record.splitlines() if " = " in line)
                if fields.get("CRC") and fields.get("Path"):
                    self.add(fields["Path"], int(fields["Size"]), int(fields["CRC"], 16))

    def add(self, original, size, crc):
        if not original.lower().endswith((*SOURCE, *MATERIALS, *COMPANIONS)):
            return
        name = asset_path(original)
        if any(s in name for s in "\r\n") or name.casefold() in self.files:
            raise ValueError(f"Duplicate or invalid archive path {name!r}.")
        self.files[name.casefold()] = Member(name, original, size, crc)

    def models(self):
        files = [e.name for e in self.files.values() if e.name.lower().endswith((".mdl", ".qc"))]
        if not files:
            files = [
                e.name
                for e in self.files.values()
                if e.name.lower().endswith((".smd", ".dmx"))
                and not any(p.lower().endswith("_anims") for p in Path(e.name).parts)
            ]
        return sorted(files, key=str.casefold)

    @staticmethod
    def _copy(stream, item, output):
        dest = (output / item.name).resolve()
        if not dest.is_relative_to(output):
            raise ValueError(f"Invalid output path {item.name}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        remaining, crc = item.size, 0
        with dest.open("xb") as file:
            while remaining:
                block = stream.read(min(remaining, 1024**2))
                if not block:
                    raise ValueError(f"Truncated archive entry {item.name}")
                file.write(block)
                remaining -= len(block)
                crc = zlib.crc32(block, crc)
        if crc != item.crc:
            raise ValueError(
                f"Archive data mismatch for {item.name}. Extract the pack manually and select the model."
            )

    def extract_model(self, name, output, textures=True, shared=False):
        return self.extract_models([name], output, textures, shared)[0]

    def extract_models(self, names, output, textures=True, shared=False):
        # Read a solid pack once, sharing its materials between all selected models.
        names = [asset_path(n).casefold() for n in names]
        if not names or any(
            n not in self.files or not n.endswith((".mdl", ".qc", ".smd", ".dmx")) for n in names
        ):
            raise ValueError(f"Model not found in {self.path.name}")
        output = Path(output).resolve()
        loose = any(not n.endswith(".mdl") for n in names)
        model_files = {n[:-4] + suffix for n in names if n.endswith(".mdl") for suffix in COMPANIONS}
        selected = [
            item
            for key, item in self.files.items()
            if key in model_files
            or (textures and key.endswith(MATERIALS))
            or (loose and key.endswith(SOURCE))
            or (shared and key.endswith(COMPANIONS))
        ]
        if sum(e.size for e in selected) > 16 * 1024**3:
            raise ValueError(
                "The selection exceeds 16 GiB. Extract only the needed directories and select the model."
            )
        if self.zip:
            with zipfile.ZipFile(self.path) as package:
                for item in selected:
                    with package.open(item.original) as stream:
                        self._copy(stream, item, output)
        else:
            # Streaming preserves a single solid-archive decode. Only our
            # validated paths are written, even for entries marked as links.
            with tempfile.TemporaryDirectory(prefix="BridgeList-") as work:
                manifest = Path(work) / "members.txt"
                manifest.write_text("\n".join(e.original for e in selected), encoding="utf-8")
                cmd = [
                    self.exe,
                    "x",
                    "-so",
                    "-bd",
                    "-y",
                    "-p-",
                    "-spd",
                    "-scsUTF-8",
                    "-i@" + str(manifest),
                    "--",
                    self.path,
                ]
                with subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                ) as proc:
                    try:
                        for item in selected:
                            self._copy(proc.stdout, item, output)
                        if proc.stdout.read(1) or proc.wait():
                            raise ValueError("7-Zip returned an incomplete selection.")
                    except BaseException:
                        proc.kill()
                        raise
        return [output / self.files[name].name for name in names]
