# LEGO Star Wars: The Skywalker Saga — PC

Format documentation for the NTT engine files of the Steam PC release, contributed from the
[ReOMP](https://github.com/Mirimxn/ReOMP) modding project. No Workshop importer or exporter exists for this
game yet; these notes are research input for one.

- [File formats](FORMATS.md): DAT archives, the resource header, AN4 (ANI-E) skeletal animation, GHG/GSC
  models (meshes, skin weights, skeleton), `.prefab_baked`/`.scene_baked`, `.texture`, `.nxg_textures`, and
  the roles of `.clip` and `.pod_baked`.

## Evidence

Observed on the Windows Steam build whose `LEGOSTARWARSSKYWALKERSAGA_DX11.exe` is 100,657,664 bytes
(November–December 2026). Each section of [FORMATS.md](FORMATS.md) states what was checked. In short:

| Area | Level reached |
| --- | --- |
| DAT index, name hashes, OODL chunks | Original-file decoding: all eight `GAME*.DAT` indexes listed (242,230 named files); unpacked files byte-identical between two independent readers (JavaScript and C#). |
| AN4 ANI-E reading | Original-file decoding and inspected renders: R2-D2 (16 bones) and shared minifig clips (65 bones) posed on their skeletons; decoded translations equal the bind offsets. |
| AN4 ANI-E writing | Decoded round trip only (re-encoded blocks decode within 0.0009 units and 0.44 degrees). In-game playback of a written file not yet confirmed. |
| GHG meshes, skin weights, skeleton | Original-file decoding and inspected skinned renders of the minifig body under decoded animations. |
| `.prefab_baked` edits | In-game tests of the specific edits listed (material slots, tints, model and texture swaps, load list). |

Unverified items are marked as such in [FORMATS.md](FORMATS.md). Not covered: shaders (`.pc_shaders`),
cutscenes, levels, audio, face animation playback and native facial export. The game's
[shader and facial completion items](../../docs/VISUAL_AND_FACE_COVERAGE.md) are all open.

## Shader and facial completion

This edition must separately pass **1:1 shader matching, face reconstruction, facial animation and native
facial/material export**. None of these has been attempted; see the
[per-game checklist](../../docs/VISUAL_AND_FACE_COVERAGE.md).

## Credits

Research by Mirimxn and the ReOMP project, written up with AI assistance (Claude). The ANI-E animation work
builds on this repository's ANI-D notes and sampler ([AN4 for LMSH1](../../formats/an4/lmsh1/README.md),
`formats/cu3`); field names come from the game executable's own serializer. The archive reader follows
DATExtract ([DATManager](https://github.com/ArchLeaders/DATManager)); the GSC mesh layout was first read from
connorh315's MIT-licensed [Hologram](https://github.com/connorh315/Hologram). Reference implementations
(MIT, ReOMP): `tools/minifig-viewer/gamedat.js`, `model.js`, `prefab.js`, `tools/anim-research/` and the
Blender add-on `tools/blender-anim/io_lswtss_anim.py`.
