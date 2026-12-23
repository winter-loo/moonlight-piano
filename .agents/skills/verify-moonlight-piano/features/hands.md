# Hand selection

## Sub-features

Switch the playable keyboard between hands.

## How to get to it (user POV)

On / use the two buttons under the keyboard.

## Driving it with Playwright

Run node .agents/skills/verify-moonlight-piano/verify.mjs from repo root. Click 左手 then 右手. For each require aria-pressed=true, the corresponding 钢琴键盘 label, visible key buttons and the matching 已切换到…练习 notice.

## Gotchas

The keyboard remounts. Locate the keys again after each switch.
