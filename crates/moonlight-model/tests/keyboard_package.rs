use moonlight_model::{
    encode_keyboard_package, parse_physical_keyboard, KeyboardOrigin, ModelError,
    KEYBOARD_PACKAGE_MAGIC, KEYBOARD_PACK_MAX_BYTES, NATIVE_ENGINE_ABI, WASM_ENGINE_ABI,
};
use sha2::{Digest, Sha256};

const INPUT: &str = include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");

fn origin() -> KeyboardOrigin {
    KeyboardOrigin {
        voicing_id: "development".into(),
        capture_id: "dry-line".into(),
        generator: "keyboard-test-v1".into(),
        source_license: "CC-BY-4.0".into(),
        provenance_sha256: format!("{:x}", Sha256::digest(b"synthetic provenance")),
    }
}

fn canonical() -> String {
    INPUT.replace("\r\n", "\n")
}

fn packaged() -> String {
    encode_keyboard_package(&canonical(), 48_000, &origin()).unwrap()
}

fn rehash(text: &str) -> String {
    let (header, tail) = text.split_once('\n').unwrap();
    let (_, content) = tail.split_once('\n').unwrap();
    let digest = Sha256::digest(format!("{header}\n{content}").as_bytes());
    format!("{header}\nsha256={digest:x}\n{content}")
}

#[test]
fn legacy_and_packaged_keyboards_share_the_exact_parameters() {
    let text = packaged();
    assert!(text.starts_with(KEYBOARD_PACKAGE_MAGIC));
    assert_eq!(text, packaged());
    assert_eq!(text, rehash(&text));
    assert!(text.contains(&format!(
        "native_abi={NATIVE_ENGINE_ABI}\nwasm_abi={WASM_ENGINE_ABI}\n"
    )));
    assert!(text.contains("key_count=88\nstring_count=221\n"));
    for rate in [44_100, 48_000] {
        let old = parse_physical_keyboard(INPUT, rate).unwrap();
        let new = parse_physical_keyboard(&text, rate).unwrap();
        assert!(old.manifest.is_none());
        let identity = new.manifest.as_ref().unwrap();
        assert_eq!(identity.origin, origin());
        assert_eq!(identity.instrument_id, new.instrument_id());
        assert_eq!(identity.string_count, 221);
        assert_eq!(
            identity.board_modes,
            new.board.as_ref().unwrap().modes.len()
        );
        assert_eq!(new.instrument_id(), old.instrument_id());
        for (a, b) in old.keys().iter().zip(new.keys()) {
            assert_eq!(a.model, b.model);
            assert_eq!(a.contact_only_modes, b.contact_only_modes);
            assert_eq!(a.courses.len(), b.courses.len());
        }
    }
}

#[test]
fn checksum_covers_metadata_and_coefficients_without_normalizing_bytes() {
    let text = packaged();
    for (a, b) in [
        ("dry-line", "wet-line"),
        ("output_gain=0.011", "output_gain=0.012"),
        ("CC-BY-4.0", "CC-BY-2.0"),
    ] {
        let changed = text.replacen(a, b, 1);
        assert_ne!(changed, text);
        assert_eq!(
            parse_physical_keyboard(&changed, 48_000).unwrap_err(),
            ModelError::PackageChecksumMismatch
        );
    }
    for changed in [
        text.replace('\n', "\r\n"),
        text.trim_end().to_owned(),
        text.replacen("sha256=", "sha256=ab", 1),
        format!("{text}# unknown\n"),
    ] {
        assert!(parse_physical_keyboard(&changed, 48_000).is_err());
    }
}

#[test]
fn a_fresh_digest_cannot_authorize_a_different_abi_topology_or_asset_kind() {
    let text = packaged();
    for (a, b) in [
        ("native_abi=1", "native_abi=2"),
        ("wasm_abi=8", "wasm_abi=9"),
        ("schema=2", "schema=3"),
        ("key_count=88", "key_count=87"),
        ("string_count=221", "string_count=222"),
        ("board_modes=", "board_modes=1"),
        ("payload_bytes=", "payload_bytes=3"),
        (
            "instrument_id=development-88-v2",
            "instrument_id=other-instrument",
        ),
        ("asset=keyboard-parameters-v1", "asset=audio"),
        ("range_profile=physical-keyboard-v1", "range_profile=custom"),
        ("limits=24,3,512", "limits=24,3,513"),
        (
            "voicing_id=development",
            "voicing_id=development\nvoicing_id=alternate",
        ),
        ("source_license=CC-BY-4.0", "sample=blob"),
        ("capture_id=dry-line", "capture_id="),
        ("provenance_sha256=", "provenance_sha256=g"),
        ("output_gain=0.011", "output_gain=1e999"),
        ("output_gain=0.011", "output_gain=00NaN"),
    ] {
        let changed = text.replacen(a, b, 1);
        assert_ne!(changed, text);
        let error = parse_physical_keyboard(&rehash(&changed), 48_000).unwrap_err();
        assert_ne!(error, ModelError::PackageChecksumMismatch, "{a}");
    }
}

#[test]
fn size_limit_applies_to_the_entire_package_and_metadata_is_bounded() {
    let old = canonical();
    let mut info = origin();
    info.generator = "x".repeat(65);
    assert!(encode_keyboard_package(&old, 48_000, &info).is_err());
    info = origin();
    info.capture_id = "line\nextra=field".into();
    assert!(encode_keyboard_package(&old, 48_000, &info).is_err());
    assert!(encode_keyboard_package(&format!("{old}# extension\n"), 48_000, &origin()).is_err());
    assert!(encode_keyboard_package(&format!("\n{old}"), 48_000, &origin()).is_err());
    assert!(encode_keyboard_package(&packaged(), 48_000, &origin()).is_err());
    let text = format!("{}{}", packaged(), "0".repeat(KEYBOARD_PACK_MAX_BYTES));
    assert_eq!(
        parse_physical_keyboard(&text, 48_000).unwrap_err(),
        ModelError::KeyboardPackTooLarge
    );
}

#[test]
fn shared_keyboard_name_is_bounded_before_copying_it_to_every_key() {
    let input = canonical();
    for length in [65, 900_000] {
        let long = input.replacen("development-88-v2", &"a".repeat(length), 1);
        assert!(long.len() < KEYBOARD_PACK_MAX_BYTES);
        assert_eq!(
            parse_physical_keyboard(&long, 48_000).unwrap_err(),
            ModelError::InvalidInstrumentId
        );
        assert_eq!(
            encode_keyboard_package(&long, 48_000, &origin()).unwrap_err(),
            ModelError::InvalidInstrumentId
        );
    }
    let valid = input.replacen("development-88-v2", &"a".repeat(64), 1);
    assert!(encode_keyboard_package(&valid, 48_000, &origin()).is_ok());
}

#[test]
fn freshly_hashed_parameters_must_fit_both_string_polarizations() {
    let text = packaged();
    for (from, to) in [
        ("4.8,0.145", "0.01,0.145"),
        ("0.18,1.3,5,16", "0.18,0.2,5,16"),
    ] {
        let changed = text.replacen("partial=6,1", "partial=0.001,1", 1);
        let bad = changed.replacen(from, to, 1);
        assert_ne!(bad, changed);
        let payload = bad.split_once("\n\n").unwrap().1;
        for result in [
            parse_physical_keyboard(&rehash(&bad), 48_000).unwrap_err(),
            encode_keyboard_package(payload, 48_000, &origin()).unwrap_err(),
        ] {
            assert!(matches!(
                result,
                ModelError::InvalidMode {
                    reason: "invalid effective string decay",
                    ..
                }
            ));
        }
    }
    assert!(encode_keyboard_package(&canonical(), 384_001, &origin()).is_err());
}

#[test]
fn truncation_and_distributed_byte_changes_are_rejected() {
    let text = packaged();
    for len in (0..text.len()).step_by(509).chain(0..100) {
        assert!(parse_physical_keyboard(&text[..len], 44_100).is_err());
    }
    for index in (0..text.len()).step_by(503) {
        let mut bytes = text.as_bytes().to_vec();
        bytes[index] ^= 1;
        assert!(parse_physical_keyboard(std::str::from_utf8(&bytes).unwrap(), 44_100).is_err());
    }
}
