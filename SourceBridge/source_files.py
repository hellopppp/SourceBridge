"""Loose Source 1 assets and read-only access to VPK 1/2 packages."""

from __future__ import annotations

import os
import re
import struct
import zlib
from pathlib import Path, PurePosixPath

COMPANIONS = (".mdl", ".vvd", ".dx90.vtx", ".dx80.vtx", ".sw.vtx", ".vtx", ".phy", ".ani")
ASSET_EXTENSIONS = {"mdl", "vvd", "vtx", "phy", "ani", "vmt", "vtf", "tga", "png", "jpg"}
VPK_ENTRY = struct.Struct("<IHHIIH")


def asset_path(name: str) -> str:
    """Asset names are game-relative, even when a VMT uses backslashes."""
    name = name.strip().replace("\\", "/")
    parts = PurePosixPath(name).parts
    if (
        not parts
        or name.startswith("/")
        or any(
            p == ".."
            or p.endswith((" ", "."))
            or any(c in p for c in ':*?"<>|\x00')
            or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", p)
            for p in parts
        )
    ):
        raise ValueError(f"Invalid game-relative asset name {name!r}")
    return "/".join(parts)


class VPK:
    """Read the directory once, then seek only to requested assets."""

    def __init__(self, path):
        self.path = Path(path).resolve()
        self.files = {}
        with self.path.open("rb") as f:
            header = f.read(12)
            if len(header) != 12 or not header.startswith(b"\x34\x12\xaa\x55"):
                raise ValueError(f"{self.path.name} has no VPK directory. Select the _dir.vpk file.")
            _, version, size = struct.unpack("<III", header)
            if version not in (1, 2):
                raise ValueError(f"VPK version {version} is unsupported. Choose a Source 1 package.")
            if version == 2:
                f.seek(28)
            self.data_offset = f.tell() + size
            if self.data_offset > self.path.stat().st_size or size > 512 * 1024**2:
                raise ValueError(f"Invalid VPK directory size in {self.path.name}")
            data = f.read(size)
        pos = 0

        def word():
            nonlocal pos
            end = data.find(b"\0", pos)
            if end < 0:
                raise ValueError(f"Truncated directory in {self.path.name}")
            value = data[pos:end].decode("utf-8", "replace")
            pos = end + 1
            return value

        while ext := word():
            relevant = ext.lower() in ASSET_EXTENSIONS
            while folder := word():
                prefix = "" if folder == " " else folder + "/"
                while stem := word():
                    if pos + VPK_ENTRY.size > size:
                        raise ValueError("Truncated VPK entry")
                    crc, preload, index, offset, length, marker = VPK_ENTRY.unpack_from(data, pos)
                    pos += VPK_ENTRY.size
                    if marker != 65535 or pos + preload > size:
                        raise ValueError(f"Malformed VPK entry {stem}.{ext}")
                    if relevant:
                        name = asset_path(f"{prefix}{stem}.{ext}")
                        self.files[name.casefold()] = (
                            name,
                            crc,
                            data[pos : pos + preload],
                            index,
                            offset,
                            length,
                        )
                    pos += preload

    def models(self):
        return sorted((e[0] for k, e in self.files.items() if k.endswith(".mdl")), key=str.casefold)

    def read(self, name):
        name, crc, prefix, index, offset, length = self.files[name.casefold()]
        if length > 1024**3:
            raise ValueError(f"{name} is too large to load safely.")
        if length:
            path = self.path
            if index == 0x7FFF:
                offset += self.data_offset
            else:
                base = re.sub(r"(?i)_dir$", "", path.stem)
                path = path.with_name(f"{base}_{index:03d}.vpk")
            if not path.is_file():
                raise FileNotFoundError(
                    f"Missing archive part {path.name} for {name}. Keep the VPK parts together."
                )
            with path.open("rb") as f:
                f.seek(offset)
                prefix += f.read(length)
        if zlib.crc32(prefix) != crc:
            raise ValueError(f"CRC mismatch for {name} in {self.path.name}. Check the archive parts.")
        return prefix

    def extract_model(self, name, output):
        name = asset_path(name)
        if not name.lower().endswith(".mdl") or name.casefold() not in self.files:
            raise ValueError(f"Model {name} was not found in {self.path.name}")
        # Never extract a whole game. Keep the path inside a new private folder.
        out = Path(output).resolve()
        for extension in COMPANIONS:
            entry = name[:-4] + extension
            if entry.casefold() in self.files:
                dest = (out / entry).resolve()
                if not dest.is_relative_to(out):
                    raise ValueError(f"Invalid archive path {entry}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as stream:
                    stream.write(self.read(entry))
        return out / (name[:-4] + ".mdl")


def inspect_mdl(path):
    """Validate Source studio headers and companion checksums before decompiling."""
    path = Path(path)
    with path.open("rb") as f:
        hdr = f.read(408)
    if len(hdr) < 80 or hdr[:4] != b"IDST":
        raise ValueError(f"{path.name} does not have a Source MDL header (IDST).")
    version, checksum = struct.unpack_from("<II", hdr, 4)
    if version not in range(44, 50):
        raise ValueError(
            f"MDL v{version} is outside the supported Source 1 range (44–49). "
            "Use Crowbar to decompile it and select the resulting QC."
        )
    if len(hdr) < 360 or struct.unpack_from("<I", hdr, 76)[0] > path.stat().st_size:
        raise ValueError(f"{path.name} appears truncated. Extract the model again.")
    stats = {"version": version}
    for key, off in (
        ("bones", 156),
        ("animations", 180),
        ("sequences", 188),
        ("bodyparts", 232),
        ("flex_descriptors", 260),
        ("animation_blocks", 352),
    ):
        stats[key] = struct.unpack_from("<I", hdr, off)[0]
    missing = []
    if stats["bodyparts"]:
        vvd = path.with_suffix(".vvd")
        vtx = next(
            (path.with_suffix(s) for s in COMPANIONS if s.endswith(".vtx") and path.with_suffix(s).is_file()),
            None,
        )
        if not vvd.is_file():
            missing.append(vvd.name)
        if not vtx:
            missing.append(path.with_suffix(".dx90.vtx").name + " (or another .vtx)")
        for side, offset in ((vvd, 8), (vtx, 16)):
            if side and side.is_file():
                with side.open("rb") as f:
                    header = f.read(20)
                if len(header) < 20 or struct.unpack_from("<I", header, offset)[0] != checksum:
                    raise ValueError(
                        f"{side.name} is damaged or belongs to a different build of {path.name}. "
                        "Extract matching MDL, VVD and VTX files together."
                    )
    if stats["animation_blocks"] > 1 and not path.with_suffix(".ani").is_file():
        missing.append(path.with_suffix(".ani").name)
    if missing:
        raise FileNotFoundError("Missing " + ", ".join(missing) + f". Place beside {path.name} and retry.")
    return stats


def find_game():
    """Look for SFM via Steam's own library file, then common install paths."""
    steam = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam"
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
        except OSError:
            pass
    roots = [steam]
    libraries = steam / "steamapps" / "libraryfolders.vdf"
    if libraries.is_file():
        roots += [
            Path(p.replace("\\\\", "\\"))
            for p in re.findall(r'"path"\s+"([^"]+)"', libraries.read_text("utf-8", errors="replace"))
        ]
    for root in roots:
        path = root / "steamapps" / "common" / "SourceFilmmaker" / "game"
        if path.is_dir():
            return path
    return None


def discover_roots(source, extra):
    """Find matching content before falling back to the SFM search path."""
    roots = []

    def add(p):
        if p and p.is_dir() and p not in roots and p.parent != p:
            roots.append(p)

    src = Path(source).resolve().parent
    for p in [src, *list(src.parents)[:6]]:
        if p.name.casefold() == "models":
            add(p.parent)
            break
        if (p / "materials").is_dir() or (p / "models").is_dir():
            add(p)
            break
    add(src)
    for folder in extra:
        folder = Path(folder).resolve()
        if not folder.is_dir():
            raise ValueError(f"Content folder does not exist: {folder}")
        add(folder.parent if folder.name.casefold() == "materials" else folder)
        add(folder)
    game = next((p for p in src.parents if p.name.lower() == "game"), None) or find_game()
    for root in [*roots, game]:
        if not root:
            continue
        if (root / "usermod").is_dir() or root.name.lower() == "game":
            for child in ("workshop", "usermod", "tf_movies", "tf", "left4dead2_movies", "hl2"):
                add(root / child)
            for sub in sorted(root.iterdir()):
                if (sub / "materials").is_dir() or (sub / "models").is_dir():
                    add(sub)
    return roots


class Content:
    """Find loose files and optional VPK assets in Source search order."""

    def __init__(self, roots, packages=()):
        self.roots = list(map(Path, roots))
        self.packages = [p if isinstance(p, VPK) else VPK(p) for p in packages]

    def find(self, name):
        name = asset_path(name)
        for root in self.roots:
            p = root / name
            if p.is_file():
                return p
        for package in self.packages:
            if name.casefold() in package.files:
                return package
        return None

    @staticmethod
    def read(location, name):
        return location.read(name) if isinstance(location, VPK) else location.read_bytes()
