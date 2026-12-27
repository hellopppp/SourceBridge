"""Source material resolution and 32-bit Targa export via VTFEdit's VTFLib."""

from __future__ import annotations

import ctypes as c
import re
import struct
from pathlib import Path

from qc import decode, tokens
from source_files import asset_path


class VTFDecoder:
    """Use in one process, on one thread. VTFLib maintains a bound image."""

    def __init__(self, library):
        if not Path(library).is_file():
            raise FileNotFoundError(
                "Missing vtfedit/x64/VTFLib.dll. Supply VTFEdit or pre-converted textures."
            )
        self.dll = dll = c.CDLL(str(Path(library).resolve()))
        u, b, p = c.c_uint, c.c_ubyte, c.c_void_p
        for name, result, args in [
            ("vlInitialize", b, []),
            ("vlShutdown", None, []),
            ("vlCreateImage", b, [c.POINTER(u)]),
            ("vlBindImage", b, [u]),
            ("vlDeleteImage", None, [u]),
            ("vlGetLastError", c.c_char_p, []),
            ("vlImageLoadLump", b, [c.c_char_p, u, b]),
            ("vlImageGetWidth", u, []),
            ("vlImageGetHeight", u, []),
            ("vlImageGetFrameCount", u, []),
            ("vlImageGetFormat", u, []),
            ("vlImageGetData", p, [u, u, u, u]),
            ("vlImageConvert", b, [p, p, u, u, u, u]),
        ]:
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = result, args
        self.handle = u()
        self._check(dll.vlInitialize())
        self._check(dll.vlCreateImage(c.byref(self.handle)))
        self._check(dll.vlBindImage(self.handle))

    def _check(self, ok):
        if not ok:
            detail = (self.dll.vlGetLastError() or b"Unsupported VTF").decode(errors="replace")
            raise ValueError(f"VTFLib could not decode the texture. {detail}")

    def convert(self, data, target):
        if len(data) < 64 or data[:4] != b"VTF\0":
            raise ValueError("Invalid VTF file header")
        w, h = struct.unpack_from("<HH", data, 16)
        if not (0 < w <= 16384 and 0 < h <= 16384 and w * h <= 8192**2):
            raise ValueError(f"Unsupported VTF size {w} by {h}")
        d = self.dll
        self._check(d.vlImageLoadLump(data, len(data), 0))
        if (d.vlImageGetWidth(), d.vlImageGetHeight()) != (w, h):
            raise ValueError("VTF dimensions do not match header")
        src = d.vlImageGetData(0, 0, 0, 0)
        self._check(src)
        pixels = c.create_string_buffer(w * h * 4)
        self._check(d.vlImageConvert(src, pixels, w, h, d.vlImageGetFormat(), 12))  # BGRA8888
        with target.open("wb") as f:
            # Uncompressed true color, top-left origin, 8 attribute bits (alpha).
            f.write(struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, w, h, 32, 0x28))
            f.write(pixels)
        return d.vlImageGetFrameCount()

    def close(self):
        self.dll.vlDeleteImage(self.handle)
        self.dll.vlShutdown()


def parse_vmt(data):
    words = iter(tokens(decode(data)))

    def block(depth=0):
        if depth > 32:
            raise ValueError("VMT nesting limit exceeded")
        values = {}
        for key in words:
            if key == "}":
                break
            value = next(words, "")
            values[key.lower()] = block(depth + 1) if value == "{" else value
        return values

    shader = next(words, "")
    if next(words, None) != "{":
        raise ValueError("Missing opening brace in VMT")
    return shader, block()


def clean_name(name):
    name = name.replace("\\", "/").strip().strip("/")
    name = re.sub(r"(?i)^materials/", "", name)
    return asset_path(re.sub(r"(?i)\.(vmt|vtf|tga|png|jpg)$", "", name))


def enabled(value):
    return str(value).strip().lower() not in ("", "false", "off", "no", "none", "0", "0.0")


class Materials:
    def __init__(self, content, directories, output, dll, warn, material_folders=()):
        self.content, self.output = content, Path(output)
        self.directories = directories
        self.dll, self.warn = dll, warn
        self.decoder = None
        self.exports = {}
        self.local_folders = list(map(Path, material_folders))
        self.local_files = None

    def loose_asset(self, name, extensions):
        if not self.local_folders or "/" in clean_name(name):
            return None, None
        if self.local_files is None:
            self.local_files = {}
            for folder in self.local_folders:
                for path in folder.rglob("*"):
                    if path.suffix.lower() in (".vmt", ".vtf", ".png", ".tga", ".jpg") and path.is_file():
                        self.local_files.setdefault(path.name.casefold(), []).append(
                            (path, path.relative_to(folder).as_posix())
                        )
        for ext in extensions:
            matches = self.local_files.get((clean_name(name) + ext).casefold(), [])
            if len(matches) == 1:
                return matches[0]
            if len(matches) > 1:
                self.warn(f"Several files match {name}{ext}. Select the specific material folder.")
                break
        return None, None

    def close(self):
        if self.decoder:
            self.decoder.close()

    def candidates(self, name, parent=""):
        name = clean_name(name)
        folders = [parent, *self.directories, ""]
        if "/" in name:
            folders.insert(0, "")
        for folder in dict.fromkeys(folders):
            path = asset_path(folder + "/" + name if folder else name)
            yield "materials/" + path
            # Also accept an explicitly selected material subfolder.
            yield path
        if "/" in name:
            yield name.rsplit("/", 1)[-1]

    def locate(self, name, extensions, parent=""):
        for candidate in self.candidates(name, parent):
            for ext in extensions:
                key = candidate + ext
                location = self.content.find(key)
                if location:
                    return location, key
        return self.loose_asset(name, extensions)

    def _read_vmt(self, loc, key, seen):
        if key.lower() in seen or len(seen) >= 16:
            raise ValueError(f"Circular or deeply nested VMT include in {key}")
        seen.add(key.lower())
        shader, values = parse_vmt(self.content.read(loc, key))
        if shader.lower() == "patch":
            src = values.get("include", "")
            base, path = self.locate(src, (".vmt",))
            if not base:
                raise FileNotFoundError(f"Missing patch material {src}")
            shader, merged = self._read_vmt(base, path, seen)
            for k, v in values.get("insert", {}).items():
                merged.setdefault(k, v)
            merged.update(values.get("replace", {}))
            values = merged
        return shader, {k: v for k, v in values.items() if isinstance(v, str)}

    def _image(self, name, parent, optional=False):
        formats = (".vtf", ".tga", ".png", ".jpg")
        if not self.dll or not Path(self.dll).exists():
            formats = (".tga", ".png", ".jpg", ".vtf")
        loc, key = self.locate(name, formats, parent)
        if not loc:
            if not optional:
                self.warn(f"Missing texture {name}")
            return None
        if key.casefold() in self.exports:
            return self.exports[key.casefold()]
        data = self.content.read(loc, key)
        relative = re.sub(r"(?i)^materials/", "", key)
        out = self.output / relative
        out.parent.mkdir(parents=True, exist_ok=True)
        if key.lower().endswith(".vtf"):
            if self.decoder is None:
                self.decoder = VTFDecoder(self.dll)
            out = out.with_suffix(".tga")
            if self.decoder.convert(data, out) > 1:
                self.warn(f"{key} is animated. The material uses its first frame.")
        else:
            out.write_bytes(data)
        self.exports[key.casefold()] = str(out)
        return str(out)

    def material(self, name):
        loc, key = self.locate(name.strip(), (".vmt",))
        if loc:
            shader, values = self._read_vmt(loc, key, set())
            parent = clean_name(key).rpartition("/")[0]
        else:
            shader, values, parent = "", {}, ""
        base = values.get("$basetexture") or values.get("$iris") or name
        normal = values.get("$bumpmap") or values.get("$normalmap")
        maps = {}
        for role, texture in [
            ("base", base),
            ("normal", normal),
            ("specular", values.get("$envmapmask")),
            ("exponent", values.get("$phongexponenttexture")),
            ("emission", values.get("$selfillummask")),
        ]:
            if texture:
                try:
                    path = self._image(texture, parent, optional=not loc)
                    if path:
                        maps[role] = path
                except (OSError, ValueError) as exc:
                    self.warn(f"{name} • {texture} • {exc}")
        if not loc and not maps:
            self.warn(f"No VMT or matching image for {name}. Check the materials folder.")
        return {"vmt": key, "shader": shader, "values": values, "maps": maps}
