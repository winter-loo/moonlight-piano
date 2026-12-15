# Note release

## Sub-features

Hear the tone decay after releasing C4.

## How to get to it (user POV)

Hold the supplied strike to frame 48000 and release at value 0.50.

## Driving it with verify.py

Run `python .agents/skills/verify-piano-acoustics/verify.py` from the repository root. Inspect all 60 windows in c4-energy.csv per take. Require held RMS from 0.5 to 1 s above the last half second. Inspect the curve for abrupt cuts.

## Gotchas

A silent tail can pass this relative smoke check. Measure long decay separately. This fixture provides no pedal trajectory.
