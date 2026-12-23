"""Measure passive transfer to a silently held key and the resulting stereo change."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from scipy.signal import butter, sosfilt


RATE = 48000
BLOCK = 96
SHIFTS_MS = (-5, 0, 5)
HEADER = "endFrame,driverInputJ,driverJ,boardJ,receiverJ,receiverWorkJ,damperLift,systemErrorJ"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def level(ratio):
    return float(10 * np.log10(ratio)) if ratio > 0 else None


def power(x):
    return float(np.mean(x**2))


def trace_metrics(trace, held):
    if (trace.shape != (750, 8) or not np.isfinite(trace).all()
            or not np.array_equal(trace[:, 0], np.arange(BLOCK, 72001, BLOCK))):
        raise ValueError("bad receiver trace")
    if np.any(trace[:50, 1:6]) or np.any(trace[:, 1:5] < 0):
        raise ValueError("negative energy or nonzero state before the driver strike")
    if not np.all(trace[50:, 6] == int(held)):
        raise ValueError("the receiver damper did not follow the silent-key control")
    energy = float(trace[:, 1].max())
    if energy <= 0:
        raise ValueError("missing hammer input")
    receiver = trace[:, 4]
    late = (trace[:, 0] > 36000) & (trace[:, 0] <= 69600)
    return dict(inputJ=energy, driverMaxJ=float(trace[:, 2].max()),
                boardMaxJ=float(trace[:, 3].max()), receiverMaxJ=float(receiver.max()),
                receiverMaxDb=level(receiver.max()/energy),
                receiverTailOverInputDb=level(receiver[late].mean()/energy),
                receiverNetWorkJ=float(trace[-1, 5]),
                maxSystemErrorJ=float(abs(trace[:, 7]).max()))


def stereo_measurement(rest, held, spectrum_note=None):
    signals = []
    for x in (rest, held):
        if x.shape != (72000, 2) or not np.isfinite(x).all() or np.any(x[:4800]):
            raise ValueError("expected 1.5 s of stereo with a silent 100 ms lead-in")
        signals.append(sosfilt(butter(4, 18, fs=RATE, btype="highpass", output="sos"), x, axis=0))
    reference = power(signals[0][7200:14400])
    if reference <= 0:
        raise ValueError("silent driver window")
    delta = signals[1] - signals[0]
    difference = [level(power(delta[36000+48*ms:69600+48*ms])/reference) for ms in SHIFTS_MS]
    result = dict(driverDbfs=level(reference), deltaOverDriverDb=difference)
    if spectrum_note is not None:
        result["tailBands"] = tail_bands(delta, spectrum_note)
    return result


def stereo_metrics(rest, held):
    return stereo_measurement(rest, held)["deltaOverDriverDb"]


def tail_bands(delta, receiver):
    """Describe the pressure difference near the receiver's nominal pitch and overtones."""
    if not 21 <= receiver <= 108:
        raise ValueError("receiver outside the 88-key range")
    if delta.shape != (72000, 2) or not np.isfinite(delta).all():
        raise ValueError("expected a 1.5 s finite stereo difference")
    fundamental = 440. * 2.**((receiver-69)/12.)
    rows = []
    for start, stop in ((24000, 36000), (36000, 69600)):
        window = np.hanning(stop - start)
        hz = np.fft.rfftfreq(len(window), 1./RATE)
        # Include the Hann main lobe and leave space between adjacent bands.
        widths = [min(.4*fundamental, max(2.*RATE/len(window), .03*j*fundamental))
                  for j in range(1, 5)]
        masks = [abs(hz - j*fundamental) <= width for j, width in enumerate(widths, 1)]
        for ms in SHIFTS_MS:
            x = delta[start+48*ms:stop+48*ms]
            # Add channel powers. Summing the waveforms would cancel opposite polarities.
            bins = np.fft.rfft(x*window[:, None], axis=0)
            energy = (abs(bins)**2).sum(axis=1)
            energy[1:-1] *= 2.
            total = energy.sum()
            fractions = [float(energy[mask].sum()/total) if total else None for mask in masks]
            rows.append(dict(windowFrames=[start, stop], shiftMs=ms, deltaDbfs=level(power(x)),
                             halfWidthsHz=widths, powerFractions=fractions))
    return dict(receiverHz=fundamental, rows=rows)


def partial_metrics(path, trace):
    """Check sums at each block boundary, then average orders in the pressure windows."""
    with path.open(encoding="ascii") as source:
        labels = source.readline().strip().split(",")
        split = labels.index("receiverH1J")
        expected = (["endFrame"] + [f"driverH{j}J" for j in range(1, split)]
                    + [f"receiverH{j}J" for j in range(1, len(labels)-split+1)])
        if labels != expected or split < 2:
            raise ValueError("bad partial energy header")
        rows = np.loadtxt(source, delimiter=",")
    if (rows.shape != (750, len(labels)) or not np.isfinite(rows).all() or (rows[:, 1:] < 0.).any()
            or not np.array_equal(rows[:, 0], trace[:, 0])):
        raise ValueError("invalid partial energy trace")
    driver, receiver = rows[:, 1:split], rows[:, split:]
    for values, total in ((driver, trace[:, 2]), (receiver, trace[:, 4])):
        if not np.allclose(values.sum(axis=1), total, rtol=1.e-12, atol=1.e-28):
            raise ValueError("partial energies do not match total string energy")
    readings = []
    for start, stop in ((7200, 14400), (24000, 36000), (36000, 69600)):
        for ms in SHIFTS_MS:
            take = (rows[:, 0] > start+48*ms) & (rows[:, 0] <= stop+48*ms)
            readings.append(dict(windowFrames=[start, stop], shiftMs=ms,
                                 driverMeanJ=driver[take].mean(axis=0).tolist(),
                                 receiverMeanJ=receiver[take].mean(axis=0).tolist()))
    return dict(trace=digest(path), rows=readings)


def read_pair(folder, connected, spectrum_note=None, partials=False):
    rows, samples = {}, {}
    for key in ("rest", "held"):
        raw, csv = folder / (key + ".f32le"), folder / (key + ".csv")
        with csv.open(encoding="ascii") as source:
            if source.readline().strip() != HEADER:
                raise ValueError("unknown probe columns")
            trace = np.loadtxt(source, delimiter=",")
        data = trace_metrics(trace, key == "held")
        x = np.fromfile(raw, "<f4").astype("f8").reshape(-1, 2)
        samples[key] = x
        rows[key] = dict(audio=digest(raw), trace=digest(csv), **data)
        if partials:
            rows[key]["partialEnergy"] = partial_metrics(folder / (key + "-partials.csv"), trace)
    stereo = stereo_measurement(samples["rest"], samples["held"], spectrum_note)
    same = np.array_equal(samples["rest"], samples["held"])
    if not connected and (not same or any(r["receiverMaxJ"] for r in rows.values())):
        raise ValueError("transfer or output change with the board disconnected")
    return dict(rows=rows, same=same, **stereo)


def measure(probe, pack, driver, receiver, spectrum=False, partials=False):
    readings = {}
    for mode in ("disconnected", "connected"):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / "pair"
            command = [probe, pack, str(driver), str(receiver), mode, dest]
            if partials:
                command.append("--partials")
            subprocess.run(command, check=True)
            readings[mode] = read_pair(dest, mode == "connected", receiver if spectrum else None, partials)
    return dict(probeSha256=digest(probe), packSha256=digest(pack), rateHz=RATE, blockSize=BLOCK,
                driver=driver, receiver=receiver, strikeVelocity=96, releaseVelocity=64,
                silentDownFrame=960, strikeFrame=4800, releaseFrame=21600,
                driverWindowFrames=[7200, 14400], tailWindowFrames=[36000, 69600],
                shiftsMs=SHIFTS_MS, audioFilter="causal fourth order Butterworth high-pass at 18 Hz",
                energyReference="driver hammer input, mechanical states at block ends, no filter",
                nullDb="zero power", **readings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--driver", type=int, default=60)
    parser.add_argument("--receiver", type=int, default=72, help="choose a key with a damper")
    parser.add_argument("--spectrum", action="store_true",
                        help="include stereo pressure fractions around receiver harmonics 1–4")
    parser.add_argument("--partials", action="store_true",
                        help="record the energy in each string order separately from pickup pressure")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = measure(args.probe, args.pack, args.driver, args.receiver, args.spectrum, args.partials)
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")
