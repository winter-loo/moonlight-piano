# Practice transport

## Sub-features

Start and pause visual practice.

## How to get to it (user POV)

On / find the score above the keyboard.

## Driving it with Playwright

Run node .agents/skills/verify-moonlight-piano/verify.mjs from repo root. Click 播放或暂停练习乐谱 twice. Require .score-button.active then its absence, and the playing and paused notices in actions.json.

## Gotchas

示范 is a different control. This UI state proves no sound.
