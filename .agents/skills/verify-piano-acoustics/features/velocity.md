# Touch response

## Sub-features

Compare light and firm attacks at fixed gain.

## How to get to it (user POV)

Use note 60 at frame 2400, velocities 0.40 and 0.82.

## Driving it with verify.py

Run `python .agents/skills/verify-piano-acoustics/verify.py` from the repository root. Compare soft and a WAVs and metrics.json. Require positive attack RMS over frames [2400,12000) and greater RMS for the firmer strike.

## Gotchas

Do not normalize takes. Loudness response alone cannot establish timbre or continuity across all velocities.
