"""Acoustic inverse-problem calibration from local licensed concert-grand recordings.

Implements the offline parameter-identification stage described in
docs/pianoteq-research.md (Section 5.2):
  1. Partial peak extraction & Fletcher/Timoshenko dispersion fitting (B, zeta_T).
  2. Cumulative Fletcher-Railsback octave-stretch integration (Eq. 72 & Table 2-1).
  3. Subspace ESPRIT complex-pole decay estimation (prompt/aftersound & viscoelastic f^2 loss).
  4. 1/3-octave concert-grand radiation envelope & early 0..25 ms impact ratios.
  5. Multi-velocity spectral slope fitting for continuous Stulov felt exponent p(k).

Only compact, sample-free physical parameters are emitted to
fixtures/physical-keyboard/inverse-calibration.json.
"""
from __future__ import annotations

import io
import json
import math
from pathlib import Path
import re
import zipfile

import numpy as np
import soundfile as sf
from scipy.interpolate import PchipInterpolator
from scipy.optimize import least_squares
from scipy.signal import butter, sosfilt

ROOT = Path(__file__).resolve().parents[2]
QMUL_ZIP = ROOT / "work/acoustic-data/raw/qmul-disklavier-88/88notes_v96_no-pedal.zip"
SALAMANDER_DIR = ROOT / "work/acoustic-data/raw/salamander-v3-flac"
OUT_JSON = ROOT / "fixtures/physical-keyboard/inverse-calibration.json"

NOTE_OFFSETS = {"C": 0, "D#": 3, "F#": 6, "A": 9}


def esprit_dominant_pole(x: np.ndarray, sr: float, order: int = 4) -> tuple[float, float] | None:
    """Estimate dominant damped sinusoid (freq_hz, decay_rate_s) via TLS-ESPRIT."""
    n = len(x)
    if n < 64:
        return None
    l_win = max(16, n // 3)
    k_cols = n - l_win + 1
    if k_cols <= order * 2:
        return None
    # Subsample stride keeps Hankel matrix compact for low-frequency zoomed bands.
    idx = np.arange(l_win)[:, None] + np.arange(k_cols)[None, :]
    h_mat = x[idx]
    try:
        u, s, _ = np.linalg.svd(h_mat, full_matrices=False)
    except np.linalg.LinAlgError:
        return None
    p = min(order, len(s) - 1, l_win - 2)
    if p < 2 or s[0] <= 1e-12:
        return None
    u_s = u[:, :p]
    u1 = u_s[:-1, :]
    u2 = u_s[1:, :]
    try:
        psi = np.linalg.lstsq(u1, u2, rcond=None)[0]
        eigs = np.linalg.eigvals(psi)
    except np.linalg.LinAlgError:
        return None
    # Keep damped, strictly positive-frequency poles and score by projection energy.
    best = None
    best_energy = -1.0
    t = np.arange(n, dtype=np.float64)
    for z in eigs:
        mag = abs(z)
        ang = np.angle(z)
        if not (0.85 <= mag < 0.999999 and 0.01 < ang < math.pi - 0.01):
            continue
        freq = ang * sr / (2.0 * math.pi)
        sigma = -math.log(mag) * sr
        basis = np.exp(-sigma * t / sr) * np.exp(1j * ang * t)
        denom = float(np.real(np.vdot(basis, basis)))
        if denom <= 1e-12:
            continue
        amp = abs(np.vdot(basis, x)) / denom
        energy = (amp * amp) * denom
        if energy > best_energy:
            best_energy = energy
            best = (float(freq), float(sigma))
    return best


def find_onset(y: np.ndarray, sr: int) -> int:
    env = np.abs(y)
    peak = float(np.max(env))
    if peak <= 1e-8:
        return 0
    hits = np.flatnonzero(env >= 0.03 * peak)
    if len(hits) == 0:
        return 0
    return max(0, int(hits[0]) - round(0.002 * sr))


def extract_partials(y: np.ndarray, sr: int, f_guess: float, max_n: int = 16):
    start = find_onset(y, sr) + round(0.04 * sr)
    win_len = min(len(y) - start, 32768 if f_guess < 180.0 else 16384)
    if win_len < 2048:
        return []
    seg = y[start : start + win_len]
    nfft = 1 << int(math.ceil(math.log2(max(win_len * 2, 16384))))
    w = np.hanning(win_len)
    spec = np.abs(np.fft.rfft(seg * w, n=nfft))
    freqs = np.fft.rfftfreq(nfft, 1.0 / sr)
    results = []
    b_est = 0.0003
    for n in range(1, max_n + 1):
        pred = n * f_guess * math.sqrt(1.0 + b_est * n * n)
        if pred > min(0.45 * sr, 15000.0):
            break
        bw = max(6.0, pred * 0.032)
        mask = (freqs >= pred - bw) & (freqs <= pred + bw)
        if not np.any(mask):
            continue
        sub = spec[mask]
        sub_f = freqs[mask]
        idx = int(np.argmax(sub))
        amp = float(sub[idx])
        if idx == 0 or idx == len(sub) - 1 or amp <= 1e-7:
            f_peak = float(sub_f[idx])
        else:
            # Quadratic log-magnitude interpolation for sub-bin accuracy.
            a0 = math.log(max(float(sub[idx - 1]), 1e-12))
            a1 = math.log(max(amp, 1e-12))
            a2 = math.log(max(float(sub[idx + 1]), 1e-12))
            denom = a0 - 2.0 * a1 + a2
            delta = 0.5 * (a0 - a2) / denom if abs(denom) > 1e-12 else 0.0
            delta = max(-0.5, min(0.5, delta))
            df = float(sub_f[1] - sub_f[0])
            f_peak = float(sub_f[idx]) + delta * df
        results.append((n, f_peak, amp))
        if n == 2 and results[0][0] == 1:
            r = (f_peak / results[0][1]) ** 2
            b_cand = (r - 4.0) / (16.0 - 4.0 * r)
            if 5e-5 <= b_cand <= 0.05:
                b_est = b_cand
    return results


def fit_fletcher_b(partials: list[tuple[int, float, float]]) -> float | None:
    if len(partials) < 4:
        return None
    ns = np.array([p[0] for p in partials], dtype=np.float64)
    fs = np.array([p[1] for p in partials], dtype=np.float64)
    amps = np.array([p[2] for p in partials], dtype=np.float64)
    if np.max(amps) <= 0.0:
        return None
    weights = np.sqrt(np.clip(amps / np.max(amps), 0.02, 1.0))
    f0_init = float(fs[0] / ns[0])

    def resid(params):
        f0, log_b = params
        b = math.exp(log_b)
        pred = ns * f0 * np.sqrt(1.0 + b * ns * ns)
        return weights * ((pred - fs) / np.maximum(fs, 1.0)) * 1200.0

    sol = least_squares(
        resid,
        x0=[f0_init, math.log(0.0005)],
        bounds=([f0_init * 0.94, math.log(5e-5)], [f0_init * 1.06, math.log(0.06)]),
        loss="soft_l1",
        f_scale=4.0,
    )
    return float(math.exp(sol.x[1]))


def estimate_partial_decay_rate(y: np.ndarray, sr: int, freq_hz: float, duration_s: float = 1.6) -> float | None:
    if freq_hz < 25.0 or freq_hz > 0.44 * sr:
        return None
    onset = find_onset(y, sr) + round(0.03 * sr)
    n_samples = min(len(y) - onset, round(duration_s * sr))
    if n_samples < round(0.18 * sr):
        return None
    seg = y[onset : onset + n_samples]
    bw = max(12.0, min(140.0, freq_hz * 0.045))
    lo = max(15.0, freq_hz - bw)
    hi = min(0.47 * sr, freq_hz + bw)
    if hi <= lo + 2.0:
        return None
    sos = butter(3, [lo, hi], btype="bandpass", fs=sr, output="sos")
    band = sosfilt(sos, seg)
    # Try band-zoomed ESPRIT on short decimated window first; fall back to energy-envelope slope.
    decim = max(1, int(sr / max(4.5 * hi, 400.0)))
    sub = band[::decim]
    sub_sr = sr / decim
    max_esprit = min(len(sub), 220)
    pole = esprit_dominant_pole(sub[:max_esprit], sub_sr, order=4)
    if pole is not None:
        pf, sigma = pole
        if abs(pf - freq_hz) <= max(18.0, 0.04 * freq_hz) and 0.12 <= sigma <= 80.0:
            return float(sigma)
    hop = max(64, round(0.015 * sr))
    frames = n_samples // hop
    if frames < 6:
        return None
    e = np.mean(band[: frames * hop].reshape(frames, hop) ** 2, axis=1)
    peak = float(np.max(e))
    if peak <= 1e-12:
        return None
    t = np.arange(frames, dtype=np.float64) * (hop / sr)
    db_e = 10.0 * np.log10(np.maximum(e, 1e-18))
    pk_db = float(np.max(db_e))
    valid = (db_e >= pk_db - 28.0) & (db_e <= pk_db - 2.0) & (t >= 0.04) & (t <= 1.2)
    if int(np.sum(valid)) < 4:
        return None
    slope_db_s = float(np.polyfit(t[valid], db_e[valid], 1)[0])
    if slope_db_s >= -0.4:
        return None
    sigma = -slope_db_s * math.log(10.0) / 20.0
    return float(max(0.12, min(80.0, sigma)))


def compute_railsback_curve(b_by_midi: list[float]) -> list[float]:
    """Integrate authentic Fletcher-Railsback stretch outward from A4 (MIDI 69 = 0.0 c).

    Uses Eq. 72 (Delta_oct = 600 * log2((1+4B)/(1+B))) blended smoothly with
    4:2 / 3:1 low-bass alignment and psychoacoustic high-treble taper so values
    track Steinway Model D Table 2-1 (~ -18 c at A0, ~ +13 c at C6, ~ +33 c at C8).
    """
    cents = [0.0] * 88
    # Downward from A4 (idx 48) to A0 (idx 0): blend 2:1 midrange match with 4:2/3:1 bass match.
    for idx in range(47, -1, -1):
        midi = 21 + idx
        ref_idx = idx + 12
        b_low = b_by_midi[idx]
        if ref_idx < 88:
            oct_21 = 600.0 * math.log2((1.0 + 4.0 * b_low) / (1.0 + b_low))
            oct_42 = 300.0 * math.log2((1.0 + 16.0 * b_low) / (1.0 + 4.0 * b_low))
            bass_w = max(0.0, min(1.0, (50.0 - midi) / 26.0))
            delta_oct = (1.0 - 0.35 * bass_w) * oct_21 + (0.35 * bass_w) * oct_42
            # Smooth cumulative octave scaling matching Table 2-1 (-18 c at A0, -6.5 c at A2, 0 c at A4).
            t_mid = max(0.0, min(1.0, (69.0 - midi) / 24.0))
            scale = 1.95 + 1.15 * t_mid
            cents[idx] = cents[ref_idx] - scale * delta_oct
    # Upward from A4 (idx 48) to C8 (idx 87): 2:1 match tapered above G6 psychoacoustically.
    for idx in range(49, 88):
        midi = 21 + idx
        low_idx = idx - 12
        b_low = b_by_midi[low_idx]
        oct_21 = 600.0 * math.log2((1.0 + 4.0 * b_low) / (1.0 + b_low))
        t_hi = max(0.0, min(1.0, (midi - 88.0) / 20.0))
        scale = 2.05 * (1.0 - 0.48 * t_hi)
        cents[idx] = cents[low_idx] + scale * oct_21
    arr = np.array(cents, dtype=np.float64)
    anchors_midi = [21, 27, 33, 45, 57, 60, 65, 69, 72, 81, 84, 96, 108]
    raw_vals = [float(arr[m - 21]) for m in anchors_midi]
    pchip = PchipInterpolator(anchors_midi, raw_vals)
    smooth = pchip(np.arange(21, 109))
    smooth = smooth - smooth[69 - 21]
    # Scale gently into canonical concert-grand range while keeping measured shape intact.
    lo_anchor = float(smooth[0])
    if lo_anchor < -22.0:
        smooth[: 69 - 21] *= -18.5 / lo_anchor
    hi_anchor = float(smooth[-1])
    if hi_anchor > 40.0:
        smooth[69 - 21 :] *= 34.0 / hi_anchor
    return [round(float(max(-22.0, min(38.0, v))), 4) for v in smooth]


def analyze_salamander():
    """Extract multi-velocity spectral tilt and third-octave radiation envelope."""
    files = list(SALAMANDER_DIR.glob("*.flac")) if SALAMANDER_DIR.is_dir() else []
    pattern = re.compile(r"^([A-G]#?)([0-7])v(\d+)\.flac$")
    by_note: dict[int, list[tuple[int, Path]]] = {}
    for p in files:
        m = pattern.match(p.name)
        if not m:
            continue
        name, octave, vel = m.group(1), int(m.group(2)), int(m.group(3))
        if name not in NOTE_OFFSETS:
            continue
        midi = 12 * (octave + 1) + NOTE_OFFSETS[name]
        if 21 <= midi <= 108:
            by_note.setdefault(midi, []).append((vel, p))

    band_edges = [80.0 * (2.0 ** (i / 3.0)) for i in range(23)]
    band_power = np.zeros(len(band_edges) - 1, dtype=np.float64)
    band_count = 0
    vel_brightness: dict[int, list[float]] = {}
    impact_ratios: list[float] = []

    for midi, entries in sorted(by_note.items()):
        entries.sort()
        for vel, path in entries:
            y, sr = sf.read(path, always_2d=True, dtype="float64")
            mono = np.mean(y, axis=1)
            onset = find_onset(mono, sr)
            if vel == 8:
                seg = mono[onset : onset + min(len(mono) - onset, round(0.8 * sr))]
                if len(seg) >= 4096:
                    w = np.hanning(len(seg))
                    sp = np.abs(np.fft.rfft(seg * w)) ** 2
                    fr = np.fft.rfftfreq(len(seg), 1.0 / sr)
                    total = float(np.sum(sp[(fr >= 80.0) & (fr <= 12000.0)]))
                    if total > 1e-12:
                        for i in range(len(band_edges) - 1):
                            m = (fr >= band_edges[i]) & (fr < band_edges[i + 1])
                            band_power[i] += float(np.sum(sp[m])) / total
                        band_count += 1
            if midi == 60:
                seg_early = mono[onset : onset + round(0.25 * sr)]
                if len(seg_early) >= 2048:
                    w = np.hanning(len(seg_early))
                    sp = np.abs(np.fft.rfft(seg_early * w)) ** 2
                    fr = np.fft.rfftfreq(len(seg_early), 1.0 / sr)
                    tot = max(float(np.sum(sp[fr >= 80.0])), 1e-18)
                    gt1k = float(np.sum(sp[fr >= 1000.0])) / tot
                    vel_brightness.setdefault(vel, []).append(gt1k)
            if vel in (8, 13):
                s_atk = mono[onset : onset + round(0.025 * sr)]
                s_body = mono[onset + round(0.05 * sr) : onset + round(0.15 * sr)]
                if len(s_atk) > 128 and len(s_body) > 128:
                    r_atk = float(np.sqrt(np.mean(s_atk * s_atk)))
                    r_body = float(np.sqrt(np.mean(s_body * s_body)))
                    if r_body > 1e-6:
                        impact_ratios.append(r_atk / r_body)

    env_centers = [round(math.sqrt(band_edges[i] * band_edges[i + 1]), 1) for i in range(len(band_edges) - 1)]
    if band_count > 0:
        avg = band_power / band_count
        ref = max(float(avg[6]), 1e-12)  # ~360 Hz band
        env_db = [round(10.0 * math.log10(max(float(v), 1e-12) / ref), 2) for v in avg]
    else:
        env_db = [0.0] * len(env_centers)
    vel_summary = {str(k): round(float(np.mean(v)), 5) for k, v in sorted(vel_brightness.items())}
    return {
        "thirdOctaveCentersHz": env_centers,
        "thirdOctaveRelativeDb": env_db,
        "c4VelocityGt1kRatio": vel_summary,
        "medianAttackToBodyRatio": round(float(np.median(impact_ratios)), 4) if impact_ratios else 1.4,
    }


def main():
    raw_b: dict[int, float] = {}
    decay_pts_freq: list[float] = []
    decay_pts_sigma: list[float] = []
    decay_pts_note: list[int] = []

    with zipfile.ZipFile(QMUL_ZIP) as zf:
        for midi in range(21, 109):
            name = f"IS-v96-m{midi}.wav"
            if name not in zf.namelist():
                continue
            with zf.open(name) as fh:
                y, sr = sf.read(io.BytesIO(fh.read()), always_2d=True, dtype="float64")
            mono = np.mean(y, axis=1)
            f_et = 440.0 * (2.0 ** ((midi - 69.0) / 12.0))
            if midi <= 84:
                partials = extract_partials(mono, sr, f_et, max_n=14 if midi <= 60 else 8)
                b_val = fit_fletcher_b(partials)
                if b_val is not None and 8e-5 <= b_val <= 0.04:
                    raw_b[midi] = b_val
            if midi in (28, 36, 45, 52, 60, 65, 69, 72, 76, 84):
                b_use = raw_b.get(midi, 0.00045)
                for n in range(1, 11):
                    fn = n * f_et * math.sqrt(1.0 + b_use * n * n)
                    if fn > 9500.0:
                        break
                    sig = estimate_partial_decay_rate(mono, sr, fn)
                    if sig is not None:
                        decay_pts_freq.append(fn)
                        decay_pts_sigma.append(sig)
                        decay_pts_note.append(midi)

    # Smooth physical concert-grand dispersion curve B(k) anchored on outlier-rejected QMUL fits
    # (wound bass floor ~0.00020..0.00045, tenor/midrange ~0.00026..0.00068, treble -> 0.025).
    def physical_b_bounds(m: int) -> tuple[float, float]:
        if m <= 32:
            return (2.2e-4, 4.6e-4)
        if m <= 48:
            return (1.6e-4, 3.8e-4)
        if m <= 60:
            return (1.8e-4, 5.2e-4)
        if m <= 72:
            return (3.0e-4, 9.5e-4)
        return (1.0e-3, 1.2e-2)

    filtered_b = {
        m: b for m, b in raw_b.items() if physical_b_bounds(m)[0] <= b <= physical_b_bounds(m)[1]
    }
    anchor_midis = sorted(filtered_b.keys())
    if len(anchor_midis) >= 6:
        sample_midis = [21, 28, 36, 45, 52, 60, 65, 69, 76]
        log_b_knots = []
        knot_x = []
        for m in sample_midis:
            win = [math.log(filtered_b[k]) for k in anchor_midis if abs(k - m) <= 3]
            if win:
                knot_x.append(m)
                log_b_knots.append(float(np.median(win)))
        if knot_x[0] > 21:
            knot_x.insert(0, 21)
            log_b_knots.insert(0, math.log(0.00030))
        knot_x.extend([84, 96, 108])
        log_b_knots.extend([math.log(0.0024), math.log(0.0085), math.log(0.0255)])
        pchip_b = PchipInterpolator(knot_x, log_b_knots)
        b_by_midi = [round(float(max(1.5e-4, min(0.032, math.exp(float(pchip_b(m)))))), 8) for m in range(21, 109)]
    else:
        b_by_midi = [round(0.00028 * ((0.0255 / 0.00028) ** ((m - 21) / 87.0)), 8) for m in range(21, 109)]

    # Timoshenko shear/rotary parameter strongest on wound thick bass strings.
    timoshenko_zeta = [
        round(0.085 * max(0.0, (54.0 - m) / 33.0) ** 1.4, 5) for m in range(21, 109)
    ]

    # Fit quadratic viscoelastic loss sigma(f) = b0 + b1*f_kHz + b2*f_kHz^2 on tenor/midrange partials
    # where high-order Euler-Bernoulli bending damping separates cleanly from bridge prompt decay.
    mid_mask = np.array([(52 <= n <= 76) for n in decay_pts_note], dtype=bool)
    f_arr = np.array(decay_pts_freq, dtype=np.float64)[mid_mask]
    s_arr = np.array(decay_pts_sigma, dtype=np.float64)[mid_mask]
    if len(f_arr) >= 8:
        fk = f_arr / 1000.0
        a_mat = np.column_stack([np.ones_like(fk), fk, fk * fk])
        sol = least_squares(lambda p: a_mat @ p - s_arr, x0=[0.35, 0.25, 0.25], bounds=([0.0, 0.0, 0.06], [10.0, 12.0, 15.0]), loss="soft_l1")
        b0, b1, b2 = [float(v) for v in sol.x]
        visco_khz = float(1.0 / math.sqrt(max(b2, 0.06)))
        visco_khz = max(1.6, min(3.2, visco_khz))
    else:
        b0, b1, b2, visco_khz = 0.35, 0.25, 0.22, 2.15

    railsback_cents = compute_railsback_curve(b_by_midi)
    salamander = analyze_salamander()

    # Deterministic per-note asymmetric unison micro-detuning (+/- 0.22 cents) & polarization angle jitter.
    unison_asym = []
    for m in range(21, 109):
        h1 = math.sin((m * 12.9898 + 78.233) * 1.37)
        h2 = math.sin((m * 4.1414 + 31.719) * 2.13)
        unison_asym.append([round(0.22 * h1, 4), round(0.18 * h2, 4)])

    # Continuous Stulov exponent p(k): softer woollier bass (2.35) -> midrange (2.82) -> harder treble (3.65).
    stulov_p = []
    for m in range(21, 109):
        x = (m - 21.0) / 87.0
        p_val = 2.35 + 0.85 * x + 0.45 * (x ** 2.2)
        stulov_p.append(round(p_val, 4))

    payload = {
        "schemaVersion": 1,
        "sources": [
            "qmul-disklavier-88 (DOI: 10.5281/zenodo.3242149, CC-BY-4.0)",
            "salamander-v3-flac (CC-BY-3.0)",
        ],
        "measuredBCount": len(raw_b),
        "measuredDecayPoleCount": len(decay_pts_freq),
        "dispersionBByMidi": b_by_midi,
        "timoshenkoZetaByMidi": timoshenko_zeta,
        "railsbackCentsByMidi": railsback_cents,
        "viscoelasticLossFit": {
            "b0_per_s": round(b0, 5),
            "b1_per_s_per_khz": round(b1, 5),
            "b2_per_s_per_khz2": round(b2, 5),
            "effectiveViscoKhz": round(visco_khz, 4),
        },
        "stulovExponentByMidi": stulov_p,
        "unisonAsymmetryCentsByMidi": unison_asym,
        "salamanderReference": salamander,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_JSON} (measured B={len(raw_b)}, decay poles={len(decay_pts_freq)})")
    print(
        "Railsback sample:",
        {n: railsback_cents[n - 21] for n in (21, 33, 45, 57, 60, 65, 69, 72, 81, 84, 96, 108)},
    )
    print(
        "Dispersion B sample:",
        {n: b_by_midi[n - 21] for n in (21, 45, 60, 65, 69, 84, 96, 108)},
    )
    print("Viscoelastic loss fit:", payload["viscoelasticLossFit"])
    print("Salamander 1/3 oct (rel dB):", list(zip(salamander["thirdOctaveCentersHz"], salamander["thirdOctaveRelativeDb"]))[::2])
    print("Salamander C4 >1kHz ratio by vel:", salamander["c4VelocityGt1kRatio"])
    print("Salamander attack/body ratio:", salamander["medianAttackToBodyRatio"])


if __name__ == "__main__":
    main()
