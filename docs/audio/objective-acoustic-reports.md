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
Steinway B C4 files add observations of recorded pedal-up and pedal-down states.
The QMUL Disklavier measurements below add three registers at known MIDI strike
and release velocities with three matched pedal depths. The dry recording has
a different release time. A separate repeated-C4 recording now supplies a dry
release matched to all three pedalled conditions. Outstanding comparisons
include silent-key sympathetic resonance and synchronized recordings
from separate microphone positions. Synthetic fixtures verify the estimators.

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

## Knight upright register and layer measurements

Six stereo sustain recordings from a Knight upright supply upright-specific calibration material for Bright Upright. Simon Dalzell of Ivy Audio recorded this instrument for Versilian Studios. The publisher describes a whole-tone sampling sequence from the low A, and its key chart identifies MIDI 21, 69 and 105 at indices 000, 024 and 042. The distributed WAVs label these notes A-1, A3 and A6. Their observed fundamentals confirm scientific A0, A4 and A7. All six files belong to one calibration source. An independent upright evaluation requires another instrument. [Pinned recording notes and key chart](https://github.com/sgossner/VCSL/tree/c1ea7bcc3c7309650ab0da9d15c9cd1fbc4a4c7e/Chordophones/Zithers/Upright%20Piano%2C%20Knight) · [Collection license](https://github.com/sgossner/VCSL/blob/c1ea7bcc3c7309650ab0da9d15c9cd1fbc4a4c7e/LICENSE)

| Note | Published layer | Fundamental (Hz) | Integrated LUFS | Spectral centroid (Hz) |
| --- | ---: | ---: | ---: | ---: |
| A0 | 1 | 27.39 | −33.80 | 163 |
| A0 | 2 | 27.38 | −29.97 | 178 |
| A4 | 1 | 439.67 | −37.98 | 467 |
| A4 | 2 | 439.88 | −28.44 | 538 |
| A7 | 1 | 3605.20 | −42.47 | 749 |
| A7 | 2 | 3605.23 | −38.88 | 2036 |

Each second layer is louder in the distributed file. Exact impact speed, MIDI velocity, gain, microphone geometry, pedal state and key-off timing are undocumented for these takes. The centroid includes energy below the nominal fundamental, particularly in the soft A7 capture. These observations describe this piano and recording chain. Bright Upright still needs its own parameter fit and paired listening assessment.

Run the registry preparation and analyzer with case IDs `vcsl-knight-upright-{a0,a4,a7}-{v1,v2}`. For example:

~~~sh
node scripts/prepare-acoustic-analysis.mjs --case vcsl-knight-upright-a4-v1 --output work/acoustic-analysis/knight-job.json
python -m tools.acoustics.cli --manifest work/acoustic-analysis/knight-job.json --output work/acoustic-analysis/reference-knight
~~~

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
| Known strike conditions | The Disklavier cases establish MIDI velocity 96 and release velocity 85 across three registers. They leave independent physical hammer-speed calibration open. |
| Pedal contrast | The half, three-quarter and full commands share strike and release conditions. The repeated C4 sequence also covers a matched dry release. Independent pedal displacement and between-take variation remain unmeasured. |
| Sympathetic resonance | Record matched trials with the same excitation and pedal state, with the target key either silently held or left at rest. Record the target note, confirm it was unstruck, and identify the observation interval after the excitation note is damped. |
| Microphone contrast | Capture the same take at independently documented close and distant positions on common-clock channels. Preserve microphone identities, positions, channel mapping, polarity and any gain differences. |

Keep raw audio and metadata read-only and retain checksums, instrument identity,
room, playback or performer conditions, sample rate and permission for offline
commercial model development. Store raw files outside Git. Matches within one
recording session support controlled contrasts. Independent development and
sealed test assignments follow the [data registry](acoustic-data-registry.md).

The public [Disklavier single-note corpus](https://www.kaggle.com/datasets/riccardosimionato/pianorecordingssinglenotes)
uses CC BY-SA 4.0 and requires the registry's separate clearance for commercial
fitting. The QMUL continuous-pedal study below uses one synchronized Chopin passage.
The [Fraunhofer multi-position corpus](https://www.idmt.fraunhofer.de/en/publications/datasets/piano-mm.html)
uses CC BY-NC-ND 4.0 for evaluation. The Fraunhofer and BY-SA sources remain outside the fitting pipeline.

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
- Levels include RMS and sample peak in dBFS and whole-file integrated loudness in LUFS for mono or front stereo. The meter filters each channel at the source rate, sums channel powers and gates complete 400 ms blocks every 100 ms. The absolute gate is −70 LUFS and the second gate is 10 LU below the absolute-gated mean. Reports record how many blocks survived. Clips shorter than a block, entirely below-gate material and files with unspecified multichannel speaker layout have a null loudness and a reason. [ITU-R BS.1770-5, Annex 1](https://www.itu.int/rec/R-REC-BS.1770-5-202311-I/en)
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
for the bass/treble/velocity/pedal/microphone matrix. Confidence calibration on real recordings and source-specific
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

The university also distributes the original performance MIDI. The registry pins its individual 30,540-byte file. The MIDI has 4,000 ticks per quarter note, compared with 480 in the match edition. After anchoring to the same first strike, the 727 corresponding note-on velocities agree exactly; the maximum timing residual is 0.625 ms for both note-on and note-off. The source writes a release velocity of 64 for every note-off. The release bytes are observable, but no per-strike physical release speed can be recovered from this constant. [University corpus and original files](https://repo.mdw.ac.at/projects/IWK/the_vienna_4x22_piano_corpus/data/index.html)

The original retains 133 sustain (CC64) messages before the first note, which occurs at tick 44,860; sustain is already 124 at that strike. In total it has 5,628 sustain messages and 121 soft-pedal (CC67) messages. The match edition has 119 soft-pedal messages. Both contain the same initial state and the same 64 subsequent changes in soft-pedal value. The noninitial change times agree within 0.625 ms after anchoring. At the first observed CC67 maximum of 113, the estimated audio time is 53.883 s. C3, G3, E4 and C5 are held and sustain is 15. The final soft-pedal movement reaches zero at 128.002 s with all keys up and sustain at 6.

The report retains the CC67 states, concurrent key and sustain states, and stereo RMS in 50 ms windows shifted by −17.33/0/+17.33 ms on the DAT clock. Sixty-four complete event windows are available. The initial message predates the audio interval. At the final return to zero, the three levels are −51.06, −52.53 and −53.52 dBFS. The recording is one performance with changing notes and two pedals. These levels describe the passage; isolating una-corda timbre requires matched strikes with controlled pedal states.

The WAV contains 5,653,588 stereo frames at 44.1 kHz. Its audio starts with the performance. Using the published first-onset table value of 2.4855 s as the offset for this WAV would misalign the key events. For each eight-second section the report searches ±250 ms for the lag with the largest velocity-squared-weighted spectral novelty at recorded note-on times. Even sections fit the affine clock, odd sections check it. The measured offset is −5.79 ms, with +0.259 ms drift per performance second. The largest residual across the eight held-out section landmarks is 2.59 ms. Individual mechanical events can have greater uncertainty.

The final A4 had MIDI velocity 25, a 1.414 s key hold and CC64 value 107 at both strike and release. Key-off maps to WAV time 126.202 s. Stereo RMS over 100–200 ms before and after key-off is −43.94 and −43.26 dBFS. Moving both windows by ±16.70 ms gives before-window readings of −44.31/−43.25 dBFS and after-window readings of −43.24/−43.39 dBFS. The readings include the ringing piano and room with sustain active. Isolated damper loss, calibrated strike speed, a silent-key contrast, and near/audience radiation still require controlled evidence.

### Pedal lift after all keys are up

After the last logged key-off, the Vienna sustain controller falls from 107 to 6. The report keeps all 67 subsequent CC64 messages, including repeated values. For each event it measures stereo RMS over a 50 ms window centered on its estimated audio time, then repeats at ±16.70 ms. Sixty-five events have complete audio for all three windows. The last two messages, both CC64 6, map beyond the end of the WAV.

| First logged reading at or below | Actual CC64 | WAV time (s) | Centered RMS (dBFS) | Range across three placements (dBFS) |
| ---: | ---: | ---: | ---: | ---: |
| 96 | 96 | 126.861 | −44.18 | −44.43 to −43.42 |
| 80 | 80 | 127.272 | −47.09 | −47.09 to −46.34 |
| 64 | 63 | 127.412 | −45.25 | −45.43 to −45.25 |
| 48 | 47 | 127.442 | −46.05 | −46.66 to −45.46 |
| 32 | 31 | 127.492 | −48.06 | −48.31 to −47.38 |
| 16 | 15 | 127.962 | −49.47 | −50.61 to −49.29 |
| 8 | 8 | 127.992 | −51.40 | −53.20 to −50.13 |

The 80-to-63 segment gets louder while the pedal rises. Elapsed decay, earlier ringing strings and room sound contribute to the measured level. A physical damping curve needs controlled repetitions and pedal calibration. The same Vienna reproduction command above writes the trajectory to `pedalAfterLastKeyOff`. Each event includes its original tick, raw controller value and estimated WAV time. The array of RMS measurements follows the order in `shiftsSeconds`.

### Does this performance isolate a pedal catch?

Run `python -m tools.acoustics.vienna_repedal` after the Vienna ingestion above. The JSON and Markdown reports share the stem `work/acoustic-analysis/reference-vienna-repedal`. This [registered analysis](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7659620918) uses the cross-piano validation split. No calibration parameters depend on it.

On the original MIDI clock, take the first CC64 value below a threshold and the next value at or above it. Each downward crossing counts once, including simultaneous changes and lifts without a return. For each pair, map both ticks through the first-note anchor and the fitted DAT clock. Record the minimum, held keys, CC67 changes, surrounding key edges, and releases from 500 ms before the lift through the return. Count a release under prior sustain only if its tick lies strictly inside the preceding high interval. Mark restrikes of that pitch by the return.

Compare stereo RMS 100–50 ms before the lift with 50–100 ms after the return. Shift both windows together by −17.327, 0 and +17.327 ms and keep all three signed changes. Only complete triplets enter the medians. A short return follows a lift by more than zero and at most 250 ms. For an isolated change, also require a prior sustained release, an empty keyboard at both crossings and no other key edges, CC67 changes or extra threshold crossings in the full interval extended by the clock uncertainty.

| CC64 threshold | Lifts | Short returns | With key edges in the expanded interval | With keys held at either crossing | Isolated | Median level change for short returns at the central clock |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 48 | 142 | 82 | 82 | 82 | 0 | +3.513 dB |
| 64 | 145 | 61 | 61 | 60 | 0 | +6.823 dB |
| 80 | 144 | 49 | 49 | 49 | 0 | +7.076 dB |

The thresholds describe overlapping events. Each has one final lift without a return. Every short change overlaps key activity, so the positive median changes describe the musical mixture. No isolated change, calibrated damper travel or matched performance with the return omitted is available here. [Audit files](evidence/vienna-repedal.zip) include an independent PCM16 and MIDI check. From the repository root, run the extracted `verify_vienna.py` with the registered raw directory and the newly generated JSON path.

## Steinway D early decay at string and audience microphone positions

The bitKlavier team recorded a Steinway D with its lid open in Princeton's Taplin Auditorium in January 2021. An Earthworks omni pair inside the piano near the hammers supplies the Piano Bar view. The audience view uses a Schoeps CMC64 ORTF pair at the stage edge, approximately nine feet above the stage. Andrés Villalta recorded Matt Wang, with Dan Trueman producing. The recording guide documents an 18-channel Pro Tools session at 96 kHz/24 bit. Both Princeton deposits license the released audio under CC BY 4.0. [Recording, editing and credits](https://bitklavier.com/the-bitklavier-grand/) · [Piano Bar deposit](https://doi.org/10.34770/r75s-9j74) · [House ORTF deposit](https://doi.org/10.34770/5d16-w750) · [License](https://creativecommons.org/licenses/by/4.0/)

For A0, C4 and C7, the following measurements use the individually downloadable 48 kHz/24-bit stereo files ending in `v8.wav`. The number denotes level 8 of 16 hand-selected dynamic layers. The pianist played multiple strikes at each pitch. The release identifies the layer, while physical hammer speed, pedal state and a common take identifier for the two edited files remain unknown. The editors denoised the recordings, trimmed them by detected onset, applied fades and adjusted level. These pairs support comparisons of early decay within the published files. Physical propagation delay, cross-placement phase, absolute sound pressure and microphone gain need the aligned, calibrated source channels. [Production and naming](https://bitklavier.com/the-bitklavier-grand/) · [Piano Bar file manifest](https://datacommons.princeton.edu/discovery/catalog/doi-10-34770-r75s-9j74.json) · [House ORTF file manifest](https://datacommons.princeton.edu/discovery/catalog/doi-10-34770-5d16-w750.json)

Pool squared samples from both channels without downmixing. For each file compute late-to-early change as `10 * log10(mean(late**2) / mean(early**2))`, with half-open windows at 0.10–0.25 and 0.55–0.70 seconds after file start. The last column gives the minimum and maximum across common window shifts of −20, 0 and +20 ms. The span describes window sensitivity. Across these three pitches the close view changes by different amounts, and C7 is particularly sensitive to the window position.

| Note | View | Stereo frames | Change (dB) | Window sensitivity (dB) |
| --- | --- | ---: | ---: | --- |
| A0 | PianoBar | 1,870,656 | -3.00 | -3.09 to -2.94 |
| A0 | HouseORTF | 1,870,464 | -2.34 | -2.65 to -2.15 |
| C4 | PianoBar | 1,490,976 | -4.78 | -4.97 to -4.70 |
| C4 | HouseORTF | 1,490,592 | -3.98 | -4.08 to -3.83 |
| C7 | PianoBar | 368,304 | -7.79 | -9.01 to -7.79 |
| C7 | HouseORTF | 368,064 | -12.92 | -13.87 to -10.63 |


The six independent per-file reports use the normal registry and analysis commands. For example, reproduce the inside-piano C4 case from the repository root:

~~~sh
node scripts/prepare-acoustic-analysis.mjs --case bitklavier-grand-piano-bar-c4-v8 --output work/acoustic-analysis/c4-piano-bar-job.json
python -m tools.acoustics.cli --manifest work/acoustic-analysis/c4-piano-bar-job.json --output work/acoustic-analysis/reference-c4-piano-bar
~~~

In each JSON report, `cases[0].measurement.fileWindowLevels` contains both absolute window levels and their within-file change for every offset. The analysis workflow publishes all six reports. The registry pins each file and the publisher's license notice to its own Princeton deposit and assigns the audio to cross-piano development validation.

### Integrated loudness of the distributed files

Version 0.2.0 also measures the stereo files at their supplied gain. Each entry below gives integrated LUFS and the number of 400 ms blocks retained by both gates. Short treble tails make the C7 results depend on only six blocks in each view.

| Note | PianoBar LUFS | Blocks | HouseORTF LUFS | Blocks |
| --- | ---: | ---: | ---: | ---: |
| A0 | −35.61 | 63/386 | −36.32 | 68/386 |
| C4 | −36.42 | 31/307 | −27.74 | 33/307 |
| C7 | −37.30 | 6/73 | −39.38 | 6/73 |

FFmpeg 8.1.1's independent `ebur128` meter agreed within 0.008 LU on all six files. To reproduce the comparison, run the following on each registered WAV and compare the last `lavfi.r128.I` to `measurement.levels.integratedLufs`.

~~~sh
ffmpeg -v error -i INPUT.wav -af "ebur128=metadata=1,ametadata=mode=print:key=lavfi.r128.I:file=-" -f null -
~~~

Publisher gain edits limit comparisons of absolute level across views. For §18.3, measure an agreed calibration passage and keep each side's chosen gain fixed across the entire dynamic and decay comparison. Matching each note separately would erase part of the dynamic response under test.

## Matched pedal depths on a Yamaha Disklavier

In March 2017 Beici Liang recorded specified MIDI strikes on a Yamaha Disklavier grand in Milton Keynes. Two Earthworks QTC40 omnidirectional microphones stayed about 50 cm above the strings. The Zenodo deposit includes the original MIDI and stereo PCM24 AIFF recordings under CC BY 4.0. This is a different experiment from the ten performed Chopin passages. [Source, attribution and recording method](https://doi.org/10.5281/zenodo.3242149)

The registered selection covers C2, C4 and C7 at MIDI velocity 96, release velocity 85 and commanded CC64 values 0, 64, 96 and 127. In the three anticipatory-pedal conditions the controller changes 0.5 s before key-on, the key releases after 1 s and the pedal releases after 2 s. The dry MIDI holds the key for 2 s. The three pedalled strikes per pitch therefore support a matched post-key-off comparison. The dry take supports comparison during the common held-key interval. The MIDI files identify 63 dry and 567 pedalled notes across the complete source.

The report aligns each excerpt to the strongest rise in stereo RMS in 5 ms blocks around its nominal attack. The twelve measured audio attacks occurred 0.498–0.508 s after the MIDI times. For each individual strike, late level is the stereo RMS at 1.65–1.90 s relative to its 0.10–0.35 s RMS. The table subtracts the full-pedal result. The last column repeats the half-minus-full calculation with both windows shifted by ±25 ms. All values are dB.

| Note | Half minus full | Three-quarter minus full | Half minus full at −25 / +25 ms |
| --- | ---: | ---: | ---: |
| C2 | −3.76 | +0.05 | −3.57 / −3.89 |
| C4 | −14.14 | −0.62 | −14.66 / −13.26 |
| C7 | +6.97 | +1.01 | +6.44 / +7.86 |

Each cell uses one strike per condition. These observations describe individual recordings. They include contributions from coupled strings, the room and strike variation. The C7 result has the opposite sign to C4. The input log identifies the commanded pedal and key states. Actual hammer speed and physical damper travel were not sensed.

The registry stores byte ranges for the original headers and twelve six-second interleaved PCM excerpts. Together they require about 19 MB. The original AIFF SHA-256 values are `2248f9035c042d93df2a466f119531cc8570b445eb861bddd348f89cc34c5c1d` (dry) and `379348e5681db0c5bab95264cdef85b724200afa7dd634109565cf8454d81695` (pedalled). Both complete files matched the publisher's MD5 checksums. The twelve decoded excerpts matched their original frames, and all 144 stereo window levels matched an independent decode of the full files. Source bytes remain outside Git; the CI evidence artifact contains the inputs' hashes, MIDI conditions, onset frames, absolute readings and paired differences.

```sh
node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-pedalling
python -m pip install -r tools/acoustics/requirements.txt
python -m tools.acoustics.disklavier
```

## Repeated C4 with a matched dry release

A second recording from the same QMUL session supplies the dry contrast missing from the isolated-note takes. Its MIDI commands 15 C4 strikes at velocity 96 with release velocity 85. Relative MIDI ticks for the first 14 attacks and releases match exactly across CC64 0, 64, 96 and 127. The final attack also matches, but its key hold lasts 480 ticks in the dry file and 30 ticks in the three pedalled arms. The final release is excluded from paired interpretation. Both selections from this piano remain in calibration. [Published experiment and attribution](https://doi.org/10.5281/zenodo.3242149)

The first key releases 386 ticks (0.402 s) after its attack. The next strike occurs 772 ticks (0.804 s) after the first. Each file has an acoustic attack approximately 0.503 s after its MIDI command. For this first gap, the table compares the stereo RMS from 0.54–0.72 s to the held level from 0.10–0.25 s after the observed attack. The shifted windows stay within the same key states.

| Commanded CC64 | Released minus held (dB) | Change relative to dry (dB) | Change at −25 / +25 ms (dB) |
| ---: | ---: | ---: | ---: |
| 0 | −28.04 | 0.00 | 0.00 / 0.00 |
| 64 | −15.23 | +12.82 | +10.81 / +14.53 |
| 96 | −2.13 | +25.91 | +23.28 / +27.93 |
| 127 | −2.27 | +25.77 | +23.11 / +27.79 |

Each condition contains one eight-second excerpt from a single repeated-note sequence. The results identify level changes for this C4 strike and capture. Physical pedal travel, between-take repeatability and the contribution of any individual unstruck string remain unresolved.

```sh
node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-repetitions
python -m tools.acoustics.disklavier_repetitions
```

The JSON lists the original 15 MIDI attack and release pairs, aligned frames, source byte hashes, levels and window shifts. All four audio excerpts together occupy 8.47 MB.

## Simultaneous C4 key impact, bridge motion and radiated sound

Niko Plath recorded the key/key-bed impact force, acceleration normal to the soundboard at the bridge, and left/right sound pressures at the player-position dummy head on one 50 kHz acquisition clock in an anechoic chamber. The registry contains key 40 (C4), takes M0000–M0002 from the initial PROD07 session. Each take has 262,144 frames. The selected CSVs and instrument headers occupy 15.8 MB of the 4.61 GB archive. All three takes are calibration material. [Original deposit and CC BY 4.0 license](https://doi.org/10.5281/zenodo.3271370)

| Take | Peak absolute key impact (N) | Bridge acceleration change (dB) | Left ear pressure change (dB) | Right ear pressure change (dB) |
| --- | ---: | ---: | ---: | ---: |
| M0000 | 24.67 | −21.92 | −24.43 | −26.77 |
| M0001 | 18.80 | −21.37 | −24.29 | −26.82 |
| M0002 | 17.26 | −21.06 | −24.43 | −26.83 |

Changes compare RMS levels at 1.80–2.00 s with 0.10–0.25 s on the source trigger clock. Peak absolute force uses ±30 ms around that trigger. The report also retains the background window at −0.27 to −0.15 s and all channel levels in physical units. Across these takes the bridge and ear channels have measurably different decay. The force transducer measures key/key-bed impact. Hammer velocity, string contact force, pedal travel and an audience-position microphone remain unmeasured in these records.

Run `node scripts/acoustic-data-registry.mjs ingest --source plath-concert-grand-c4`, then `python -m tools.acoustics.plath`. CI publishes `reference-plath-c4.json` with the per-take data and input hashes.

### Simultaneous bridge and ear observations

The same three instrument records provide a shared sample clock for the bridge accelerometer and both player-ear pressure channels. The report compares 0.10–0.35 s with 1.75–2.00 s after the acquisition trigger. It repeats each window 25 ms earlier and later. Each 250 ms window contributes six overlapping Hann segments of 3,125 frames to the spectra, with 16 Hz bin spacing. The signed lag maximizes absolute correlation within ±2 ms. Positive lag means the right waveform follows the left. Competing peaks within 2% of the largest or a maximum at the search boundary flag the lag as ambiguous.

| Unshifted window, range across three takes | Right/left level | Right vs. left waveform lag | Aligned correlation | Right/left phase at the 256 Hz bin |
| --- | ---: | ---: | ---: | ---: |
| Early | +1.96 to +2.02 dB | −0.20 ms | 0.803 to 0.825 | +0.001 to +0.006 rad |
| Late | −0.53 to −0.32 dB | −0.34 to −0.32 ms | 0.575 to 0.616 | +1.304 to +1.317 rad |

The inter-ear balance changes sign in every take and at each of the three window offsets. The report also gives the cross-spectrum from the bridge sensor to each ear. At 256 Hz the early left pressure/acceleration magnitude is −26.61 to −26.42 dB relative to 1 Pa per (m/s²), with squared coherence above 0.998. The late left magnitude falls to −33.13 to −33.10 dB. The reported magnitude is the absolute cross-spectrum divided by reference autospectral power. Phase uses the conjugate of the reference spectrum. These relationships include the string excitation, instrument radiation, room, sensor axis and ear placement. A waveform lag alone does not determine distance. An audience-position channel is still needed for the close/audience comparison.

The existing Plath command writes the signed lags, ambiguity flags, window offsets and frequency-resolved gains, phases and coherences into `rows[].earComparisons` of `reference-plath-c4.json`. The report identifies each unit, both tool versions and the estimator source hash. [Original four-channel measurement and instrument setup](https://doi.org/10.5281/zenodo.3271370)

## Continuous physical pedal gesture synchronized with piano audio

Beici Liang recorded the sustain pedal sensor and stereo performance of Chopin’s Op. 28 No. 7 on a Yamaha baby grand. The selected recording contains 1,391,424 audio frames at 44.1 kHz and 695,712 sensor samples at 22.05 kHz over the same 31.552 seconds. The performance, continuous sensor data and publisher's five pedal-depth labels share a calibration assignment. [Original data and CC BY 4.0 license](https://doi.org/10.5281/zenodo.3237929)

| Publisher pedal label | Complete 20 ms windows | Median window-mean sensor value | 10th–90th percentile |
| --- | ---: | ---: | ---: |
| None | 266 | 417.37 | 401.51–420.69 |
| Quarter | 141 | 308.30 | 300.20–323.32 |
| Half | 822 | 290.87 | 279.93–318.96 |
| Three-quarter | 255 | 276.11 | 274.38–295.04 |
| Full | 93 | 258.53 | 256.26–281.99 |

The measured values decrease as the pedal moves down. Adjacent label distributions overlap, especially quarter and half pedal. The last 255 sensor samples (11.6 ms) have a publisher label and are excluded from complete-window statistics. The report retains the sensor trajectory and left/right audio RMS at 20 ms resolution, plus the sensor readings around all 32 annotated label changes. The sensor's published units do not establish millimetres of pedal or damper travel. Notes and dynamics change during the passage, which limits attribution of stereo-level differences to the pedal.

Run `node scripts/acoustic-data-registry.mjs ingest --source qmul-chopin-continuous-pedal`, then `python -m tools.acoustics.qmul_gesture`. CI publishes `reference-qmul-gesture.json` with timing, hashes, tool versions and per-window measurements.

## Matched repeated-note releases across register and strike velocity

The same Yamaha Disklavier study also provides matched first releases at C2 and C7, and three C4 velocities. For each row, the first 14 MIDI note-on/off times, strike velocities and release velocities match the dry timeline across all four pedal settings. The first release is at tick 386 (0.402 s), and the next strike is at tick 772 (0.804 s). Each value below is the stereo RMS at 0.54–0.72 s minus the RMS at 0.10–0.25 s, measured after the observed acoustic onset, in dB. The registered source includes an eight-second stereo excerpt per condition. [Source recording and MIDI](https://doi.org/10.5281/zenodo.3242149)

| Note | MIDI velocity | Dry | Half (64) | Three-quarter (96) | Full (127) |
| --- | ---: | ---: | ---: | ---: | ---: |
| C2 | 96 | −16.48 | −7.66 | −6.19 | −6.41 |
| C4 | 49 | −27.76 | −17.25 | −2.05 | −1.93 |
| C4 | 80 | −29.31 | −15.26 | −1.99 | −1.99 |
| C4 | 96 | −28.04 | −15.23 | −2.13 | −2.27 |
| C7 | 96 | −24.07 | −14.33 | −14.14 | −20.05 |

Full pedal raised the first-gap level relative to dry by 10.07 dB at C2 and by 25.83/27.32/25.77 dB at C4 velocities 49/80/96. At C7 the observed full-pedal increment was 4.03 dB, smaller than either partial-pedal increment. These are single performances of each gesture; there is no per-string damper measurement. The reports retain readings at −25, 0 and +25 ms and all 15 MIDI events, excluding the unequal last release from the matched observations.

After ingesting `qmul-disklavier-repetitions`, run `python -m tools.acoustics.disklavier_repetitions --case CASE` with `c2-v96`, `c4-v49`, `c4-v80`, `c4-v96` or `c7-v96`. The original C4/96 command and output filename remain supported.

### How much does a repeated strike rise above the preceding sound?

The same five commands also report `rows[].repeatedAttacks` for every pedal depth in the [QMUL recordings](https://doi.org/10.5281/zenodo.3242149). The [measurement plan](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7362124126) fixes the first detected attack as the time origin. Each subsequent frame is predicted from the original MIDI ticks relative to that origin. There is no local peak search or gain correction.

For strikes 2–15, `attackMinusResidual` subtracts the stereo RMS level 30–10 ms before the predicted attack from the level 10–30 ms after it. `attackMinusFirst` compares the post-attack level with the same window of strike 1. Both differences are in dB. The JSON retains the levels, source frames, key-up and hold times, velocities and differences for shifts of −5, 0 and +5 ms. Paired ranges use a common shift. Independent ranges allow the two windows to shift separately.

| CC64 | C4/96 at 804.17 ms | At 95.83 ms | At 87.50 ms |
| ---: | ---: | ---: | ---: |
| 0 | 31.33 | 2.62 | 0.97 |
| 64 | 23.14 | 1.95 | 0.33 |
| 96 | 10.15 | 3.72 | 0.92 |
| 127 | 9.88 | 4.56 | 0.57 |

The columns show unshifted `attackMinusResidual` at three onset intervals. Across 20 sequences, all 280 repeated strikes have a central reading and 265 have all three shifts (825 of 840 pairs). The last key hold in the 15 pedalled sequences is 31.25 ms. Its +5 ms window would extend to 35 ms, so that reading and both ranges are null. The other two shifts remain available. Eligibility flags distinguish a key-state crossing from zero power. The unequal final release remains excluded from paired release measurements.

Each condition has a single take. Timing sensitivity cannot quantify take-to-take variation. These levels combine the new strike with residual strings, pedal response and room sound. A small difference cannot establish whether the hammer reset, its speed or the exact time of a later acoustic onset.

The analysis workflow verifies the two QMUL deposits and saves these five derived JSON reports and the checkout revision in `disklavier-repetitions-<sha>`. This limited artifact remains available if a later source fails verification. Only the complete run can produce `acoustic-analysis-<sha>`. Both workflows still require every applicable registered source to pass.

## Free decay across the upper register

Six isolated Yamaha Disklavier strikes have MIDI velocity 96, release velocity 85, CC64=0 and a two-second key hold. The late window (0.54–0.72 s after observed attack) and the early window (0.10–0.25 s) both precede key-off. The table compares the change in full-band stereo RMS with that of a Hann-windowed power band extending 4% to either side of the equal-tempered fundamental. Stereo channel powers are summed before conversion to dB. The last column compares late band power with the same band during preroll.

| MIDI note | Full-band change | Fundamental-band change | Late fundamental band above preroll |
| ---: | ---: | ---: | ---: |
| 84 | −17.11 dB | −16.10 dB | 69.33 dB |
| 88 | −13.72 dB | −12.17 dB | 68.80 dB |
| 92 | −28.25 dB | −28.03 dB | 55.13 dB |
| 96 | −26.02 dB | −26.39 dB | 51.80 dB |
| 100 | −16.30 dB | −16.54 dB | 47.30 dB |
| 104 | −19.16 dB | −19.45 dB | 42.57 dB |

One strike per key supports a register check on this instrument. The measured decline varies by key, including between neighboring sampled notes. Reproduce with `node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-pedalling` and `python -m tools.acoustics.disklavier_treble`. The JSON records the original source ranges by registered asset ID, hashes, source-frame onsets, six windows from preroll through 1.40 s, three onset shifts and the analysis versions. [Beici Liang, QMUL piano pedalling dataset, CC BY 4.0](https://doi.org/10.5281/zenodo.3242149).

## Isolated C4 strikes at three known velocities

Three separate strikes from the QMUL isolated-note recording share the same stereo microphone setup, MIDI note 60, two-second commanded hold, CC64=0 and release velocity 85. For each take the report locates the acoustic rise approximately 0.50 s after the MIDI timestamp. The table gives the change in stereo RMS and the ratio of power-weighted centroids from 100 Hz to 10 kHz. All windows start from the observed acoustic rise and use the original recording gain.

| MIDI velocity change | RMS change at 20–100 ms | Centroid ratio at 20–100 ms | RMS change at 100–250 ms | Centroid ratio at 100–250 ms |
| --- | ---: | ---: | ---: | ---: |
| 49 → 80 | +8.55 dB | 1.229 | +8.12 dB | 1.120 |
| 80 → 96 | +2.91 dB | 1.056 | +2.60 dB | 1.038 |

Reproduce with `node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-pedalling` and `python -m tools.acoustics.disklavier_dynamics`. The JSON records all six combinations of window and onset offset per take, original signal/MIDI/license hashes and tool versions. Each velocity has one isolated performance on this instrument. The same-piano repeated-note recording supplies a separate comparison. Both belong to calibration. [Beici Liang, QMUL piano pedalling dataset, CC BY 4.0](https://doi.org/10.5281/zenodo.3242149).

## Held notes and the first repeated-note release

The isolated and repeated-note takes on the same QMUL Disklavier use the same note, strike velocity, release velocity (85), pedal command and fixed stereo setup. In the repeated sequence the key is released after 0.402 s and the next strike arrives at 0.804 s. The isolated key is held for two seconds dry and one second with pedal. Both recordings therefore contain the first strike in the early window (0.10–0.25 s), while only the isolated key remains down in the late window (0.54–0.72 s). Window times are relative to each take's detected acoustic rise.

| Dry condition | Held key, late minus early RMS | Released key, late minus early RMS | Released minus held change |
| --- | ---: | ---: | ---: |
| C2/96 | −5.03 dB | −16.48 dB | −11.45 dB |
| C4/49 | −7.38 dB | −27.76 dB | −20.37 dB |
| C4/80 | −7.92 dB | −29.31 dB | −21.39 dB |
| C4/96 | −8.23 dB | −28.04 dB | −19.82 dB |
| C7/96 | −26.02 dB | −24.07 dB | +1.95 dB |

At C7 the dry held note already loses 26.02 dB over these windows. The large decline after release on that recording alone therefore gives insufficient grounds to add a treble damper. At C2 and C4, CC64=127 narrows the released-minus-held difference to +0.07 and +0.17 dB at velocity 96. Each entry compares separate performances. The spread across the ±25 ms window shifts quantifies timing sensitivity. Between-take variability remains unmeasured.

Reproduce each row with `python -m tools.acoustics.disklavier_repetitions --case CASE --isolated-raw work/acoustic-data/raw/qmul-disklavier-pedalling` after ingesting both QMUL sources. The resulting JSON includes paired and independent shift ranges, both source-hash sets and the exact note and pedal events. C4/49 and C4/80 have a registered dry comparison. The three velocity-96 registers also have CC64=64/96/127 comparisons. [Original MIDI and recordings, Beici Liang, CC BY 4.0](https://doi.org/10.5281/zenodo.3242149).

### Piano-rim and rear-room pickup from the same performance

Four mono master tracks from Kimiko Ishizaka’s Bösendorfer 280 performance at Teldex Studio share a 96 kHz, 24-bit timeline of 143,807,971 frames. The session photograph places the U67 ORTF pair (10/11) at the rim and identifies the M50 surround pair (05/06) farther back. The release credits Tobias Lehmann for engineering and Anne-Marie Sylvestre for session production, editing and mixing. The artist’s master-file notice grants CC0, and the album also links CC BY 4.0. The registry retains attribution and verifies the archived publisher notice. [Publisher and track identities](https://kimikoishizaka.bandcamp.com/album/master-tracks-the-open-well-tempered-clavier) · [Archived publisher notice](https://web.archive.org/web/20210127042047id_/https://music.kimiko-piano.com/album/master-tracks-the-open-well-tempered-clavier) · [Annotated session photograph](https://archive.org/download/master-tracks-the-open-well-tempered-clavier/Kimiko%20Ishizaka%20-%20Master%20Tracks-%20The%20Open%20Well-Tempered%20Clavier%20-%20Teldex-Microphone-Placement.jpg)

From section one of each master, verify the registered 2 MiB prefix and decode exactly the common first 768,000 frames. The table uses original channel gains. Stereo RMS averages left and right power. The mono fold averages left and right samples first and compares its power with the stereo average.

| File interval | Rear minus rim RMS | Rim / rear L–R correlation | Rim / rear mono fold |
| --- | ---: | ---: | ---: |
| 2–4 s | −8.87 dB | 0.536 / 0.327 | −1.15 / −1.81 dB |
| 4–6 s | −9.99 dB | −0.014 / 0.049 | −3.07 / −2.80 dB |
| 6–8 s | −10.16 dB | 0.102 / 0.023 | −2.59 / −2.91 dB |

Run `node scripts/acoustic-data-registry.mjs ingest --source ishizaka-teldex-microphones` followed by `python -m tools.acoustics.teldex`. The report includes four original channel levels per window and same-side cross-spectral comparisons. Measured levels combine instrument radiation, mic characteristics, gain and room. The aligned master tracks document one edited performance. Physical distances, preamp gains, an audience-seat coordinate, absolute propagation time, MIDI and pedal depth remain unknown. [Public distribution inventory](https://archive.org/metadata/master-tracks-the-open-well-tempered-clavier)

Windows and the hosted Linux analysis produced the same six waveform-lag and ambiguity decisions. Across all three windows, the 33 checked channel/stereo levels, mono folds, rear-minus-rim differences and correlations agreed within 5.6 × 10⁻¹⁶ in their reported units. The Linux registry job independently fetched the complete registered collection. [Analysis and report](https://github.com/winter-loo/moonlight-piano/actions/runs/46930902955) · [Ingestion and provenance](https://github.com/winter-loo/moonlight-piano/actions/runs/46930924169)

The estimator also repeats the level, correlation and mono-fold calculations after trimming 100 ms from the start or the end of each common two-second window. On these masters the rear-minus-rim level difference moved by at most 0.218 dB across the six trims. This quantifies dependence on the chosen passage boundaries in this performance. The command writes the measured variations and software versions to JSON and places a readable window summary beside it in Markdown.

### Dry Disklavier dynamics across the recorded scale

Beici Liang’s complete CC BY 4.0 dry recording contains 21 keys at four-semitone intervals, MIDI 24 through 104. Each key was struck once at each of velocities 49, 80 and 96, with CC64 at zero. The master reproduces all ten previously registered dry PCM excerpts and their header byte for byte. [Source and original MIDI](https://doi.org/10.5281/zenodo.3242149)

Run `node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-pedalling` and `python -m tools.acoustics.disklavier_scale`. The JSON retains three estimates of acoustic onset for each strike. Each estimate has four held windows, three offsets per window, stereo RMS at recording gain and a 20 Hz–10 kHz power centroid. The Markdown table lists the measured keys in pitch order. Across 42 adjacent velocity pairs the central attack and early-hold levels increased in all 42, the late-hold level in 41, and the tail level in 39. Each pair compares two strikes on the same key.

On MIDI 32 the strongest-rise detector picked a later rise at all three velocities, carrying the tail window past MIDI release. The report retains those failures. An onset rule registered after that discovery selects the first sustained rise above local background and a fraction of the strike peak. The detector alternatives differ by as much as 74.83 ms on the quietest MIDI 24 strike. Inspect the measurements at all three landmarks before fitting weak notes. The recording supplies one take per setting and does not establish repeatability, hammer contact time or perceptual equivalence. [Detector rule and recorded failures](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7353549841)

## Synchronous bass and treble bridge and ear measurements

Six additional PROD07 takes from the same concert grand cover C2 and C6. Each has five columns on one 50 kHz clock: time, key/keybed impact force, acceleration normal to the board at the bridge, and left and right ear pressure at the player-position head. The registry selects twelve ZIP members totalling 31,676,733 bytes and the existing licence record. All six takes are calibration data. Keybed force depends on the action and does not give a bridge driving-point force. These take identifiers do not encode a MIDI strike velocity or a measured pedal position. [Plath dataset and CC BY 4.0 attribution](https://zenodo.org/records/3271370)

| Note | Takes | Peak keybed impact (N) | Bridge level change (dB) | Left ear change (dB) | Right ear change (dB) | Early right / left (dB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| C2 | M0000–M0002 | 19.97 to 22.36 | −9.51 to −9.37 | −11.06 to −11.04 | −10.95 to −10.92 | −0.92 to −0.90 |
| C6 | M0000–M0002 | 26.65 to 34.78 | −20.28 to −19.45 | −37.22 to −36.53 | −45.83 to −42.53 | −2.68 to −2.23 |

Level change compares RMS at 1.80–2.00 s with RMS at 0.10–0.25 s after the acquisition trigger. The early interaural column uses the central 0.10–0.35 s window. C6 lost substantially more ear pressure than local bridge acceleration across these windows. The complete reports retain the background RMS, both ear/bridge complex transfer estimates, coherence and three shifted windows for each take.

Run `node scripts/acoustic-data-registry.mjs ingest --source plath-concert-grand-registers`, then `python -m tools.acoustics.plath --note c2` and `python -m tools.acoustics.plath --note c6`. The outputs are `work/acoustic-analysis/reference-plath-c2.json` and `reference-plath-c6.json`. With no note argument the analyzer continues to emit the original C4 report.

## All 88 dry key excerpts on the Disklavier

The [registered coverage study](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7660668122) uses [Beici Liang’s Disklavier deposit](https://doi.org/10.5281/zenodo.3242149), Zenodo 2019, CC BY 4.0. The 88 WAVs cover A0–C8. Each has 176,400 mono PCM16 samples at 44.1 kHz. The archive name contains v96, the description calls the playing mezzo-forte and labels that dynamic 84, while the separate isolated-scale MIDI uses 80 for its middle layer. There is no corresponding 88-event clock. Keep all excerpts in calibration with unknown key-off, pickup and full-set velocity.

```sh
node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-pedalling
node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-88
python -m tools.acoustics.disklavier_keys
```

The [study archive](evidence/disklavier-88-keys.zip) contains the plan, per-key Markdown and JSON, and an independent integer cross-check. Extract it into an empty directory. Run `python PATH/probe.py` from the repository root after ingestion. No reference audio is in the archive.

### Repeated material

Twenty-one WAVs reproduce the isolated master exactly. For MIDI 24–104 every fourth key, start at the velocity-96 MIDI command frame and take four seconds. Average the left and right PCM24 channels and quantize to PCM16 with nearest-even rounding. All 3,704,400 samples match. The independent check searched every integer offset within one second on either side and compared each channel and the mean for velocities 49, 80 and 96. Only the velocity-96 means at offset zero matched. These excerpts cannot add independent observations. The remaining 67 pitches add coverage on this same piano. Their velocities are unresolved.

### Spectral support

For each note, inspect up to twelve harmonic neighborhoods at file-relative times 0.60–1.40, 0.56–0.96 and 0.95–1.75 s. Use a Hann window and the shared interpolated FFT peak estimator. The search stops below 98% of Nyquist. Retain peaks within 55 dB of the window maximum and at least 12 dB above the same band in the 0.05–0.35 s background. Mark a second qualifying peak within 6 dB and at least one inverse window duration away as ambiguous. Report signed offsets only for an unambiguous fundamental within half a semitone of the labeled key. These are signal quality checks. They do not establish perceptual tolerances or identify individual unison strings.

| MIDI range | Clips | Fundamental resolved in primary window | Resolved in all three |
| --- | ---: | ---: | ---: |
| 21–47 | 27 | 23 | 23 |
| 48–83 | 36 | 33 | 30 |
| 84–108 | 25 | 15 | 8 |
| Total | 88 | 71 | 61 |

No sample reached either PCM rail. The maximum absolute sample was 0.40625 FS at MIDI 46. The primary window had two weak or missing fundamentals (21, 22), one outside the labeled key’s range (30) and fourteen ambiguous peaks. Coverage in the short and later windows was 76 and 70 keys respectively. The marked cases remain in the reports. In particular, the dense treble peaks cannot justify a tuning correction from one FFT maximum.

### Where the 88-key peaks support a dispersion estimate

This [secondary analysis](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7662479866) reuses the windows and the exact peak selections above. After ingestion, run `python -m tools.acoustics.disklavier_keys --output work/acoustic-analysis/dispersion/keys.json --dispersion-output work/acoustic-analysis/dispersion/dispersion.json`. The registered source, calibration role and license checks run before decoding. Markdown accompanies both reports.

Only orders labeled measured enter the unweighted line fit of (frequency / order)² against order². Order numbers stay fixed across gaps. Require no rail hits, a resolved fundamental, at least four orders, positive intercept, 0 < B ≤ 0.02 and R² ≥ 0.95. B is slope divided by intercept. The reports retain every rejection, signed residual in cents, maximum absolute error and the effect of removing each individual upper order when four or more orders remain. The omission results flag sensitivity without changing the primary decision.

| MIDI or source overlap | Keys | Body | Short | Later | All three windows |
| --- | ---: | ---: | ---: | ---: | ---: |
| 21–47 | 27 | 11 | 12 | 10 | 8 |
| 48–83 | 36 | 25 | 29 | 25 | 24 |
| 84–108 | 25 | 1 | 4 | 4 | 1 |
| Exact repeats of the isolated scale | 21 | 11 | 14 | 12 | 11 |
| Other pitches | 67 | 26 | 31 | 27 | 22 |
| Total | 88 | 37 | 45 | 39 | 33 |

Of 264 windows, 176 had enough usable observations for regression and 121 qualified. Of 1,480 omission fits, 486 failed. Five otherwise qualifying windows had at least one failed omission, at MIDI 32 (short), 35 (later), 37 (body and short), and 46 (short). All are in the bass. The windows overlap within each clip. Each pitch appears in one register and one overlap group.

The delivery supplies 88 distinct labels. The other 67 pitches have no verified independent strike or velocity. Several groups of adjacent keys have similar offsets and B values. Keep this material out of independent tests and defer any new parameter anchors pending the [source check](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7662543721). Even a stable B cannot uniquely determine core diameter, winding, tension or speaking length.

Extract the [dispersion reports and independent checks](evidence/disklavier-88-dispersion.zip) to a fresh folder. Run these commands there, with the first archive above as input.

```sh
python -B audit_keys.py PATH/disklavier-88-keys.zip --out fresh.json
python -B compare.py PATH/disklavier-88-keys.zip
```

The first script fits the frozen decimal frequencies by rational arithmetic. Its output reproduces `independent.json`. The second checks every remeasured peak row and compares the two saved regressions. All selections and omission decisions agreed across 20,738 numeric comparisons. The largest absolute difference in B was below 1.52 × 10⁻¹⁷ and in residuals below 7.69 × 10⁻¹³ cents. Both calculations use the same underlying measurements. Archive SHA-256 is `ac1fe0febbda7ca0713de98a642f4cb387f8413e71830a5e6a1e331f62a89b52`.

### Waveform comparisons between neighboring pitches

[Liang, Fazekas and Sandler, §II.A](https://www.eurasip.org/Proceedings/Eusipco/Eusipco2018/papers/1570437306.pdf#page=2) describe using 88 mezzo-forte notes from the same piano to form attack and decay templates. The [deposit metadata](https://doi.org/10.5281/zenodo.3242149) describes that recording session. The 21 exact waveform matches above establish overlap at specific pitches. Neither reference gives a file-by-file processing history for the distributed mono excerpts.

The [registered waveform check](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7662543721) used the original mono calibration archive. For every anchor between one and eight semitones from the query, resample it about 0.5 s by the nominal equal-tempered ratio using linear interpolation. Choose one integer lag in ±100 ms by signed cosine similarity over 0.50–0.80 s. Keep the lag for 0.95–1.25 s and 1.35–1.65 s and for the 1–6 kHz comparisons. The latter use a zero-phase Butterworth bandpass. Suppress correlations if either RMS is below one PCM16 step. A flag requires at least 0.98 in the full band and 0.90 in the restricted band in each of the three windows. These cutoffs test one transformation hypothesis.

| Comparisons | Pairs | Full threshold in first window | Full in all three | Restricted in all three | Both in all three |
| --- | ---: | ---: | ---: | ---: | ---: |
| Other pitches against anchors | 248 | 12 | 2 | 1 | 0 |
| Distinct anchor pairs, both directions | 78 | 0 | 0 | 0 | 0 |

The synthetic rate changes all recovered their known lags. Independent noise, silence and a low sine all failed the combined screen as intended. The real data produced no flags. The comparison does not test other processing such as time-preserving pitch changes. It neither establishes a transposition history nor verifies independent takes for the remaining 67 pitches. Keep the original 21 exact matches and retain all files in calibration.

Extract the [plan, verifier and complete pair table](evidence/disklavier-key-origin.zip) into a new folder after ingesting the registered sources. From the repository root with the root on `PYTHONPATH`, run `python -B DIRECTORY/check_origin.py --output DIRECTORY/fresh.json`. The script rejects an existing output file. The original archive SHA-256 is `9e4bf6eb5bbcb12abc5fb2f8142e215521da0309bf085c6cfb89610744682070`.

## Unstruck receiver and the observation interval

[Registered estimator checks](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7661295074) use generated signals. **There is still no controlled piano recording in this comparison.** An unstruck target can also be present in the driver's partials, microphone spill or the room.

The existing `rmsDbfs` and `baselineDifferenceDb` fields apply a forward and reverse third-order Butterworth bandpass to channel one of the full file. Read those as historical diagnostics. The filter can smear an event across a time boundary. In a 3 s test at 24 and 48 kHz, two versions shared an identical 1–2 s interval and the same low 392 Hz component. Adding more 392 Hz energy only after that interval increased the older reading by 13.11 dB. The new central-window difference stayed at zero.

Use `windowAnalysis` to inspect the requested interval at its original sample positions and shifted by ±5 ms. The end frame is exclusive. Intervals outside the recording are unavailable. A declared release is checked against the start of each interval. These placements overlap and are a sensitivity analysis. They provide no estimate of variability between takes.

- Subtract each segment's mean, use a periodic Hann taper and sum one-sided power within ±5 Hz of the declared frequency. Divide the doubled squared bin magnitudes by the segment length times the sum of squared taper values. Average segment powers per channel and channel powers before computing dBFS. A full-scale sine measures approximately −3.01 dBFS. Each segment is at most one second. Starts are evenly spaced between the first and last full segment with at least half overlap up to frame rounding.
- Reject the window reading if its Hann main lobe cannot fit in 10 Hz or if the band reaches the common guarded Nyquist limit. To screen numerical residue, use the larger of 10⁻³⁰ and the square of the product of peak amplitude, segment length and float64 machine epsilon. Apply this per channel and average floors when pooling power. Report raw pooled power and the floor, with a null level at or below that floor. A missing reference yields no dB difference. This conservative screen does not quantify microphone noise.
- The case pair still requires matched excitation, pedal, instrument, microphone and observation shape, and `targetWasStruck: false`. The historical jobs without receiver metadata remain `band-only`. For a declared pair, use separate recordings in one evidence role with the same channel selection and `noteOffSeconds`. Set `conditions.receiver` to `{"note":67,"state":"resting","struck":false}` in the reference and change the state to `silently-held` in the other take. The driver must be a different key. The target frequency must be within half a semitone of the stated key on the A4=440 Hz grid. The declared key-off time is a command. Physical damper contact needs separate instrumentation.

Use the same controller scale on both takes. Velocity and pedal accept normalized values or MIDI codes through 127. The driver velocity must be positive. Compare the first blocks reaching 1% and 10% of each take's peak RMS envelope. A common quiet transient can obscure a half-second driver offset at 1%. A difference larger than one envelope step at either threshold or a 10% crossing at or after release is marked `timing-mismatch`. Inspect the signed onset, hold and 10% crossing differences and all `afterDriverRelease` flags. Both thresholds can still respond to loud background noise. Timing agreement cannot establish synchronized key motion. A mismatched or undocumented pair can describe observed band energy only.

### Reproduce the checks

Use the acoustic Python environment. Generate the stereo pair separately so the original fixture suite stays intact.

```sh
python -m tools.acoustics.fixtures --receiver-pair --output work/acoustic-analysis/receiver-fixtures
python -m tools.acoustics.cli --manifest work/acoustic-analysis/receiver-fixtures/job.json --output work/acoustic-analysis/receiver-pair
python -m unittest discover -s tests/acoustics -p test_receiver.py -v
```

Extract the [reference and current results, standalone oracle, plan and generated report](evidence/silent-receiver-windows.zip). With the project root on `PYTHONPATH`, run `python -B DIRECTORY/receiver_audit.py --check-windows fresh.json`. The independent integer-cycle projection verifies the analytic signals. All 22 central comparisons passed, including missing targets and changes confined to the preceding or following second. Left-only and right-only targets both measured −24.0824 dBFS after channel pooling. In the separate quantized fixture, opposite-polarity targets with twofold amplitude change yielded 6.0206 dB at all three placements. These results establish estimator behavior only.

## When sustain begins before, with or after the key

Beici Liang's [QMUL Disklavier deposit](https://doi.org/10.5281/zenodo.3242149) (2019, CC BY 4.0) includes 567 isolated pedalled strikes. These are calibration performances on the same piano. The [comparison plan](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7656769270) covers MIDI 24–104 every four semitones, velocities 49, 80 and 96 and sustain values 64, 96 and 127. For each pitch, velocity and depth, subtract the take with sustain pressed 0.5 s before the note. The alternatives press sustain at the note (key first in the file) or 0.5 s later. The key releases at +1 s, velocity 85. The pedal lifts at +2 s. Even the later press precedes key release.

All events share the [registered +0.500 s recording origin correction](https://github.com/winter-loo/moonlight-piano/issues/20#issuecomment-7656851967). The analysis retains a second set of readings on the uncorrected MIDI clock. It never moves a window to a detected attack. The 44.1 kHz stereo windows cover 0.10–0.35, 0.65–0.90, 1.20–1.45 and 1.65–1.90 s from key down. Earlier and later estimates use a common ±25 ms displacement.

Here the level is the 1.20–1.45 s reading after key release. The relative column subtracts each take's own 0.10–0.35 s reading before comparing takes. This also removes any difference already present in that early window. Each row contains 63 pairs. Span is the largest within-pair change across the three shifts. Sign changes count relative contrasts on both sides of zero.

| CC64 | Pedal command | Median change (dB) | Median relative change (dB) | Largest relative span (dB) | Sign changes | Flagged pairs |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 64 | At strike | −0.691 | −0.734 | 3.385 | 5 | 31 |
| 64 | 500 ms later | −1.551 | −1.655 | 5.952 | 6 | 31 |
| 96 | At strike | −0.380 | −0.081 | 1.783 | 8 | 9 |
| 96 | 500 ms later | −3.394 | −2.446 | 2.926 | 5 | 7 |
| 127 | At strike | −0.365 | +0.166 | 1.642 | 7 | 7 |
| 127 | 500 ms later | −3.265 | −2.158 | 3.097 | 6 | 7 |

There are 48 flagged strikes across 92 of the 378 comparisons. The central sustained detector was over 50 ms from the corrected origin on 45 anticipatory and two synchronous takes. On MIDI 80, velocity 49, CC64 96, synchronous, one sustained landmark was missing. All flagged cases remain in the fixed-time results. The strongest-rise detector can also select a later transient. The three shifts quantify timing sensitivity, and the single take per condition leaves between-performance variability unknown. Controller timing cannot identify damper displacement, independent sympathetic transfer or repedalling.

The 18 adjacent ranges of the 673,489,586-byte AIFF are checked as one stream against the deposit MD5 and the registered SHA-256. The header and nine previously measured excerpts match the same byte locations. The raw recording stays in ignored local storage. An independent signed PCM24 decoder recovered all 13,608 stereo level readings, both clocks included. The audit checked 9,072 signed contrasts and 48 medians. The archived Windows run had zero discrepancy in the window measurements.

Reproduce from the repository root with the analysis dependencies installed.

```sh
node scripts/acoustic-data-registry.mjs ingest --source qmul-disklavier-pedalling
python -m tools.acoustics.disklavier_timing --raw work/acoustic-data/raw/qmul-disklavier-pedalling --output-dir work/acoustic-analysis
```

When all registered files already exist, `verify-local` can replace `ingest` in the first command. The [derived reports, independent decoder and nine earlier controls](evidence/disklavier-timing.zip) contain no source audio. Extract them under `work/timing-check`. Run `python work/timing-check/check_timing.py work/acoustic-data/raw/qmul-disklavier-pedalling work/acoustic-analysis/reference-disklavier-timing.json work/timing-check/verify_prior.json work/timing-check/recheck.json`. The input report digest includes local command paths and tool versions. CI retains a timing-only artifact at the checked-out revision even if a later unrelated source fails.
