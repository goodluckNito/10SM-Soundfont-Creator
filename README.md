# 10 Second Mixtape Soundfont Creator

Builds a SoundFont from your own copy of [10 Second Mixtape](https://www.10secondmixtape.xyz/) —
every instrument and drum kit in the game, as a 60-preset `.sf2` you can load in FL Studio,
Kontakt, sforzando, or anything else that reads SoundFonts.

**This repo contains no audio.** You build the soundfont from the game on your own machine.
[Why](#why-the-samples-arent-in-this-repo).

Wanna remake some 10 Second Mixtape songs? Check out [Mixtape 2 MIDI](https://skltn.boo/mixtape2midi.html) where you can download the MIDI for songs!

## Requirements

- The game installed — the demo is free on
  [Steam](https://store.steampowered.com/app/4592490/10_Second_Mixtape_Demo/)
- Python 3.8+

## Usage

```bash
pip install -r requirements.txt
python build_mixtape_sf2.py
```

That's it. It finds a Steam install on its own, or you can drop the script into the game folder
and run it there. Takes a few seconds and writes:

- `10 Second Mixtape.sf2` — ~80 MB, 60 presets
- `10 Second Mixtape - preset map.json` — preset numbers, and the note each drum piece sits on

If it can't find the game automatically:

```bash
python build_mixtape_sf2.py --game-dir "C:\Program Files (x86)\Steam\steamapps\common\10 Second Mixtape Demo"
```

**Other flags**

| flag | |
|---|---|
| `--out FILE` | where to write the `.sf2` |
| `--list` | print the instrument roster and exit |
| `--dump-samples DIR` | also write every sample as `.wav` |
| `--dump-gamedata FILE` | dump the instrument and scale tables as JSON |
| `--decoder fmod\|fsb5` | force one audio decoder (default: try both) |

## What you get

**Pitched instruments** are mapped across the whole keyboard from the game's sparse
multisamples, with each sample's root key and zone boundaries taken from the game's own
sample→semitone tables. Registers match the game too, so Piano's root sits at C3 while Acid
Bass sits at C1 — instruments land in the right octaves relative to each other.

**Drum kits** are normal melodic presets, one key per piece, starting at C2 and counting up in
the game's own kit order. Rock Drums:

| note | 36 | 37 | 38 | 39 | 40 | 41 | 42 | 43 | 44 | 45 |
|---|---|---|---|---|---|---|---|---|---|---|
| piece | kick | snare | snare2 | hat | hatOpen | ride | crash | tom1 | tom2 | tom3 |

Every kit's full layout is in the generated preset map. See
**[FL STUDIO SETUP.md](FL%20STUDIO%20SETUP.md)** for loading it in FL.

Nothing is retuned or looped — these are one-shots at the game's own pitch and fidelity
(44.1 kHz mono, originally ~39 kbps Vorbis, so expect lo-fi). The church bell is about 30 cents
sharp of C#4 in the original recording and stays that way, because that's what the game plays.

## Why the samples aren't in this repo

At least some of the game's sounds trace back to Logic Pro's stock library — one of the files on
the game's CDN still carries a `TSS=Logic Pro 11.2.2` tag. Apple's licence lets you make music
with that content, but says the assets "may not be commercially **or otherwise** distributed on
a standalone basis, nor repackaged in whole or in part as audio samples … sound libraries."
A prebuilt `.sf2` is exactly that, and free distribution is the case that clause names rather
than an exception to it. Other samples have unknown provenance, which isn't the same as safe.

So the tool travels and the audio doesn't. If you fork this, keep `*.sf2` and any extracted
audio out of your commits — there's a `.gitignore` for it.

## Troubleshooting

**"No audio decoder worked."** There are two routes and the script tries both. `fmod` is
UnityPy's own and works out of the box, since FSB5 is FMOD's own container. `fsb5` is a fallback
needing libogg/libvorbis/libvorbisenc on the system — normal on Linux and macOS, usually missing
on Windows. The error shows what each route reported; `--decoder fmod` or `--decoder fsb5`
forces one so you can see the full traceback.

**Wrong instrument count, or nothing found.** The roster is read out of the game bundle, so a
game update can move things. Run `--list` to see what was detected and open an issue with the
output.

## Related

The `.sf2` pairs with a browser tool that converts songs from the site into multitrack MIDI —
useful if you want to rebuild a song in a DAW rather than just play the instruments. Its drum
export mode matches the C2-upward layout above. `--dump-gamedata` here regenerates the
instrument and scale tables that tool needs, so if the devs add instruments you can refresh it
without touching the parsing code.

## Credits

10 Second Mixtape is made by [Different Folks](https://www.differentstrokes.xyz) — ScotttS,
midblue, Rincs and Suzu_Mushi_. Go
[play it](https://store.steampowered.com/app/4592490/10_Second_Mixtape_Demo/), it's lovely.

Unofficial fan tool, not affiliated with or endorsed by the developers.

## Licence

MIT — see [LICENSE](LICENSE). Covers the code in this repository only, not any game content it
reads.
