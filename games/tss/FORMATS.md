# The Skywalker Saga (PC) file formats

Windows Steam build, `LEGOSTARWARSSKYWALKERSAGA_DX11.exe` 100,657,664 bytes, observed November–December 2026.
Each section says how it was checked. "Decoded" means original files were parsed to consistent results;
"rendered" means decoded data was drawn and inspected; "in game" means a file written from these notes was
loaded by the game with the stated result. Open questions are listed as such.

Contents: [DAT archives](#dat-archives) · [Resource header](#resource-header) · [AN4 animation](#an4-animation-ani-e)
· [Clips and animation sets](#clip-and-pod_baked) · [GHG and GSC models](#ghg-and-gsc-models)
· [Prefabs and scenes](#prefab_baked-and-scene_baked) · [Textures](#texture-and-nxg_textures)
· [Executable reference](#executable-reference)

## DAT archives

Checked: decoded. All eight `GAME*.DAT` indexes list 242,230 named files. Files unpacked by a JavaScript reader and
an independent C# reader (both following DATExtract) are byte-identical.

The game folder holds `GAME.DAT` and `GAME0.DAT`–`GAME6.DAT` (up to 4.3 GB each), plus `CP_*.DAT` (content packs)
and `LP_*.DAT` (languages), which were not examined.

**Locating the index.** At offset 0, little-endian: `u32 index offset`, `u32 index size`. If bit 31 of the offset is
set, the offset is `(value ^ 0xFFFFFFFF) * 256 + 256`. For archives larger than 4 GiB whose computed offset is below
4 GiB, add 4 GiB.

**Index** (big-endian):

| Offset | Content |
| --- | --- |
| 0 | u32 (not needed for reading) |
| 4 | `.CC40TAD` |
| 12 | i32 archive kind: **-13** |
| 16 | u32 version: 2 |
| 20 | u32 file count |
| 24 | u32 name-entry count |
| 28 | u32 name-block size |
| 32 | name block: NUL-terminated names; a name at `32 + name offset` |

Name entries start at `32 + 4 + name-block size`, 12 bytes each: `u32 name offset` (`0xFFFFFFFF` = unused),
`u16 parent folder entry`, 4 bytes, `u16 file id`. An entry with file id 0 is a folder; its full path is the parent's
path + `\` + name. Any other entry is a file. For the last entry, use the running file count as the id.

After the name entries: 4 bytes, `u32 file count`, then one 16-byte record per file: `u32 hi, u32 lo, u32 packed size,
u32 unpacked size`. For kind -13: offset = `(hi & 0xFFFFFF) << 32 | lo`, and `hi >> 24` is a packing flag (seen 0, 6
and 10). Then one 8-byte hash per file record, in the same order: **FNV-1a 64** of the path without its leading `\`,
with ASCII letters upper-cased (`\` separators kept). A file's record is the one whose hash matches its path. More
index data follows the hashes; it is not needed to extract files.

**Entry data** is a sequence of chunks: `4CC, i32 packed size, i32 unpacked size` (little-endian), then the data.
Equal sizes mean stored. `OODL` is Oodle (the game ships `oo2core_8_win64.dll`; `OodleLZ_Decompress` unpacks each
chunk). `DFLT` is raw deflate with block types 0 and 2 swapped (0 = dynamic Huffman, 2 = stored). Every chunk seen in
character and animation files was `OODL`.

## Resource header

Checked: decoded on AN4, GHG, GSC, `.prefab_baked`, `.scene_baked`, `.texture` and `.nxg_textures`; in game for
prefabs, models and textures (see their sections).

Most baked resources start with the same big-endian chunk:

- `u32 header size` (the header is `size + 4` bytes), `.CC4HSERHSER`, `u32 version` (0x0E seen).
- Self path: `u16 length` (including the NUL), the path, then the 16-byte **resource ID**. The length must be exact:
  a model whose header held a shorter path padded with zeros was requested by the game tens of thousands of times
  and never appeared (in game). Rebuild the header with the new length and size instead.
- Load list: `u32 1, u32 2, u32 file count, u32 node count, u32 name-block size`, the name block (names separated by
  `\0\0`), a name tree of 12-byte nodes (`u16 last child, u16 previous sibling, i32 name offset, u16 parent,
  u16 file number`; node 0 is the root, folders have file number 0), then `u32 0, u32 0, u32 record count` and
  64-byte records: `u32 kind` (1 `gsc`, 2 `ghg`, 36 texture, 44 animation, 47 behaviour tree, 53 audio event,
  62 `prefab_baked`, …), `u32 tree node`, `u32 0`, `u32 platform flags` (`0x4FFFFFFF` the `_dx11` model,
  `0x8FFFFFFF` the `_nxg` model, otherwise `0xFFFFFFFF`), `u32 0, u32 0, u32 -1`, the file's 16-byte ID at record
  offset 28, `u32 link type` (1 or 2), 16 zero bytes.
- Build information, then (in prefabs and scenes) the **source path**: `u16 length` (including the NUL, written
  big-endian), the path with no leading slash (`chars/minifig/<folder>/<name>.prefab`), then a 16-byte ID. For a
  prefab, this ID is what the character roster links to.

The game only loads a resource that some loaded file's load list names (in game: a prefab entity whose model was not
on the list spawned nothing).

## AN4 animation (ANI-E)

Checked: decoded (R2-D2 and 13 shared minifig files, both byte orders) and rendered on the matching skeletons. A
writer's re-encoded blocks decode to the originals within 0.0009 units and 0.44 degrees; whether the game plays a
written file is not yet confirmed.

This layout extends the ANI-D layout documented for older games in
[AN4 for LMSH1](../../formats/an4/lmsh1/README.md) and the shared `formats/cu3` reader. Field names below come from
the game's own serializer (see [Executable reference](#executable-reference)).

### File structure

After the [resource header](#resource-header), the body's byte order varies per file: little-endian when its first
byte is 0x14–0x16 and its second byte 0, otherwise big-endian. Most files are big-endian; R2-D2's `walk` and
`hover` are little-endian.

Two body layouts occur:

- **Single block** (R2-D2's `basic_r2d2`): a fixed preamble with a 4×4 identity matrix at body offset 0x90 and
  `u32 0xD4` = offset of the animation block (0xE0).
- **Actor tree** (shared minifig clips): the same tree as older AN4 files (`u32 strings offset, u32 children
  offset` at body offset 16, 0x48-byte nodes, 80-byte records holding a 4×4 matrix, a label index and, at record
  offset 68, the offset of that actor's animation block). Minifig clips have a 65-bone body actor and a 64-bone
  `Face` actor. `jumpandland` has two body actors (jump, then land). Some files carry extra blocks with fewer
  bones (43, 52, 19, 1) that no record points to. Spare offset 6 of the body block (below) points near them,
  so they are probably lower-detail versions. `idle` has none.

Find a file's blocks by the tag (`ANIE` big-endian, `EINA` little-endian) and keep the ones some record points to.
Simply taking the first tag can pick an unreferenced block.

### Block header (`NuAnimHeader`, tag `ANIA`…`ANIE`)

Offsets from the tag, in the body's byte order:

| Offset | Type | Game name | Notes |
| --- | --- | --- | --- |
| 0 | 4CC | `m_AnimHeaderVersion` | `ANIE` |
| 4 | u16 | `m_NumNodes` | equals the skeleton's bone count (R2-D2 16, minifig 65, face 64) |
| 6 | u16 | (keys) | stored key count; the serializer reads this field as `m_NumFrames` |
| 8 | u16 | `m_CurveGroupSize` | bytes per key group (stride) |
| 10 | u16 | `m_OriginalNumFramesOLD` | 0 |
| 12 | u16 | `m_NumCurves` | curves per node: 6 (move, rotate) or 9 (with scale) |
| 14 | u16 | `m_FirstFrameOLD` | 0 or 0xFFFF |
| 16 | u8 ×4 | `m_EndFrames`, `m_NumShortIntegers`, `m_FixedUp`, `m_MiscFlags` | flags 0xE4 or 0xE6 seen |
| 20 | u8, u8 | | 1, 0 |
| 22 | u16 | frames | frame count |
| 28 | f32 ×2 | `m_ConstantBase`, `m_ConstantScale` | for embedded constants |
| 36 | u32 ×9 | section offsets | from the tag; see below |
| 72 | f32 ×2 | `m_CompressionRatio`, `m_fFirstFrame` | key position = `(frame - first) * ratio` |

Long clips store fewer keys than frames: `ratio = (keys - 1) / (frames - 1)` (`idle`: 134 keys, 181 frames,
ratio 0.7389). R2-D2's `walk` has `first = -1`.

Section offsets: [0] (scale, minimum) f32 pairs, one per keyed curve; [1] constant list; [2] u16 curve type per
node × curve; [3] key groups; [4] one flag byte per node; [5]–[8] 0, except [6] in files with lower-detail copies.
The sections appear in the order [1], [2], [0], [3], [4], starting at block offset 0x50.

### Curves and types

Curves per node: `tx ty tz`, then Euler `rx ry rz` in radians, then (9-curve blocks) `sx sy sz`. Node flag bit 2
enables the translation curves, bit 1 the rotation curves, bit 8 the scale curves. A disabled group keeps the
bind pose.

With `m_MiscFlags & 0x20`, a type word's low 15 bits are the type and bit 15 marks a stepped curve:

| Type | Meaning | Bytes per key group |
| --- | --- | --- |
| 14 | value 0 | 0 |
| 15 | value 1 | 0 |
| ≥ 16 | constant `type * m_ConstantScale + m_ConstantBase` | 0 |
| 6 | keyed: u32, low byte value + four 6-bit blends | 4 |
| 7 | keyed: four u16, value + 12-bit blends (top nibbles hold the fourth blend) | 8 |
| 2, 8–11 | `packedQuat4` (16), `KeyShort` (4), `Key064` (8), `Key32Bit` (16), per the serializer | — |

Only types 6, 14, 15 and constants occur in the R2-D2 and minifig files examined. The constant list (section [1])
holds the constant types minus 16, in order of first appearance; with flag 0x20 the constants are read from the type
words themselves.

**Sampling a keyed curve** (type 6) at key `k`: group `g = k / 4`, `q = k % 4`. With `w0` the group's word and
`w1` the next group's word: `v0 = w0 & 0xFF`, `v1 = w1 & 0xFF`, `blend = ((w0 >> (8 + 6q)) & 63) / 63`,
`value = (v0 + (v1 - v0) * blend) * scale + minimum`. There are `(keys + 7) / 4` groups, so the last real key still
has a following group. Between keys, interpolate the blend.

**Rotation order and space.** The rotation is `Rz · Ry · Rx` for column vectors (X applied first). The game uses
row vectors (`v' = v · M`) and is left-handed with y up, so a conversion to Blender mirrors z (for example, map
game `(x, y, z)` to Blender `(x, z, y)` on both sides of each matrix). Checked by matching still bones to the bind
pose (the transposed `xyz` order matched 21–26 of 22–30 such bones per clip; the untransposed form matched 9–14)
and by rendering walk, run, taunt and a combo clip.

**Writing** (decoded round trip only): append a new block to the end of a copy of the original body, aligned to 16,
point the actor's record at it and update the body size (`u32` at body offset 4). The resource header stores no body
size. Type 6 anchors must bracket all four keys of their group; choosing anchors by dynamic programming over a few
candidates per group keeps errors under one 8-bit step (about 0.5 degrees on typical clips). Writing a block without
lower-detail copies (spare offset 6 = 0) matches files such as `idle` that have none.

## Clip and pod_baked

Checked: file listing only; formats not decoded.

- About 21,000 `.clip` files sit next to about 15,600 `*_dx11.an4` files: `idle.clip` with `idle_dx11.an4`.
  Some clips reuse another clip's AN4 (`air_clapping.clip` has no AN4 of its own). Clips are small (1.4–12 KB) and
  presumably hold playback settings and events.
- A character's animation set is `<name>_animation.pod_baked`, referenced by the handle `_animation.pod_baked` in the
  prefab's root `AnimBlendTreeComponent`. Swapping that handle to another character's set changes the animations
  used (in game).
- Shared minifig movement is in `chars/sharedanims/sharedanims_minifig/` (2,113 AN4 files), for example
  `basic_male_minifig/`.

## GHG and GSC models

Checked: decoded (minifig body and X-ray skeleton models, astromech, hats, ships) and rendered with skin weights
under decoded animations. Mesh edits were tested in game by the ReOMP tools.

**Chunks.** After the resource header: `02UN`/`OFNI`/`LBTN`, `HSEM` (meshes), `LTMU` (materials; each record ends
with its vertex layout), `SUPC`, `PSID` (draw groups and specials, including `[All Specials]`), `BNAT`, `3ALA`,
`BCSB`, `BCCO`, `5LVI` (LOD count), `LOGH` (skeleton), `ATEM`. The only size field is the chunk size after the
header. Ship GHGs crashed the game unless the file kept its original size (in game).

**Meshes** (`HSEM`, version 0xC9, big-endian structure, little-endian vertex data): `u32 part count`, then per part
`u32 1`, `SMNR` 0xC9, `u32 list count` and the vertex lists. A list is `u32 0x502, u32 vertex count`, `DXTV` 0xA9,
`u32 field count`, 3-byte fields `(usage, type, offset)`, 6 zero bytes, the data, `u32 0`. A list or index buffer
can instead be a reference `0xC000xxxx` to an earlier object (followed by 8 or 4 bytes). Then `u32 0`, the index
list (`u32 2, u32 count, u32 2`, u16 data, triangle list) or a reference, then the part info: `u32 index offset,
u32 index count, u32 vertex offset, u16 0, u32 vertex count`; at info + 22 an `i32` byte count (a list of that
many bytes follows), another `i32` (non-zero not seen in supported files), then 44 bytes ending in a bounding box.

| Usage | Field | Type seen |
| --- | --- | --- |
| 0 | position | 6 (four halves) or 3 (three floats) |
| 1 | normal | 8 (four bytes, `(n + 1) * 128`) |
| 3 | colour | 7 or 8 (B, G, R, A) |
| 5 | UV | 6 (four halves: UV0 then UV1) |
| 9 | bone indices | 7 (four bytes) |
| 10 | bone weights | 8 (four bytes / 255) |

Type sizes: 2 → 8, 3 → 12, 4 → 16, 5 → 4, 6 → 8, 7 → 4, 8 → 4 bytes. A list's stride is the last field's offset plus
its size. For UV1, the diffuse print layer, and UV0, used for normal and BRDF maps, see the ReOMP GSC editor notes.

Detail levels repeat a piece with the same bounds; keeping the copy with the most indices per bounding box gives the
full model. In skinned models, the unskinned parts are posed copies and break-apart pieces (laid out below the
ground in the astromech). Droid bodies are rigid parts without bone fields.

**Skin weights.** Bone indices in the most detailed parts address the `LOGH` skeleton directly (minifig body: head
on `Head`/`NeckDriven`, arms, legs and hips on their bones; deformation under decoded animations is clean). A few
low-detail parts point at bones far from the part (in the X-ray skeleton model, parts 27 and up; in the minifig
body, part 66, an arm peg on the right side weighted to left-hand fingers), presumably through a per-part palette
not yet found. The byte list at part info + 26 was empty in the parts examined.

**Skeleton** (`LOGH`): `u32 bone count` at tag + 12; per bone `u16 name length` (including the NUL), the name, 64 +
12 bytes, `u8 parent` (0xFF = none), 1 byte. Then 4 bytes, `u32 bone count` again, and one big-endian 4×4 local
matrix (row vectors) per bone; world = local · parent world. The minifig skeleton has 65 bones (`Character`, `Hips`,
…), the astromech 16 (`Character`, `Body`, `LegR`, `FootR`, `LegPegR`, `LegR_Extend`, `LegL`, …, `Head`,
`AttachedCharacter`). The character's left is +x.

**Names and companions.** A model names its `<stem>.shaders` and `<stem>_dx11.nxg_textures` companions. The
companions carry their own self paths, and the game looks for them in the folder the model's header names, whatever
folder the model is served from (in game). A GSC stores its model name twice (in `NTBL` after `default_string`, and
near the end as `$` + name); a prefab's Special Name must match it (in game).

## prefab_baked and scene_baked

Checked: decoded (94% of objects in a character prefab decode to their exact size; the rest are named below) and in
game for the edits listed.

**Body** (little-endian): `StreamInfo`, 8 bytes, `ResourceTimeStampGUID`, `GraphType`,
`BakeContributingResources`, `u32 object count, u32 link count`, `TypeList`, `ClassList`, `u32 1`, `OLST` (the
objects), then the link table. Records are `u32 size (including itself), u32 name length, name\0, payload`.

- `TypeList`: 26 basic types (`Char` 1, `Short` 2, `Int` 4, `Int64` 8, `Float` 4, `String` −1, `Colour3` 12,
  `NuHSpecial` 16, `Vec3` 12, `Vec4` 16, `Mtx` 64, `Ptr` 8, `ClassObject` 56, `ClassObjectRef` 56, `Half` 2, `Data` −1,
  …, `NuTransform` 48, `NuGuid` 16, 23 = resource reference, `NuQuat`, `Colour32`).
- `ClassList`: per file, only the classes it uses, numbered in its own order (a clone trooper prefab has 944, Darth
  Maul's hooded variant 999). Class: name, `Version` (float), `Types`: `u8 0, u32 count`, then per field
  `u32 type, name, i32 offset, i32, u32 flags, i32, i32 c`. Flags `0xC…` with offset 0: base class (its fields
  first). `c == 0`: list. Flags `0x9…`: link (stored in the link table). Type ≥ 26 or a class-typed field: embedded
  instance; resource handles store `u32 type, u8 has id, [16-byte id], u32 length, path\0`.
- Objects: `MOBJ` records preceded by `u8 1, u32 class index`; nested by byte range. `apiComponent`: `Enabled` (u8),
  `Guid` (16), `ManagedByAsset`, `Locked`. `apiEntity` adds `Name`, `Mobility`, `Platform`, `NameSearch` and
  `Components` (u32 count, then objects). The root entity `RootNode` lists the top-level entities (attachments,
  locators, ragdoll) among its components.
- Link table: u32 slots, each the pre-order number of an `MOBJ` (root = 0) or −1, filled in object order by link
  fields.
- Still undecoded: `BuildItTimeline*`, `RunBTAction`, `EntitySelectorViaScorer`, `InventoryItemLocator`,
  `ChooseItContext2`, `GameFlagComponent`, `ProjectileComponent`, `MiniCut`, `ActionMapComponent`, `RangedAttack`,
  `AnimBlendTreeComponent` (partly), `PlaceResourceSequence`.

**Character attachments.** Entities such as `HAT_*`, `FaceTex_*`, `AdditionalModel_*` and `SkinnedSkirt_*` hold a
transform, an `AttachToLocatorComponent` (the locator is a joint name string such as `Hat_Locator`; the transform
links are runtime-only) and an `nttRenderTTExportObject` (model handle, Special Name, material overrides).

**Edits confirmed in game:**

- Model swap: point the render object's model handle at the new model with that model's own header ID, and add a
  load-list record with the same ID.
- `Material State Overrides`: items keyed by `u16 ID` (the model's material index) with `colour_tint_enabled_0` and
  `colour_tint_0` (stored floats; shown as stored, without colour-space conversion). Texture slots
  (`diffuse_0..3`, `normal_0..3`, `specular_0..3`, `detail_0..3`, `mask_3`) are resource handles; an empty slot is a
  5-byte handle. Texture overrides reach only the parts named by the render object's Special Name (use
  `[All Specials]`); tints apply regardless.
- Body textures go through an override per body part. Left-side parts are +x.
- A new character copy needs a new self path and ID, and a source path naming its own prefab, followed by a new
  ID. Some game prefabs were built from another character's: the clone trooper's header names
  `chars/minifig/captaintypho/captaintypho.prefab`, so renaming only the base name misses it.
- Preview scenes (`*_cheapminifig.scene_baked`) use the same layout. A disabled entity there left the preview
  loading forever; hiding it (alpha 0, moved down) works.

## .texture and .nxg_textures

Checked: decoded and in game (textures replaced and added by ReOMP tools).

- `.texture`: the resource header, then `.CC4HSERRTXT`: `u32 0x13, width, height, depth, mip count, ?, format`
  (31 = BC7), an inner 16-byte ID at RTXT + 46, then all mip data. A BC7 DDS (DX10 header, DXGI format 98) converts
  by copying its pixel data. A copy needs both a new self ID and a new inner ID.
- `.nxg_textures`: the resource header, a `TSXT` chunk listing textures (16-byte id and `.nut` name, followed by a
  u32 and a kind byte: 04 and 03 in character templates, 0B for real albedo, decal and normal maps), then the
  textures as plain DDS files (DXT1/DXT5) back to back, each sized by its own header. A model's materials name each
  texture by both its id and its `.nut` name.

## Executable reference

In the build above (image base 0x140000000):

| Address | What |
| --- | --- |
| 0x1402375D0 | `NuAnimHeader` header serializer (field names `m_AnimHeaderVersion` … `m_fFirstFrame`) |
| 0x140237782 | key and curve-array serializer: version checks `ANIA`, `ANID`, `ANIE`; key types `Key064`, `KeyShort`, `Key1648`, `Key32Bit`, `packedQuat4`; current-version key data is `m_CurveGroupSize × m_KeysNeeded` bytes |
| 0x140238198 | jump table of key types 2–11 (bytes per key group: 2 → 16, 6 → 4, 7 → 8, 8 → 4, 9 → 8, 10 → 4, 11 → 16, others 0) |

The runtime sampler has not been located. The decoding above was confirmed by rendering instead.
