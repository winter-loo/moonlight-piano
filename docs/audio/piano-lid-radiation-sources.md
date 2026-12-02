# Grand-piano lid radiation and microphone geometry

## Open and closed lid at two metres

Brandner, Meyer-Kahlen and Frank recorded individual grand-piano notes from A0 through C8 at 48 kHz with the lid open and closed. Their array used 22 microphones at a nominal 2 m radius about a point inside the instrument. Table 1 gives each azimuth and elevation. Azimuth 0° faces away from the keyboard toward the tail, and 270° faces the opening. The room had a reported 0.7 s reverberation time. The authors applied floor corrections to the lower ring and nadir. [DAGA 2020 paper, Figs. 1–2 and Table 1](https://pub.dega-akustik.de/DAGA_2020/data/articles/000301.pdf)

The authors' reconstructed patterns were similar across lid positions at 500 Hz and 1 kHz. At 3 kHz the open instrument projected upward and sideways, while the closed instrument projected principally downward and toward the tail. These are directional **magnitude** observations. The analysis discarded phase, used third-order spherical harmonics and limited the displayed range to 25 dB. I found no linked raw take or explicit commercial data licence in the proceedings. [Measurement processing and Figs. 5–8](https://pub.dega-akustik.de/DAGA_2020/data/articles/000301.pdf#page=3)

## Near the curved rim

DPA placed a calibrated vertical array 0.60 m outside a Kawai's curved rim, on the side facing the lid opening. Its omnidirectional capsules were spaced 0.10 m apart. At heights 0.10, 0.50 and 1.00 m above the string plane, the reported SPL with the 80 cm prop changed by **−6, −6 and −8 dB** respectively relative to the lid removed at the same receiver. With the 12 cm prop the corresponding changes were **−6, −5 and −6 dB**. These differences are calculated from the rounded values in Fig. 5. The prop dimensions describe lengths, so reproducing the angles would require the hinge and support geometry. The published spectra are sequence averages. The article supplies figures and listening examples; a licensed multichannel measurement archive was not identified. [DPA measurements, Figs. 4–6 and Fact Box 1](https://www.dpamicrophones.com/mic-university/background-knowledge/piano-sound-fields-and-miking-implications/)

## Recorded comparisons and permissions

The BiVib library contains paired-condition material for a Yamaha DC3 M4 grand. A KEMAR binaural head occupied the player's listening position for closed, fully open and detached-lid runs. The authors describe 96 kHz, 24-bit WAVs at ten MIDI velocities. The recording licence is CC BY-NC-SA 4.0. Commercial model development would require additional permission from the rights holders. [Authors' methods and data licence](https://www.mdpi.com/2076-3417/9/5/914) · [BiVib deposit](https://zenodo.org/records/2573232)

For the existing open-lid Steinway D comparison, Princeton distributes the Piano Bar and House ORTF audio under CC BY 4.0. They provide an inside and audience view of that instrument with its lid in one position. The repository already documents their room, microphone differences, editing and fixed-gain measurements. [Recording setup](https://bitklavier.com/the-bitklavier-grand/) · [Piano Bar](https://doi.org/10.34770/r75s-9j74) · [House ORTF](https://doi.org/10.34770/5d16-w750) · [Project measurements](objective-acoustic-reports.md)

## Proposed development comparison for #17

Render the same score and board excitation through independently specified lid geometry with a fixed reference gain. At the DPA positions, compare broadband SPL differences with the lid removed baseline and examine the one-third-octave changes separately. At the IEM positions, compare upper, lateral and lower directions within each frequency band and retain both lid states. The current above-plane bridge strip covers only the upper receivers. Testing the full 3 kHz pattern requires below-board radiation and cabinet geometry. Record room treatment, smoothing, coordinate mapping and any geometry assumptions alongside the comparison. Exact phase, model-specific coefficients and a perceptual tolerance would need independent evidence.
