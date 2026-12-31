"""Procedural offline music composer for Parsa (stdlib only, pure Python synthesis).

Creates original instrumental pieces (WAV, 22.05 kHz mono 16-bit) from a Persian/English
description: mood/genre, tempo, length and instrument hints.  No samples, no downloads,
no neural models - every note is synthesised on the CPU.
"""
from __future__ import annotations

import array
import io
import math
import random
import re
import sys
import wave

from . import creative
from .creative import CreativeError, _has, _norm, _seed_for

SR = 22050
TWO_PI = 2.0 * math.pi

_GENRES = {
    "sad": dict(fa="غمگین", scale=[0, 2, 3, 5, 7, 8, 10], root=57, bpm=68, prog=[0, 5, 2, 6],
                insts=["piano", "pad", "strings"], lead="piano", drums=False, energy=0),
    "happy": dict(fa="شاد", scale=[0, 2, 4, 5, 7, 9, 11], root=60, bpm=112, prog=[0, 4, 5, 3],
                  insts=["piano", "pluck", "bass", "drums", "pad"], lead="piano", drums=True, energy=2),
    "calm": dict(fa="آرام و لطیف", scale=[0, 2, 4, 5, 7, 9, 11], root=60, bpm=76, prog=[0, 5, 3, 4],
                 insts=["piano", "pad", "bass", "bell"], lead="piano", drums=False, energy=1),
    "epic": dict(fa="حماسی", scale=[0, 2, 3, 5, 7, 8, 10], root=50, bpm=92, prog=[0, 5, 2, 6],
                 insts=["strings", "brass", "pad", "bass", "drums"], lead="strings", drums=True, energy=2),
    "eastern": dict(fa="شرقی و سنتی", scale=[0, 1, 4, 5, 7, 8, 10], root=57, bpm=88, prog=[0, 3, 4, 0, 0, 1, 4, 3],
                    insts=["santur", "ney", "bass", "tombak", "pad"], lead="ney", drums=False, energy=1),
    "edm": dict(fa="الکترونیک", scale=[0, 2, 3, 5, 7, 8, 10], root=57, bpm=124, prog=[0, 5, 2, 6],
                insts=["synth", "pluck", "bass", "drums"], lead="synth", drums=True, energy=3),
    "lullaby": dict(fa="لالایی", scale=[0, 2, 4, 7, 9], root=60, bpm=60, prog=[0, 3, 2, 0],
                    insts=["bell", "pad", "piano"], lead="bell", drums=False, energy=0),
}
_GENRE_WORDS = [
    ("lullaby", ["لالایی", "خواب", "نینی", "کودک", "lullaby"]),
    ("sad", ["غمگین", "غم", "غمناک", "حزین", "دلتنگ", "دلتنگی", "هجران", "جدایی", "دلشکسته", "اندوه", "sad", "melancholy"]),
    ("epic", ["حماسی", "قهرمانی", "اکشن", "نبرد", "باشکوه", "عظیم", "epic", "heroic", "trailer"]),
    ("eastern", ["شرقی", "ایرانی", "سنتی", "اصیل", "کردی", "بختیاری", "عربی", "رمضان", "رمضانی", "شرق", "eastern", "oriental"]),
    ("edm", ["الکترونیک", "تکنو", "دنس", "دیجی", "کلاب", "رقص الکترونیک", "edm", "techno", "dance", "house", "club"]),
    ("happy", ["شاد", "شادی", "جشن", "عروسی", "تولد", "سرزنده", "خوشحال", "رقص", "happy", "joyful", "party"]),
    ("calm", ["آرام", "آرامش", "مدیتیشن", "ذن", "طبیعت", "باران", "مطالعه", "تمرکز", "امید", "لطیف", "رویایی",
              "پیانو", "ambient", "calm", "relax", "chill", "lofi", "lo-fi"]),
]
_INST_WORDS = [
    ("piano", ["پیانو", "piano"]),
    ("guitar", ["گیتار", "guitar"]),
    ("strings", ["ویولن", "کمانچه", "ویولنسل", "زهی", "سیم", "strings", "violin", "cello"]),
    ("flute", ["فلوت", "ساز بادی", "نی چوپان", "نی هفت بند", "flute", "ney", "nay"]),
    ("santur", ["سنتور", "قانون", "تار", "سه تار", "عود", "تنبور", "هارپ", "چنگ", "santur", "harp", "oud"]),
    ("synth", ["سینت", "سینتی سایزر", "سینتی سایز", "الکترونیک", "synth", "pad"]),
    ("bell", ["زنگ", "باکس موسیقی", "جعبه موسیقی", "ناقوس", "bell", "celesta", "music box"]),
    ("brass", ["شیپور", "ترومپت", "هورن", "برس", "brass", "trumpet", "horn"]),
    ("drums", ["درام", "طبل", "کوبیدن", "ضرب", "تنبک", "دف", "بیت", "درامز", "drums", "beat"]),
]
_INST_FA = {"piano": "پیانو", "guitar": "گیتار", "strings": "زهی", "flute": "نی", "santur": "سنتور", "synth": "سینت",
            "bell": "زنگ", "brass": "شیپور", "drums": "درام", "ney": "نی", "pluck": "پلاک", "pad": "پد", "bass": "بیس",
            "tombak": "تنبک", "tombak": "تنبک"}


def _freq(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def _parse(prompt: str, options: dict) -> dict:
    t = _norm(prompt)
    seed = _seed_for(prompt, options.get("seed"))
    rng = random.Random(seed ^ 0x3A17)
    genre = None
    for g, words in _GENRE_WORDS:
        if _has(t, words):
            genre = g
            break
    if genre is None:
        genre = rng.choice(["calm", "calm", "happy", "sad", "eastern", "edm"])
    gcfg = _GENRES[genre]
    explicit_insts = [k for k, words in _INST_WORDS if _has(t, words)]
    if re.search(r"(?:^|\s)نی(?=\s|$|،|\.)", t) and "flute" not in explicit_insts:
        explicit_insts.append("flute")
    bpm = float(gcfg["bpm"])
    if _has(t, ["تند", "سریع", "پرانرژی", "پرشور", "fast", "upbeat"]):
        bpm *= 1.16
    if _has(t, ["کند", "آهسته", "ملایم", "آرام", "slow"]):
        bpm *= 0.88
    m = re.search(r"(?:تمپو|ضرب|bpm|سرعت)\s*(\d{2,3})|(\d{2,3})\s*(?:bpm|ضرب)", t)
    if m:
        try:
            val = float(m.group(1) or m.group(2))
            if 45 <= val <= 190:
                bpm = val
        except Exception:
            pass
    bpm = max(48.0, min(170.0, bpm))
    duration = 24.0
    m = re.search(r"(\d{1,2})\s*ثانیه", t)
    if m:
        duration = float(m.group(1))
    if options.get("duration") is not None:
        try:
            duration = float(options["duration"])
        except Exception:
            pass
    duration = max(8.0, min(60.0, duration))
    # instruments: start from genre default and adjust with explicit hints
    insts = list(gcfg["insts"])
    drums = bool(gcfg["drums"])
    lead = gcfg["lead"]
    if explicit_insts:
        if any(k in ("piano", "pluck", "guitar", "bell", "santur", "synth", "strings", "flute", "brass") for k in explicit_insts):
            # keep rhythmic core (bass / pad) from the genre and add the requested melodic instruments
            core = [k for k in insts if k in ("bass", "pad", "tombak")]
            chosen = []
            for k in explicit_insts:
                key = "flute" if k == "flute" else k
                if key not in chosen:
                    chosen.append(key)
            insts = chosen + core
            lead_pref = [k for k in ("flute", "strings", "piano", "santur", "synth", "brass", "bell", "guitar", "pluck") if k in chosen]
            # prefer ney/flute/piano/strings as lead when present
            lead = lead_pref[0] if lead_pref else lead
            if genre == "eastern" and "flute" in insts and "ney" not in insts:
                insts.append("ney")
        if "drums" in explicit_insts:
            drums = True
            if genre in ("sad", "lullaby"):
                bpm = max(bpm, 78.0)
    if "drums" not in insts and drums and genre in ("happy", "epic", "edm"):
        insts.append("drums")
    if genre == "eastern" and ("drums" in explicit_insts) and "tombak" not in insts:
        insts.append("tombak")
    title = " ".join(str(prompt or "").split())[:70] or "قطعهٔ بی‌کلام"
    return {"genre": genre, "cfg": gcfg, "bpm": bpm, "duration": duration, "insts": insts, "drums": drums,
            "lead": lead, "seed": seed, "title": title, "prompt": " ".join(str(prompt or "").split())[:300]}


# ---------------------------------------------------------------------------
# Instruments
# ---------------------------------------------------------------------------
def _add_pad(buf, n, start, dur, freq, amp):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    w2 = w * 1.004
    atk = max(1, int(min(0.45, dur * 0.3) * SR))
    rel = max(1, int(min(0.55, dur * 0.35) * SR))
    sin = math.sin
    for i in range(ln):
        t = i / SR
        env = (i / atk) if i < atk else (1.0 if i < ln - rel else (ln - i) / rel)
        buf[s0 + i] += amp * env * (sin(w * i) + 0.7 * sin(w2 * i + 0.6) + 0.18 * sin(w * 0.5 * i))


def _add_piano(buf, n, start, dur, freq, amp, bright=1.0):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    sin, exp = math.sin, math.exp
    d1 = 2.4 + freq / 420.0
    atk = max(1, int(0.006 * SR))
    rel = max(1, int(0.09 * SR))
    for i in range(ln):
        e = exp(-d1 * i / SR)
        if e < 0.0012:
            break
        a = (i / atk) if i < atk else 1.0
        if i > ln - rel:
            a *= (ln - i) / rel
        v = sin(w * i) + 0.42 * bright * sin(2 * w * i) * exp(-3.2 * i / SR) \
            + 0.18 * bright * sin(3 * w * i) * exp(-5.5 * i / SR) + 0.07 * sin(4.02 * w * i) * exp(-8 * i / SR)
        buf[s0 + i] += amp * a * e * v


def _add_pluck(buf, n, start, dur, freq, amp, bright=1.0):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    sin, exp = math.sin, math.exp
    w2 = w * 1.003
    atk = max(1, int(0.003 * SR))
    rel = max(1, int(0.07 * SR))
    for i in range(ln):
        e = exp(-3.4 * i / SR)
        if e < 0.0015:
            break
        a = (i / atk) if i < atk else 1.0
        if i > ln - rel:
            a *= (ln - i) / rel
        v = (sin(w * i) + 0.55 * bright * sin(2.01 * w * i) * exp(-2.4 * i / SR)
             + 0.3 * bright * sin(3.02 * w * i) * exp(-4.5 * i / SR) + 0.16 * sin(4.03 * w * i) * exp(-6.5 * i / SR))
        buf[s0 + i] += amp * a * e * (v * 0.6 + 0.4 * (sin(w2 * i) + 0.4 * sin(2.01 * w2 * i) * exp(-2.4 * i / SR)) * exp(-3.4 * i / SR))


def _add_santur(buf, n, start, dur, freq, amp):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    sin, exp = math.sin, math.exp
    d = 3.8 + freq / 300.0
    atk = max(1, int(0.002 * SR))
    rel = max(1, int(0.05 * SR))
    for i in range(ln):
        e = exp(-d * i / SR)
        if e < 0.0015:
            break
        a = (i / atk) if i < atk else 1.0
        if i > ln - rel:
            a *= (ln - i) / rel
        v = (sin(w * i) + 0.5 * sin(1.004 * w * i) + 0.38 * sin(2.01 * w * i) * exp(-2.5 * i / SR)
             + 0.22 * sin(3.03 * w * i) * exp(-4 * i / SR) + 0.1 * sin(5.02 * w * i) * exp(-6 * i / SR))
        buf[s0 + i] += amp * a * e * v


def _add_ney(buf, n, start, dur, freq, amp, rng, breathy=1.0):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    sin, exp = math.sin, math.exp
    atk = max(1, int(0.055 * SR))
    rel = max(1, int(0.12 * SR))
    phase = 0.0
    ns = 12345 + int(start * 1000) % 99991
    vib_f = 5.1 + rng.random() * 0.5
    for i in range(ln):
        t = i / SR
        env = (i / atk) if i < atk else (1.0 if i < ln - rel else (ln - i) / rel)
        # gentle breath envelope + vibrato that grows after the attack
        vib = 1.0 + 0.011 * min(1.0, t / 0.45) * sin(TWO_PI * vib_f * t)
        phase += w * vib
        ns = (ns * 1103515245 + 12345) & 0x7FFFFFFF
        noise = (ns / 1073741824.0) - 1.0
        v = sin(phase) + 0.16 * sin(2 * phase + 0.4) * exp(-t * 2.2) + 0.09 * sin(3 * phase) * exp(-t * 4.0)
        buf[s0 + i] += amp * env * (v + 0.10 * breathy * noise * (0.4 + 0.6 * exp(-t * 9)))


def _add_strings(buf, n, start, dur, freq, amp, attack=0.12, bright=1.0):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    w2 = w * 1.005
    sin = math.sin
    atk = max(1, int(attack * SR))
    rel = max(1, int(min(0.25, dur * 0.3) * SR))
    for i in range(ln):
        t = i / SR
        env = (i / atk) if i < atk else (1.0 if i < ln - rel else (ln - i) / rel)
        vib = 1.0 + 0.0045 * min(1.0, t / 0.5) * sin(TWO_PI * 5.4 * t)
        ph = w * i * vib
        ph2 = w2 * i
        v = sin(ph) + 0.5 * bright * sin(2 * ph) + 0.33 * bright * sin(3 * ph) + 0.22 * bright * sin(4 * ph) \
            + 0.15 * bright * sin(5 * ph) + 0.10 * bright * sin(6 * ph)
        v2 = sin(ph2) + 0.45 * bright * sin(2 * ph2) + 0.25 * bright * sin(3 * ph2)
        buf[s0 + i] += amp * env * (v + 0.65 * v2) * 0.45


def _add_brass(buf, n, start, dur, freq, amp):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    sin, exp = math.sin, math.exp
    atk = max(1, int(0.045 * SR))
    rel = max(1, int(min(0.16, dur * 0.3) * SR))
    for i in range(ln):
        t = i / SR
        env = (i / atk) if i < atk else (1.0 if i < ln - rel else (ln - i) / rel)
        # brass brightness swells with the attack
        b = 0.55 + 0.45 * min(1.0, t / 0.18)
        v = sin(w * i) + b * (0.75 * sin(2 * w * i) + 0.5 * sin(3 * w * i) + 0.33 * sin(4 * w * i) + 0.2 * sin(5 * w * i))
        buf[s0 + i] += amp * env * v * 0.55


def _add_synth(buf, n, start, dur, freq, amp, rng=None):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    w2 = w * 1.007
    sin, exp = math.sin, math.exp
    atk = max(1, int(0.008 * SR))
    rel = max(1, int(min(0.12, dur * 0.3) * SR))
    for i in range(ln):
        env = (i / atk) if i < atk else (1.0 if i < ln - rel else (ln - i) / rel)
        e = exp(-1.3 * i / SR)
        v = sin(w * i) + 0.34 * sin(3 * w * i) + 0.2 * sin(5 * w * i) + 0.12 * sin(7 * w * i)
        v2 = 0.6 * (sin(w2 * i) + 0.34 * sin(3 * w2 * i) + 0.2 * sin(5 * w2 * i))
        buf[s0 + i] += amp * env * (0.45 + 0.55 * e) * (v + v2) * 0.5


def _add_bell(buf, n, start, dur, freq, amp):
    s0 = int(start * SR)
    ln = min(int(2.6 * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    sin, exp = math.sin, math.exp
    atk = max(1, int(0.004 * SR))
    for i in range(ln):
        t = i / SR
        e = exp(-2.3 * t)
        if e < 0.0015:
            break
        a = (i / atk) if i < atk else 1.0
        v = sin(w * i) + 0.5 * sin(2.0 * w * i) * exp(-1.5 * t) + 0.35 * sin(2.76 * w * i) * exp(-2.2 * t) \
            + 0.2 * sin(5.4 * w * i) * exp(-3.4 * t)
        buf[s0 + i] += amp * a * e * v * 0.6


def _add_bass(buf, n, start, dur, freq, amp):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    w = TWO_PI * freq / SR
    sin, exp = math.sin, math.exp
    atk = max(1, int(0.008 * SR))
    rel = max(1, int(min(0.08, dur * 0.25) * SR))
    for i in range(ln):
        t = i / SR
        env = (i / atk) if i < atk else (1.0 if i < ln - rel else (ln - i) / rel)
        e = 0.55 + 0.45 * exp(-2.6 * t)
        v = sin(w * i) + 0.32 * sin(2 * w * i) * exp(-2.5 * t) + 0.1 * sin(3 * w * i) * exp(-4 * t)
        buf[s0 + i] += amp * env * e * v


def _add_kick(buf, n, start, amp, style="normal"):
    s0 = int(start * SR)
    ln = min(int(0.26 * SR), n - s0)
    if ln <= 0:
        return
    sin, exp = math.sin, math.exp
    phase = 0.0
    f_hi, f_lo, dec = (135.0, 42.0, 15.0) if style != "soft" else (95.0, 48.0, 11.0)
    for i in range(ln):
        t = i / SR
        f = f_lo + (f_hi - f_lo) * exp(-t * 34.0)
        phase += TWO_PI * f / SR
        buf[s0 + i] += amp * exp(-dec * t) * sin(phase)


def _add_noise_hit(buf, n, start, amp, dur, decay, tone=None, hp=False, tone_amp=0.0):
    s0 = int(start * SR)
    ln = min(int(dur * SR), n - s0)
    if ln <= 0:
        return
    sin, exp = math.sin, math.exp
    ns = (1234567 + s0 * 7919) & 0x7FFFFFFF
    prev = 0.0
    for i in range(ln):
        t = i / SR
        e = exp(-decay * t)
        if e < 0.002:
            break
        ns = (ns * 1103515245 + 12345) & 0x7FFFFFFF
        r = (ns / 1073741824.0) - 1.0
        if hp:
            r, prev = r - prev, r
        v = r
        if tone is not None and tone_amp > 0:
            v += tone_amp * sin(TWO_PI * tone * t)
        buf[s0 + i] += amp * e * v


def _drum(buf, n, kind: str, start: float, amp: float, rng: random.Random):
    if kind == "kick":
        _add_kick(buf, n, start, amp)
    elif kind == "kick_soft":
        _add_kick(buf, n, start, amp * 0.7, "soft")
    elif kind == "snare":
        _add_noise_hit(buf, n, start, amp * 0.55, 0.2, 21.0, tone=185.0, tone_amp=0.55)
    elif kind == "hat":
        _add_noise_hit(buf, n, start, amp * 0.22, 0.07, 75.0, hp=True)
    elif kind == "openhat":
        _add_noise_hit(buf, n, start, amp * 0.2, 0.22, 15.0, hp=True)
    elif kind == "clap":
        for k in range(3):
            _add_noise_hit(buf, n, start + k * 0.012, amp * 0.28, 0.14, 34.0, tone=900.0, hp=True, tone_amp=0.05)
    elif kind == "dum":
        _add_kick(buf, n, start, amp * 0.95, "soft")
        _add_noise_hit(buf, n, start, amp * 0.12, 0.06, 45.0, hp=True)
    elif kind == "tek":
        _add_noise_hit(buf, n, start, amp * 0.35, 0.09, 60.0, tone=520.0, hp=True, tone_amp=0.35)


# ---------------------------------------------------------------------------
# Composition
# ---------------------------------------------------------------------------
def _chord(scale, deg, octave=0, notes=3):
    """Chord built by stacking scale thirds starting at scale degree index `deg`."""
    out = []
    ln = len(scale)
    for k in range(notes):
        idx = deg + 2 * k
        out.append(scale[idx % ln] + 12 * (idx // ln) + 12 * octave)
    return out


def _scale_note(scale, idx, root, octave=0):
    ln = len(scale)
    return root + scale[idx % ln] + 12 * (idx // ln) + 12 * octave


def compose(p: dict) -> bytes:
    cfg = p["cfg"]
    genre = p["genre"]
    scale = cfg["scale"]
    root = cfg["root"]
    insts = p["insts"]
    lead = p["lead"]
    rng = random.Random(p["seed"] ^ 0x77AA)
    energy = cfg["energy"]
    duration = p["duration"]
    bpm = p["bpm"]
    beat = 60.0 / bpm
    bar_s = beat * 4.0
    bars = max(2, min(64, int(round(duration / bar_s))))
    bpm_eff = bpm
    # keep the requested tempo honest: the clip length snaps to whole bars
    duration = bars * bar_s
    total_s = duration + 0.5
    n = int(total_s * SR)
    buf = [0.0] * n
    prog = cfg["prog"]
    pad_notes = 3
    chord7 = genre in ("calm", "sad", "edm", "lullaby")

    motif = None  # list of 32 eighth slots: (idx_offset or None, length)
    motif_bar_len = 16  # two bars of 8 eighth-slots each -> we generate one bar (8 slots) + repeat with variation

    def gen_motif_bar(chord_deg):
        """Return list of 8 slots: None (rest) or (scale_idx, hold_slots) for one bar."""
        slots = [None] * 8
        chord_degs = set()
        for k in range(3):
            chord_degs.add((chord_deg + 2 * k) % len(scale))
            chord_degs.add((chord_deg + 2 * k + len(scale)) % len(scale))  # upper octave equivalent
        i = 0
        cur = 5 + rng.choice([-1, 0, 1])  # scale index in the 'singing' register
        while i < 8:
            if genre == "calm" and i in (1, 5) and rng.random() < 0.25:
                i += 1
                continue
            if genre == "lullaby" and i in (2, 6) and rng.random() < 0.2:
                i += 1
                continue
            # rhythm: decide note length in eighth slots
            if energy >= 2:
                hold = 1 if rng.random() < 0.7 else 2
            elif energy == 1:
                hold = rng.choice([1, 2, 2])
            else:
                hold = rng.choice([2, 2, 3])
            if i in (0, 4):
                hold = min(2, hold) if energy >= 1 else hold
            if i + hold > 8:
                hold = 8 - i
            if i != 0 and rng.random() < (0.16 if energy >= 2 else 0.10):
                i += 1
                continue
            step = rng.choice([-2, -1, -1, 0, 1, 1, 2, 3])
            cur = max(3, min(11, cur + step))
            # snap to a chord tone near strong beats
            if i in (0, 4):
                for d in (0, 1, -1, 2, -2, 3, -3):
                    if (cur + d) % len(scale) in chord_degs:
                        cur = max(3, min(11, cur + d))
                        break
            slots[i] = (cur, hold)
            i += hold
        return slots

    for b in range(bars):
        t_bar = b * bar_s
        is_intro = (b == 0 and bars >= 6)
        is_outro = (b == bars - 1 and bars >= 5)
        sec_fade = 1.0
        if is_outro:
            sec_fade = 0.9
        if is_intro:
            sec_fade = 0.75
        chord_deg = prog[b % len(prog)]
        if is_outro:
            chord_deg = 0
        cnotes = _chord(scale, chord_deg, 0, 3)
        if chord7 and not is_outro:
            cnotes.append(scale[(chord_deg + 6) % len(scale)] + 12 * ((chord_deg + 6) // len(scale)))
        # ---------------- pad (sustained chord bed)
        if "pad" in insts:
            for k, off in enumerate(cnotes[:pad_notes + (1 if chord7 else 0)]):
                _add_pad(buf, n, t_bar, bar_s * (1.02 if not is_outro else 1.35), _freq(root + off + 12), 0.034 * sec_fade)
        if "strings" in insts:
            for k, off in enumerate(cnotes[:3]):
                _add_strings(buf, n, t_bar, bar_s * (0.98 if not is_outro else 1.4), _freq(root + off + 12), 0.05 * sec_fade)
        if "brass" in insts and not is_intro:
            for k, off in enumerate(cnotes[:3]):
                _add_brass(buf, n, t_bar + (0 if k == 0 else 0.0), bar_s * 0.48, _freq(root + off + 12), 0.048 * sec_fade)
                if energy >= 2 and "epic" in genre:
                    _add_brass(buf, n, t_bar + beat * 2.5, beat * 1.2, _freq(root + off + 12), 0.036 * sec_fade)
        # ---------------- rhythmic chord comping
        if "piano" in insts:
            if is_outro:
                for k, off in enumerate(cnotes[:4]):
                    _add_piano(buf, n, t_bar + k * 0.10, beat * 3.5, _freq(root + off + 24), 0.085 * sec_fade)
            elif genre == "happy":
                seq = [0, 1, 2, 3, 2, 1, 0, 2]
                for s in range(8):
                    off = cnotes[seq[s] % len(cnotes)]
                    _add_piano(buf, n, t_bar + s * beat * 0.5, beat * 1.3, _freq(root + off + 24), 0.07 * sec_fade, 1.15)
            elif genre == "calm":
                for q in range(4):
                    off = cnotes[(q * 2) % len(cnotes)]
                    _add_piano(buf, n, t_bar + q * beat, beat * 2.2, _freq(root + off + 24), 0.065 * sec_fade, 0.9)
            elif genre == "sad":
                for q in range(4):
                    off = cnotes[[0, 2, 1, 3][q] % len(cnotes)]
                    _add_piano(buf, n, t_bar + q * beat, beat * 2.6, _freq(root + off + 24), 0.072 * sec_fade, 0.85)
            else:
                for k, off in enumerate(cnotes[:3]):
                    _add_piano(buf, n, t_bar, bar_s * 0.92, _freq(root + off + 24), 0.05 * sec_fade, 0.9)
        if "pluck" in insts or "guitar" in insts:
            seq = [0, 1, 2, 3, 2, 1, 2, 1] if "pluck" in insts else [0, 1, 2, 1, 0, 1, 2, 1]
            if not is_outro:
                for s in range(8):
                    off = cnotes[seq[s] % len(cnotes)]
                    fn = _add_pluck if "pluck" in insts else _add_piano
                    fn(buf, n, t_bar + s * beat * 0.5, beat * 1.1, _freq(root + off + 24), 0.062 * sec_fade)
        if "santur" in insts and not is_outro:
            seq = [0, 2, 1, 2, 3, 2, 1, 2]
            for s in range(8):
                off = cnotes[seq[s] % len(cnotes)]
                _add_santur(buf, n, t_bar + s * beat * 0.5, beat * 1.2, _freq(root + off + 24), 0.07 * sec_fade)
        if "synth" in insts:
            if is_outro:
                for k, off in enumerate(cnotes[:3]):
                    _add_synth(buf, n, t_bar, beat * 3.6, _freq(root + off + 24), 0.075 * sec_fade)
            elif genre == "edm":
                seq = [0, 1, 2, 3, 2, 1, 3, 2]
                for s in range(16):
                    off = cnotes[seq[s % 8] % len(cnotes)]
                    _add_synth(buf, n, t_bar + s * beat * 0.25, beat * 0.55, _freq(root + off + 24), 0.05 * sec_fade)
            else:
                for k, off in enumerate(cnotes[:3]):
                    _add_synth(buf, n, t_bar + beat * (2 if k == 1 else 0), beat * 1.8, _freq(root + off + 24), 0.06 * sec_fade)
        if "bell" in insts:
            pattern = [0, 2, 1] if not is_outro else [0, 1, 2, 3]
            for q, slot in enumerate(pattern):
                off = cnotes[slot % len(cnotes)]
                when = t_bar + q * beat * (1.0 if not is_outro else 0.6)
                _add_bell(buf, n, when, 1.5, _freq(root + off + 36), 0.055 * sec_fade)
        # ---------------- bass
        if "bass" in insts and not is_intro:
            bass_off = scale[chord_deg % len(scale)] + 12 * (chord_deg // len(scale))
            f_bass = _freq(root - 12 + bass_off)
            if is_outro:
                _add_bass(buf, n, t_bar, beat * 3.4, f_bass, 0.17 * sec_fade)
            elif genre == "edm":
                for s in range(8):
                    oct_up = 12 if s in (3, 7) else 0
                    _add_bass(buf, n, t_bar + s * beat * 0.5, beat * 0.45, _freq(root - 12 + bass_off + oct_up), 0.19 * sec_fade)
            elif genre == "happy":
                pattern = [(0, 1.4), (1.5, 0.45), (2, 0.9), (3, 0.45), (3.5, 0.45)]
                for pos, ln in pattern:
                    _add_bass(buf, n, t_bar + pos * beat, ln * beat, f_bass, 0.17 * sec_fade)
            else:
                _add_bass(buf, n, t_bar, beat * 1.7, f_bass, 0.16 * sec_fade)
                if bars >= 8:
                    _add_bass(buf, n, t_bar + beat * 2.5, beat * 1.3, f_bass, 0.13 * sec_fade)
                _add_bass(buf, n, t_bar + beat * 3.5, beat * 0.45, f_bass * 1.5, 0.08 * sec_fade)
        # ---------------- drums
        if not is_intro and not is_outro:
            if "drums" in insts and p["drums"]:
                if genre == "edm":
                    for q in range(4):
                        _drum(buf, n, "kick", t_bar + q * beat, 0.38, rng)
                        _drum(buf, n, "openhat", t_bar + (q + 0.5) * beat, 0.26, rng)
                        _drum(buf, n, "hat", t_bar + (q + 0.25) * beat, 0.14, rng)
                        _drum(buf, n, "hat", t_bar + (q + 0.75) * beat, 0.14, rng)
                    _drum(buf, n, "clap", t_bar + beat, 0.32, rng)
                    _drum(buf, n, "clap", t_bar + 3 * beat, 0.32, rng)
                elif genre == "epic":
                    _drum(buf, n, "kick", t_bar, 0.4, rng)
                    _drum(buf, n, "kick", t_bar + beat * 2, 0.36, rng)
                    _drum(buf, n, "kick", t_bar + beat * 2.75, 0.26, rng)
                    _drum(buf, n, "snare", t_bar + beat, 0.3, rng)
                    _drum(buf, n, "snare", t_bar + beat * 3, 0.32, rng)
                    for s in range(8):
                        _drum(buf, n, "hat", t_bar + s * beat * 0.5, 0.13, rng)
                elif genre == "happy":
                    _drum(buf, n, "kick", t_bar, 0.34, rng)
                    _drum(buf, n, "kick", t_bar + beat * 2, 0.32, rng)
                    _drum(buf, n, "kick", t_bar + beat * 2.5, 0.18, rng)
                    _drum(buf, n, "snare", t_bar + beat, 0.24, rng)
                    _drum(buf, n, "snare", t_bar + beat * 3, 0.24, rng)
                    for s in range(8):
                        _drum(buf, n, "hat", t_bar + s * beat * 0.5, 0.14 if s % 2 else 0.08, rng)
                else:  # soft / other genres with requested drums
                    _drum(buf, n, "kick_soft", t_bar, 0.26, rng)
                    _drum(buf, n, "kick_soft", t_bar + beat * 2, 0.22, rng)
                    for s in range(4):
                        _drum(buf, n, "hat", t_bar + (s + 0.5) * beat, 0.09, rng)
                    if b % 2 == 1:
                        _drum(buf, n, "snare", t_bar + beat * 3, 0.12, rng)
            if "tombak" in insts:
                pat = [(0.0, "dum"), (0.5, "tek"), (1.0, "tek"), (1.5, "dum"), (2.0, "dum"), (2.5, "tek"),
                       (3.0, "tek"), (3.25, "tek"), (3.5, "dum"), (3.75, "tek")]
                for pos, kind in pat:
                    if pos in (0.0, 2.0):
                        _drum(buf, n, kind, t_bar + pos * beat, 0.3, rng)
                    else:
                        _drum(buf, n, kind, t_bar + pos * beat, 0.17, rng)
        # ---------------- lead melody
        if not is_intro and not is_outro:
            if motif is None:
                motif = gen_motif_bar(chord_deg)
            slots = motif if (b % 2 == 0) else gen_motif_bar(chord_deg)
            # vary the second bar a bit around the first motif
            for s_idx, cell in enumerate(slots):
                if cell is None:
                    continue
                idx, hold = cell
                # occasionally adapt repeated material to the current chord
                if b % 2 == 1 and s_idx in (0, 4):
                    idx = max(3, min(11, idx + rng.choice([-1, 0, 0, 1])))
                when = t_bar + s_idx * beat * 0.5
                d_note = min(hold * beat * 0.5 + 0.05, beat * 2.4)
                amp = 0.115 * sec_fade
                if genre == "eastern" and lead in ("ney", "flute", "santur"):
                    # grace note slide for a traditional feel
                    f0 = _freq(_scale_note(scale, idx - 1, root, 1))
                    f1 = _freq(_scale_note(scale, idx, root, 1))
                    if lead == "santur":
                        _add_ney(buf, n, when - beat * 0.06, beat * 0.12, f0, amp * 0.5, rng)
                        _add_santur(buf, n, when, d_note + 0.2, f1, amp)
                    else:
                        _add_ney(buf, n, when - beat * 0.06, beat * 0.12, f0, amp * 0.55, rng)
                        _add_ney(buf, n, when, d_note, f1, amp, rng)
                        if s_idx in (0, 4):
                            _add_santur(buf, n, when, beat * 0.8, _freq(_scale_note(scale, idx + 2, root, 1)), amp * 0.65)
                elif lead in ("piano",):
                    f = _freq(_scale_note(scale, idx, root, 1))
                    _add_piano(buf, n, when, d_note + 0.25, f, amp, 1.0)
                elif lead in ("strings",):
                    f = _freq(_scale_note(scale, idx, root, 1))
                    _add_strings(buf, n, when, d_note + 0.12, f, amp * 1.25, attack=0.06, bright=1.15)
                elif lead in ("flute", "ney"):
                    f = _freq(_scale_note(scale, idx, root, 1))
                    _add_ney(buf, n, when, d_note + 0.08, f, amp, rng)
                elif lead in ("synth", "pluck", "guitar"):
                    f = _freq(_scale_note(scale, idx, root, 1))
                    _add_synth(buf, n, when, d_note * 0.9, f, amp * 0.95)
                elif lead == "bell":
                    f = _freq(_scale_note(scale, idx, root, 1))
                    _add_bell(buf, n, when, d_note + 0.3, f, amp * 1.1)
                elif lead == "santur":
                    f = _freq(_scale_note(scale, idx, root, 1))
                    _add_santur(buf, n, when, d_note + 0.2, f, amp)
                elif lead == "brass":
                    f = _freq(_scale_note(scale, idx, root, 1))
                    _add_brass(buf, n, when, d_note, f, amp * 0.9)
                else:
                    f = _freq(_scale_note(scale, idx, root, 1))
                    _add_piano(buf, n, when, d_note + 0.2, f, amp, 1.0)
        elif is_intro:
            # hint of the melody in the intro (last beat)
            if bars >= 6 and "piano" in insts or lead in ("piano", "bell"):
                for k, off in enumerate(cnotes[:3]):
                    _add_piano(buf, n, t_bar + beat * (2 + k * 0.5), beat * 2.0, _freq(root + 24 + off), 0.055)
        elif is_outro:
            # final ringing tonic note
            f_end = _freq(root + 24)
            if lead in ("bell", "piano"):
                _add_bell(buf, n, t_bar + 0.02, 2.0, f_end, 0.09)
            _add_piano(buf, n, t_bar + beat * 0.5, beat * 3.0, f_end, 0.07)

    # ---------------- mix: short stereo-less echo + master fades + normalise
    d1 = int(beat * 0.75 * SR)
    d2 = int(beat * 1.5 * SR)
    if 0 < d1 < n:
        for i in range(n - 1, d1 - 1, -1):
            buf[i] += 0.13 * buf[i - d1]
    if 0 < d2 < n:
        for i in range(n - 1, d2 - 1, -1):
            buf[i] += 0.06 * buf[i - d2]
    fade_in = min(n, int(0.18 * SR))
    fade_out = min(n, int(min(1.6, duration * 0.15) * SR))
    peak = 0.0
    for i in range(n):
        v = buf[i]
        if i < fade_in:
            v *= i / fade_in
        if i >= n - fade_out:
            v *= max(0.0, (n - 1 - i) / fade_out)
        buf[i] = v
        a = v if v >= 0 else -v
        if a > peak:
            peak = a
    gain = (0.92 / peak) if peak > 1e-9 else 0.0
    pcm = array.array("h", (int(32767 * max(-1.0, min(1.0, v * gain))) for v in buf))
    if sys.byteorder == "big":
        pcm.byteswap()
    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    p["bpm_eff"] = bpm_eff
    p["bars"] = bars
    p["duration"] = duration
    return out.getvalue()


def generate_music(prompt: str, options: dict | None = None) -> dict:
    options = options or {}
    prompt = " ".join(str(prompt or "").split())
    if not prompt:
        raise CreativeError("برای ساختن آهنگ، حال‌وهوایش را بنویس؛ مثلاً «آرام و امیدوار با پیانو».")
    p = _parse(prompt, options)
    wav = compose(p)
    inst_names = []
    for k in p["insts"]:
        fa = _INST_FA.get(k, k)
        if fa not in inst_names:
            inst_names.append(fa)
    dur_txt = creative.num_fa(int(round(p["duration"])))
    bpm_txt = creative.num_fa(int(round(p.get("bpm_eff", p["bpm"]))))
    summary = f"آهنگ بی‌کلام {dur_txt} ثانیه‌ای · {p['cfg']['fa']} · تمپو {bpm_txt} · {'، '.join(inst_names[:5])}"
    msg = (f"آهنگ «{p['title']}» را ساختم: {summary}.\n\n"
           "این قطعه به‌صورت بداهه و کامل روی همین کامپیوتر ساخته و سینتِز شده (بدون اینترنت و بدون مدل موسیقی آماده). "
           "با دکمهٔ پخش گوش بده یا دانلودش کن؛ اگر خواستی تندتر، غمگین‌تر یا با ساز دیگری باشد، همان را در حالت «آهنگ» بنویس.")
    return {"type": "music", "mime": "audio/wav", "ext": "wav", "data": wav, "prompt": prompt,
            "title": prompt[:80], "summary": summary, "message": msg,
            "meta": {"genre": p["genre"], "genre_fa": p["cfg"]["fa"], "bpm": int(round(p.get("bpm_eff", p["bpm"]))),
                     "duration": round(p["duration"], 2), "instruments": p["insts"], "seed": p["seed"],
                     "prompt": p["prompt"]}}
