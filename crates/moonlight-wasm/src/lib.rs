//! WebAssembly realtime boundary used by the browser AudioWorklet.
//! Initialization may parse the embedded model. The render entry point is bounded,
//! allocation-free, and crosses the JS/WASM boundary once per render quantum.

use std::cell::RefCell;

use moonlight_dsp::{
    BasicPianoEngine, CaptureLayout, CapturePose, FullKeyboardEngine, KeyboardEngine,
    KeyboardSwitchBlockers, OctaveEngine, PianoEngine, PianoEvent, PianoEventKind, ProcessError,
    MAX_BLOCK_FRAMES, MAX_EVENTS_PER_BLOCK,
};
use moonlight_model::{parse_model_pack, parse_physical_keyboard, parse_rigid_octave};

const C4_MODEL: &str = include_str!("../../../fixtures/physical-c4/minimal-c4.mlpiano");

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct WasmEvent {
    frame_offset: u32,
    kind: u32,
    note: u32,
    value: f32,
}

struct WasmEngine {
    engine: Core,
    active_voices: u32,
    blockers: KeyboardSwitchBlockers,
    // ABI 8 appends the current grand hammer shift position.
    // All fields describe the last rendered block. Basic mode leaves them zeroed.
    hammer_diagnostics: [f64; 19],
    board_snapshot: Vec<f64>,
    key_snapshot: [f64; 3],
    events: [WasmEvent; MAX_EVENTS_PER_BLOCK],
    output: [f32; MAX_BLOCK_FRAMES * 2],
}

enum Core {
    C4(Box<PianoEngine>),
    Basic(Box<BasicPianoEngine>),
    Octave(Box<OctaveEngine>),
    Full(Box<FullKeyboardEngine>),
}

thread_local! {
    static ENGINE: RefCell<Option<WasmEngine>> = const { RefCell::new(None) };
    static KEYBOARD_PACK: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
}

#[no_mangle]
pub extern "C" fn moonlight_engine_abi_version() -> u32 {
    moonlight_model::WASM_ENGINE_ABI
}

#[no_mangle]
pub extern "C" fn moonlight_engine_init(sample_rate_hz: u32, seed_lo: u32, seed_hi: u32) -> i32 {
    let seed = (u64::from(seed_hi) << 32) | u64::from(seed_lo);
    let pack = match parse_model_pack(C4_MODEL, sample_rate_hz) {
        Ok(pack) => pack,
        Err(_) => return 1,
    };
    let engine = match PianoEngine::new(&pack, sample_rate_hz, seed) {
        Ok(engine) => engine,
        Err(_) => return 2,
    };
    install(Core::C4(Box::new(engine)))
}

fn install(engine: Core) -> i32 {
    let snapshot_len = match &engine {
        Core::Octave(engine) => engine.board_mode_energies().map_or(0, |m| 4 + m.len()),
        Core::Full(engine) => engine.board_mode_energies().map_or(0, |m| 4 + m.len()),
        _ => 0,
    };
    ENGINE.with(|slot| {
        *slot.borrow_mut() = Some(WasmEngine {
            engine,
            key_snapshot: [0.0; 3],
            board_snapshot: vec![0.0; snapshot_len],
            active_voices: 0,
            blockers: KeyboardSwitchBlockers::default(),
            hammer_diagnostics: [0.0; 19],
            events: [WasmEvent::default(); MAX_EVENTS_PER_BLOCK],
            output: [0.0; MAX_BLOCK_FRAMES * 2],
        });
    });
    0
}

#[no_mangle]
pub extern "C" fn moonlight_octave_init(rate: u32, seed_lo: u32, seed_hi: u32) -> i32 {
    init_octave(
        include_str!("../../../fixtures/physical-octave/middle-octave.mlpiano"),
        rate,
        seed_lo,
        seed_hi,
    )
}

#[no_mangle]
pub extern "C" fn moonlight_unison_init(rate: u32, seed_lo: u32, seed_hi: u32) -> i32 {
    init_octave(
        include_str!("../../../fixtures/physical-octave/unison-octave.mlpiano"),
        rate,
        seed_lo,
        seed_hi,
    )
}

#[no_mangle]
pub extern "C" fn moonlight_board_init(rate: u32, seed_lo: u32, seed_hi: u32) -> i32 {
    init_octave(
        include_str!("../../../fixtures/physical-octave/board-octave.mlpiano"),
        rate,
        seed_lo,
        seed_hi,
    )
}

#[no_mangle]
pub extern "C" fn moonlight_keyboard_init(rate: u32, seed_lo: u32, seed_hi: u32) -> i32 {
    load_keyboard(rate, seed_lo, seed_hi, false, None)
}

/// Obtain a writable region for one UTF-8 pack before starting the worklet.
#[no_mangle]
pub extern "C" fn moonlight_keyboard_pack_buffer(len: u32) -> *mut u8 {
    KEYBOARD_PACK.with(|slot| {
        let mut bytes = slot.borrow_mut();
        bytes.clear();
        let len = len as usize;
        if len == 0
            || len > moonlight_model::KEYBOARD_PACK_MAX_BYTES
            || bytes.try_reserve_exact(len).is_err()
        {
            return std::ptr::null_mut();
        }
        bytes.resize(len, 0);
        bytes.as_mut_ptr()
    })
}

#[no_mangle]
pub extern "C" fn moonlight_keyboard_init_pack(rate: u32, seed_lo: u32, seed_hi: u32) -> i32 {
    load_keyboard(rate, seed_lo, seed_hi, true, None)
}

#[no_mangle]
pub extern "C" fn moonlight_keyboard_init_capture(
    rate: u32,
    seed_lo: u32,
    seed_hi: u32,
    external_pack: u32,
    placement: u32,
    layout: u32,
) -> i32 {
    let placement = match placement {
        0 => "performer",
        1 => "inside",
        2 => "audience",
        _ => return 1,
    };
    let layout = match layout {
        0 => CaptureLayout::SpacedOmni,
        1 => CaptureLayout::XyCardioid { aim_m: [0.0; 3] },
        _ => return 1,
    };
    if external_pack > 1 {
        return 1;
    }
    load_keyboard(
        rate,
        seed_lo,
        seed_hi,
        external_pack == 1,
        CapturePose::named(placement, layout),
    )
}

fn load_keyboard(
    rate: u32,
    seed_lo: u32,
    seed_hi: u32,
    external: bool,
    pose: Option<CapturePose>,
) -> i32 {
    let bytes;
    let text = if external {
        bytes = KEYBOARD_PACK.take();
        let Ok(text) = std::str::from_utf8(&bytes) else {
            return 1;
        };
        text
    } else {
        include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano")
    };
    let seed = (u64::from(seed_hi) << 32) | u64::from(seed_lo);
    let pack = match parse_physical_keyboard(text, rate) {
        Ok(pack) => pack,
        Err(moonlight_model::ModelError::PackageChecksumMismatch) => return 3,
        Err(moonlight_model::ModelError::IncompatibleKeyboardAbi) => return 4,
        Err(moonlight_model::ModelError::InvalidPackageManifest) => return 5,
        Err(_) => return 1,
    };
    let Ok(engine) = FullKeyboardEngine::new_with_capture(&pack, rate, seed, pose) else {
        return 2;
    };
    install(Core::Full(Box::new(engine)))
}

#[no_mangle]
pub extern "C" fn moonlight_capture_move(
    x: f64,
    y: f64,
    z: f64,
    layout: u32,
    aim_x: f64,
    aim_y: f64,
    aim_z: f64,
    frames: u32,
) -> i32 {
    let layout = match layout {
        0 => CaptureLayout::SpacedOmni,
        1 => CaptureLayout::XyCardioid {
            aim_m: [aim_x, aim_y, aim_z],
        },
        _ => return 1,
    };
    ENGINE.with(|slot| {
        let mut state = slot.borrow_mut();
        let Some(Core::Full(engine)) = state.as_mut().map(|state| &mut state.engine) else {
            return 1;
        };
        let pose = CapturePose {
            center_m: [x, y, z],
            layout,
        };
        i32::from(engine.move_capture_to(pose, frames).is_err())
    })
}

#[no_mangle]
pub extern "C" fn moonlight_capture_info(field: u32) -> u32 {
    ENGINE.with(|slot| {
        let slot = slot.borrow();
        let Some(Core::Full(engine)) = slot.as_ref().map(|state| &state.engine) else {
            return 0;
        };
        let Some((delay, bytes)) = engine.capture_info() else {
            return 0;
        };
        match field {
            0 => delay as u32,
            1 => bytes as u32,
            _ => 0,
        }
    })
}

fn init_octave(text: &str, rate: u32, seed_lo: u32, seed_hi: u32) -> i32 {
    let seed = (u64::from(seed_hi) << 32) | u64::from(seed_lo);
    let Ok(pack) = parse_rigid_octave(text, rate) else {
        return 1;
    };
    let Ok(engine) = OctaveEngine::new(&pack, rate, seed) else {
        return 2;
    };
    install(Core::Octave(Box::new(engine)))
}

#[no_mangle]
pub extern "C" fn moonlight_basic_init(sample_rate_hz: u32) -> i32 {
    let engine = match BasicPianoEngine::new(sample_rate_hz) {
        Ok(engine) => engine,
        Err(_) => return 2,
    };
    install(Core::Basic(Box::new(engine)))
}

#[no_mangle]
pub extern "C" fn moonlight_event_buffer_ptr() -> *mut WasmEvent {
    ENGINE.with(|slot| {
        let mut slot = slot.borrow_mut();
        slot.as_mut()
            .map_or(std::ptr::null_mut(), |state| state.events.as_mut_ptr())
    })
}

#[no_mangle]
pub extern "C" fn moonlight_output_buffer_ptr() -> *const f32 {
    ENGINE.with(|slot| {
        let slot = slot.borrow();
        slot.as_ref()
            .map_or(std::ptr::null(), |state| state.output.as_ptr())
    })
}

#[no_mangle]
pub extern "C" fn moonlight_active_voices_ptr() -> *const u32 {
    ENGINE.with(|slot| {
        let slot = slot.borrow();
        slot.as_ref()
            .map_or(std::ptr::null(), |state| &state.active_voices)
    })
}

/// Optional ABI 8 diagnostic. Read the u32 after rendering and reacquire after
/// successful initialization. Null for engines without whole-keyboard state.
#[no_mangle]
pub extern "C" fn moonlight_keyboard_switch_blockers_ptr() -> *const u32 {
    ENGINE.with(|slot| {
        let slot = slot.borrow();
        match slot.as_ref() {
            Some(state) if matches!(state.engine, Core::Full(_)) => {
                std::ptr::from_ref(&state.blockers).cast()
            }
            _ => std::ptr::null(),
        }
    })
}

/// Read-only shared diagnostic block. Obtain once after initialization; reading
/// it does not require another JS/WASM call in the realtime render path.
#[no_mangle]
pub extern "C" fn moonlight_hammer_diagnostics_ptr() -> *const f64 {
    ENGINE.with(|slot| {
        let slot = slot.borrow();
        slot.as_ref()
            .map_or(std::ptr::null(), |state| state.hammer_diagnostics.as_ptr())
    })
}

/// Called on demand from the worklet message handler between render quanta.
#[no_mangle]
pub extern "C" fn moonlight_key_snapshot_ptr(note: u32) -> *const f64 {
    ENGINE.with(|slot| {
        let mut slot = slot.borrow_mut();
        let Some(state) = slot.as_mut() else {
            return std::ptr::null();
        };
        let diagnostics = u8::try_from(note)
            .ok()
            .and_then(|note| match &state.engine {
                Core::Octave(e) => e.key_diagnostics(note),
                Core::Full(e) => e.key_diagnostics(note),
                _ => None,
            });
        let Some((lift, key)) = diagnostics else {
            return std::ptr::null();
        };
        state.key_snapshot = [key.string_energy_joules, lift, key.input_energy_joules];
        state.key_snapshot.as_ptr()
    })
}

#[no_mangle]
pub extern "C" fn moonlight_board_snapshot_ptr() -> *const f64 {
    ENGINE.with(|slot| {
        let mut slot = slot.borrow_mut();
        let Some(state) = slot.as_mut() else {
            return std::ptr::null();
        };
        match &state.engine {
            Core::Octave(e) => write_board_snapshot(e, &mut state.board_snapshot),
            Core::Full(e) => write_board_snapshot(e, &mut state.board_snapshot),
            _ => std::ptr::null(),
        }
    })
}

fn write_board_snapshot<const P: usize>(
    engine: &KeyboardEngine<P>,
    snapshot: &mut [f64],
) -> *const f64 {
    let (Some(d), Some(modes)) = (engine.board_diagnostics(), engine.board_mode_energies()) else {
        return std::ptr::null();
    };
    let (header, energies) = snapshot.split_at_mut(4);
    header.copy_from_slice(&[
        modes.len() as f64,
        d.energy_j,
        d.active_modes as f64,
        d.system_balance_error_j,
    ]);
    for (out, energy) in energies.iter_mut().zip(modes) {
        *out = energy;
    }
    snapshot.as_ptr()
}

#[no_mangle]
pub extern "C" fn moonlight_process_block(
    block_start_lo: u32,
    block_start_hi: u32,
    frame_count: u32,
    event_count: u32,
) -> i32 {
    if frame_count == 0 || frame_count as usize > MAX_BLOCK_FRAMES {
        return 3;
    }
    if event_count as usize > MAX_EVENTS_PER_BLOCK {
        return 4;
    }
    let block_start = (u64::from(block_start_hi) << 32) | u64::from(block_start_lo);

    ENGINE.with(|slot| {
        let mut slot = slot.borrow_mut();
        let Some(state) = slot.as_mut() else {
            return 5;
        };

        let mut events = [PianoEvent {
            frame: 0,
            kind: PianoEventKind::Reset,
        }; MAX_EVENTS_PER_BLOCK];

        for (source, event) in state
            .events
            .iter()
            .copied()
            .zip(events.iter_mut())
            .take(event_count as usize)
        {
            if source.frame_offset >= frame_count {
                return 6;
            }
            if matches!(source.kind, 1 | 2 | 7) && source.note > 127 {
                return 6;
            }
            let Some(frame) = block_start.checked_add(u64::from(source.frame_offset)) else {
                return 6;
            };
            let kind = match source.kind {
                1 => PianoEventKind::NoteOn {
                    note: source.note as u8,
                    velocity: source.value,
                },
                2 => PianoEventKind::NoteOff {
                    note: source.note as u8,
                    release_velocity: source.value,
                },
                3 => PianoEventKind::Reset,
                4 => PianoEventKind::Sustain {
                    position: source.value,
                },
                5 => PianoEventKind::UnisonWidth {
                    width: source.value,
                },
                6 => PianoEventKind::BoardCoupling {
                    amount: source.value,
                },
                9 => PianoEventKind::UnaCorda {
                    position: source.value,
                },
                8 => PianoEventKind::Sostenuto {
                    position: source.value,
                },
                7 if source.value == 0.0 => PianoEventKind::SilentKeyDown {
                    note: source.note as u8,
                },
                _ => return 7,
            };
            *event = PianoEvent { frame, kind };
        }

        let (left, remaining) = state.output.split_at_mut(MAX_BLOCK_FRAMES);
        let output = &mut left[..frame_count as usize];
        let okay = match &mut state.engine {
            Core::C4(engine) => engine
                .process_block(block_start, &events[..event_count as usize], output)
                .is_ok(),
            Core::Octave(engine) => engine
                .process_stereo_block(
                    block_start,
                    &events[..event_count as usize],
                    output,
                    &mut remaining[..frame_count as usize],
                )
                .is_ok(),
            Core::Full(engine) => {
                let batch = &events[..event_count as usize];
                let result = engine.process_stereo_block(
                    block_start,
                    batch,
                    output,
                    &mut remaining[..frame_count as usize],
                );
                match &result {
                    Ok(report) => state.blockers.observe(engine, report, batch),
                    Err(ProcessError::NonFiniteOutput) => {
                        state.blockers = KeyboardSwitchBlockers::default();
                    }
                    Err(_) => {}
                }
                result.is_ok()
            }
            Core::Basic(engine) => engine
                .process_stereo_block(
                    block_start,
                    &events[..event_count as usize],
                    output,
                    &mut remaining[..frame_count as usize],
                )
                .is_ok(),
        };
        state.active_voices = match &state.engine {
            Core::Octave(engine) => engine.state_counts().active_strings as u32,
            Core::Full(engine) => engine.state_counts().active_strings as u32,
            Core::C4(engine) => engine.state_counts().active_strings as u32,
            Core::Basic(engine) => engine.active_voices() as u32,
        };
        match &state.engine {
            Core::Octave(engine) => {
                state.hammer_diagnostics[16] = engine.sustain_position();
                state.hammer_diagnostics[17] = f64::from(engine.sostenuto_position());
                state.hammer_diagnostics[18] = f64::from(engine.grand_shift_position());
            }
            Core::Full(engine) => {
                state.hammer_diagnostics[16] = engine.sustain_position();
                state.hammer_diagnostics[17] = f64::from(engine.sostenuto_position());
                state.hammer_diagnostics[18] = f64::from(engine.grand_shift_position());
            }
            _ => {}
        }
        if let Core::C4(engine) = &state.engine {
            let hammer = engine.hammer_diagnostics();
            state.hammer_diagnostics = [
                hammer.force_newtons,
                hammer.peak_force_newtons,
                hammer.compression_meters,
                hammer.peak_compression_meters,
                hammer.initial_velocity_mps,
                hammer.hammer_velocity_mps,
                hammer.contact_seconds,
                hammer.hammer_energy_joules,
                hammer.string_energy_joules,
                hammer.total_energy_joules,
                hammer.dissipated_energy_joules,
                hammer.input_energy_joules,
                hammer.max_energy_error_joules,
                f64::from(hammer.contact_count),
                if hammer.in_contact { 1.0 } else { 0.0 },
                engine.damper_lift(),
                engine.sustain_position(),
                f64::from(engine.sostenuto_position()),
                0.0,
            ];
        }
        if okay {
            0
        } else {
            output.fill(0.0);
            remaining[..frame_count as usize].fill(0.0);
            8
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use moonlight_model::parse_model_pack;

    #[test]
    fn keyboard_switch_diagnostic_tracks_applied_events_and_preserves_the_last_valid_block() {
        assert_eq!(moonlight_basic_init(48_000), 0);
        assert!(moonlight_keyboard_switch_blockers_ptr().is_null());
        assert_eq!(moonlight_keyboard_init(48_000, 17, 0), 0);
        let pointer = moonlight_keyboard_switch_blockers_ptr();
        assert!(!pointer.is_null());
        let event = |kind, note, value| WasmEvent {
            frame_offset: 0,
            kind,
            note,
            value,
        };
        let reset = event(3, 0, 0.);
        let mut start = 0;
        let mut check = |batch: &[WasmEvent], accepted: bool, expected| {
            ENGINE.with(|slot| {
                slot.borrow_mut().as_mut().unwrap().events[..batch.len()].copy_from_slice(batch);
            });
            let status = moonlight_process_block(start, 0, 8, batch.len() as u32);
            assert_eq!(status == 0, accepted);
            assert_eq!(moonlight_keyboard_switch_blockers_ptr(), pointer);
            ENGINE.with(|slot| {
                assert_eq!(slot.borrow().as_ref().unwrap().blockers.mask(), expected);
            });
            start += 8;
        };
        check(&[], true, 0);
        check(&[event(7, 60, 0.), event(7, 64, 0.)], true, 1);
        check(&[event(2, 60, 0.), event(4, 0, 0.01)], true, 3);
        check(&[event(8, 0, 1.), event(9, 0, 0.5)], true, 15);
        check(&[reset, event(1, 0, 0.5)], false, 15);
        check(&[event(6, 0, 0.5)], true, 31);
        check(&[reset, event(5, 0, 1.)], true, 16);
        check(&[], true, 16);
        check(&[event(5, 0, 1.), reset], true, 0);
        check(&[event(1, 60, 0.9)], true, 1);
        check(&[event(2, 60, 0.5)], true, 0);
    }

    #[test]
    fn failed_package_replacement_preserves_sounding_keyboard_sample_for_sample() {
        use moonlight_model::{encode_keyboard_package, KeyboardOrigin, KEYBOARD_PACK_MAX_BYTES};

        let input = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
        let origin = KeyboardOrigin {
            voicing_id: "test".into(),
            capture_id: "dry".into(),
            generator: "test-v1".into(),
            source_license: "test-fixture".into(),
            provenance_sha256: "0".repeat(64),
        };
        let package =
            encode_keyboard_package(&input.replace("\r\n", "\n"), 48_000, &origin).unwrap();
        let load = |bytes: &[u8]| {
            KEYBOARD_PACK.with(|slot| *slot.borrow_mut() = bytes.to_vec());
            moonlight_keyboard_init_pack(48_000, 17, 0)
        };
        let render = |bytes: &[u8], interrupt: bool| {
            assert_eq!(load(bytes), 0);
            ENGINE.with(|slot| {
                slot.borrow_mut().as_mut().unwrap().events[0] = WasmEvent {
                    frame_offset: 0,
                    kind: 1,
                    note: 60,
                    value: 0.8,
                };
            });
            assert_eq!(moonlight_process_block(0, 0, 128, 1), 0);
            if interrupt {
                let changed = package.replacen("capture_id=dry", "capture_id=wet", 1);
                assert_eq!(load(changed.as_bytes()), 3);
                assert_eq!(load(b"MOONLIGHT_PHYSICAL_KEYBOARD_V2\n"), 5);
                assert_eq!(load(&[0xff]), 1);
                assert!(
                    moonlight_keyboard_pack_buffer(KEYBOARD_PACK_MAX_BYTES as u32 + 1).is_null()
                );
                assert_eq!(moonlight_keyboard_init_pack(48_000, 17, 0), 1);
                assert_eq!(moonlight_keyboard_init_capture(48_000, 17, 0, 0, 3, 0), 1);
            }
            assert_eq!(moonlight_process_block(128, 0, 128, 0), 0);
            ENGINE.with(|slot| {
                let state = slot.borrow();
                let out = &state.as_ref().unwrap().output;
                let mut samples = Vec::new();
                for start in [0, MAX_BLOCK_FRAMES] {
                    let channel = &out[start..start + 128];
                    assert!(channel.iter().any(|&s| s != 0.0));
                    samples.extend(channel.iter().map(|x| x.to_bits()));
                }
                samples
            })
        };
        let control = render(input.as_bytes(), false);
        assert_eq!(render(package.as_bytes(), false), control);
        assert_eq!(render(package.as_bytes(), true), control);
    }

    #[test]
    fn wasm_block_path_matches_direct_core_exactly() {
        let sample_rate = 48_000;
        let pack = parse_model_pack(C4_MODEL, sample_rate).unwrap();
        let mut direct = PianoEngine::new(&pack, sample_rate, 0x85a308d3243f6a88).unwrap();
        let mut direct_output = [0.0_f32; 128];
        direct
            .process_block(
                0,
                &[PianoEvent {
                    frame: 17,
                    kind: PianoEventKind::NoteOn {
                        note: 60,
                        velocity: 0.8,
                    },
                }],
                &mut direct_output,
            )
            .unwrap();

        assert_eq!(
            moonlight_engine_init(sample_rate, 0x243f6a88, 0x85a308d3),
            0
        );
        assert_eq!(moonlight_engine_abi_version(), 8);
        assert!(!moonlight_hammer_diagnostics_ptr().is_null());
        ENGINE.with(|slot| {
            slot.borrow_mut().as_mut().unwrap().events[0] = WasmEvent {
                frame_offset: 17,
                kind: 1,
                note: 60,
                value: 0.8,
            };
        });
        assert_eq!(moonlight_process_block(0, 0, 128, 1), 0);
        ENGINE.with(|slot| {
            let state = slot.borrow();
            let state = state.as_ref().unwrap();
            assert_eq!(&state.output[..128], &direct_output);
            assert_eq!(
                state.hammer_diagnostics[1],
                direct.hammer_diagnostics().peak_force_newtons
            );
            assert_eq!(
                state.hammer_diagnostics[6],
                direct.hammer_diagnostics().contact_seconds
            );
            assert!(state.hammer_diagnostics[11] > 0.0);
        });
    }

    #[test]
    fn malformed_wide_note_cannot_wrap_to_c4_in_the_abi() {
        assert_eq!(moonlight_engine_init(48_000, 1, 0), 0);
        ENGINE.with(|slot| {
            slot.borrow_mut().as_mut().unwrap().events[0] = WasmEvent {
                frame_offset: 0,
                kind: 1,
                note: 316,
                value: 0.8,
            };
        });
        assert_ne!(moonlight_process_block(0, 0, 128, 1), 0);
        ENGINE.with(|slot| {
            assert!(slot
                .borrow()
                .as_ref()
                .unwrap()
                .hammer_diagnostics
                .iter()
                .all(|value| *value == 0.0));
        });
    }

    #[test]
    fn reset_clears_diagnostics_in_the_same_render_call() {
        assert_eq!(moonlight_engine_init(48_000, 1, 0), 0);
        ENGINE.with(|slot| {
            slot.borrow_mut().as_mut().unwrap().events[0] = WasmEvent {
                frame_offset: 0,
                kind: 1,
                note: 60,
                value: 1.0,
            };
        });
        assert_eq!(moonlight_process_block(0, 0, 128, 1), 0);
        ENGINE.with(|slot| {
            slot.borrow_mut().as_mut().unwrap().events[0].kind = 3;
        });
        assert_eq!(moonlight_process_block(128, 0, 128, 1), 0);
        ENGINE.with(|slot| {
            let state = slot.borrow();
            let state = state.as_ref().unwrap();
            assert!(state.hammer_diagnostics.iter().all(|value| *value == 0.0));
            assert!(state.output[..128].iter().all(|value| *value == 0.0));
        });
    }
}
