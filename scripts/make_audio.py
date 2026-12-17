"""
make_audio.py - synthesise the Halloween soundtrack from code.

    blender -b Ghost.blend --factory-startup -P scripts/make_audio.py -- [--out PATH] [--wav-only]

It runs inside Blender for two reasons. Blender's bundled Python ships numpy, so nothing
has to be installed. And the ghost's position on screen comes from the scene's own cameras,
so the moan pans and swells with the picture. Outside Blender (any Python with numpy) it
still runs, with the moan left in the centre.

Every sound is generated here from oscillators and noise. There are no samples and no
third-party audio, so the result carries no licence terms beyond this repository's.

Layers (all times come from scripts/timing.json):
  wind       pink noise through a moving band-pass, plus a narrow "howl" band in the gusts
  rumble     brown noise under everything
  music box  inharmonic tine partials, a little out of tune, playing an original minor tune
  theremin   a sine with portamento and vibrato, the line under the drift
  moan       an additive "oo" vowel with breath noise, panned and scaled by the ghost track
  thunder    a crack and a rolling rumble after each lightning flash
  events     eyes-on shimmer, heartbeat, the pass-by whoosh, the collapse, pumpkin puffs
The reverb is a synthetic stone-hall impulse response. ffmpeg then sets the loudness
(two-pass loudnorm, linear) and writes FLAC.
"""
import sys, os, json, math, wave, subprocess, shutil
import numpy as np

try:
    import bpy
except ImportError:
    bpy = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = os.path.join(ROOT, "assets", "audio", "ghost_bed.flac")
WAV_ONLY = "--wav-only" in argv
for i, a in enumerate(argv):
    if a == "--out" and i + 1 < len(argv):
        OUT = os.path.abspath(argv[i + 1])

with open(os.path.join(HERE, "timing.json")) as fh:
    TM = json.load(fh)
FPS = TM["fps"]
F0, F1 = TM["film"]
DUR = (F1 - F0 + 1) / FPS
SR = 48000
N = int(round(DUR * SR))
t = np.arange(N) / SR


def sec(frame):
    return (frame - F0) / FPS


def rng(seed):
    return np.random.default_rng(seed)


def hz(midi):
    return 440.0 * 2.0 ** ((np.asarray(midi, dtype=float) - 69.0) / 12.0)


# ----------------------------------------------------------------------------- DSP helpers
def colored(n, alpha, seed):
    """Noise with a 1/f^alpha power spectrum: 0 white, 1 pink, 2 brown. Peak 1."""
    X = np.fft.rfft(rng(seed).standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    f[0] = f[1]
    X *= f ** (-alpha / 2)
    x = np.fft.irfft(X, n)
    return x / (np.abs(x).max() + 1e-12)


def ffilt(x, gain):
    """Zero-phase static filter; gain(freqs) gives the magnitude."""
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(np.fft.rfft(x) * gain(f), len(x))


def band(fc, octaves):
    return lambda f: np.exp(-0.5 * (np.log2(np.maximum(f, 1.0) / fc) / octaves) ** 2)


def lowpass(fc, order=2):
    return lambda f: 1.0 / np.sqrt(1.0 + (f / fc) ** (2 * order))


def highpass(fc, order=2):
    return lambda f: 1.0 / np.sqrt(1.0 + (fc / np.maximum(f, 1e-3)) ** (2 * order))


def stft_filter(x, gain_tf, nfft=4096, hop=1024):
    """Time-varying zero-phase filter. gain_tf(times[:, None], freqs[None, :]) gives gains;
    times are seconds from the start of x."""
    win = np.sin(np.pi * (np.arange(nfft) + 0.5) / nfft)
    xp = np.concatenate([np.zeros(nfft), x, np.zeros(2 * nfft)])
    nfr = (len(xp) - nfft) // hop + 1
    times = (np.arange(nfr) * hop + nfft / 2 - nfft) / SR
    freqs = np.fft.rfftfreq(nfft, 1 / SR)
    y = np.zeros(len(xp))
    for b in range(0, nfr, 256):                 # blocks of frames keep memory bounded
        idx = np.arange(b, min(b + 256, nfr))
        seg = np.stack([xp[i * hop:i * hop + nfft] for i in idx]) * win
        spec = np.fft.rfft(seg, axis=1) * gain_tf(times[idx][:, None], freqs[None, :])
        out = np.fft.irfft(spec, nfft, axis=1) * win
        for j, i in enumerate(idx):
            y[i * hop:i * hop + nfft] += out[j]
    return y[nfft:nfft + len(x)] / 2.0           # a sine window at 75 % overlap sums to 2


def smooth(x, seconds):
    """Centred moving average."""
    k = int(seconds * SR)
    if k < 2:
        return x
    c = np.cumsum(np.concatenate([[0.0], x]))
    y = (c[k:] - c[:-k]) / k
    left = k // 2
    return np.concatenate([np.full(left, y[0]), y, np.full(len(x) - len(y) - left, y[-1])])


def wander(seed, rate, times=None):
    """Smooth random curve in 0..1 with about `rate` new values per second."""
    g = rng(seed)
    kt = np.arange(-2.0, DUR + 4.0, 1.0 / rate)
    kv = g.uniform(0, 1, len(kt))
    tt = t if times is None else times
    i = np.clip(np.searchsorted(kt, tt) - 1, 0, len(kt) - 2)
    u = np.clip((tt - kt[i]) * rate, 0, 1)
    u = (1 - np.cos(np.pi * u)) / 2
    return kv[i] * (1 - u) + kv[i + 1] * u


def env(points, times=None):
    ts, vs = zip(*points)
    return np.interp(t if times is None else times, ts, vs)


def pan(x, p):
    """Constant-power pan; p in -1..1, scalar or per-sample."""
    a = (np.clip(p, -1, 1) + 1) * np.pi / 4
    return np.stack([x * np.cos(a), x * np.sin(a)])


def place(buf, sig, t0):
    """Add a mono or stereo clip into a (2, N) buffer at t0 seconds."""
    if sig.ndim == 1:
        sig = pan(sig, 0.0)
    i0 = int(round(t0 * SR))
    a, b = max(i0, 0), min(i0 + sig.shape[1], N)
    if b > a:
        buf[:, a:b] += sig[:, a - i0:b - i0]


def peak1(x):
    return x / (np.abs(x).max() + 1e-12)


def fftconv(x, h):
    n = len(x) + len(h) - 1
    nf = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(x, nf) * np.fft.rfft(h, nf), nf)[:len(x)]


# ----------------------------------------------------------------------------- the scene
def scene_track():
    """Pan (-1..1) and camera distance of the ghost's head per sample, plus the screen pan
    of every prop that carries an 'out_frame' property (the jack-o'-lanterns)."""
    centre = (np.zeros(N), np.full(N, 10.0), {})
    if bpy is None:
        print("  not inside Blender: moan stays centred")
        return centre
    sc = bpy.context.scene
    head = bpy.data.objects.get("Sphere")
    marks = sorted(((m.frame, m.camera) for m in sc.timeline_markers if m.camera), key=lambda m: m[0])
    if head is None or not marks:
        print("  no head or no camera markers: moan stays centred")
        return centre
    # The sound only needs the root, the head and the cameras. The cloth and the smoke domain
    # are unlinked from the scene in this process, which never saves. Switching their
    # modifiers off instead would reset a cloth cache that is not marked baked and delete
    # its frames from disk, even while another process is still baking it.
    for ob in list(bpy.data.objects):
        if any(m.type == "CLOTH" or (m.type == "FLUID" and m.fluid_type == "DOMAIN") for m in ob.modifiers):
            for coll in list(ob.users_collection):
                coll.objects.unlink(ob)
    from bpy_extras.object_utils import world_to_camera_view
    outs = {o.name: int(o["out_frame"]) for o in bpy.data.objects if "out_frame" in o.keys()}
    xs, ds, prop_pan = [], [], {}
    for f in range(F0, F1 + 1):
        sc.frame_set(f)
        live = [c for fr, c in marks if fr <= f]
        cam = live[-1] if live else marks[0][1]
        v = world_to_camera_view(sc, cam, head.matrix_world.translation)
        xs.append(v.x)
        ds.append(max(v.z, 0.5))
        for name, of in outs.items():
            if of == f:
                pv = world_to_camera_view(sc, cam, bpy.data.objects[name].matrix_world.translation)
                prop_pan[of] = float(np.clip((pv.x - 0.5) * 1.6, -1, 1))
    ft = (np.arange(F0, F1 + 1) - F0) / FPS
    p = np.interp(t, ft, np.clip((np.array(xs) - 0.5) * 1.6, -1, 1))
    d = np.interp(t, ft, np.array(ds))
    print(f"  ghost track: distance {min(ds):.1f} to {max(ds):.1f}, {len(prop_pan)} prop cues")
    return p, d, prop_pan


# ----------------------------------------------------------------------------- instruments
TINE = ((1.0, 1.0, 1.0), (2.756, 0.30, 0.38), (5.404, 0.15, 0.17), (8.933, 0.06, 0.09))


def music_box_note(midi, vel, g):
    f = float(hz(midi)) * 2 ** (g.uniform(-22, 22) / 1200)     # out of tune on purpose
    n = int(3.2 * SR)
    tt = np.arange(n) / SR
    decay = 1.7 * (523.0 / f) ** 0.35
    y = np.zeros(n)
    for ratio, amp, dscale in TINE:
        if f * ratio < SR / 2 - 800:
            y += amp * np.sin(2 * np.pi * f * ratio * tt + g.uniform(0, 2 * np.pi)) * np.exp(-tt / (decay * dscale))
    k = int(0.004 * SR)
    y[:k] += 0.2 * g.standard_normal(k) * np.linspace(1, 0, k)  # the pin plucking the tine
    return vel * y * np.minimum(1, tt / 0.0015)


def music_box(buf, t0, tune, bpm, g, rit_from=None, rit=1.0):
    """tune: list of (beats, melody midi or None, bass midi or None)."""
    beat = 60.0 / bpm
    pos = t0
    for i, (beats, mel, bass) in enumerate(tune):
        if mel is not None:
            place(buf, pan(music_box_note(mel, 0.9, g), -0.15), pos)
        if bass is not None:
            place(buf, pan(music_box_note(bass, 0.45, g), 0.2), pos)
        stretch = rit ** (i - rit_from + 1) if rit_from is not None and i >= rit_from else 1.0
        pos += beats * beat * stretch
    return pos


def theremin(t0, t1, notes, bpm, g):
    n = int((t1 - t0) * SR)
    tt = np.arange(n) / SR
    beat = 60.0 / bpm
    target = np.full(n, np.nan)
    age = np.zeros(n)
    gate = np.zeros(n)
    pos = 0.0
    for m, beats in notes:
        a, z = int(pos * SR), min(n, int((pos + beats * beat) * SR))
        if m is not None and z > a:
            target[a:z] = m
            gate[a:z] = 1.0
            age[a:z] = tt[a:z] - tt[a]
        pos += beats * beat
    first = target[~np.isnan(target)][0]
    idx = np.where(np.isnan(target), 0, np.arange(n))
    np.maximum.accumulate(idx, out=idx)
    target = np.where(np.isnan(target[idx]), first, target[idx])   # hold pitch through rests
    pitch = smooth(smooth(target, 0.075), 0.075)                     # portamento
    vib = 0.32 * np.minimum(1, age / 0.7) * np.sin(2 * np.pi * (5.6 + 0.3 * np.sin(2 * np.pi * 0.21 * tt)) * tt)
    f = hz(pitch + vib)
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = np.sin(ph) + 0.16 * np.sin(2 * ph) + 0.05 * np.sin(3 * ph)
    amp = smooth(gate, 0.11) * np.minimum(1, tt / 1.0) * np.minimum(1, (tt[-1] - tt) / 1.2)
    return y * amp


U_FORMANTS = ((330.0, 0.22, 1.0), (820.0, 0.20, 0.45), (2350.0, 0.18, 0.10))


def formant_gain(f):
    out = np.zeros_like(f, dtype=float)
    for fc, bw, a in U_FORMANTS:
        out += a * np.exp(-0.5 * (np.log2(np.maximum(f, 20.0) / fc) / bw) ** 2)
    return out


def moan(length, base_hz, fall, g):
    """A hollow 'oooo': three detuned voices through 'u' formants, plus breath."""
    n = int(length * SR)
    tt = np.arange(n) / SR
    u = tt / length
    semis = 2.0 * np.sin(np.pi * np.minimum(u * 1.4, 1.0)) - fall * u ** 1.6
    voice = np.zeros(n)
    for v, (cents, ph0) in enumerate(((-9, 0.0), (0, 2.1), (11, 4.0))):
        vib = 0.25 * np.sin(2 * np.pi * (4.8 + 0.4 * v) * tt + ph0) * np.minimum(1, tt / 1.0)
        f0 = base_hz * 2 ** ((semis + vib + cents / 100.0) / 12)
        ph = 2 * np.pi * np.cumsum(f0) / SR
        for k in range(1, 28):
            fk = k * f0
            voice += formant_gain(fk) * k ** -0.5 * (fk < 9000) * np.sin(k * ph + g.uniform(0, 2 * np.pi))
    hp = highpass(200)
    breath = ffilt(g.standard_normal(n), lambda f: formant_gain(f) * hp(f))
    y = peak1(voice) + 0.35 * peak1(breath)
    amp = np.sin(np.pi * np.clip(u, 0, 1)) ** 0.8 * (1 + 0.15 * np.sin(2 * np.pi * 0.7 * tt))
    return y * amp


def thunder(close, lp_hz, g, length=7.5):
    n = int(length * SR)
    tt = np.arange(n) / SR
    out = np.zeros((2, n))
    for ch in range(2):
        # Band-limit before normalising: brown noise keeps most of its power below 25 Hz,
        # which the final high-pass removes. The rolling texture sits in the low mids, so
        # the thunder still carries on small speakers; the sub layer gives it weight.
        mid = peak1(ffilt(colored(n, 1.0, int(g.integers(1 << 30))),
                          lambda f: lowpass(lp_hz, 2)(f) * highpass(40, 2)(f)))
        sub = peak1(ffilt(colored(n, 2.0, int(g.integers(1 << 30))),
                          lambda f: lowpass(90, 2)(f) * highpass(28, 2)(f)))
        r = 0.75 * mid + 0.4 * sub
        bumps = np.zeros(n)
        for _ in range(int(g.integers(6, 11))):
            c = 3.4 * g.uniform(0, 1) ** 1.6
            w = g.uniform(0.08, 0.5)
            bumps += g.uniform(0.3, 1.0) * np.exp(-0.5 * ((tt - c) / w) ** 2)
        out[ch] = r * (0.35 + bumps) * np.exp(-tt / 2.6)
    out = peak1(out)
    if close:                                    # a near strike tears before it rolls
        k = int(0.6 * SR)
        cr = ffilt(g.standard_normal(k), highpass(700, 1)) * np.exp(-np.arange(k) / SR / 0.08)
        crackle = np.zeros(k)
        for _ in range(40):
            j = int(g.uniform(0, 0.45) * SR)
            crackle[j:j + 60] += g.uniform(-1, 1)
        out[:, :k] += 0.5 * peak1(cr) + 0.2 * peak1(ffilt(crackle, highpass(1500, 1)))
    attack = np.minimum(1, tt / (0.006 if close else 0.3))
    return out * attack


def shimmer(g, length=4.0):
    n = int(length * SR)
    tt = np.arange(n) / SR
    y = np.zeros(n)
    for m in (88, 95, 100, 103):                 # E6 B6 E7 G7, slightly detuned
        f = float(hz(m)) * 2 ** (g.uniform(-15, 15) / 1200)
        y += np.sin(2 * np.pi * f * tt + g.uniform(0, 6.28)) * (1 + 0.5 * np.sin(2 * np.pi * g.uniform(3, 7) * tt))
    e = np.minimum(1, tt / 0.35) * np.exp(-np.maximum(tt - 0.35, 0) / 1.4)
    sub = np.sin(2 * np.pi * np.cumsum(38 + 10 * np.exp(-tt / 0.4)) / SR) * np.minimum(1, tt / 0.2) * np.exp(-tt / 1.2)
    return 0.6 * peak1(y) * e + 0.8 * sub


def thump(f, length=0.35):
    n = int(length * SR)
    x = np.arange(n) / SR
    return np.sin(2 * np.pi * np.cumsum(f * (1 + 0.6 * np.exp(-x / 0.03))) / SR) * np.exp(-x / 0.09) * np.minimum(1, x / 0.004)


def whoosh(g, length=1.8):
    n = int(length * SR)
    x = colored(n, 0.6, int(g.integers(1 << 30)))

    def sweep(tt, f):
        fc = 250.0 * 2 ** (3.2 * np.sin(np.pi * np.clip(tt / length, 0, 1)))
        return np.exp(-0.5 * (np.log2(np.maximum(f, 1.0) / fc) / 0.7) ** 2)
    y = peak1(stft_filter(x, sweep, nfft=2048, hop=512))
    y *= np.sin(np.pi * np.arange(n) / n) ** 2.2
    return pan(y, np.linspace(-0.85, 0.85, n))


def collapse(g):
    ns = int(1.6 * SR)                           # reverse swell into the hit
    ts = np.arange(ns) / SR
    sw = peak1(ffilt(colored(ns, 1.0, int(g.integers(1 << 30))), band(900, 1.2))) * (ts / 1.6) ** 3
    tone = sum(np.sin(2 * np.pi * float(hz(m)) * ts) for m in (45, 52, 57)) / 3 * (ts / 1.6) ** 2.5
    swell = 0.6 * sw + 0.5 * tone
    nb = int(3.0 * SR)                           # the boom
    tb = np.arange(nb) / SR
    boom = np.sin(2 * np.pi * np.cumsum(32 + 26 * np.exp(-tb / 0.25)) / SR) * np.exp(-tb / 1.1) * np.minimum(1, tb / 0.003)
    thud = peak1(ffilt(g.standard_normal(nb), lowpass(180, 2))) * np.exp(-tb / 0.18)
    hit = boom + 0.6 * thud
    nr = int(3.2 * SR)                           # the smoke rushing out
    tr = np.arange(nr) / SR
    rush = np.stack([peak1(ffilt(colored(nr, 1.0, int(g.integers(1 << 30))), band(1000, 0.9))) for _ in range(2)])
    rush *= np.minimum(1, tr / 0.12) * np.exp(-tr / 1.4)
    return swell, hit, rush


def limit(x, headroom_db, look=0.004, release=0.18):
    """Peak limiter. The ceiling sits headroom_db above the loud passages (90th percentile
    of 0.4 s RMS), so the thunder and the collapse stay the loudest moments while the
    peak-to-loudness ratio stays small enough for a linear loudnorm pass."""
    blk = int(0.4 * SR)
    rms = np.sqrt(np.mean(x[:, :len(x[0]) // blk * blk].reshape(2, -1, blk) ** 2, axis=(0, 2)))
    ceiling = np.percentile(rms, 90) * 10 ** (headroom_db / 20)
    step = int(0.001 * SR)                       # gain is computed per millisecond
    a = np.abs(x).max(0)
    nb = -(-len(a) // step)
    pk = np.pad(a, (0, nb * step - len(a))).reshape(nb, step).max(1)
    ahead = int(round(look / 0.001))
    pk = np.max(np.stack([np.roll(pk, -k) for k in range(ahead + 1)]), axis=0)
    want = np.minimum(1.0, ceiling / np.maximum(pk, 1e-12))
    gain = np.empty(nb)
    cur, rel = 1.0, np.exp(-0.001 / release)
    for i in range(nb):                          # instant attack (looked ahead), slow release
        cur = want[i] if want[i] < cur else want[i] + (cur - want[i]) * rel
        gain[i] = cur
    gs = np.interp(np.arange(len(a)), np.arange(nb) * step + step / 2, gain)
    red = 20 * np.log10(gain.min())
    print(f"  limiter: ceiling {20 * np.log10(ceiling):.1f} dBFS, most reduction {red:.1f} dB")
    return x * gs


def rustle(g, length):
    """Cloth stirring: soft bursts of band-passed noise."""
    n = int(length * SR)
    tt = np.arange(n) / SR
    x = ffilt(g.standard_normal(n), band(2600, 1.1))
    e = np.zeros(n)
    for _ in range(int(length * 2.2)):
        c, w = g.uniform(0.1, length - 0.2), g.uniform(0.05, 0.25)
        e += g.uniform(0.3, 1.0) * np.exp(-0.5 * ((tt - c) / w) ** 2)
    return peak1(x * e)


def rise_swell(g, length):
    """A low cluster with a minor-second rub and air that opens upward, under the rise."""
    n = int(length * SR)
    tt = np.arange(n) / SR
    u = tt / length
    tone = sum(np.sin(2 * np.pi * float(hz(m)) * 2 ** (g.uniform(-8, 8) / 1200) * tt + g.uniform(0, 6.28))
               for m in (33, 40, 45, 46)) / 4 * u ** 2
    air = peak1(stft_filter(colored(n, 1.0, int(g.integers(1 << 30))),
                            lambda tm, f: band(300 * 2 ** (2.5 * np.clip(tm / length, 0, 1)), 0.8)(f)))
    return 0.7 * tone + 0.5 * air * u ** 3


def puff(g):
    n = int(0.45 * SR)
    x = np.arange(n) / SR
    y = peak1(ffilt(g.standard_normal(n), band(1100, 0.9))) * np.minimum(1, x / 0.02) * np.exp(-x / 0.09)
    return y + 0.5 * np.sin(2 * np.pi * 140 * x) * np.exp(-x / 0.03)


# ----------------------------------------------------------------------------- the mix
def main():
    print(f"make_audio.py: {DUR:.2f} s at {SR} Hz")
    g = rng(2026)
    gpan, gdist, prop_pan = scene_track()
    dry = np.zeros((2, N))
    send = np.zeros((2, N))

    def add(sig, gain, wet):
        nonlocal dry, send
        dry += sig * gain
        send += sig * gain * wet

    # wind: a broad moving band plus a narrow howl that rides the gusts
    wind = np.zeros((2, N))
    for ch in range(2):
        def gtf(tt, f, ch=ch):
            gust = wander(310 + ch, 0.45, tt)
            fc = 420 * 2 ** (0.55 * np.sin(2 * np.pi * tt / 13.0 + ch) + 0.5 * (gust - 0.5))
            fh = 560 * 2 ** (0.9 * (wander(330 + ch, 0.3, tt) - 0.5))
            broad = np.exp(-0.5 * (np.log2(np.maximum(f, 1.0) / fc) / 0.85) ** 2)
            howl = np.exp(-0.5 * (np.log2(np.maximum(f, 1.0) / fh) / 0.06) ** 2)
            return 0.55 * broad + 2.2 * howl * gust ** 2
        wind[ch] = peak1(stft_filter(colored(N, 1.0, 300 + ch), gtf))
    wind_level = env([(0, .9), (8, .75), (10, .55), (22, .38), (38, .5), (45, .6), (50, .8), (DUR, .9)])
    add(wind * wind_level * (0.6 + 0.4 * wander(350, 0.35)), 0.30, 0.25)
    print("  wind")

    rumble = np.stack([peak1(ffilt(colored(N, 2.0, 400 + ch), lambda f: lowpass(110)(f) * highpass(22)(f))) for ch in range(2)])
    add(rumble * (0.7 + 0.3 * wander(410, 0.2)), 0.22, 0.1)
    print("  rumble")

    # music box: an original tune in A minor, 3/4; it returns at the end and winds down
    mb = np.zeros((2, N))
    a_start, _ = TM["music_box"][0]
    music_box(mb, a_start, [
        (1, 76, 69), (1, 81, None), (1, 84, None),
        (1, 83, 64), (1, 81, None), (1, 76, None),
        (1, 77, 62), (1, 76, None), (1, 75, None),
        (3, 76, 64),
    ], 100, g)
    b_start, _ = TM["music_box"][1]
    music_box(mb, b_start, [
        (1, 84, 69), (1, 83, None), (1, 81, None),
        (1, 80, 64), (1, 81, None), (1, 83, None),
        (1, 76, 62), (3, 69, None),
    ], 96, g, rit_from=4, rit=1.09)
    add(mb, 0.17, 0.55)
    print("  music box")

    # theremin over the drift
    th0, th1 = TM["theremin"]
    th = theremin(th0, th1, [
        (69, 2), (70, 1), (69, 1), (65, 2), (64, 1.5), (None, 0.5),
        (74, 2), (73, 1), (69, 1), (70, 2.5), (69, 2),
    ], 66, g)
    place_buf = np.zeros((2, N))
    place(place_buf, pan(th, -0.25), th0)
    add(place_buf, 0.15, 0.5)
    print("  theremin")

    # moans: panned and scaled by where the ghost is on screen
    near = np.clip((np.median(gdist) / gdist) ** 0.8, 0.4, 1.8)
    moans = np.zeros(N)
    for i, (m0, m1) in enumerate(TM["moans"]):
        last = i == len(TM["moans"]) - 1
        clip = moan(m1 - m0, 150.0 if not last else 165.0, 4.0 if not last else 9.0, g)
        a = int(m0 * SR)
        b = min(N, a + len(clip))
        moans[a:b] += clip[:b - a] * (0.75 + 0.25 * i / max(1, len(TM["moans"]) - 1))
    add(pan(moans * near, gpan), 0.42, 0.6)
    print("  moans")

    # lightning: thunder follows each flash by the travel time of the sound
    thun = np.zeros((2, N))
    ducks = np.ones(N)
    for L in TM["lightning"]:
        t0 = sec(L["frame"]) + L["thunder_delay_s"]
        clip = thunder(L["close"], 700 if L["close"] else 330, g)
        place(thun, clip * L["thunder_gain"], t0)
        ducks -= 0.45 * L["thunder_gain"] * env([(t0 - 0.1, 0), (t0 + 0.2, 1), (t0 + 3.0, 0.5), (t0 + 6.0, 0)])
        if L["close"]:                           # a held breath before the near strike
            tf = sec(L["frame"])
            ducks -= 0.75 * env([(tf - 1.0, 0), (tf - 0.5, 1), (t0, 1), (t0 + 0.5, 0)])
    dry *= np.clip(ducks, 0.15, 1.0)             # the wind and music dip under the thunder
    send *= np.clip(ducks, 0.15, 1.0)
    add(thun, 1.8, 0.3)
    print("  thunder")

    ev = np.zeros((2, N))
    st0, st1 = (sec(f) for f in TM["ghost"]["stir"])
    place(ev, pan(rustle(g, st1 - st0), float(gpan[int(st0 * SR)])) * 0.3, st0)
    r0 = sec(TM["ghost"]["rise"][0])
    place(ev, pan(rise_swell(g, sec(TM["ghost"]["eyes_on"]) - r0 + 0.3), 0.0) * 0.45, r0)
    place(ev, pan(shimmer(g), 0.0), sec(TM["ghost"]["eyes_on"]) - 0.2)
    hb0, hb1 = TM["heartbeat"]
    pos, k = hb0, 0
    while pos < hb1:
        bpm = 62 + 26 * (pos - hb0) / (hb1 - hb0)
        gain = 0.55 + 0.45 * (pos - hb0) / (hb1 - hb0)
        place(ev, thump(62.0) * gain, pos)
        place(ev, thump(52.0) * 0.7 * gain, pos + 0.13)
        pos += 60.0 / bpm
        k += 1
    place(ev, whoosh(g) * 0.9, sec(TM["whoosh"]) - 0.9)
    swell, hit, rush = collapse(g)
    t_hit = sec(TM["ghost"]["release"][0])
    place(ev, pan(swell, 0.0) * 0.55, t_hit - 1.6)
    place(ev, pan(hit, 0.0) * 1.0, t_hit)
    place(ev, rush * 0.45, t_hit + 0.05)
    for of in TM["pumpkins_out"]:
        place(ev, pan(puff(g), prop_pan.get(of, 0.0)) * 0.35, sec(of))
    add(ev, 1.0, 0.35)
    print(f"  events ({k} heartbeats)")

    # stone-hall reverb: decorrelated decaying noise per channel, highs die faster
    rt60, n_ir = 3.4, int(3.4 * 1.2 * SR)
    tir = np.arange(n_ir) / SR
    irs = []
    for ch in range(2):
        x = rng(77 + ch).standard_normal(n_ir)
        lo = ffilt(x, lowpass(1800, 1))
        ir = lo * np.exp(-6.91 * tir / rt60) + 0.5 * (x - lo) * np.exp(-6.91 * tir / (0.42 * rt60))
        ir *= np.minimum(1, tir / 0.012)
        ir = np.concatenate([np.zeros(int(0.022 * SR)), ir])
        irs.append(ir / np.sqrt(np.sum(ir ** 2)))
    wet = np.stack([fftconv(send[ch], irs[ch]) for ch in range(2)])
    mix = dry + 0.8 * wet
    print("  reverb")

    mix = np.stack([ffilt(mix[ch], highpass(25, 2)) for ch in range(2)])
    fade = env([(0, 0), (TM["fade_in_s"], 1), (DUR - TM["fade_out_s"], 1), (DUR, 0)])
    mix *= fade ** 1.5

    wav = os.path.splitext(OUT)[0] + ".wav"
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    ff = shutil.which("ffmpeg")
    target = "loudnorm=I=-16:TP=-1.5:LRA=18"

    def write_wav(x):
        pcm = np.clip(x + (rng(9).uniform(-.5, .5, x.shape) + rng(10).uniform(-.5, .5, x.shape)) / 32768, -1, 1)
        pcm = np.round(pcm * 32767).astype("<i2")
        with wave.open(wav, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.T.copy().tobytes())

    def loudnorm_json(args):
        p = subprocess.run(args, capture_output=True, text=True, check=True)
        return json.loads(p.stderr[p.stderr.rfind("{"):p.stderr.rfind("}") + 1])

    # loudnorm applies one fixed gain (linear mode) only while true peak minus loudness
    # stays under 14.5 dB; past that it rides the gain. Tighten the limiter until it fits.
    headroom = 12.0
    for attempt in range(4):
        out = limit(mix, headroom)
        out *= 0.89 / (np.abs(out).max() + 1e-12)
        write_wav(out)
        if WAV_ONLY or not ff:
            break
        m = loudnorm_json([ff, "-hide_banner", "-nostats", "-i", wav, "-af",
                           target + ":print_format=json", "-f", "null", "-"])
        plr = float(m["input_tp"]) - float(m["input_i"])
        if plr <= 14.0:
            break
        headroom -= plr - 13.6
        print(f"  peak-to-loudness {plr:.1f} dB; limiter headroom now {headroom:.1f} dB")
    print(f"  wrote {wav}")

    if WAV_ONLY or not ff:
        print("  FLAC step skipped (" + ("--wav-only" if WAV_ONLY else "no ffmpeg on PATH") + ")")
        return
    af = (target + ":measured_I={input_i}:measured_TP={input_tp}:measured_LRA={input_lra}:"
          "measured_thresh={input_thresh}:offset={target_offset}:linear=true:print_format=json,"
          "aresample=48000").format(**m)
    m2 = loudnorm_json([ff, "-y", "-hide_banner", "-nostats", "-i", wav, "-af", af,
                        "-c:a", "flac", "-sample_fmt", "s16", OUT])
    os.remove(wav)
    print(f"  wrote {OUT} (measured {m['input_i']} LUFS, LRA {m['input_lra']}; "
          f"{m2['normalization_type']} gain to {m2['output_i']} LUFS)")

main()
