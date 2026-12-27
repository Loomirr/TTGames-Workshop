# Observed LEGO Star Wars III: The Clone Wars (Nintendo 3DS) layouts

Measured on the USA release (CTR-P-ALGE). Other regions are untested. This is a
separate profile: the [Marvel BTGA/FUSE notes](../../btga/3ds/FORMAT.md)
describe different packed fields and texture headers.

## Archive

The observed RomFS root contains the FIB and a cutscene directory, no CSV index.
The optional CCI reader checks the product code, IVFC and first file entry of
this readable layout. It assumes a 4 KiB level offset. Use the loose FIB route
for other container layouts. The remaining RomFS files are 31
`cutscenes/*.moflex`. ExeFS supplies `icon` (SMDH), `banner` (CBMD) and `logo`
(LZ11 darc). The program is decompressed in memory only, for path strings that
name FIB records; it is not written out.

All integer fields are little-endian unless specified. The 20-byte FIB header
contains `FUSE1.00`, u32 count, zero u32 (meaning unknown), u32 index offset.
The index extends to EOF: 11,304 × 12 bytes at `0x112921e2` in a 288,043,970
byte archive. Each row is a u32 path CRC, u32 archive-relative offset and u32
decoded length with storage in bits 30–31. Keys ascend unsigned, but payload
order differs. No duplicate keys, shared offsets, empty entries, gaps or padding
observed. Use the next physical offset as an upper bound. First entry: offset
`0x0bc2e641`, packed `0x40000138`; 54 command bytes plus four header bytes
produce 312 decoded bytes, an 8×8 texture.

518 records are raw (0); 10,786 are chunked (1). Each chunk has its own u32 with
high two bits for storage and low 30 for **stored** length excluding the word.
All 18,928 observed chunks use 1. Raw chunk handling is synthetic only. Each
produces 32 KiB except the last, and resets history. Stored data may grow to
33,057 bytes in this sample. Command byte `c` and following bytes `a,b,d` in
stream order, with shifts and masks as in Python:

| c | Literal bytes | History count | Distance minus one |
| --- | --- | --- | --- |
| 00–7f | `(c>>2)&3` | `(c>>4)+3` | `((c&3)<<8)+a` |
| 80–bf | `a>>6` | `(c&63)+4` | `((a&63)<<8)+b` |
| c0–df | `(c>>3)&3` | `((c&6)<<7)+d+5` | `((c&1)<<16)+(a<<8)+b` |
| e0–fb | `4*(c-223)` | 0 | — |
| fc–ff | `c&3` then stop | 0 | — |

Literals precede overlapping history copies. Validate termination, bounds,
decoded sizes and total stored consumption. With distances below 32 KiB, the
long command's highest distance bit is not independently exercised.

Keys are standard CRC32 of lowercase ASCII forward-slash paths complemented with
`0xffffffff`. Actual roots include `pspdata/`, `3dsdata/` and no prefix. Resolve
candidates from internal strings, naming patterns and matching type. These are
CRC matches, not guaranteed original spelling. For example,
`pspdata/levels/char_anakin.blvl` points to the `char_minifig_caped` model and
`char_head_anakin`; `3dsdata/models/textures/head_anakin.btga` replaces the face
template. For equal-length suffixes, XOR of the two suffix CRCs also relates the
complete keys. This permits pairing unnamed `.bfnmdl` and `.bfnskl` records
after type, uniqueness and palette checks.

## Objects

A block starts with u32 section count, u32 payload length, then that many u32
lengths summing to the payload length. Sections are concatenated; strings end at
NUL and bytes after it can be nonzero. Many values resemble runtime pointers;
the reader follows section order rather than dereferencing them.

- **BLVL:** first block has a 60-byte header, level filename, then 20-byte
  properties. u32 field ID is ordinary CRC32 of the lowercase property name for
  confirmed fields such as `FaceTexture`. Type u16 at +6 equal to 1 consumes the
  next string section. Three character definitions put the model in the
  following block. The parser uses IDs for model, head, upper, lower, face, cape
  and attachments, not string similarity.
- **BFNSKL:** header length 16 with bone count at +1, order and ancestry
  sections, then 152 bytes per bone and individual name sections. Parent i32 at
  +4 (-1 root), global and local 4×4 float matrices at +8 and +72. Transpose for
  column vectors. The final 16 bytes are a joint orientation quaternion (x, y,
  z, w), needed by animation. Across primary character rigs, `parent_global @
  local` agrees with global within 0.000002 per element. Store both frames as
  bone properties. Blender uses the global rest matrix, implicitly applying its
  inverse during deformation. Native units, +Y up; rotate the root +90° on X.
- **Handedness:** the game's space is left-handed. Characters face +Z with +Y
  up, yet their left joints are at -X. Blender is right-handed, so the importer
  negates X for positions, normals, joints and animation, and reverses triangle
  winding. UVs and pictures are unchanged. Checked against Captain Rex's
  rangefinder in the game's portrait, lettering on `prop_hub_arcade_cabinets`,
  and an in-game picture of Mace Windu.
- **BFNMDL:** header length 28 with u16 node, mesh and room counts at +2, +4,
  +6. Node stride 24; signed mesh ID +16, signed parent +18, optional joint
  string when +20 is nonzero. The two labeled eye nodes use node-local
  coordinates and the corresponding 64-byte matrix in the last section. For mesh
  nodes, a finite matrix with homogeneous component 1 transforms rigid vertices
  and directions into model space, whether or not a joint label is present.
  Zero-homogeneous entries and non-mesh hierarchy entries are not applied.
  Skinned vertices remain in their native palette space. Mesh descriptors have
  stride 36; byte +2 counts draws. Skip the optional spatial tree after checking
  its framing. Each mesh has a bounds block, then one 80-byte shader block and a
  resource block per draw, then the geometry blocks in draw order. Resource
  sections from index 2 give texture names. Room-only catalogs contain
  references, not drawable models. One file has both draws and rooms.
- **Draws:** 72-byte header with vertex count, index count and stride at +2, +4,
  +26 (u16), optional 272-byte palettes, then separate u16 triangle indices
  padded to four bytes and interleaved vertex data. Keep winding and vertex
  order. Float3 position first. Base strides 16/24 have color with zero/one
  float2 UV; 40/44/48/56 have zero/one/one/two UVs then normal and tangent
  float3, with four color bytes except for 44. Skin adds four byte weights and
  four local indices. Palette +4/+8/+12 give count/start/length, +16 maps slots
  to bones. Normalize nonzero weights. Disjoint accessory rigs use their own
  indices offset into the assembled armature. Wing roots attach to the chest; an
  identical full bind hierarchy is reused.
- **BTGA:** three u32s `1,32,32`; u16 dimensions +12/+14, u32 PICA format +20,
  mip count +24, repeated payload length +48/+52. Data at +56. Format 0 is ABGR
  bytes, 8 alpha, 12 ETC1, 13 ETC1A4. Check every tiled mip. Morton order inside
  8×8 tiles, four 4×4 ETC blocks per tile, little-endian alpha before color. Use
  bottom-up pixels and `(u, 1-v)` with repeat.
- **BFNMDL tree:** 486 models carry the skipped spatial tree. Its 120,149 leaves
  of 56 bytes are a normal, three points and flags: collision triangles without
  UVs or materials. They are not imported.
- **BXAML:** UI layout trees with `LayoutRoot` and `images\*.png` references.
  Their pictures use the BTGA layout with a `.bpng` extension in
  `sprites/blend/{frontend,hud_trial,missionselect}/images/`. Some references
  have no matching record in this release.
- **CAM:** plain-text `CameraFollow` settings per level room.

## Character skeletons

A character definition names its body model, and that model's skeleton decides
the bones. All 175 skeletons were compared by bone name and parent. The stored
parent and the separate ancestry section agree for all 1,773 bones.

Humanoid characters use three main layouts:

| Layout | Shoulders under | Used by |
| --- | --- | --- |
| Minifigure, 28 bones | `chest` | 124 of the 161 definitions, in four body models |
| Battle droid, 14 bones | `body` | Battle droids, jetpack droid, A-4D |
| Super battle droid, 13 bones | `shoulders`, under `chest` | Super battle droid |

Variants of these layouts:

- **Small minifigure**, 27 bones: a shorter body for 10 definitions, such as
  Jawas and Ewoks. It has a `hat` bone and no `leftFtBall` or `rightFtBall`. Two
  unnamed skeletons also lack those foot bones, at full size.
- **Clone gunner, viceroy hologram and Malevolence cockpit props:** the
  minifigure layout with `leftHand` named `leftHand1`.
- **Commando droid**, 13 bones: the battle droid layout without `Weapon_JA_1`.
- **IG-86**, 16 bones: the battle droid layout with `neck` under an added
  `Spine`, hand bones and no `Weapon_JA_1`. The right hand bone is also named
  `rightElbow`, so identify bones by index. Blender shows it as
  `rightElbow.001`.
- **Baseball super battle droid**, 14 bones: adds `rightWeapon`.

Other characters, such as Grievous, the MagnaGuard, droideka, astromechs and
creatures, have their own layouts. The tactical droid uses the MagnaGuard's.

On battle droid layouts the shoulders belong to `body`, not `neck`. The parent
index, ancestry section and bind matrices agree. Tracks are relative to these
parents, so keep them; changing a parent alone would move the arms twice.

## Animation (BFNANM)

One block. All 2,259 files decode with every track's length matching its header
exactly. The layout was read from the game's own unpacking routine.

- **Header, 28 bytes:** byte +1 object tracks, +2 UV tracks, +3 blend tracks;
  u16 +4 frame count (low 14 bits); +8 nonzero when joints follow. The top 2
  bits are the [frame rate](#frame-rate).
- **Joints:** a 20-byte section starts with a u32: bits 0-12 joint count, 13-14
  frame rate, 15-27 sample count, 28 an extra root motion track stored last, 29
  one extra sample on that track (or on joint 0) giving the start of the next
  loop. A table of 4 bytes per track follows, then the tracks in skeleton order.
- **Packed track:** a little-endian bit stream, lowest bit first. An 8-bit head:
  bits 0-3 say which of rotation, scale, shear and translation are present, bits
  4-6 give `extra` precision bits, bit 7 adds two more bits to translation when
  `extra` is not zero. Then three bits per present group say which of X, Y, Z
  are stored. For each stored channel: a signed base (12 bits, 16 for
  translation, plus `extra`), a delta width (4 bits, 5 for translation, plus
  `extra`), then one unsigned delta per sample. The value is `(base + delta) *
  scale / 2**extra`, with scale 0.02 radians for rotation and 0.01 otherwise.
  Absent channels are 0, or 1 for scale. Tracks are padded to four bytes. A
  first byte `0xfa` means raw 4x4 matrices; no file uses it.
- **Pose:** a joint's local matrix is translation, inverse joint orientation,
  then rotation Rx Ry Rz with shear and scale. Model space is plain parent times
  child. Blender's joint positions matched this product; see below.
- **Object tracks:** 12 bytes each (name, track present, visibility present),
  then the node name, a packed track and one visibility byte per frame (1 is
  shown). These are absolute model-space node transforms.
- **UV tracks:** 16 bytes each with material slot, UV layer and accumulate flags
  at +4, then the node name and two floats per frame.
- **Blend tracks:** four weights and four indices per frame. Decoded only.
- **Damaged source data:** five files have a stray `char` object track padded
  with leftover memory, and one has pointers instead of node names. The readable
  tracks are kept and the skipped one is reported. A few more decode to
  impossible values, up to 10^73 where good ones stay below 300, such as two
  bricks in `10595_ef87cfcc`. Those tracks are skipped and reported too.

### Frame rate

The two rate bits index a table in the game's code: 0 is 15, 1 is 30 and 2 is 60
frames per second. The game reads the copy in the joint section when there is
one, otherwise the header's. Both copies agree in every file: 1,843 animations
use 15 and 416 use 30, including the ones that only move objects. None use 60.

The game counts 30 ticks per second and shows frame `ticks / 30 * rate * speed`.
`speed` is chosen by the game when it starts an animation, so scripted scenes
and some moves can differ from the stored rate. The addon uses a speed of 1.

In the running game, Obi-Wan's idle in the hub repeats every 1.2 seconds, which
is 18 frames at 15. The picture changes 36 times per loop, so the game blends
between stored frames. Whether it also blends UV tracks is not known; the addon
holds them.

When looping, the game's code adds one frame to files without the extra sample,
so every loop blends from its last frame into the next cycle. The addon does the
same. Files with root motion and no extra sample hold their last position.

## Fonts, text and tables

- **TNF:** u16 end code, u8 first code, u8 line height, then u16 width, height,
  X and Y per character in the font's texture.
- **LOC:** u32 offsets, then Windows-1252 strings by number.
- **BXLS:** compiled Excel sheets. A list of 28-byte records gives u16 columns,
  u16 rows and u32 row size. Each sheet then has one type byte per column, rows
  and strings. Types: 0 row number, 1 integer, 2 short, 3 byte, 6 text offset,
  10 one bit, packed from the lowest bit. Column titles are not stored. The six
  named books cover characters (with shop prices), levels, animations, sound
  effects, hints and melee attacks. One sheet has a four-byte section of unknown
  meaning, which is skipped.
- **customchar.bin:** 600 records of 180 bytes: character number, count and
  character numbers, then a part model name at +116. Three lists of 200.
- **BPRT:** the particle definitions, seven sections. Only identified.
- **NSC:** Nintendo DS screen layouts (`NCSC`), left over from the DS version.
- **TXT:** script function and trigger lists, and small leftovers.

## Audio, video and HOME Menu files

- **BWAV:** 40-byte section block with sample rate at +20 and bits (16) at +28,
  then a block whose single section is the samples from +64. All 1,005 have the
  same constant fields, one channel and little-endian signed PCM. Names come
  from the sound bank that lists `lego_sfx/` paths. Loop points are not
  identified. Music is ordinary RIFF WAVE.
- **MOFLEX:** descriptor 3 gives frame rate, 400x240 and stereo layout 0: frames
  alternate left eye then right eye. All 31 use it. Playing every frame would
  flicker between eyes, so each output runs at half the stored rate. The video
  is MobiClip and the audio IMA ADPCM; one file has no sound.
- **Banner:** LZ11 CGFX at +0x88 and a CWAV at the offset in +0x84. Its three
  textures are converted; its 3D model is not. The jingle is stereo DSP ADPCM.
- **Shine:** character skins go on bodies whose material is solid and paired
  with `fx_psp_specular`, so their alpha is read as shine, not transparency.
  This is inferred from the model files, not confirmed in the running game.
  Converted skins, and other textures only used that way, become a solid picture
  and a `_shine` one.
- **Orientation:** BTGA rows are stored bottom first, so converted pictures are
  flipped. SMDH, CLIM and CGFX pictures are stored top first.

## Names and animation matches

`names.txt` lists 9,187 known paths. Each is used only when its CRC and file
type match a record. The other 2,117 records keep their row and key as a name.

`matches.txt` links animations to models or skeletons for the tested archive,
using limb lengths, node names, shared skeletons and folder siblings. These
links are inferred. With the folder of a known animation hidden, the first
suggestion was that folder's model in 94% of cases with a suggestion.

An object track may put the model's name before the node's, or name the whole
model. `bind` in `addon/native.py` applies both; exact names always win.

## Display adjustments

These are Blender preview choices, not confirmed game behavior.

- Commander Fox's visor, the Shadow Trooper's left sleeve and the Geonosian
  wings get adjusted texture placement. The original is kept in the **Native
  UV** map.
- Coincident two-sided surfaces keep only the side matching the stored normals.
- Capes are posed to hang from the shoulders.
- Two exhaust draws have no bone assignments and are attached to the root.
- Standalone heads use the face texture named by the character definition.

For the stored pose and triangles, call `bpy.ops.import_scene.lsw3_3ds` with
`drape=False, single_surface=False`; `anchor_exhaust=False` leaves the exhaust
draws unattached.

## Checks

- Two extractions gave the same SHA-256 for all 11,304 records.
- All 4,874 textures (14,335 mip levels) match the Marvel BTGA reader's color
  bytes for formats 0, 12 and 13, and alpha for format 8.
- Blender joint positions agree with the plain matrix product within 0.004% of
  model size, apart from 91 animations with shear.
- Sample characters, droids and props were inspected in rendered frames.
  Lighting and materials were not compared with the game.

## Open questions

- 29 animations hold a frame count and no tracks.
- 24 animations fit seven skeletons that no known model uses. One skeleton's
  joints are named `PirateTank`, like the separate `prop_s1e12r_piratetank_*`
  models.
- 36 animations match no known model or skeleton, including the four
  `prop_s1e05_crane_*` files and `prop_s1e05_bridge_02_fall`.
- Ten matched animations are refused: their parts are not in the matching model,
  or they have no tracks.
- 38 stored triangles in 14 models repeat a vertex. They have no area and are
  left out of the mesh.
- How the game looks up animation targets has not been traced.
