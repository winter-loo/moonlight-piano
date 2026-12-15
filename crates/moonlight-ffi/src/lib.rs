//! Stable native-host boundary. Platform callbacks are added by later tickets.

pub mod keyboard;
pub mod keyboard_v1;

pub use moonlight_dsp::{PianoEngine, PianoEvent, PianoEventKind};
pub use moonlight_model::{ModelPack, MODEL_SCHEMA_VERSION};

#[no_mangle]
pub extern "C" fn moonlight_engine_abi_version() -> u32 {
    moonlight_model::NATIVE_ENGINE_ABI
}
