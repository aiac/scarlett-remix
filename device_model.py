"""Scarlett 1st Gen device models.

All 1st Gen Scarletts with a mixer speak the same protocol (Linux `mixer_scarlett.c`); they differ in
how many sources, mixes and outputs they have. Mux source values on the wire run, per model:

    PCM (DAW playback) | analogue in | S/PDIF in | ADAT in | Mix A.. | Off

e.g. on the 18i20: 0..19 DAW 1..20, 20..27 analogue 1..8, 28..29 S/PDIF, 30..37 ADAT, 38..45 Mix A..H,
46 Off. The 18i20 numbers were recorded from Scarlett MixControl and checked on hardware; the other
models' numbers come from the Linux driver's tables (offsets, mix count, output and capture counts,
default mixer inputs) and have not been tried on hardware yet: see README, "Testers wanted".

`configure(key)` sets the module constants below for one model. It is called once at start-up, before
the engine builds its config; everything else reads `device_model.X` at call time.
"""

MIX_LETTERS = "ABCDEFGH"
N_MIX_IN = 18        # matrix mixer inputs: 18 on every model

# key: (USB PID, name, PCM, analogue, S/PDIF, ADAT, mono mixes, capture channels,
#       output pairs [(name, note, kind)], default mixer inputs (Linux matrix_mux_init), verified on hardware,
#       front-panel monitor section (knob + Dim/Mute with LEDs) known)
_A, _S, _D = "analogue", "spdif", "adat"
MODELS = {
    "18i20": dict(pid=0x800C, name="Scarlett 18i20", pcm=20, analog=8, spdif=2, adat=8, mixes=8, capture=18,
                  pairs=[("Output 1-2", "Monitor", _A), ("Output 3-4", "", _A), ("Output 5-6", "", _A),
                         ("Output 7-8", "Headphones 1", _A), ("Output 9-10", "Headphones 2", _A),
                         ("S/PDIF 1-2", "", _S), ("ADAT 1-2", "", _D), ("ADAT 3-4", "", _D),
                         ("ADAT 5-6", "", _D), ("ADAT 7-8", "", _D)],
                  mix_in=None, verified=True, hw_monitor=True),
    "18i8": dict(pid=0x8014, name="Scarlett 18i8", pcm=8, analog=8, spdif=2, adat=8, mixes=8, capture=18,
                 pairs=[("Output 1-2", "Monitor", _A), ("Output 3-4", "Headphones 1", _A),
                        ("Output 5-6", "Headphones 2", _A), ("S/PDIF 1-2", "", _S)],
                 mix_in=[8, 9, 10, 11, 12, 13, 14, 15, 18, 19, 20, 21, 22, 23, 16, 17, 0, 1],
                 verified=False, hw_monitor=False),
    "18i6": dict(pid=0x8004, name="Scarlett 18i6", pcm=6, analog=8, spdif=2, adat=8, mixes=6, capture=18,
                 pairs=[("Output 1-2", "Monitor", _A), ("Output 3-4", "Headphones", _A), ("S/PDIF 1-2", "", _S)],
                 mix_in=[6, 7, 8, 9, 10, 11, 12, 13, 16, 17, 18, 19, 20, 21, 14, 15, 0, 1],
                 verified=False, hw_monitor=False),
    "8i6": dict(pid=0x8002, name="Scarlett 8i6", pcm=12, analog=4, spdif=2, adat=0, mixes=6, capture=8,
                pairs=[("Output 1-2", "Monitor", _A), ("Output 3-4", "Headphones", _A), ("S/PDIF 1-2", "", _S)],
                mix_in=[12, 13, 14, 15, 16, 17, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
                verified=False, hw_monitor=False),
    "6i6": dict(pid=0x8012, name="Scarlett 6i6", pcm=12, analog=4, spdif=2, adat=0, mixes=8, capture=6,
                pairs=[("Output 1-2", "Monitor", _A), ("Output 3-4", "Headphones", _A), ("S/PDIF 1-2", "", _S)],
                mix_in=[12, 13, 14, 15, 16, 17, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
                verified=False, hw_monitor=False),
}
PIDS = {m["pid"]: k for k, m in MODELS.items()}
DEFAULT = "18i20"


def model_for_pid(pid):
    return PIDS.get(pid)


def configure(key):
    """Set the module constants for one model (`KEY`, `NAME`, source offsets, counts, outputs)."""
    global KEY, NAME, PID, VERIFIED, HW_MONITOR, PCM, ANALOG, SPDIF, ADAT, MIX, OFF
    global N_PCM_PLAY, N_ANALOG_IN, N_SPDIF_IN, N_ADAT_IN, N_INPUTS, N_CAPTURE, N_MIXES, N_OUTPUTS
    global N_ANALOG_OUT, PAIRS, OUTPUTS, OUTPUT_PAIRS, _MIX_IN_INIT
    m = MODELS[key]
    KEY, NAME, PID, VERIFIED, HW_MONITOR = key, m["name"], m["pid"], m["verified"], m["hw_monitor"]
    N_PCM_PLAY, N_ANALOG_IN, N_SPDIF_IN, N_ADAT_IN = m["pcm"], m["analog"], m["spdif"], m["adat"]
    PCM = 0
    ANALOG = PCM + N_PCM_PLAY
    SPDIF = ANALOG + N_ANALOG_IN
    ADAT = SPDIF + N_SPDIF_IN
    MIX = ADAT + N_ADAT_IN
    N_MIXES = m["mixes"]
    OFF = MIX + N_MIXES                    # the value after the last mix (46 on the 18i20, as MixControl writes)
    N_INPUTS = N_ANALOG_IN + N_SPDIF_IN + N_ADAT_IN     # physical inputs (input meter block)
    N_CAPTURE = m["capture"]
    PAIRS = [{"name": n, "sub": s, "kind": k} for n, s, k in m["pairs"]]
    N_OUTPUTS = 2 * len(PAIRS)
    N_ANALOG_OUT = 2 * sum(1 for p in PAIRS if p["kind"] == _A)
    OUTPUTS = []
    adat = 0
    for p, pair in enumerate(PAIRS):
        for side in (0, 1):
            b = 2 * p + side
            if pair["kind"] == _A:
                name = ("Monitor " + "LR"[side]) if b < 2 else f"Line {b + 1}"
            elif pair["kind"] == _S:
                name = "S/PDIF " + "LR"[side]
            else:
                adat += 1
                name = f"ADAT {adat}"
            OUTPUTS.append({"bus": b, "name": name, "kind": pair["kind"]})
    OUTPUT_PAIRS = [(OUTPUTS[i], OUTPUTS[i + 1]) for i in range(0, N_OUTPUTS, 2)]
    _MIX_IN_INIT = m["mix_in"]


configure(DEFAULT)


def source_name(v):
    if v == OFF or v is None:
        return "Off"
    if PCM <= v < ANALOG:
        return f"DAW {v - PCM + 1}"
    if ANALOG <= v < SPDIF:
        return f"Analogue {v - ANALOG + 1}"
    if SPDIF <= v < ADAT:
        return "S/PDIF " + "LR"[v - SPDIF]
    if ADAT <= v < MIX:
        return f"ADAT {v - ADAT + 1}"
    if MIX <= v < OFF:
        return f"Mix {MIX_LETTERS[v - MIX]}"
    return f"? {v}"


def source_groups(include_mixes=True):
    g = [("Analogue", [ANALOG + i for i in range(N_ANALOG_IN)]),
         ("S/PDIF", [SPDIF + i for i in range(N_SPDIF_IN)])]
    if N_ADAT_IN:
        g.append(("ADAT", [ADAT + i for i in range(N_ADAT_IN)]))
    g.append(("DAW", [PCM + i for i in range(N_PCM_PLAY)]))
    if include_mixes:
        g.append(("Mixes", [MIX + i for i in range(N_MIXES)]))
    return g


# Matrix node: wValue = 0x0100 | (mixer_input << 3) | mix  (same on every model)
def matrix_node(mix_in, mix):
    return (mix_in << 3) | mix


def describe():
    """What the web UI needs to know about the model."""
    return {"key": KEY, "name": NAME, "verified": VERIFIED, "pairs": PAIRS, "n_inputs": N_INPUTS,
            "n_pcm": N_PCM_PLAY, "n_mixes": N_MIXES, "n_analog_out": N_ANALOG_OUT,
            "models": {k: m["name"] for k, m in MODELS.items()}}


# Defaults used when nothing can be read back (18i20: MixControl's factory preset; others: the Linux driver's)
def default_state():
    if _MIX_IN_INIT:
        mix_in = list(_MIX_IN_INIT)
    else:
        mix_in = [ANALOG + i for i in range(8)] + [OFF] * 8 + [PCM, PCM + 1]
    physical = ([ANALOG + i for i in range(N_ANALOG_IN)] + [SPDIF + i for i in range(N_SPDIF_IN)]
                + [ADAT + i for i in range(N_ADAT_IN)])
    capture = (physical + [OFF] * N_CAPTURE)[:N_CAPTURE]
    outputs = [MIX + (b % 2) if o["kind"] == _A else OFF for b, o in enumerate(OUTPUTS)]
    return {"mix_in": mix_in, "capture": capture, "outputs": outputs,
            "gains": [[-128.0] * N_MIXES for _ in range(N_MIX_IN)]}
