# Tempo

## Sub-features

Read and change the practice tempo.

## How to get to it (user POV)

On / open the practice panel.

## Driving it with Playwright

Run node .agents/skills/verify-moonlight-piano/verify.mjs from repo root. Click 切换节拍速度. Require 72 → 76 and 节拍速度已调整 in the live region. Compare before.png and tempo.png.

## Gotchas

Wait for hydration. This checks the displayed setting only.
