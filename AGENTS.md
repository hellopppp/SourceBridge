# AGENTS.md

Source Bridge converts Source 1 models to `.blend` files on Windows. A WPF app starts a Python CLI, which runs Crowbar and then a background Blender process.

## Layout

The repository root doubles as the app's install folder. `Source Bridge.exe` expects the `SourceBridge/` folder beside it, and default tool paths are relative to the root. Moving either breaks both the app and the CLI.

| Path | Runs in | Role |
| --- | --- | --- |
| `SourceBridge/windows/Desktop.cs`, `Main.xaml` | .NET Framework 4, x64 | Desktop app. The XAML is an embedded resource. |
| `SourceBridge/windows/CrowbarHost.cs` | .NET Framework 4, **x86** | Drives Crowbar's decompiler through reflection. Tied to Crowbar 0.74. |
| `SourceBridge/bridge.py` | Any Python 3.10+ | CLI and conversion job: output folder, decompiling, report. |
| `inputs.py`, `archives.py`, `source_files.py` | Any Python | Selections, ZIP/7Z/VPK reading, MDL checks, content lookup. |
| `qc.py`, `materials.py` | Any Python | QC parsing; VMT parsing and VTF decoding through VTFLib. |
| `blender_job.py` | Blender only | Background worker that imports, saves, reopens and verifies. |
| `rigging.py`, `layers.py`, `flexes.py`, `shaders.py`, `assembly.py` | Blender only | Bone alignment, gesture baking, shape keys, materials, multi-model scenes. |
| `source_bridge_panel.py` | Blender UI session | The Source sidebar, loaded by **Open in Blender**. |

Data flow: `Desktop.cs` → `bridge.py --request file.json` → `CrowbarHost.exe` → `blender_job.py` → `result.json` → `report.json`.

## Commands

Run these from the repository root in PowerShell.

```powershell
# Build both executables. Close the app first.
powershell -ExecutionPolicy Bypass -File .\SourceBridge\build.ps1

# Lint, as CI does
uvx ruff@0.14.0 check .
uvx ruff@0.14.0 format --check .

# Unit tests: about a second, no Blender needed
python -B -m unittest discover -s SourceBridge/tests

# Integration: real conversions in Blender. Needs Blender and Source Tools.
python -B SourceBridge/tests/integration.py

# Also covers MDL and VPK input. Needs Crowbar and an SFM install (for studiomdl).
python -B SourceBridge/tests/integration.py --compiled

# Build and render the desktop window to PNGs. Add -CheckModel <file> to run real conversions too.
powershell -ExecutionPolicy Bypass -File .\SourceBridge\build.ps1 -CheckOutput build\checks
```

Put the third-party tools in the repository root as the README describes. They are gitignored. `test_vtf_rgba_alpha` and `test_7z` skip themselves when VTFLib or 7-Zip is absent, so check for skips before treating a run as full coverage.

Integration groups run concurrently. Lower `--jobs` on a small machine, and pass `--blender <path>` to test another version. `--mina <file.blend>` is a maintainer regression against a third-party model that is not distributed. Never add that model to the repository.

### What to run

| Changed | Run |
| --- | --- |
| Parsing, archives, CLI | Unit tests, then integration |
| Anything that runs in Blender | Integration with `--compiled`, on the oldest and newest Blender available |
| `CrowbarHost.cs` | Build, then integration with `--compiled` |
| `Desktop.cs`, `Main.xaml` | Build with `-CheckOutput` and `-CheckModel`, then look at the PNGs |

CI covers lint, unit tests, the build and the window render. It has no Blender, so integration must be run locally.

## Rules that are easy to break

- **Never modify user input.** Every run writes to a new folder from `create_output`. Appending clips saves a copy of the `.blend`.
- **Keep Blender isolated.** The worker uses `--factory-startup`, `--disable-autoexec` and a temporary profile through `BLENDER_USER_*`. Do not install add-ons into the user's profile.
- **Treat archives and models as untrusted.** Pass member names through `asset_path`, which rejects traversal, absolute paths and reserved names. Extract only the known asset types.
- **Do not import `bpy` or `mathutils` in modules marked "Any Python".** The CLI and the unit tests import them outside Blender.
- **Standard library only.** NumPy is acceptable in code that runs in Blender. Users should never need `pip`.
- **Stdout is a protocol.** The app parses one JSON object per line from `--json-events`, and `bridge.py` parses lines starting with `BRIDGE_EVENT `. Changing an event means updating both ends.
- **Bone names alone do not prove a match.** `assembly.compatibility` also checks parents, joint positions and axes before sharing a rig. On a conflict it keeps separate rigs and reports a warning.
- **Realigning bones means rebasing animation.** Changes in `rigging.py` have to keep skinning and clip space intact. Test deformation, not just bone positions.
- **C# must compile with the Framework `csc.exe`,** which stops at C# 5. No `$""` strings, `?.`, `nameof` or expression-bodied members.
- **PowerShell scripts must run in Windows PowerShell 5.1.** Keep them ASCII, because 5.1 misreads UTF-8 without a BOM.

## Conventions

- Ruff settings are in `pyproject.toml`, with 110 columns. Line endings are LF.
- Error messages say what is wrong and what to do next, since the app shows them directly.
- Fixtures are generated in `tests/fixtures.py`. Do not commit game assets, converted models or third-party binaries. `.gitignore` blocks the usual extensions.
- When behavior or options change, update `docs/USAGE.md`. Update the README if installation or the basic workflow changes.

## Releasing

1. Update `AssemblyVersion` in `Desktop.cs`, the single source of the release version, and the version in the README's folder diagram.
2. Run the complete local checks above.
3. Push a matching tag such as `v0.0.1`. CI builds the ZIP and creates a **draft** release for a maintainer to publish.

To build the ZIP locally, run `powershell -ExecutionPolicy Bypass -File .\package.ps1`. It packages tracked files and the two executables only, so new files must be added to git first.
