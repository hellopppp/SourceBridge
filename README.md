# Source Bridge

Convert Source Filmmaker and other Source 1 models into editable Blender files, with the rig, materials, flexes and animations in place.

Drop in an MDL, VPK, ZIP, 7Z, QC, SMD or DMX file and get a `.blend`. Source Bridge runs the decompiler, texture converter and importer for you, fixes the parts that usually need hand work, then reopens the result in Blender to check it.

[![Watch the 36-second Source Bridge trailer](docs/images/trailer.jpg)](https://github.com/hellopppp/SourceBridge/releases/download/v0.0.1/SourceBridge-trailer.mp4)

*Watch the 36-second trailer (MP4, 15 MB, with sound). Demo character and animations by [Quaternius](https://quaternius.com), CC0.*

![Source Bridge after converting a small test model](docs/images/converted.png)

## What it does

- **Rigs that pose properly.** Bones are aligned to their joints while mesh weights and animation are preserved.
- **Animations as Blender actions.** Includes shared `$includemodel` libraries and gestures rebuilt from `blendlayer` data.
- **Facial flexes as shape keys**, named from the QC.
- **Materials.** VMTs become Principled shaders, with VTF textures converted and packed into the file.
- **Several models in one scene.** Combine a body, hair and clothing on one armature, or keep separate rigs side by side.
- **A Source sidebar in Blender** for picking actions and switching bodygroups and skins.
- **Safe to repeat.** Each run writes to a new folder. Your source files and Blender preferences are left alone.

There is a drag-and-drop Windows app and a [command line](docs/USAGE.md#command-line).

## Install

You need 64-bit Windows 10 or 11 and [Blender](https://www.blender.org/download/) 4.1 or newer. The test suite has been run on Blender 4.3.2 and 5.2.3.

1. Download the Source Bridge ZIP from this repository's **Releases** page and extract it to a folder you can write to. You can also [build it from source](#build-from-source).
2. Source Bridge relies on three other tools, which are not included. Download them and put them in the same folder:

   | Tool | Used for | Where it goes |
   | --- | --- | --- |
   | [Crowbar 0.74](https://github.com/ZeqMacaw/Crowbar/releases) | Decompiling MDL files | `Crowbar.exe` |
   | [Blender Source Tools 3.4.3](http://steamreview.org/BlenderSourceTools/) | Importing SMD and DMX | Leave the `blender_source_tools_*.zip` zipped |
   | [VTFLib / VTFEdit 1.3.3](https://github.com/NeilJed/VTFLib/releases) | Converting VTF textures | Extract `vtfedit133.zip` into a new folder named `vtfedit` |

3. For 7Z archives, also install [7-Zip](https://www.7-zip.org/).

The folder should look like this:

```text
SourceBridge-0.0.1/
├── Source Bridge.exe
├── Crowbar.exe
├── blender_source_tools_3.4.3.zip
├── SourceBridge/
└── vtfedit/
    └── x64/
        └── VTFLib.dll
```

Run **Source Bridge.exe**. The dot beside the Blender version turns green when everything is found. If the tools are somewhere else, set their locations under **Tools**. The executable is not code signed, so Windows SmartScreen may warn you the first time.

## Convert a model

1. Drop a model onto the window. If you are using loose files, keep the MDL's matching VVD and VTX files beside it. For a split VPK, choose the `_dir.vpk`.
2. Click **Create .blend**.
3. Click **Open in Blender**, then press **N** in the 3D viewport and choose the **Source** tab.

To put several models in one scene, select them together or use **+ Add files**, then choose **Combine parts** or **Separate rigs**.

![Two models selected for one Blender file](docs/images/combine-models.png)

If something is missing from the result, start with **View details**. The [usage guide](docs/USAGE.md) covers every option, the output files and troubleshooting.

## Limits

- MDL decompiling covers Source 1 versions 44–49. Source 2 models and full SFM session files are not supported.
- Materials approximate Source shaders. Animated textures use their first frame.
- Source IK rules, flex controller expressions, jiggle bones and dynamic pose parameters are not recreated.

## Build from source

The app builds with the C# compiler included in Windows' .NET Framework 4, so there is nothing else to install.

```powershell
powershell -ExecutionPolicy Bypass -File .\SourceBridge\build.ps1
python -B -m unittest discover -s SourceBridge/tests
```

[AGENTS.md](AGENTS.md) describes the architecture, the full test suite and the release process. It is written for coding agents but works just as well for people.

When reporting a bug, include `import.log` and `report.json` from the output folder. Both can contain local file paths, so check them before posting. Please don't attach models you don't have permission to share.

## License and credits

Source Bridge is licensed under the [GNU GPL v3](LICENSE) or, at your option, any later version.

It depends on the work of others, whose tools keep their own licenses: [Crowbar](https://github.com/ZeqMacaw/Crowbar) by ZeqMacaw, [Blender Source Tools](https://github.com/Artfunkel/BlenderSourceTools) by Tom Edwards, and [VTFLib](https://github.com/NeilJed/VTFLib) by Neil Jedrzejewski and Ryan Gregg.

Converting a model does not change who owns it. Follow its author's terms before sharing the result. Source Bridge is not affiliated with or endorsed by Valve or the Blender Foundation.
