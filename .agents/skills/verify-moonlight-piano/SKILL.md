---
name: verify-moonlight-piano
description: Verify Moonlight Piano / 月光琴房 home practice controls and standalone grand staff Web Audio in Chromium after UI or sound changes. Capture Playwright evidence.
---

Read [the feature map](features/README.md) before choosing coverage.

## Launch

From the repository root use Node >=22.13, npm ci on a fresh checkout, then npx playwright install chromium. An existing Chromium binary can be selected with PIANO_CHROMIUM_PATH. Run one verification at a time per checkout. Stop if another dev process owns the checkout or port. Never attach to another browser.

    node .agents/skills/verify-moonlight-piano/verify.mjs

This launches the Vite/Vinext app from vite.config.ts on loopback with a private Chromium context, runs the doctor and all home journeys, then tears down. Interactive development uses npm run dev separately. Home state comes from app/page.tsx. No login, DB migration or seed is required (.openai/hosting.json has no D1 or R2 binding). Rust offline rendering and the separate score page are distinct surfaces.

## Doctor

The first read-only browser check requires the owned strict port 43127, HTTP success at / without redirects, visible tempo 72, right-hand keys and a hydrated React click handler (read-only check of the React props key, revisit after React upgrades). Require "doctor passed" before trusting clicks. If missing, inspect actions.json and startup stderr first. Never reuse a stale page.

## Drive

Run the command above for the four home entries. For audio use [score](features/score.md) as well. Keep the same selectors and assertions when extending the journeys. Check each mapped entry point affected by the change.

## Evidence

Keep the printed work/verification/home-* directory with before and after PNGs, actions.json (revision, clicks, live text, non-GET requests and errors), and trace.zip. Inspect locally with npx playwright show-trace followed by the trace path. Require exit zero, matching action and resulting UI, no page exceptions and no unexplained writes. Check git status before and after. Home toggles are local state. For actual output require score analyser assertions. Never substitute setters, mock audio or infer perceptual equivalence. Only inject failures at an existing external boundary. Inspect file and network effects even for dry runs.

## Cleanup

The helper closes its browser and Vite server in finally. Confirm no listener remains with Get-NetTCPConnection -LocalPort 43127 -State Listen -ErrorAction SilentlyContinue. If interrupted only stop a PID confirmed to belong to this run. Preserve evidence, existing dependencies, user files and shared caches. The score harness closes its ephemeral server and browser itself.

## Helpers

verify.mjs runs directly through Node as shown in Launch. Exit nonzero means failed verification. Retain failures separately.
