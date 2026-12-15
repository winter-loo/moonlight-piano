# Course lock

## Sub-features

Inspect locked duet access.

## How to get to it (user POV)

On / find 双手合奏 on the course map.

## Driving it with Playwright

Run node .agents/skills/verify-moonlight-piano/verify.mjs from repo root. Click 双手合奏 and require 双手合奏将在下一章节解锁 in p[aria-live="polite"].

## Gotchas

The notice is screen-reader text. A screenshot alone misses it. No unlock seed exists.
