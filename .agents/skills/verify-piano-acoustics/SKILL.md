---
name: verify-piano-acoustics
description: Verify Moonlight Piano Rust physical piano model, DSP, offline WAV, dynamics, decay and real-time changes before reporting acoustic progress or reviewing model PRs.
---

Read [the map](features/README.md). Use the current checkout including uncommitted edits. For browser integration also use verify-moonlight-piano.

## Launch

From repository root with Git, Python 3.10+, Cargo and the installed rust-toolchain.toml toolchain run

    python .agents/skills/verify-piano-acoustics/verify.py doctor
    python .agents/skills/verify-piano-acoustics/verify.py

This is a CLI. No service, device, authentication, database or external samples are needed. Cargo may resolve dependencies. The helper builds moonlight-render once, then launches independent processes following scripts/render-physical-c4.sh. The printed directory identifies the run. Require PASS and exit zero.

## Doctor

The first command reads revision, status, Rust version and C4 fixture identity. Stop on mismatches and inspect the branch before changing any assumptions. Do not switch branches or edit inputs during a run. Use one run per checkout to avoid Cargo.lock contention.

## Drive

The second command exercises all four mapped paths. Inspect commands.log for exact invocations. Use real model files and event CSV through the CLI. Never patch DSP state or substitute synthetic output. For a changed model outside this fixture, also run the matching branch's .github/workflows/physical-c4.yml measurements with its actual package and events. Missing package or missing reference means unverified. Compare baseline and candidate using identical settings and record dirty diffs separately.

## Evidence

Keep work/verification/acoustics-* including source.json, copied inputs, commands.log, metrics.json and all three output directories. Check git status against source.json and inspect generated files. Retain failures. No raw licensed material in commits or shared artifacts. These are engineering smoke checks only. Preserve existing CI thresholds and run relevant full regression suites.

For #25, #33 and #35 follow §18.3 of docs/product/月光琴房-专业物理建模钢琴音色规范-v0.1.md. Record exact Pianoteq version, instrument and preset, identical MIDI, comparable microphones and fixed gain. Preregister tasks, tolerances, rationale and uncertainty rules before hearing candidates. Evaluate Concert Grand, Studio Warm and Bright Upright individually for dynamics/timbre, long decay, unison beating, repetition, half-pedal/repedalling and sympathetic resonance with real brand-blind players. Missing, uncertain or failed cells block release. Use independent physics and authorized data only.

## Cleanup

Commands are synchronous. Python removes its own temporary Cargo target on exit including ordinary failures. Keep evidence and pre-existing Cargo state. After interruption verify the unique moonlight-build- path in commands.log and ownership before cleaning only that directory. Never terminate unrelated processes.

## Helpers

verify.py implements both commands above using only the standard library. No npm install required.
