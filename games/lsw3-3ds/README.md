# LEGO Star Wars III: The Clone Wars — Nintendo 3DS

Use the [Clone Wars Extractor and Blender addon](../../formats/fuse/lsw3-3ds/README.md).
The extractor reads a decrypted `.cci` or its FIB archive and can convert textures,
audio, cutscenes and text. The addon imports characters, models, skeletons and
animations into Blender 5.3.1.

Tested with the USA release (CTR-P-ALGE); other regions are untested. This is a
separate profile from the [Marvel 3DS FUSE and BTGA tools](../../formats/btga/3ds/README.md),
which read different record flags and texture headers. See the
[file layouts and open questions](../../formats/fuse/lsw3-3ds/FORMAT.md).

## Shader and facial completion

This edition must separately pass **1:1 shader matching, face reconstruction,
facial animation and native facial/material export**. These remain open goals;
see the [per-game checklist and required evidence](../../docs/VISUAL_AND_FACE_COVERAGE.md).
