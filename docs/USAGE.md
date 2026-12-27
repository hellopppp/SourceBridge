# Usage guide

See the [README](../README.md) for installation and a quick start.

- [Make a Blender file](#make-a-blender-file)
- [Put multiple models in one .blend](#put-multiple-models-in-one-blend)
- [Working in Blender](#working-in-blender)
- [Working with models and clips](#working-with-models-and-clips)
- [Materials and output](#materials-and-output)
- [Troubleshooting](#troubleshooting)
- [Scope](#scope)
- [Command line](#command-line)

## Make a Blender file

1. Drop one or more **MDL**, **QC**, **SMD**, **DMX**, **VPK**, **ZIP** or **7Z** files onto the window. You can also drop a folder or press **Ctrl+O**. For an archive or folder with several models, filter by name. Ctrl-click or Shift-click to select multiple files.
2. Leave **Model animations**, **Link materials** and **Pack images** on for a portable scene. Enable **Shared animations** if you want the available external `$includemodel` libraries. These can add hundreds of poses and clips.
3. Choose **Create .blend**. Every run creates a new subfolder under **Blender Exports** by default. Repeats use `-002`, `-003`, and so on. The converter leaves your inputs, open work and Blender preferences alone.
4. Choose **Open in Blender**. In the 3D viewport, press **N** if necessary and select the **Source** tab. You can also drop a finished `.blend` onto Source Bridge and open it without adding clips.

The app opens a separate Blender session with the Source controls loaded. Opening a converted file directly in Blender works with ordinary Actions, materials and shape keys. Use **Open in Blender** in Source Bridge to get the extra controls.

## Put multiple models in one .blend

No QC is required. Select the models together, or choose **+ Add files** after loading the first one. **Shift-drop** also adds to the current selection. A normal drop of new models replaces the selection. Use **Manage files** to choose the main model or remove files from the list. These changes affect only the selection.

| Choose | Result |
| --- | --- |
| **Combine parts** | A body, clothing, hair and other compatible pieces share one armature at the original position. Matching bones are reused. Extra bones, weights, meshes, materials and shape keys are retained. |
| **Separate rigs** | Each input keeps its own rig and actions. The first stays in place and the others are arranged side by side along X. Click a rig name on the Source tab to pose it. |

Click **Create .blend** once. Each model has an Outliner collection. The first model receives extra animation clips and sets the opening timeline. Each rig's Source action picker lists its own actions. Bodygroups and skins are scoped to the model. The **assembly** section in the report lists the target armature, shared and added bones, and placement where applicable.

The importer checks the parents, joint positions and axes before combining skeletons. If they conflict, the models stay at their source positions on separate rigs and the converter reports the conflict. Two full characters with matching skeletons should use **Separate rigs** if they need independent poses.

For loose SMD meshes, place the matching VTA beside the mesh as `head.vta`, `head_flex.vta` or `head_flexes.vta` for `head.smd`. A nearby QC can supply exact flex names and material paths. If no QC supplies a material path, the app looks for unambiguous file names in the local or selected materials folder. Loose skeletal SMD and DMX clips can be dropped with the meshes or chosen with **Add clips**.

## Working in Blender

- Converted files open in the mesh's rest pose. Choose **Pose rig**, select a bone and press **R** to test the weights. **Rest pose** clears the active action and resets the rig.
- Choose **Find action** to search the clips, select one and press **Play**. The picker hides correction and proportion data that is not useful on its own. Additive animations are previewed against the bind pose.
- Toggle **In Front** and the bone collections to show just the controls you need.
- **Bodygroups and skins** switches mesh variations and materials.

## Working with models and clips

| Goal | How to do it |
| --- | --- |
| Import all parts from a model | Choose its MDL or QC. Keep the matching VVD and VTX files together with the MDL, plus the ANI and PHY if provided. |
| Read a split VPK | Select the `_dir.vpk`. Leave the numbered chunks next to it. The app extracts only the selected model and its companions and reads materials from the package. |
| Add a few animations | Choose the MDL, QC or existing `.blend`, then **Add clips**. Pick one or more skeletal SMD or DMX files. Turn off **Model animations** to get only your extra clips. |
| Add actions to an existing Blender rig | Select the `.blend`, specify the armature name if needed, add clips, then click **Save a copy**. The selected or only armature is used by default. Use matching bone names and a compatible rest pose. |
| Attach an already converted part | For new files use **Combine parts**. For an existing scene, open the main file through Source Bridge. Select the main rig and click **Attach .blend part** in the Source tab. Pick a compatible converted accessory file. Matching bones follow the main rig through constraints. Save the combined scene under a new name. |
| Change bodygroups | Use **Bodygroups and skins** to switch visibility for both viewport and rendering. The first choice in each group is used by default, including a blank first choice. |
| Edit expressions | Use **Facial flexes** on the Source tab or select a mesh and use **Object Data Properties → Shape Keys**. Sliders start at zero. |
| Fix an earlier import with stray VTA helper objects | Reopen the file through Source Bridge. In **Facial flexes**, choose **Restore flexes from VTA** if available. This replaces matching shape coordinates from the sibling `decompiled` folder and hides the old helpers. Save a copy to preserve any edits. Alternatively, reconvert the original MDL. |
| Adjust bone display | Choose Stick or Octahedral before conversion. In the Source sidebar, use **In Front** to see the rig through the mesh. On larger character rigs, turn on extra bone collections for hair, face, clothing, props or helpers. |
| Keep collision geometry and lower detail levels | Enable **Keep physics and LODs**. They are hidden by default. Toggle their viewport and render visibility in the Outliner. |

## Materials and output

Source Bridge searches near the model, in the optional **Game or materials folder**, and in detected SFM content folders. For a folder layout such as `MyMod/materials/models/hero`, point the picker at `MyMod` or its `materials` folder. Preserve the original subfolders. A loose SMD can use a matching QC for its flexes and material paths. Choose the QC for the complete model.

Each successful output contains a verified `.blend`, a readable `import.log` and a `report.json` with the source libraries, action names, frame ranges, texture links, flex mapping and warnings. Depending on the input and options, the folder can also contain the following.

- **decompiled** holds the original Crowbar QC, SMD, VTA and related output.
- **parts** holds the additional models' decompiled source and shared animation files when needed.
- **textures** contains converted 32-bit TGA images or copies of existing TGA, PNG or JPG files. Packed images also live inside the Blender file. When packing is off, keep this folder next to the file.
- **libraries** holds decompiled external animation libraries when requested.
- **unpacked** contains selected assets from an archive. ZIP and 7Z packs can include shared materials from several models.

## Troubleshooting

- **Missing or mismatched VVD, VTX or ANI** — Extract the files from the same build of the model. Renaming an unrelated file can leave invalid weights or geometry.
- **Missing animation library** — Supply the mod containing the referenced `models/…` path, enable **Shared animations**, and run again. Local clips still work independently.
- **Pink or blank materials** — Check **View details** for missing VMTs and VTFs. Confirm the content root and the 64-bit VTFLib path in **Tools**. Use Material Preview to inspect the shader nodes.
- **No flexes** — Check for a QC `flexfile` directive, VTA data or DMX shape data. A head bone alone does not provide morph targets. The app never creates expressions that were absent from the source.
- **Source Tools reports a 128-bone limit** — Check the verified Blender bone count in the report. Source Tools can emit this notice while importing larger rigs.
- **Import stops** — Open the full log. Try a short output path, particularly for nested Crowbar files. Canceled or failed output folders may hold partial data and are never reused automatically.

## Scope

The automated decompiler targets Source 1 studio models v44–49. Other versions can be decompiled separately and imported through a supported QC. The converter reads common Crowbar QC directives, model DMX and skeletal animation exports. Full SFM session DMX files, Source 2 models, arbitrary QC macros and game-specific control rigs are outside its scope.

The app preserves available mesh weights, raw morphs and animation clips. A Crowbar sequence with an empty base SMD and fixed-time `blendlayer` instructions is baked into a Blender action using the layer timing, joint weights and fades. The individual layers stay available. Source IK rules, dynamic pose parameters, flex controller expressions, jiggle physics and other game-specific sequence logic can require authoring in Blender. Poses from a different character skeleton may still need manual adjustments, especially around clothing and hands. The Principled setup approximates Source shaders. Color and normal maps, alpha testing and common mask inputs are supported. Animated VTFs use the first frame. Keep the source files for any game-specific behavior you want to reconstruct.

The converter works on local files and makes no network requests of its own. It does pass models to native third-party tools, so choose models, archives and tools you trust. The desktop app remembers tool and folder paths in `%LOCALAPPDATA%\SourceBridge\preferences.json`.

## Command line

Run these from the folder that contains `Source Bridge.exe`, using Python 3.10+ or Blender's bundled Python.

```powershell
python .\SourceBridge\bridge.py "hero.mdl" --shared-animations
python .\SourceBridge\bridge.py "hero.qc" --bones OCTAHEDRAL --keep-extras
python .\SourceBridge\bridge.py "body.smd" --part "hair.smd" --part "coat.dmx" --animation "walk.smd"
python .\SourceBridge\bridge.py "first.mdl" --part "second.mdl" --separate-rigs
python .\SourceBridge\bridge.py "pack.zip" --model "models/body.mdl" --model "models/hair.mdl"
python .\SourceBridge\bridge.py "model_pack_dir.vpk" --list
python .\SourceBridge\bridge.py "model_pack_dir.vpk" --model "models/hero/hero.mdl" --content "D:\MyMod"
python .\SourceBridge\bridge.py "rig.blend" --animation "walk.smd" --animation "idle.dmx"
python .\SourceBridge\bridge.py --help
```

Use `--output` to change the parent directory. Repeat `--package` to mount additional VPKs for shared materials or animation libraries. Use `--part "other.zip::models/hat.mdl"` for another archive. For workflows that require the original Source bone axes, pass `--source-axes`. The usual alignment changes the Blender edit-bone orientation and rebases imported animation keys to match it. Use Source Bridge to append clips to an aligned scene. The CLI exits with a nonzero code on failure.
