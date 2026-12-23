# Offline C4 rendering

## Sub-features

Hear the supplied instrument and reproduce an exported take.

## How to get to it (user POV)

Use moonlight-render with minimal-c4.mlpiano and c4.events.csv from fixtures/physical-c4.

## Driving it with verify.py

Run `python .agents/skills/verify-piano-acoustics/verify.py` from the repository root. Compare a and b. Require mono PCM16 at 48 kHz, 288000 frames, matching FNV and identical WAV, report JSON and energy CSV. Audition a/c4-reference.wav at a safe level.

## Gotchas

Timing varies. Never compare timing JSON bytewise or assume an unchanged hash across different models.
