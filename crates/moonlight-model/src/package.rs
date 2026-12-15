//! V2 binds a calibration record and host compatibility to exact V1 parameter bytes.
use crate::{
    octave::{parse_keyboard, MAX_BOARD_MODES, MAX_COURSES},
    ModelError, PhysicalKeyboard, KEYBOARD_FIRST, KEYBOARD_MAGIC, KEYBOARD_PACK_MAX_BYTES,
    KEYBOARD_PORTS, MAX_MODES,
};
use sha2::{Digest, Sha256};

pub const KEYBOARD_PACKAGE_MAGIC: &str = "MOONLIGHT_PHYSICAL_KEYBOARD_V2";
pub const NATIVE_ENGINE_ABI: u32 = 1;
pub const WASM_ENGINE_ABI: u32 = 8;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KeyboardOrigin {
    pub voicing_id: String,
    pub capture_id: String,
    pub generator: String,
    pub source_license: String,
    pub provenance_sha256: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct KeyboardManifest {
    pub instrument_id: String,
    pub string_count: usize,
    pub board_modes: usize,
    pub origin: KeyboardOrigin,
    pub sha256: String,
}

pub(super) fn identifier(value: &str) -> bool {
    (1..=64).contains(&value.len())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'_'))
}

fn hex(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

impl KeyboardOrigin {
    fn validate(&self) -> Result<(), ModelError> {
        if !identifier(&self.voicing_id)
            || !identifier(&self.capture_id)
            || !identifier(&self.generator)
            || !identifier(&self.source_license)
            || !hex(&self.provenance_sha256)
        {
            return Err(ModelError::InvalidPackageManifest);
        }
        Ok(())
    }
}

impl KeyboardManifest {
    fn from_keyboard(
        keyboard: &PhysicalKeyboard<KEYBOARD_PORTS>,
        origin: KeyboardOrigin,
    ) -> Result<Self, ModelError> {
        let instrument = keyboard.instrument_id();
        let board = keyboard
            .board
            .as_ref()
            .ok_or(ModelError::MissingField("board"))?;
        Ok(Self {
            instrument_id: instrument.to_owned(),
            string_count: keyboard.keys().iter().map(|key| key.courses.len()).sum(),
            board_modes: board.modes.len(),
            origin,
            sha256: String::new(),
        })
    }

    fn declaration(&self, bytes: usize) -> String {
        let info = &self.origin;
        format!(
            "schema=2\nnative_abi={NATIVE_ENGINE_ABI}\nwasm_abi={WASM_ENGINE_ABI}\n\
             voicing_id={}\ncapture_id={}\ngenerator={}\nsource_license={}\nprovenance_sha256={}\n\
             asset=keyboard-parameters-v1\nrange_profile=physical-keyboard-v1\n\
             limits={MAX_MODES},{MAX_COURSES},{MAX_BOARD_MODES}\ninstrument_id={}\nkey_count={KEYBOARD_PORTS}\n\
             string_count={}\nboard_modes={}\npayload_bytes={bytes}",
            info.voicing_id,
            info.capture_id,
            info.generator,
            info.source_license,
            info.provenance_sha256,
            self.instrument_id,
            self.string_count,
            self.board_modes
        )
    }
}

fn checksum(body: &str) -> String {
    let mut hash = Sha256::new();
    hash.update(KEYBOARD_PACKAGE_MAGIC);
    hash.update(b"\n");
    hash.update(body);
    format!("{:x}", hash.finalize())
}

fn checked_payload(text: &str, rate: u32) -> Result<PhysicalKeyboard<KEYBOARD_PORTS>, ModelError> {
    if text.starts_with('\n')
        || !text.ends_with('\n')
        || text.contains("\n\n")
        || text
            .bytes()
            .any(|b| b != b'\n' && (!b.is_ascii_graphic() || b == b'#'))
    {
        return Err(ModelError::InvalidPackageManifest);
    }
    parse_keyboard(text, rate, KEYBOARD_FIRST, KEYBOARD_MAGIC)
}

/// Check the same parameter grammar used by legacy hosts before wrapping the payload.
pub fn encode_keyboard_package(
    parameters: &str,
    rate: u32,
    origin: &KeyboardOrigin,
) -> Result<String, ModelError> {
    if parameters.len() > KEYBOARD_PACK_MAX_BYTES {
        return Err(ModelError::KeyboardPackTooLarge);
    }
    origin.validate()?;
    let keyboard = checked_payload(parameters, rate)?;
    let metadata = KeyboardManifest::from_keyboard(&keyboard, origin.clone())?;
    let declaration = metadata.declaration(parameters.len());
    let body = format!("{declaration}\n\n{parameters}");
    let result = format!(
        "{KEYBOARD_PACKAGE_MAGIC}\nsha256={}\n{body}",
        checksum(&body)
    );
    if result.len() > KEYBOARD_PACK_MAX_BYTES {
        return Err(ModelError::KeyboardPackTooLarge);
    }
    Ok(result)
}

pub(crate) fn decode(
    text: &str,
    rate: u32,
) -> Result<PhysicalKeyboard<KEYBOARD_PORTS>, ModelError> {
    let (digest, body) = text
        .strip_prefix(KEYBOARD_PACKAGE_MAGIC)
        .and_then(|s| s.strip_prefix("\nsha256="))
        .and_then(|s| s.split_once('\n'))
        .ok_or(ModelError::InvalidPackageManifest)?;
    if !hex(digest) || checksum(body) != digest {
        return Err(ModelError::PackageChecksumMismatch);
    }
    let (declaration, parameters) = body
        .split_once("\n\n")
        .ok_or(ModelError::InvalidPackageManifest)?;
    let mut lines = declaration.split('\n');
    let mut field = |prefix: &str| {
        lines
            .next()
            .and_then(|s| s.strip_prefix(prefix))
            .filter(|s| s.len() <= 64)
            .ok_or(ModelError::InvalidPackageManifest)
    };
    if field("schema=")? != "2" {
        return Err(ModelError::InvalidPackageManifest);
    }
    if field("native_abi=")? != NATIVE_ENGINE_ABI.to_string()
        || field("wasm_abi=")? != WASM_ENGINE_ABI.to_string()
    {
        return Err(ModelError::IncompatibleKeyboardAbi);
    }
    let origin = KeyboardOrigin {
        voicing_id: field("voicing_id=")?.to_owned(),
        capture_id: field("capture_id=")?.to_owned(),
        generator: field("generator=")?.to_owned(),
        source_license: field("source_license=")?.to_owned(),
        provenance_sha256: field("provenance_sha256=")?.to_owned(),
    };
    origin.validate()?;
    if field("asset=")? != "keyboard-parameters-v1" {
        return Err(ModelError::InvalidPackageManifest);
    }
    let mut keyboard = checked_payload(parameters, rate)?;
    // Reconstruct all totals from the validated model, never from sizes in the file.
    let mut manifest = KeyboardManifest::from_keyboard(&keyboard, origin)?;
    if declaration != manifest.declaration(parameters.len()) {
        return Err(ModelError::InvalidPackageManifest);
    }
    manifest.sha256 = digest.to_owned();
    keyboard.manifest = Some(manifest);
    Ok(keyboard)
}
