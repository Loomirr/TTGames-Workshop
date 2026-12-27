# Formats

Development follows the [era plan](../docs/ERA_DEVELOPMENT.md), starting with
Early Classic. Source folders remain organized by format and verified game/platform
layout. Matching extensions do not imply a shared reader.

- [CU3](cu3/README.md): PC cutscenes, names, animation and facial research.
- [Classic PC](classic-pc/README.md): separate NU20/CU2/AN3/GIZ inspectors, LB1/TCS raw model inspection and CU2 static reference scenes. Complete classic character assembly and animation playback remain unavailable; Indiana Jones layouts are contributor-reported.
- [Character importer](character/README.md): independent Blender CD/GHG/model GSC and AN4 workflow, using shared native readers.
- [LEGO Fortnite](fortnite/README.md): separate Unreal export bridge and static LEGO recipe/GLB/PNG material import.
- [HGP / original LSW1](hgp/lsw1/README.md): character models and embedded textures.
- [NU20 / LIJ1 Xbox 360 prototype](nu20/lij1-xbox360/README.md): tiled texture extraction.
- [AN4 / LMSH1](an4/lmsh1/README.md): observed skeletal animation layouts.
- [BTGA / Nintendo 3DS](btga/3ds/README.md): PICA texture and FUSE payload decoding.
- [FUSE / LEGO Star Wars III: The Clone Wars, Nintendo 3DS](fuse/lsw3-3ds/README.md): archive extraction, conversion and separate Blender addon.

Identical extensions can contain different versions. Check the component docs
before mixing assets or readers from different games.
