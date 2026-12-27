# LEGO Star Wars III: The Clone Wars (Nintendo 3DS)

A Windows extractor and a separate Blender 5.3.1 addon. Tested with the USA
release (CTR-P-ALGE); other regions are untested.

## Extract

Download [Clone Wars Extractor](../../../builds/windows/Clone_Wars_Extractor-0.4.22-win64.zip),
extract the ZIP, then run `Clone Wars Extractor.exe`.

1. Click **Open** and choose a decrypted `.cci` or `legostarwarsclonewars3ds.fib`.
   A `.fib` has no cutscenes or HOME Menu files.
2. Optionally check formats under **Also convert to common formats**.
3. Click **Extract all**, or check files in the list and click **Extract selected**.

Files go to `Clone Wars extract` beside the program, with conversions in its
`Converted` folder. Extraction needs about 700 MB, or 1.5 GB with every conversion.

| Files | Converted to |
| --- | --- |
| Textures | PNG, TGA, DDS or JPEG |
| Music (already WAV) | MP3 or OGG |
| Sound effects | WAV, OGG or MP3 |
| Cutscenes | MP4, left-eye picture |
| Text and tables | CSV |

JPEG has no transparency. A `_shine` picture shows how shiny each part of a
texture is. Files without a known name use `index_key` instead.

## Install the addon

1. Click [Download ZIP · 0.4.7](../../../builds/blender/lsw3_3ds-0.4.7.zip), then the **Download button (down-arrow icon) at the top right** of GitHub's file view. Keep the ZIP zipped.
2. In Blender 5.3.1, drag the ZIP into the Blender window and confirm installation.
3. Alternatively, go to **Edit > Preferences > Get Extensions**, click the **drop-down arrow at the top right**, then select **Install from Disk** and choose the ZIP.
4. Enable the addon under **Add-ons** if it is not already enabled.

## Import

Use **Extract all** first and keep the extracted folder as it is; the addon finds
textures and skeletons through its `manifest.json`. Then drag files into the
**3D Viewport**, or use **File > Import > LEGO Star Wars III: The Clone Wars (3DS)**.

| File | Result |
| --- | --- |
| `char_*.blvl` in `pspdata/levels` | Complete character |
| `.bfnmdl` | Single model |
| `.bfnskl` | Skeleton only |
| `.bfnanm` | Animation, on the selected model or its known match |

- **LODs** chooses the level of detail.
- **Root Motion** moves the model with the animation. Turn it off to play in place.
- **Loop** repeats each animation at its own length. Turn it off to hold the last pose.
- Several animations imported together are all kept in the Action Editor.

## Validation and remaining limits

| Check | Result |
| --- | --- |
| `test_profile.py` | 31 of 31, no game files needed |
| Archive decoding | All 11,304 records, 31 cutscenes and three HOME Menu files |
| Blender 5.3.1 import | 161 characters, 2,270 models and 175 skeletons |
| Blender 5.3.1 animation | 2,184 of 2,194 with a known model or skeleton; ten are refused |
| Running game, in an emulator | Length of one idle animation only |

- Materials are approximate and faces are static.
- Some animation matches are inferred; 65 animations have no known model.
- Three texture placements are adjusted for display. The original is the **Native UV** map.
- Levels are not assembled. There is no decryption, repacking or export to the game.

See [FORMAT.md](FORMAT.md) for the file layouts and open questions.

## Command line and build

Python 3.10 or newer with Tk runs the source. MP4, MP3, OGG and JPEG need the
converter made by `build_ffmpeg.sh`, placed beside the scripts.

```text
python extract.py list game.fib
python extract.py verify game.fib new-report
python extract.py extract game.cci new-output --textures png --video mp4
```

The packaged program takes the same commands. The exit code is nonzero after a
failure or cancellation.

```text
python tests/test_profile.py
blender --command extension build --source-dir addon --output-dir new-folder
python package_extractor.py converter-folder Clone_Wars_Extractor-0.4.22-win64.zip
```

With the addon installed, run the original-file checks in a separate Blender
profile. `smoke` also takes a new `.blend` path; the other modes are `blvl`,
`bfnmdl`, `bfnskl` and `bfnanm`.

```text
blender -b --factory-startup --addons bl_ext.user_default.lsw3_3ds --python-exit-code 1 -P tests/check_blender.py -- blvl extracted-folder
```

`build_lists.py` rebuilds `names.txt` and `matches.txt` from a full extraction.

## License

GPL-3.0-or-later; see [LICENSE](LICENSE). Notices for the components in the Windows
download are in `THIRD_PARTY_NOTICES.txt`. Made with AI assistance.
