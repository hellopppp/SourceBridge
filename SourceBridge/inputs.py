"""Resolve a selection of loose files and package members into one conversion."""

from dataclasses import dataclass
from pathlib import Path

from archives import ARCHIVE_TYPES, open_archive
from source_files import VPK, asset_path


@dataclass(frozen=True)
class Selection:
    source: Path
    member: str = ""

    @property
    def name(self):
        return Path(self.member or self.source).name

    @property
    def stem(self):
        return Path(self.name).stem


def is_animation(path):
    """Separate SMD/DMX motion files from meshes in a mixed file selection."""
    suffix = path.suffix.lower()
    if suffix == ".smd":
        with path.open("rb") as stream:
            return not any(line.strip().lower() == b"triangles" for line in stream)
    if suffix == ".dmx":
        # Element types occur in both text DMX and the binary string table.
        with path.open("rb") as stream:
            block = stream.read(4 * 1024 * 1024)
        return b"DmeMesh" not in block and (b"DmeAnimationList" in block or b"DmeChannelsClip" in block)
    return False


class Inputs:
    def __init__(self, args):
        self.items, self.archives = [], {}
        self.clips = list(args.animation)
        self.args = args
        for member in args.model or [""]:
            self.add(args.source, member)
        for other in args.part:
            path, _, member = other.partition("::")
            self.add(Path(path), member)
        if not self.items:
            raise ValueError("Select at least one model mesh, then add animations as clips.")
        if any(item.source.suffix.lower() == ".blend" for item in self.items):
            if len(self.items) != 1:
                raise ValueError(
                    "Select a single .blend for adding animation clips. For multiple models choose their Source files."
                )
            if not self.clips:
                raise ValueError("Choose one or more SMD or DMX clips to add to this Blend file.")
        for clip in self.clips:
            if not clip.is_file() or clip.suffix.lower() not in (".smd", ".dmx"):
                raise ValueError(f"Choose an SMD or DMX animation file. {clip}")

    def add(self, source, member):
        source = source.resolve()
        if not source.is_file():
            raise FileNotFoundError(
                f"Select an existing MDL, archive, QC, SMD, DMX or Blender file. {source}"
            )
        suffix = source.suffix.lower()
        if suffix in ARCHIVE_TYPES:
            if source not in self.archives:
                self.archives[source] = open_archive(source)
            package = self.archives[source]
            if not member:
                models = package.models()
                if not models:
                    raise ValueError(f"{source.name} contains no supported model files.")
                if len(models) != 1:
                    raise ValueError(
                        f"Select models in {source.name}. Use --list, then repeat --model for each model path."
                    )
                member = models[0]
            member = asset_path(member)
            if member.casefold() not in package.files or not member.lower().endswith(
                (".mdl", ".qc", ".smd", ".dmx")
            ):
                raise ValueError(f"Model not found in archive: {member}")
        elif member or suffix not in (".mdl", ".qc", ".qci", ".smd", ".dmx", ".blend"):
            raise ValueError("Select an MDL, model archive, QC, SMD, DMX or Blender file.")
        elif self.args.part and is_animation(source):
            self.clips.append(source)
            return
        item = Selection(source, member)
        if item not in self.items:
            self.items.append(item)

    def extract(self, output):
        paths = {}
        for n, (source, archive) in enumerate(self.archives.items(), 1):
            items = [item for item in self.items if item.source == source]
            folder = output / "unpacked"
            if len(self.archives) > 1:
                folder = folder / f"{n:02d}-{source.stem}"
            if isinstance(archive, VPK):
                extracted = [archive.extract_model(i.member, folder) for i in items]
            else:
                extracted = archive.extract_models(
                    [i.member for i in items],
                    folder,
                    not self.args.no_textures,
                    self.args.shared_animations and not self.args.no_animations,
                )
            paths.update(zip(items, extracted))
        result = []
        for item in self.items:
            path = paths.get(item, item.source)
            if item.member and is_animation(path):
                self.clips.append(path)
            else:
                result.append((item, path))
        if not result:
            raise ValueError("Only animation clips were selected. Include a model mesh as well.")
        return result
