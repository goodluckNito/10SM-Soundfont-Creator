#!/usr/bin/env python3
"""
build_mixtape_sf2.py - build a SoundFont from your own 10 Second Mixtape install.

This ships no audio. It reads the instrument definitions and samples out of the copy of
the game already on your machine and writes a .sf2 you can load in FL Studio (Fruity
Soundfont Player / DirectWave), or anything else that reads SoundFonts.

    pip install -r requirements.txt
    python build_mixtape_sf2.py

The game demo is free on Steam and itch.io, so anyone can produce this file themselves.

    --game-dir DIR       game install (auto-detected if omitted)
    --out FILE           output .sf2            [10 Second Mixtape.sf2]
    --decoder fmod|fsb5  force an audio decoder (default: try fmod, then fsb5)
    --dump-samples DIR   also write per-instrument .wav
    --dump-gamedata FILE write the instrument/scale tables the MIDI converter embeds
    --list               print the instrument roster and exit
"""

import argparse, json, math, os, re, struct, sys

# --------------------------------------------------------------------------- deps

REQUIRED = [("UnityPy", "UnityPy"), ("soundfile", "soundfile"), ("numpy", "numpy")]
OPTIONAL = [("fsb5", "fsb5")]

def check_deps():
    """Report everything missing at once rather than one module per run."""
    missing = [pip for mod, pip in REQUIRED if not have(mod)]
    if missing:
        sys.exit("missing required packages: " + ", ".join(missing)
                 + "\n  pip install " + " ".join(missing)
                 + "\n\nor install everything at once:  pip install -r requirements.txt")

def have(mod):
    try:
        return __import__(mod)
    except ImportError:
        return None

# --------------------------------------------------------------------- game files

STEAM_TAILS = [
    "steamapps/common/10 Second Mixtape Demo",
    "steamapps/common/10 Second Mixtape",
]
STEAM_ROOTS = [
    r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam", r"D:\Steam", r"E:\Steam",
    os.path.expanduser("~/.steam/steam"), os.path.expanduser("~/.local/share/Steam"),
    os.path.expanduser("~/Library/Application Support/Steam"),
]

def is_game_dir(p):
    return os.path.isfile(os.path.join(p, "10SecondMixtape_Data", "data.unity3d"))

def find_game_dir():
    if is_game_dir(os.getcwd()):            # script dropped into the game folder
        return os.getcwd()
    here = os.path.dirname(os.path.abspath(__file__))
    if is_game_dir(here):
        return here
    for root in STEAM_ROOTS:
        for tail in STEAM_TAILS:
            p = os.path.join(root, *tail.split("/"))
            if is_game_dir(p):
                return p
    return None

def game_files(game_dir):
    d = os.path.join(game_dir, "10SecondMixtape_Data")
    bundle, res = os.path.join(d, "data.unity3d"), os.path.join(d, "resources.resource")
    for p in (bundle, res):
        if not os.path.isfile(p):
            sys.exit(f"not found: {p}\nis --game-dir pointing at the game install folder?")
    return bundle, res

# ------------------------------------------------------------------ audio decoding
# Two routes, because neither is universally available:
#   fmod - UnityPy's own extractor, backed by fmod_toolkit (pulled in by UnityPy).
#          FMOD reads FSB5 natively since it is FMOD's own container.
#   fsb5 - python-fsb5, which rebuilds an Ogg stream. It regenerates the Vorbis setup
#          header with libvorbisenc, so it needs libogg/libvorbis/libvorbisenc present.
#          Usually fine on Linux/macOS, usually absent on Windows.

class Decoder:
    def __init__(self, res_path, prefer=None):
        self.res_path, self.prefer = res_path, prefer
        self.used = None
        self.errors = {}
        import io, numpy, soundfile
        self.io, self.np, self.sf = io, numpy, soundfile
        self.fsb5 = have("fsb5")

    def _pcm(self, blob):
        """container bytes -> (int16 mono samples, rate)

        Read as float and clamp here: libsndfile leaves clipping off by default, so
        asking it for int16 wraps anything past full scale to the opposite rail - a loud
        click on every sample that peaks, and Vorbis routinely overshoots slightly."""
        data, sr = self.sf.read(self.io.BytesIO(blob), dtype="float64")
        if getattr(data, "ndim", 1) > 1:
            data = data.mean(axis=1)
        return self.np.clip(self.np.round(data * 32767.0), -32768, 32767).astype("<i2"), sr

    def _raw(self, obj):
        r = obj.read().m_Resource
        with open(self.res_path, "rb") as f:
            f.seek(int(getattr(r, "m_Offset", 0)))
            return f.read(int(getattr(r, "m_Size", 0)))

    def _try_fmod(self, obj):
        blob = next(iter(obj.read().samples.values()))
        return self._pcm(blob) + (blob if blob[:4] == b"OggS" else None,)

    def _try_fsb5(self, obj):
        if not self.fsb5:
            raise RuntimeError("python-fsb5 not installed")
        raw = self._raw(obj)
        fsb = self.fsb5.FSB5(raw)
        ogg = fsb.rebuild_sample(fsb.samples[0])
        return self._pcm(bytes(ogg)) + (bytes(ogg),)

    def __call__(self, obj):
        order = [self.used] if self.used else ([self.prefer] if self.prefer else ["fmod", "fsb5"])
        for how in order:
            try:
                data, sr, container = getattr(self, "_try_" + how)(obj)
                self.used = how
                return obj.read().m_Name, data, sr, container
            except Exception as e:
                self.errors.setdefault(how, f"{type(e).__name__}: {e}")
        raise RuntimeError("; ".join(f"{k} -> {v}" for k, v in self.errors.items()))

def decoder_help(errors):
    lines = ["", "No audio decoder worked. What each one reported:"]
    for k, v in errors.items():
        lines.append(f"  {k:5s} {v}")
    lines += [
        "",
        "Most likely fix, in order:",
        "  1. pip install --upgrade UnityPy fmod-toolkit pyfmodex",
        "     (the 'fmod' route is UnityPy's own and needs no extra native libraries)",
        "  2. pip install fsb5",
        "     python-fsb5 additionally needs libogg / libvorbis / libvorbisenc. On Windows",
        "     these are not present by default; it will also look for libvorbis.dll,",
        "     libvorbisenc.dll and libogg.dll in the current working directory, so",
        "     dropping those three DLLs next to this script works.",
        "  3. Force one and read the full error:  --decoder fmod   /   --decoder fsb5",
    ]
    return "\n".join(lines)

# ------------------------------------------------------------- InstrumentMasterList
# The roster lives in one MonoBehaviour. The build has no type trees, so this walks the
# raw serialised bytes: length-prefixed ASCII strings, and [count][count * PPtr] arrays
# whose PPtrs resolve to AudioClip path ids.

def ascii_strings(buf, lo=0, hi=None):
    hi = len(buf) if hi is None else hi
    out, i = [], lo
    while i < hi - 4:
        n = struct.unpack_from("<i", buf, i)[0]
        if 1 <= n <= 250 and i + 4 + n <= len(buf):
            raw = buf[i + 4:i + 4 + n]
            try:
                t = raw.decode("ascii")
            except UnicodeDecodeError:
                i += 4; continue
            if all(32 <= ord(c) < 127 for c in t):
                out.append((i, t)); i = (i + 4 + n + 3) & ~3; continue
        i += 4
    return out

def find_master_list(env):
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        raw = obj.get_raw_data()
        if b"InstrumentMasterList" in raw[:64] and b"soundsOgg" in raw:
            return raw
    sys.exit("InstrumentMasterList not found - the game's layout may have changed")

IMG = "/images/instruments/full/"
SND = "/soundsOgg/"

def parse_roster(raw, clip_ids):
    """-> [ {key, name, tags, pieces[], clips[(pathid, semitone|None)]} ] in game order."""
    def i32(o): return struct.unpack_from("<i", raw, o)[0]
    def i64(o): return struct.unpack_from("<q", raw, o)[0]
    def is_pptr(o):
        return o + 12 <= len(raw) and i32(o) == 0 and i64(o + 4) in clip_ids

    arrays, o = [], 0
    while o < len(raw) - 4:
        n = i32(o)
        if 1 <= n <= 32 and all(is_pptr(o + 4 + 12 * j) for j in range(n)):
            nxt = o + 4 + 12 * n
            if nxt >= len(raw) or not is_pptr(nxt):
                arrays.append((o, [i64(o + 8 + 12 * j) for j in range(n)]))
                o = nxt; continue
        o += 4

    def semitones_before(arr_off, count):
        for k in range(count, -1, -1):
            pos = arr_off - 4 - 4 * k
            if pos >= 0 and i32(pos) == k:
                return [i32(pos + 4 + 4 * j) for j in range(k)]
        return []

    strings = ascii_strings(raw)
    images = [off for off, t in strings if IMG in t]
    roster = []
    for i, img_off in enumerate(images):
        # names/tags/sound URLs sit before an instrument's image URL, its clip array after
        str_lo = images[i - 1] if i else 0
        arr_hi = images[i + 1] if i + 1 < len(images) else len(raw)
        block = [(o, t) for o, t in strings if str_lo <= o < img_off]
        plain = [t for _, t in block
                 if not t.startswith("https://") and t != "InstrumentMasterList" and len(t) > 1]
        sounds = [t for _, t in block if SND in t]
        if not plain:
            continue
        key, name = plain[0], (plain[1] if len(plain) > 1 else plain[0])
        mine = [a for a in arrays if img_off <= a[0] < arr_hi]
        biggest = max(mine, key=lambda a: len(a[1])) if mine else None
        pids = biggest[1] if biggest else []
        semis = semitones_before(biggest[0], len(pids)) if biggest else []
        if len(semis) != len(pids):
            semis = [None] * len(pids)
        roster.append({
            "key": key, "name": name, "tags": plain[2:],
            "pieces": [re.sub(r"\.ogg$", "", s.rsplit("/", 1)[1]).replace("%20", " ") for s in sounds],
            "clips": list(zip(pids, semis)),
        })
    return roster

# ------------------------------------------------------------------- SoundFont 2.01

KEYRANGE, RELEASEVOL, SAMPLEMODES, ROOTKEY, SAMPLEID, INSTRUMENT = 43, 38, 54, 58, 53, 41

class Sf2:
    def __init__(self, name):
        self.name, self.pcm = name, bytearray()
        self.shdr, self.inst, self.pres = [], [], []

    def sample(self, name, pcm_bytes, sr, root):
        start = len(self.pcm) // 2
        self.pcm += pcm_bytes
        end = len(self.pcm) // 2
        self.pcm += b"\0" * (46 * 2)              # spec: >=46 zero points between samples
        self.shdr.append((name, start, end, sr, root))
        return len(self.shdr) - 1

    def instrument(self, name, zones):
        self.inst.append((name, zones)); return len(self.inst) - 1

    def preset(self, name, bank, prog, insts):
        self.pres.append((name, bank, prog, insts))

    @staticmethod
    def _ck(tag, data):
        return tag + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")

    @staticmethod
    def _z(s, n):
        b = s.encode("ascii", "replace")[:n - 1]
        return b + b"\0" * (n - len(b))

    def build(self):
        info = (b"INFO"
                + self._ck(b"ifil", struct.pack("<HH", 2, 1))
                + self._ck(b"isng", self._z("EMU8000", 8))
                + self._ck(b"INAM", self._z(self.name, 32))
                + self._ck(b"ISFT", self._z("build_mixtape_sf2", 20)))
        info = self._ck(b"LIST", info)
        sdta = self._ck(b"LIST", b"sdta" + self._ck(b"smpl", bytes(self.pcm)))

        ibag = igen = instrec = b""
        for iname, zones in self.inst:
            instrec += self._z(iname, 20) + struct.pack("<H", len(ibag) // 4)
            for gens, sid in zones:
                ibag += struct.pack("<HH", len(igen) // 4, 0)
                if KEYRANGE in gens:                      # keyRange must be first
                    lo, hi = gens[KEYRANGE]
                    igen += struct.pack("<HBB", KEYRANGE, lo, hi)
                for op, val in gens.items():
                    if op != KEYRANGE:
                        igen += struct.pack("<Hh", op, val)
                igen += struct.pack("<HH", SAMPLEID, sid)  # sampleID must be last
        instrec += self._z("EOI", 20) + struct.pack("<H", len(ibag) // 4)
        ibag += struct.pack("<HH", len(igen) // 4, 0)
        igen += struct.pack("<HH", 0, 0)

        pbag = pgen = phdr = b""
        for pname, bank, prog, insts in self.pres:
            phdr += (self._z(pname, 20) + struct.pack("<HHH", prog, bank, len(pbag) // 4)
                     + struct.pack("<III", 0, 0, 0))
            for ii in insts:
                pbag += struct.pack("<HH", len(pgen) // 4, 0)
                pgen += struct.pack("<HH", INSTRUMENT, ii)
        phdr += (self._z("EOP", 20) + struct.pack("<HHH", 0, 0, len(pbag) // 4)
                 + struct.pack("<III", 0, 0, 0))
        pbag += struct.pack("<HH", len(pgen) // 4, 0)
        pgen += struct.pack("<HH", 0, 0)

        shdr = b""
        for nm, st, en, sr, root in self.shdr:
            sl = st + 8 if en - st > 32 else st
            el = en - 8 if en - st > 32 else max(st + 1, en - 1)
            shdr += (self._z(nm, 20) + struct.pack("<IIII", st, en, sl, el)
                     + struct.pack("<I", sr) + struct.pack("<Bb", root, 0)
                     + struct.pack("<HH", 0, 1))
        shdr += (self._z("EOS", 20) + struct.pack("<IIII", 0, 0, 0, 0)
                 + struct.pack("<I", 0) + struct.pack("<Bb", 0, 0) + struct.pack("<HH", 0, 0))

        empty_mod = struct.pack("<HHhHH", 0, 0, 0, 0, 0)
        pdta = self._ck(b"LIST", b"pdta"
                        + self._ck(b"phdr", phdr) + self._ck(b"pbag", pbag)
                        + self._ck(b"pmod", empty_mod) + self._ck(b"pgen", pgen)
                        + self._ck(b"inst", instrec) + self._ck(b"ibag", ibag)
                        + self._ck(b"imod", empty_mod) + self._ck(b"igen", igen)
                        + self._ck(b"shdr", shdr))
        body = b"sfbk" + info + sdta + pdta
        return b"RIFF" + struct.pack("<I", len(body)) + body

# ------------------------------------------------------------------------- mapping

PC = {"c": 0, "cs": 1, "d": 2, "ds": 3, "e": 4, "f": 5, "fs": 6,
      "g": 7, "gs": 8, "a": 9, "as": 10, "b": 11}

def note_midi(n):
    m = re.fullmatch(r"([a-g]s?)(-?\d)", n)
    return 12 * (int(m.group(2)) + 1) + PC[m.group(1)] if m else None

def timecents(sec):
    return int(round(1200 * math.log2(sec)))

NATIVE_DRUM_BASE = 36          # kit piece 0 -> C2, matching the converter's Native mode
REL_PITCHED, REL_KIT = timecents(0.35), timecents(2.0)

SCALES = {
    "major": [0, 2, 4, 5, 7, 9, 11], "minor": [0, 2, 3, 5, 7, 8, 10],
    "harmonicMinor": [0, 2, 3, 5, 7, 8, 11], "majorPentatonic": [0, 2, 4, 7, 9],
    "minorPentatonic": [0, 3, 5, 7, 10], "blues": [0, 3, 5, 6, 7, 10],
    "wholeTone": [0, 2, 4, 6, 8, 10], "diminished": [0, 2, 3, 5, 6, 8, 9, 11],
    "chromatic": list(range(12)),
}
GM_PROGRAM = {
    "piano": 0, "femaleSingerAh": 53, "maleSingerAh": 52, "uprightBass": 32, "rockBass": 33,
    "rockGuitar": 29, "acousticGuitar": 24, "marimba": 12, "sax": 65, "harpsichord": 6,
    "trumpet": 56, "cat": 123, "dog": 123, "xylophone": 13, "vibraphone": 11,
    "boysChoirAh": 52, "vocaloid": 54, "acidBass": 38, "slapBass": 36, "chiptune": 80,
    "timpani": 47, "accordion": 21, "whistling": 78, "orchestraHit": 55, "koto": 107,
    "stringSection": 48, "clavinet": 7, "tuba": 58, "flute": 73, "clarinet": 71,
    "churchOrgan": 19, "airHorn": 125, "banjo": 105, "harp": 46, "churchBell": 14,
    "jawHarp": 105, "steelDrums": 114, "djentGuitar": 30, "musicBox": 10, "sitar": 104,
    "phone": 124, "wineGlass": 96, "gameboySinger": 81, "digitalToy": 82,
    "throatSinger": 52, "mellotronCello": 42, "mellotronViolins": 48, "synthKeys": 88,
}
GM_PERC = {
    "kick": 36, "kick2": 36, "kickDeep": 35, "bass": 35, "bassDrum": 35, "snare": 38,
    "snare2": 40, "snareTap": 38, "snareTap2": 40, "snareSlideQuiet": 37, "rim": 37,
    "clap": 39, "clap1": 39, "hat": 42, "hat2": 44, "hat3": 42, "hatOpen": 46,
    "hatBark": 42, "hatFizz": 44, "ride": 51, "rideBell": 53, "crash": 49,
    "crashChoke": 52, "cymbal clap": 57, "tom1": 50, "tom2": 47, "tom3": 43, "tomHi": 50,
    "tomHigh": 50, "tomMid": 47, "tomLow": 45, "tom high": 50, "tom low": 45,
    "shaker": 70, "beep1": 56, "fx1": 75, "fx2": 76, "click": 37, "recordNoise": 58,
    "bassWithPitch": 35, "doot": 68, "gruntySmack": 39, "bell": 53, "gong": 52,
    "finger cymbals": 81, "soft note": 76, "wood frog high": 76, "wood frog low": 77,
    "Claves": 75, "Triangle": 81, "Tambourine": 54, "tambourine2": 54, "Vibraslap": 58,
    "Cowbell": 56, "Guiro": 74, "SleighBells": 83, "AgogoHi": 67, "AgogoLow": 68,
    "udu (bass)": 64, "udu bend": 63, "dumbek open": 61, "dumbek slap": 62,
    "gaval 1": 66, "gaval 2": 65, "riq (jingle)": 54, "tabla 1": 48, "tabla scoop": 47,
    "tabla short": 45, "tabla tap": 43, "tala (ring)": 81, "tonbek (rim)": 37,
    "wha": 39, "wuh": 40, "low2": 41, "yeah": 42, "woo": 43, "wa": 44, "double": 45,
    "double2": 46, "rev2": 47, "hissLoud": 48, "blackbird1": 60, "blackbird2": 62,
    "blackbird3": 64, "blackbird4": 65, "blackbird6": 67, "cicadaSingleChirp": 69,
    "crowCall": 71,
}

# -------------------------------------------------------------------------- driver

def main():
    ap = argparse.ArgumentParser(description="Build a SoundFont from your 10 Second Mixtape install.")
    ap.add_argument("--game-dir")
    ap.add_argument("--out", default="10 Second Mixtape.sf2")
    ap.add_argument("--decoder", choices=["fmod", "fsb5"])
    ap.add_argument("--dump-samples", metavar="DIR")
    ap.add_argument("--dump-gamedata", metavar="FILE")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    check_deps()
    import UnityPy

    game_dir = args.game_dir or find_game_dir()
    if not game_dir:
        sys.exit("could not find the game - pass --game-dir \"...\\10 Second Mixtape Demo\"")
    bundle, res = game_files(game_dir)
    print(f"game:  {game_dir}")

    # Load the .resource alongside the bundle. The AudioClips keep their samples in
    # resources.resource, and UnityPy only resolves that reference if the file is part
    # of the environment - load the bundle alone and every clip comes back empty.
    env = UnityPy.load(bundle, res)
    clips = {o.path_id: o for o in env.objects if o.type.name == "AudioClip"}
    roster = parse_roster(find_master_list(env), set(clips))
    print(f"found: {len(roster)} instruments, {len(clips)} audio clips")

    if args.list:
        for r in roster:
            kind = f"kit x{len(r['pieces'])}" if r["pieces"] else f"pitched x{len(r['clips'])}"
            print(f"  {r['key']:20s} {r['name']:22s} {kind}")
        return

    dec = Decoder(res, prefer=args.decoder)
    sf = Sf2("10 Second Mixtape")
    entries, idx, failed = [], 0, 0

    for r in roster:
        key, disp = r["key"], r["name"]
        decoded = []
        for pid, semi in r["clips"]:
            try:
                nm, data, sr, container = dec(clips[pid])
            except Exception:
                failed += 1
                if failed == 1 and not dec.used:
                    sys.exit(decoder_help(dec.errors))
                continue
            decoded.append((nm, data, sr, container, semi))
        if not decoded:
            print(f"  ! {key}: no decodable samples, skipped"); continue

        if r["pieces"]:                                   # drum kit
            zones, mapping = [], []
            for i, (nm, data, sr, container, _) in enumerate(decoded):
                piece = r["pieces"][i] if i < len(r["pieces"]) else nm
                note = NATIVE_DRUM_BASE + i
                sid = sf.sample(f"{idx:03d}_{piece}", data.tobytes(), sr, note); idx += 1
                zones.append(({KEYRANGE: (note, note), ROOTKEY: note,
                               SAMPLEMODES: 0, RELEASEVOL: REL_KIT}, sid))
                mapping.append({"note": note, "sample": piece})
                if args.dump_samples:
                    write_sample(args.dump_samples, key, piece, data, sr, container)
            entries.append((disp, "kit", sf.instrument(disp[:19], zones), mapping))
        else:                                             # pitched
            base = None
            for nm, _, _, _, semi in decoded:
                m = note_midi(nm)
                if m is not None and semi is not None:
                    base = m - semi; break
            rooted = []
            for nm, data, sr, container, semi in decoded:
                root = note_midi(nm)
                if root is None:
                    root = (base if base is not None else 48) + (semi or 0)
                rooted.append((root, nm, data, sr, container))
            rooted.sort(key=lambda t: t[0])
            zones, mapping = [], []
            for j, (root, nm, data, sr, container) in enumerate(rooted):
                lo = 0 if j == 0 else (rooted[j - 1][0] + root) // 2 + 1
                hi = 127 if j == len(rooted) - 1 else (root + rooted[j + 1][0]) // 2
                sid = sf.sample(f"{idx:03d}_{nm}", data.tobytes(), sr, root); idx += 1
                zones.append(({KEYRANGE: (lo, hi), ROOTKEY: root,
                               SAMPLEMODES: 0, RELEASEVOL: REL_PITCHED}, sid))
                mapping.append({"note": root, "sample": nm})
                if args.dump_samples:
                    write_sample(args.dump_samples, key, nm, data, sr, container)
            entries.append((disp, "pitched", sf.instrument(disp[:19], zones), mapping))

    if not sf.shdr:
        sys.exit(decoder_help(dec.errors))
    print(f"audio: decoded {len(sf.shdr)} samples via '{dec.used}'"
          + (f", {failed} failed" if failed else ""))

    pitched = sorted([e for e in entries if e[1] == "pitched"], key=lambda e: e[0].lower())
    kits    = sorted([e for e in entries if e[1] == "kit"],     key=lambda e: e[0].lower())
    layout = []
    for n, (disp, kind, ii, mapping) in enumerate(pitched + kits):
        sf.preset(disp[:19], 0, n, [ii])
        layout.append({"preset": n, "name": disp, "kind": kind, "map": mapping})

    blob = sf.build()
    with open(args.out, "wb") as f:
        f.write(blob)
    side = os.path.splitext(args.out)[0] + " - preset map.json"
    with open(side, "w") as f:
        json.dump(layout, f, indent=1)
    print(f"wrote: {args.out}  ({len(blob)/1048576:.1f} MB, "
          f"{len(sf.pres)} presets, {len(sf.shdr)} samples)")
    print(f"wrote: {side}")

    if args.dump_gamedata:
        write_gamedata(args.dump_gamedata, roster, entries)
        print(f"wrote: {args.dump_gamedata}")

    verify(blob, layout)

def write_sample(root, inst, name, data, sr, container=None):
    import wave
    d = os.path.join(root, inst); os.makedirs(d, exist_ok=True)
    w = wave.open(os.path.join(d, name + ".wav"), "wb")
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
    w.writeframes(data.tobytes()); w.close()
    if container:
        with open(os.path.join(d, name + ".ogg"), "wb") as f:
            f.write(container)

def write_gamedata(path, roster, entries):
    """the instrument/scale tables the HTML converter embeds - regenerate if the game updates"""
    out = {"instruments": {}, "scales": SCALES}
    by_name = {e[0]: e for e in entries}
    for r in roster:
        key, disp = r["key"], r["name"]
        if r["pieces"]:
            out["instruments"][key] = {
                "name": disp, "kind": "drum", "pieces": r["pieces"],
                "notes": [GM_PERC.get(p, 39) for p in r["pieces"]],
            }
        else:
            ent, base = by_name.get(disp), 48
            if ent and ent[3]:
                semis = [s for _, s in r["clips"] if s is not None]
                if semis:
                    base = min(m["note"] for m in ent[3]) - min(semis)
            out["instruments"][key] = {"name": disp, "kind": "pitched",
                                       "base": base, "gm": GM_PROGRAM.get(key, 0)}
    with open(path, "w") as f:
        json.dump(out, f, separators=(",", ":"))

def read_chunks(blob):
    """{tag: payload} for the chunks inside LIST pdta"""
    out, i = {}, 12                                   # skip RIFF____sfbk
    while i + 8 <= len(blob):
        tag, size = blob[i:i + 4], struct.unpack_from("<I", blob, i + 4)[0]
        if tag == b"LIST":
            kind = blob[i + 8:i + 12]
            if kind == b"pdta":
                j, end = i + 12, i + 8 + size
                while j + 8 <= end:
                    t, s = blob[j:j + 4], struct.unpack_from("<I", blob, j + 4)[0]
                    out[t.decode()] = blob[j + 8:j + 8 + s]
                    j += 8 + s + (s & 1)
                return out
        i += 8 + size + (size & 1)
    return out

def verify(blob, layout):
    """Re-parse what we just wrote and check every zone covers what it claims.

    Deliberately self-contained: sf2utils would do this, but it imports audioop, which
    Python 3.13 removed, so it cannot be relied on."""
    try:
        c = read_chunks(blob)
        phdr, pbag, pgen = c["phdr"], c["pbag"], c["pgen"]
        inst, ibag, igen = c["inst"], c["ibag"], c["igen"]
        nsamples = len(c["shdr"]) // 46 - 1

        presets = [(phdr[k:k + 20].split(b"\0")[0].decode("ascii", "replace"),
                    *struct.unpack_from("<HHH", phdr, k + 20))
                   for k in range(0, len(phdr), 38)]
        insts = [(inst[k:k + 20].split(b"\0")[0].decode("ascii", "replace"),
                  struct.unpack_from("<H", inst, k + 20)[0])
                 for k in range(0, len(inst), 22)]

        def gens(buf, lo, hi):
            return [struct.unpack_from("<HH", buf, g * 4) for g in range(lo, hi)]
        def bag_range(bags, a, b):
            return [struct.unpack_from("<H", bags, i * 4)[0] for i in range(a, b + 1)]

        by_name, problems = {e["name"]: e for e in layout}, []
        for pi in range(len(presets) - 1):                       # last entry is EOP
            name, _prog, _bank, pb0 = presets[pi]
            pb1 = presets[pi + 1][3]
            cov = set()
            for b in range(pb0, pb1):
                g0 = struct.unpack_from("<H", pbag, b * 4)[0]
                g1 = struct.unpack_from("<H", pbag, (b + 1) * 4)[0]
                for op, amt in gens(pgen, g0, g1):
                    if op != INSTRUMENT:
                        continue
                    ib0, ib1 = insts[amt][1], insts[amt + 1][1]
                    for z in range(ib0, ib1):
                        i0 = struct.unpack_from("<H", ibag, z * 4)[0]
                        i1 = struct.unpack_from("<H", ibag, (z + 1) * 4)[0]
                        zg = gens(igen, i0, i1)
                        if not any(op2 == SAMPLEID for op2, _ in zg):
                            continue
                        kr = next((a for o, a in zg if o == KEYRANGE), None)
                        lo, hi = (kr & 0xFF, kr >> 8) if kr is not None else (0, 127)
                        cov |= set(range(lo, hi + 1))
            ent = by_name.get(name)
            if not ent:
                continue
            want = set(range(128)) if ent["kind"] == "pitched" else {m["note"] for m in ent["map"]}
            if cov != want:
                problems.append(f"{name} (covers {len(cov)}, expected {len(want)})")
        print(f"check: {len(presets)-1} presets, {nsamples} samples, "
              + ("all zones map correctly" if not problems else f"PROBLEM in {problems}"))
    except Exception as e:                                       # never fail the build
        print(f"check: could not self-verify ({type(e).__name__}: {e}) - the .sf2 was still written")

if __name__ == "__main__":
    main()
