"""Read Crowbar QC metadata and prepare a Blender Source Tools import list.

Only import directives go into the generated QC. Source Tools interprets some
sequence options (fps, autoplay, ikrule...) as paths. Import each real file
once against the finished armature, keeping the source QC untouched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from source_files import asset_path

_TOKEN = re.compile(r'//[^\n]*|/\*.*?\*/|"([^"\n]*)"|([{}])|([^\s{}"]+)', re.DOTALL)
_MODEL = (".smd", ".dmx")


def decode(data):
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def tokens(text):
    for match in _TOKEN.finditer(text):
        if match.lastindex is not None:
            yield match.group(match.lastindex)


def commands(text):
    """Group commands at brace depth zero, accepting single-line bodygroups."""
    depth = 0
    command = []
    for word in tokens(text):
        if not depth and word.startswith("$") and not word.endswith("$"):
            if command:
                yield command[0].lower(), command[1:]
            command = [word]
            continue
        if word == "{":
            depth += 1
        elif word == "}":
            depth = max(0, depth - 1)
        command.append(word)
    if command:
        yield command[0].lower(), command[1:]


def resolve_ref(folder, word, extensions):
    """Source references can omit the extension, or use either path separator."""
    p = folder / word.replace("\\", "/")
    if p.suffix.lower() in extensions:
        return p.resolve()
    options = [Path(str(p) + ext) for ext in extensions]
    return next((p for p in options if p.is_file()), options[0]).resolve()


def _groups(words):
    row = []
    depth = 0
    for word in words:
        if word == "{":
            depth += 1
        elif word == "}":
            if depth == 2 and row:
                yield row
                row = []
            depth -= 1
        elif depth == 2:
            row.append(word)


def _fps(args):
    try:
        value = float(args[1 + [x.lower() for x in args].index("fps")])
        if 0 < value <= 1000:
            return value
    except (IndexError, ValueError):
        pass
    return 30.0


def blend_layers(args):
    """Frame windows from Crowbar's fixed-time blendlayer commands."""
    layers = []
    lower = [v.casefold() for v in args]
    for n, word in enumerate(lower):
        if word != "blendlayer" or n + 5 >= len(args):
            continue
        try:
            window = list(map(float, args[n + 2 : n + 6]))
        except ValueError:
            continue
        options = set()
        for flag in lower[n + 6 :]:
            if flag not in ("xfade", "spline", "noblend", "local", "pose"):
                break
            options.add(flag)
        if "pose" not in options and sorted(window) == window:
            layers.append(
                {
                    "target": args[n + 1],
                    "range": window,
                    "spline": "spline" in options,
                    "xfade": "xfade" in options,
                }
            )
    return layers


@dataclass
class Plan:
    source: Path
    meshes: list = field(default_factory=list)
    clips: list = field(default_factory=list)
    includes: list = field(default_factory=list)
    directories: list = field(default_factory=list)
    skins: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    axis: str = "Z"
    proportions: str | None = None
    _visited: set = field(default_factory=set)
    _clips: dict = field(default_factory=dict)
    _variables: dict = field(default_factory=dict)
    _masks: dict = field(default_factory=dict)

    def add_clip(self, path, name=None, fps=30, loop=False, library=None):
        p = Path(path).resolve()
        if p.suffix.lower() not in _MODEL or not p.is_file():
            self.warnings.append(f"Missing animation file {p}")
            return
        if p in self._clips:
            return
        clip = {"path": str(p), "name": name or p.stem, "fps": fps, "loop": loop, "library": library}
        self._clips[p] = clip
        self.clips.append(clip)

    def clear_clips(self):
        self.clips.clear()
        self._clips.clear()

    def add_extras(self, paths):
        """Recover timing and layer data when a single Crowbar sequence is picked."""
        loaded = {}
        included = {Path(clip["path"]) for clip in self.clips}
        for file in paths:
            path = Path(file).resolve()
            if path in included:
                continue
            folder = path.parent
            if folder not in loaded:
                candidates = []
                if folder.name.casefold().endswith("_anims"):
                    candidates.append(folder.parent / (folder.name[:-6] + ".qc"))
                candidates.extend(sorted(folder.glob("*.qc"))[:32])
                available = {}
                for qc in candidates:
                    if qc.exists():
                        for clip in Plan(qc).parse().clips:
                            available.setdefault(Path(clip["path"]), clip)
                loaded[folder] = available
            available = loaded[folder]
            if path not in available:
                self.add_clip(path)
                included.add(path)
                continue
            # Only load this clip and the layers it needs, leaving unrelated
            # animations out of the new scene.
            pending = [path]
            while pending:
                current = pending.pop(0)
                if current in included or current not in available:
                    continue
                clip = available[current].copy()
                included.add(current)
                self.clips.append(clip)
                self._clips[current] = clip
                pending.extend(
                    Path(layer["source"]) for layer in clip.get("layers", []) if layer.get("source")
                )

    def _mesh(self, folder, word, group, option=0, role="body"):
        path = resolve_ref(folder, word, _MODEL)
        if not path.is_file():
            self.warnings.append(f"Missing {role} mesh {path}")
            return
        if any(m["path"] == str(path) for m in self.meshes):
            return
        self.meshes.append({"path": str(path), "group": group, "option": option, "role": role, "flex": []})

    def _read(self, qc, folder):
        if qc in self._visited:
            return
        self._visited.add(qc)
        if not qc.is_file():
            self.warnings.append(f"Missing QC include {qc}")
            return
        stack = [folder]
        for cmd, args in commands(decode(qc.read_bytes())):
            if not args:
                continue
            for key, val in self._variables.items():
                args = [w.replace("$" + key + "$", val) for w in args]
            lower = [w.lower() for w in args]
            folder = stack[-1]
            if cmd == "$definevariable" and len(args) >= 2:
                self._variables[args[0]] = args[1]
            elif cmd == "$pushd":
                stack.append(folder / args[0].replace("\\", "/"))
            elif cmd == "$popd" and len(stack) > 1:
                stack.pop()
            elif cmd == "$include":
                include = resolve_ref(folder, args[0], (".qci", ".qc"))
                if not include.is_file():
                    include = resolve_ref(qc.parent, args[0], (".qci", ".qc"))
                self._read(include, folder)
            elif cmd == "$upaxis" and lower[0] in ("x", "y", "z"):
                self.axis = args[0].upper()
            elif cmd == "$cdmaterials":
                for directory in args:
                    directory = directory.replace("\\", "/").strip("/")
                    if directory.lower().startswith("materials/"):
                        directory = directory[10:]
                    if directory not in self.directories:
                        self.directories.append(directory)
            elif cmd == "$texturegroup":
                self.skins.extend(_groups(args))
            elif cmd == "$includemodel":
                try:
                    name = asset_path(args[0])
                except ValueError as e:
                    self.warnings.append(str(e))
                    continue
                if not name.lower().endswith(".mdl"):
                    name += ".mdl"
                if not name.lower().startswith("models/"):
                    name = "models/" + name
                if name.casefold() not in (x.casefold() for x in self.includes):
                    self.includes.append(name)
            elif cmd in ("$body", "$model") and len(args) > 1:
                self._mesh(folder, args[1], args[0])
            elif cmd == "$bodygroup":
                option = 0
                for i, word in enumerate(lower[1:], 1):
                    if word == "studio" and i + 1 < len(args):
                        self._mesh(folder, args[i + 1], args[0], option)
                        option += 1
                    if word == "blank":
                        option += 1
            elif cmd in ("$collisionmodel", "$collisionjoints"):
                self._mesh(folder, args[0], "Physics", role="physics")
            elif cmd in ("$lod", "$shadowlod"):
                for i, word in enumerate(lower):
                    if word == "replacemodel" and i + 2 < len(args):
                        self._mesh(folder, args[i + 2], "LODs", role="lod")
            elif cmd == "$weightlist":
                weights = {}
                items = [v for v in args[1:] if v not in ("{", "}")]
                for name, weight in zip(items[::2], items[1::2]):
                    if name.casefold() != "posweight":
                        try:
                            weights[name] = min(1.0, max(0.0, float(weight)))
                        except ValueError:
                            pass
                self._masks[lower[0]] = weights
            elif cmd in ("$animation", "$sequence") and len(args) > 1:
                refs = [w for w in args[1:] if w.lower().endswith(_MODEL)]
                if not refs:
                    # This may refer to a named $animation instead of a file.
                    first = next((w for w in args[1:] if w not in ("{", "}")), "")
                    if first and resolve_ref(folder, first, _MODEL).is_file():
                        refs = [first]
                for ref in refs:
                    source = resolve_ref(folder, ref, _MODEL)
                    self.add_clip(
                        source,
                        args[0] if len(refs) == 1 else None,
                        _fps(args),
                        "loop" in lower,
                    )
                    clip = self._clips.get(source)
                    if not clip:
                        continue
                    if "weightlist" in lower and lower.index("weightlist") + 1 < len(args):
                        clip["mask"] = lower[lower.index("weightlist") + 1]
                    if "blendlayer" in lower:
                        clip["layers"] = blend_layers(args)
                    # Crowbar writes a sparse reference SMD for each additive
                    # layer. Interpreting these values as full poses collapses
                    # every non-root joint onto its parent.
                    if args[0].casefold().endswith("_corrective_animation"):
                        clip["kind"] = "corrective"
                    if "subtract" in lower:
                        index = lower.index("subtract") + 1
                        if index < len(args) and lower[index].endswith("_corrective_animation"):
                            clip["kind"] = "delta"
                            clip["subtract"] = args[index]
                if (
                    cmd == "$sequence"
                    and "autoplay" in lower
                    and ("predelta" in lower or "delta" in lower)
                    and any("proportion" in w for w in lower)
                ):
                    for clip in self.clips:
                        if clip["name"].casefold() in lower and clip.get("kind") == "delta":
                            clip["kind"] = "proportions"
                            self.proportions = clip["path"]

            if cmd in ("$model", "$body", "$bodygroup", "$flexfile") and self.meshes:
                if cmd == "$flexfile":
                    args, lower = ["flexfile"] + args, ["flexfile"] + lower
                for i, key in enumerate(lower):
                    if key != "flexfile" or i + 1 >= len(args):
                        continue
                    path = resolve_ref(folder, args[i + 1], (".vta",))
                    if not path.is_file():
                        self.warnings.append(f"Missing flex file {path}")
                        continue
                    names = {}
                    for j in range(i + 2, len(args) - 2):
                        if lower[j] == "flexfile":
                            break
                        if lower[j] in ("flex", "flexpair"):
                            for k in range(j + 2, min(j + 5, len(args) - 1)):
                                if lower[k] == "frame" and args[k + 1].isdigit():
                                    names[args[k + 1]] = args[j + 1]
                                    break
                    self.meshes[-1]["flex"].append({"path": str(path), "names": names})

    def parse(self):
        self.source = self.source.resolve()
        if self.source.suffix.lower() in (".qc", ".qci"):
            self._read(self.source, self.source.parent)
            # Crowbar may emit clips not named by a $sequence (e.g. corrections).
            folder = self.source.parent / (self.source.stem + "_anims")
            if folder.is_dir():
                for path in sorted(folder.rglob("*")):
                    if path.is_file() and path.suffix.lower() in _MODEL:
                        self.add_clip(path)
        elif self.source.suffix.lower() in _MODEL:
            self._mesh(self.source.parent, self.source.name, self.source.stem)
            if self.source.suffix.lower() == ".smd":
                with self.source.open("rb") as stream:
                    if not any(line.strip().lower() == b"triangles" for line in stream):
                        raise ValueError(
                            "This SMD contains no mesh. Select an MDL, QC or .blend first, "
                            "then use Add clips for a skeletal animation."
                        )
            # A loose mesh still benefits from the matching QC's material
            # paths and VTA, without pulling in other bodygroups or actions.
            neighbours = sorted(
                self.source.parent.glob("*.qc"),
                key=lambda p: p.stem.casefold() != self.source.stem.casefold(),
            )
            for neighbour in neighbours[:32]:
                parsed = Plan(neighbour)
                parsed._read(neighbour, neighbour.parent)
                match = next((m for m in parsed.meshes if Path(m["path"]) == self.source), None)
                if match:
                    self.directories = parsed.directories
                    self.meshes[0]["flex"] = match["flex"]
                    self.axis = parsed.axis
                    self.proportions = parsed.proportions
                    break
            if not self.meshes[0]["flex"]:
                for ending in (".vta", "_flex.vta", "_flexes.vta"):
                    sidecar = self.source.with_name(self.source.stem + ending)
                    if sidecar.is_file():
                        self.meshes[0]["flex"].append({"path": str(sidecar), "names": {}})
                        break
        by_name = {c["name"].casefold(): c["path"] for c in self.clips}
        for clip in self.clips:
            if clip.get("mask"):
                clip["weights"] = self._masks.get(clip["mask"], {})
            for layer in clip.get("layers", []):
                layer["source"] = by_name.get(layer["target"].casefold())
            if clip.get("subtract"):
                clip["correction"] = by_name.get(clip["subtract"].casefold())
        return self

    def write_import_qc(self, dest, extras):
        lines = [f"$upaxis {self.axis}"]
        selected = []
        for mesh in self.meshes:
            role = mesh["role"]
            if role != "body" and not extras:
                continue
            path = Path(mesh["path"]).as_posix()
            if role == "lod":
                lines.extend(["$lod 1", "{", f'    replacemodel "base" "{path}"', "}"])
            elif role == "physics":
                lines.append(f'$collisionmodel "{path}"')
            else:
                lines.append(f'$model "mesh{len(selected)}" "{path}"')
                # VTA frames are applied against the neutral mesh after import.
            selected.append(mesh)
        if not any(m["role"] == "body" for m in selected):
            raise ValueError(
                "No usable reference mesh. Select the model QC or MDL with its mesh files. "
                + " ".join(self.warnings[:2])
            )
        dest.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return selected
