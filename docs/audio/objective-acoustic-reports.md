# Objective acoustic reports (#20)

Built on the licensed acoustic-data registry now present in `main`.
These tools inspect legal development evidence. They never load sealed final
holdouts, fit the product automatically, or execute in the audio callback.

## Integration status

The analyzer covers a registered C4 probe and six lossless Yamaha C5 recordings
from the same Salamander library: A0, C4 and C7 at the lowest and highest
published velocity layers. The real files establish register and layer coverage.
The Salamander files provide one stereo microphone view and leave exact
recorded velocity, release timing and pedal conditions unspecified. Two CC0
Steinway B C4 files add observations of recorded pedal-up and pedal-down states. Issue #20 still requires
controlled pedal and sympathetic-resonance pairs and synchronized recordings
from separate microphone placements, as well as verified numerical strike
conditions. Synthetic fixtures verify the estimators.

## Reproduce the estimator validation

```sh
python3 -m pip install -r tools/acoustics/requirements.txt
python3 -m unittest discover -s tests/acoustics -v
python3 -m tools.acoustics.fixtures
python3 -m tools.acoustics.cli \
  --manifest work/acoustic-analysis/fixtures/job.json \
  --output work/acoustic-analysis/synthetic --rendered-rate 48000
```

The generator creates 12 known **synthetic estimator fixtures**, not a cheap
piano engine or a substitute for recordings: bass, middle, treble, soft/strong,
pedal-up/down decay, a synchronized microphone gain/delay pair, unstruck-target
band energy with a baseline, and a source-native 96 kHz treble case. Generation
uses a fixed seed and PCM24 WAV without timestamped floating-point PEAK chunks.
The fixture code and dependency versions establish the scope of reproducibility.

Repeat with `--rendered-rate 96000` to inspect the high-rate source's extra
partials. This does not upsample a lower-rate file. A 48 kHz input still has a
24 kHz Nyquist limit even when a larger rendered rate is requested.

## Analyze an actual registered reference

```sh
node scripts/prepare-acoustic-analysis.mjs \
  --case salamander-c4-reference \
  --output work/acoustic-analysis/reference-job.json
python3 -m tools.acoustics.cli \
  --manifest work/acoustic-analysis/reference-job.json \
  --output work/acoustic-analysis/reference-c4
```

The Node preparation seam calls the existing registry/policy validator, requires
an inspectable split and explicit commercial/fitting permission, rejects unsafe
paths and symlinks, verifies the registered audio **and license evidence** by
byte count, Git blob SHA-1 and SHA-256, and writes a job containing provenance.
Downloads are bounded by registered byte counts and a timeout. Cached data are
revalidated. Source audio stays under ignored `work/acoustic-data/raw/`.

The Python report seam rechecks original recording bytes before decoding them
from memory. Decoded observations are bounded to 16 million scalar values
(128 MB for the initial float64 decode, before analysis scratch buffers). Metadata/job hashes, tool source hash, tool and dependency versions,
parameters, source provenance, recording hash and exact invocation are recorded.
This is an integrity chain, not a substitute for license review or filesystem
access control. The private holdout's custodian must enforce access separately.

`data/acoustic/analysis-cases.json` is the curated selector for known note,
velocity, pedal and microphone conditions. Do not invent those labels by
passing a desired sound into the analyzer. The currently registered C4 MP3 has
unknown exact velocity, release timestamp, pedal trajectory and microphone
placement. Null values are intentional. Controlled pedal and synchronized multi-position cases must be registered with evidence
before claiming the real-recording matrix is complete.

The [pinned Salamander V3 distribution](https://github.com/sfzinstruments/SalamanderGrandPiano/tree/3382bf9496bba2486f5ab0de55a264d1dfc38404)
identifies the author, CC BY 3.0 terms, sample format, velocity layers and AB
stereo pair. The published rank is descriptive; MIDI ranges in the SFZ mapping
are playback rules. Both the original C4 probe and the lossless records belong to
the calibration split because they come from the same source library.

```sh
for note in a0 c4 c7; do
  for layer in v1 v16; do
    case_id="salamander-v3-flac-$note-$layer"
    node scripts/prepare-acoustic-analysis.mjs --case "$case_id" \
      --output "work/acoustic-analysis/$case_id-job.json"
    python3 -m tools.acoustics.cli \
      --manifest "work/acoustic-analysis/$case_id-job.json" \
      --output "work/acoustic-analysis/reference-$note-$layer"
  done
done
```

## Inspect released pedal-up and pedal-down recordings

The [pinned Versilian Community Sample Library](https://github.com/sgossner/VCSL/tree/c1ea7bcc3c7309650ab0da9d15c9cd1fbc4a4c7e)
includes Steinway B C4 recordings from the same nominal velocity layer and
close microphone position with pedal up and down. The publisher normalized both
articulations. Each report records the declared pedal state. Use the decay
measurements as exploratory observations from another piano. A controlled
comparison still requires matched measured strike conditions and a pedal trace.

```sh
for state in up down; do
  case_id="vcsl-steinway-b-pedal-$state"
  node scripts/prepare-acoustic-analysis.mjs --case "$case_id" \
    --output "work/acoustic-analysis/$case_id-job.json"
  python3 -m tools.acoustics.cli \
    --manifest "work/acoustic-analysis/$case_id-job.json" \
    --output "work/acoustic-analysis/reference-$case_id"
done
```

## Compare the two channels of a synchronized stereo capture

```sh
node scripts/prepare-acoustic-analysis.mjs --case salamander-v3-flac-c4-v16-ab \
  --output work/acoustic-analysis/salamander-ab-job.json
python3 -m tools.acoustics.cli --manifest work/acoustic-analysis/salamander-ab-job.json \
  --output work/acoustic-analysis/reference-salamander-ab
```

The case uses the two documented C414 microphones in one stereo file. The byte
hash and distinct source channel indices establish shared capture even though
the exact strike velocity and pedal state are unknown. The report includes
relative level, delay, correlation and frequency-dependent phase, transfer gain
and coherence. The source describes an AB pair near the strings. Player- versus
audience-position radiation still needs a separately documented recording.

## Inspect separately published close and room microphone views

The [original Headroom Piano recording](https://www.bengtnilsson.com/samplelibraries.html)
is a Yamaha C3 captured with close and ambient microphones. The
[pinned CC BY 4.0 distribution](https://github.com/sfzinstruments/BengtNilsson.HeadroomPiano/tree/2a7df3f7252227a3484202c1d61bc1bfe352a971)
identifies the room view as Decca Tree and links both files to the same note and
published velocity layer. Reports keep the actual strike velocity, release and
pedal state unknown. The source documents no shared clock or alignment, so the
files establish separate placement observations. Cross-placement phase and
delay remain unverified. Use the raw published levels as recording-chain
observations, with no calibrated relative sound pressure claim.

```sh
for position in close decca; do
  case_id="headroom-yamaha-c3-c4-$position"
  node scripts/prepare-acoustic-analysis.mjs --case "$case_id" \
    --output "work/acoustic-analysis/$case_id-job.json"
  python3 -m tools.acoustics.cli --manifest "work/acoustic-analysis/$case_id-job.json" \
    --output "work/acoustic-analysis/reference-$case_id"
done
```

## Recording conditions still needed for #20

| Comparison | Required capture and metadata |
| --- | --- |
| Known strike conditions | Reproduce isolated low, middle and high notes at recorded MIDI velocities or measured hammer speeds. Retain the original event log and mark release timing from the synchronized take. |
| Pedal contrast | Repeat the same note or chord on the same piano at matched strike and release conditions, with pedal up, half and full. Record the continuous pedal trajectory and publish the time alignment. |
| Sympathetic resonance | Record matched trials with the same excitation and pedal state, with the target key either silently held or left at rest. Record the target note, confirm it was unstruck, and identify the observation interval after the excitation note is damped. |
| Microphone contrast | Capture the same take at independently documented close and distant positions on common-clock channels. Preserve microphone identities, positions, channel mapping, polarity and any gain differences. |

Keep raw audio and metadata read-only and retain checksums, instrument identity,
room, playback or performer conditions, sample rate and permission for offline
commercial model development. Store raw files outside Git. Matches within one
recording session support controlled contrasts. Independent development and
sealed test assignments follow the [data registry](acoustic-data-registry.md).

The public [Disklavier single-note corpus](https://www.kaggle.com/datasets/riccardosimionato/pianorecordingssinglenotes)
uses CC BY-SA 4.0 and requires the registry's separate clearance for commercial
fitting. The [QMUL pedal corpus](https://zenodo.org/records/3237929) provides
synchronized gesture data and CC BY 4.0 audio of performed Chopin passages.
Its public manifest describes passages, with no matched isolated-note pair.
The [Fraunhofer multi-position corpus](https://www.idmt.fraunhofer.de/en/publications/datasets/piano-mm.html)
uses CC BY-NC-ND 4.0 for evaluation. These sources have not been ingested into
the fitting pipeline.

## What is measured

- Fundamental and partial frequency tracks: windowed FFT peaks with local
  log-parabolic interpolation. MIDI note is a search prior, not measured pitch.
- Equivalent stiff-string inharmonicity: regression of `(f_n/n)^2` against
  `n^2`, with fit residual information. Not a unique length/tension inference.
- Attack: 5 ms RMS-envelope onset and 10–90% rise, with time resolution reported.
- Early/late decay: a separate envelope spanning at least three fundamental
  periods (minimum 25 ms), with the derived resolution recorded; declared fixed segments and amplitude-dB linear fits,
  slope standard error and R-squared. T60 is extrapolated only for a sufficiently
  linear negative slope; a poor or short fit returns unavailable.
- Levels: RMS and peak dBFS. **Not** BS.1770 integrated LUFS or acoustic SPL.
- Spectral centroid: power-weighted within the common guarded bandwidth.
- Beating: a periodic narrowband-envelope **candidate**, not proof of unison
  strings. Room reflections and amplitude modulation are confounders.
- Release: separately fitted only when a real note-off timestamp is supplied.
- Noise: observed pre-onset recording floor only, not isolated hammer mechanics.

The common partial ceiling is `0.98 * min(source_rate, rendered_rate) / 2`.
Zero-padding interpolates spectral peaks but adds neither observation duration
nor physical bandwidth. Near-floor or missing partials are not filled in.

## Paired measurements

A pedal comparison requires matched known instrument, note, velocity and mic,
and explicitly different pedal states. It reports state-specific decay and
level differences, never labels them room reverb.

A microphone comparison reports gain; phase, delay, correlation and cross-spectral
transfer additionally require the same declared synchronized take. A periodic
lag ambiguity is exposed. The measured transfer combines piano, room, microphones
and recording chain; it is not an identified soundboard radiation operator.

An unstruck-target comparison requires an explicit not-struck declaration and
observation interval. Band energy with a controlled baseline is reported, with
the warning that overlapping partials can contaminate the band. It does not
infer performer intent from a waveform.

## Validation and limits

Known signals test pitch tolerance (0.3 Hz), B-fit tolerance (2e-5), exponential
T60, release decay, modulation candidates, source/native bandwidth, anti-phase
stereo, finite-input rejection, 1 ms microphone delay and -6.02 dB gain, pedal
contrasts, byte tampering, final-holdout rejection, deterministic fixture
regeneration, and JSON/Markdown output. These are estimator tests, not a
statistical demonstration of accuracy on every real piano.

## Recorded local verification

On 2026-09-18 the owner tested the unchanged commit
`e4a2759239d5b0661dff25d515686c482ef0992c` on macOS with Python 3.13.7,
NumPy 2.3.5, SciPy 1.17.0, SoundFile 0.13.1 and Node 25.8.1. All 14 acoustic
and 13 then-current registry tests passed. The real registered C4 was downloaded,
checksummed together with its license evidence, decoded and analyzed into JSON
and Markdown. Evidence ZIP SHA-256:
`6e1a69ac1ad993fd6114bbc3a5a1f63c29384c10a0534a37002391174cdf4804`.

That closes the previously unexecuted local C4 end-to-end gate, not the entire
ticket. The measured file still has unknown velocity, pedal, release and
microphone metadata. Both T60 estimates remained unavailable at the chosen
fit-quality threshold; the report does not invent decay constants to fill gaps.
Original report JSON SHA-256:
`b9ff56a83e6670fa2b325c82bb74a22b0717146d86e35228f69ce161bb12b018`.

The analysis and registry workflows are read-only with respect to tracked
source, record the actual checked-out revision, and keep raw audio outside Git.
Historical local measurements above remain provenance for that exact historical
commit; hosted CI on the rebased implementation is the authoritative current
integration gate.

Remaining before full Issue #20 acceptance: sufficiently documented real examples
for the bass/treble/velocity/pedal/microphone matrix. Integrated perceptual
loudness, confidence calibration on real recordings and source-specific
estimator error characterization remain explicit limitations, not fabricated
measurements.

Review the machine-readable JSON for full tracks and uncertainty; Markdown is
an inspection summary. Report generation uses strict JSON (no NaN or Infinity).
Do not commit generated raw audio or load reports into the runtime model pack.

## Vienna 4x22 event and audio clocks

Werner Goebl's Chopin Op. 38, pianist 01, pairs a Bösendorfer Imperial SE290 performance log with two AKG CK91 microphones in ORTF toward the open lid on a separate DAT recorder. The original WAV and onset table are byte-pinned from mdw. CPJKU's versioned match file supplies the event stream. The registry verifies both distributions and the attribution record. This take is assigned to cross-piano development validation. [Corpus and license](https://doi.org/10.21939/4X22) · [Acquisition description](https://repo.mdw.ac.at/projects/IWK/the_vienna_4x22_piano_corpus/) · [Match edition](https://github.com/CPJKU/vienna4x22/tree/1033ade0899bfd03a89f370c9ad5d8443ddccd3e)

```bash
node scripts/acoustic-data-registry.mjs ingest --source vienna-4x22-chopin-op38-p01
python -m tools.acoustics.vienna
```

The JSON in `work/acoustic-analysis/reference-vienna-performance.json` includes source hashes, tool versions, clock landmarks and window sensitivity. The take has 727 logged notes, MIDI velocities 5–75, and 5,544 sustain events spanning 123 distinct values (2–124). Physical hammer speed, pedal travel in millimetres and damper contact times remain uncalibrated.

The WAV contains 5,653,588 stereo frames at 44.1 kHz. Its audio starts with the performance. Using the published first-onset table value of 2.4855 s as the offset for this WAV would misalign the key events. For each eight-second section the report searches ±250 ms for the lag with the largest velocity-squared-weighted spectral novelty at recorded note-on times. Even sections fit the affine clock, odd sections check it. The measured offset is −5.79 ms, with +0.259 ms drift per performance second. The largest residual across the eight held-out section landmarks is 2.59 ms. Individual mechanical events can have greater uncertainty.

The final A4 had MIDI velocity 25, a 1.414 s key hold and CC64 value 107 at both strike and release. Key-off maps to WAV time 126.202 s. Stereo RMS over 100–200 ms before and after key-off is −43.94 and −43.26 dBFS. Moving both windows by ±16.70 ms gives before-window readings of −44.31/−43.25 dBFS and after-window readings of −43.24/−43.39 dBFS. The readings include the ringing piano and room with sustain active. Isolated damper loss, calibrated strike speed, a silent-key contrast, and near/audience radiation still require controlled evidence.
