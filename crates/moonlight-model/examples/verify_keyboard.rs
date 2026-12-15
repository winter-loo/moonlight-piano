//! Verify a V2 keyboard against independently supplied parameters and provenance.
use moonlight_model::{
    encode_keyboard_package, parse_physical_keyboard, KeyboardManifest, KeyboardOrigin,
    KEYBOARD_PACK_MAX_BYTES, NATIVE_ENGINE_ABI, WASM_ENGINE_ABI,
};
use sha2::{Digest, Sha256};
use std::error::Error;
use std::fs::File;
use std::io::Read;

type Result<T> = std::result::Result<T, Box<dyn Error>>;
const RATES: [u32; 2] = [44_100, 48_000];

fn keyboard_text(input: impl Read) -> Result<String> {
    let mut text = String::new();
    input
        .take(KEYBOARD_PACK_MAX_BYTES as u64 + 1)
        .read_to_string(&mut text)?;
    if text.len() > KEYBOARD_PACK_MAX_BYTES {
        return Err("input exceeds the keyboard byte limit".into());
    }
    if text.contains('\r') {
        return Err("expected LF keyboard bytes".into());
    }
    Ok(text)
}

fn provenance_sha256(mut input: impl Read) -> Result<String> {
    let mut hash = Sha256::new();
    let mut buf = [0; 16_384];
    let mut n = input.read(&mut buf)?;
    if n == 0 {
        return Err("empty provenance record".into());
    }
    while n > 0 {
        hash.update(&buf[..n]);
        n = input.read(&mut buf)?;
    }
    Ok(format!("{:x}", hash.finalize()))
}

fn verify(
    package: impl Read,
    parameters: impl Read,
    record: impl Read,
    [license, generator, voicing, capture]: [&str; 4],
) -> Result<String> {
    let package = keyboard_text(package)?;
    let parameters = keyboard_text(parameters)?;
    let origin = KeyboardOrigin {
        source_license: license.into(),
        generator: generator.into(),
        voicing_id: voicing.into(),
        capture_id: capture.into(),
        provenance_sha256: provenance_sha256(record)?,
    };
    let check = |rate| -> Result<KeyboardManifest> {
        let manifest = parse_physical_keyboard(&package, rate)?
            .manifest
            .ok_or("expected a V2 keyboard package")?;
        if encode_keyboard_package(&parameters, rate, &origin)? != package {
            return Err("package differs from the supplied parameters or provenance".into());
        }
        Ok(manifest)
    };
    let manifest = check(RATES[0])?;
    if check(RATES[1])? != manifest {
        return Err("keyboard manifest differs across sample rates".into());
    }
    // The V2 parser restricts the instrument ID to ASCII letters, digits, '.', '-' and '_'.
    Ok(format!(
        concat!(
            r#"{{"packageSha256":"{:x}","parameterSha256":"{:x}","provenanceSha256":"{}","#,
            r#""packageBodySha256":"{}","instrumentId":"{}","stringCount":{},"boardModes":{},"#,
            r#""ratesHz":[{},{}],"nativeAbi":{},"wasmAbi":{}}}"#,
        ),
        Sha256::digest(package.as_bytes()),
        Sha256::digest(parameters.as_bytes()),
        origin.provenance_sha256,
        manifest.sha256,
        manifest.instrument_id,
        manifest.string_count,
        manifest.board_modes,
        RATES[0],
        RATES[1],
        NATIVE_ENGINE_ABI,
        WASM_ENGINE_ABI
    ))
}

fn main() -> Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [package, parameters, record, license, generator, voicing, capture] = args.as_slice()
    else {
        return Err("usage: verify_keyboard PACKAGE PARAMETER_FILE PROVENANCE_FILE SOURCE_LICENSE GENERATOR VOICING CAPTURE".into());
    };
    let report = verify(
        File::open(package)?,
        File::open(parameters)?,
        File::open(record)?,
        [license, generator, voicing, capture],
    )?;
    println!("{report}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use moonlight_model::ModelError;

    const PARAMETERS: &str =
        include_str!("../../../fixtures/physical-keyboard/full-keyboard.mlpiano");
    const RECORD: &[u8] = b"test record\n";
    const LABELS: [&str; 4] = ["test-license", "test-generator", "development", "dry-line"];

    fn origin(record: &[u8], labels: [&str; 4]) -> KeyboardOrigin {
        KeyboardOrigin {
            source_license: labels[0].into(),
            generator: labels[1].into(),
            voicing_id: labels[2].into(),
            capture_id: labels[3].into(),
            provenance_sha256: format!("{:x}", Sha256::digest(record)),
        }
    }

    fn package(parameters: &str) -> String {
        encode_keyboard_package(parameters, 48_000, &origin(RECORD, LABELS)).unwrap()
    }

    #[test]
    fn report_identifies_the_full_package_and_the_separate_envelope_digest() {
        let text = package(PARAMETERS);
        let report = verify(text.as_bytes(), PARAMETERS.as_bytes(), RECORD, LABELS).unwrap();
        let envelope = text
            .lines()
            .nth(1)
            .unwrap()
            .strip_prefix("sha256=")
            .unwrap();
        for (name, bytes) in [
            ("packageSha256", text.as_bytes()),
            ("parameterSha256", PARAMETERS.as_bytes()),
            ("provenanceSha256", RECORD),
        ] {
            assert!(report.contains(&format!(r#""{name}":"{:x}""#, Sha256::digest(bytes))));
        }
        assert!(report.contains(&format!(r#""packageBodySha256":"{envelope}""#)));
        assert!(report
            .contains(r#""instrumentId":"development-88-v2","stringCount":221,"boardModes":14"#));
        assert!(report.contains(r#""ratesHz":[44100,48000],"nativeAbi":1,"wasmAbi":8"#));
        assert_eq!(report.lines().count(), 1);
    }

    #[test]
    fn independently_supplied_fields_and_unmodified_bytes_are_required() {
        let text = package(PARAMETERS);
        let check =
            |p: &str, record: &[u8], labels| verify(text.as_bytes(), p.as_bytes(), record, labels);
        for i in 0..LABELS.len() {
            let mut labels = LABELS;
            labels[i] = "other";
            assert!(check(PARAMETERS, RECORD, labels).is_err());
        }
        assert!(check(PARAMETERS, b"", LABELS).is_err());
        assert!(check(PARAMETERS, b"test record\r\n", LABELS).is_err());
        assert!(check(&PARAMETERS.replace('\n', "\r\n"), RECORD, LABELS).is_err());
        let equivalent = PARAMETERS.replacen("output_gain=0.011", "output_gain=0.0110", 1);
        assert!(check(&equivalent, RECORD, LABELS).is_err());
    }

    #[test]
    fn a_valid_repacked_substitute_must_still_match_the_external_originals() {
        let changed = PARAMETERS.replacen("output_gain=0.011", "output_gain=0.012", 1);
        let mut relabeled = LABELS;
        relabeled[1] = "another-generator";
        for (parameters, record, labels) in [
            (changed.as_str(), RECORD, LABELS),
            (PARAMETERS, b"another record\n".as_slice(), LABELS),
            (PARAMETERS, RECORD, relabeled),
        ] {
            let text =
                encode_keyboard_package(parameters, 48_000, &origin(record, labels)).unwrap();
            verify(text.as_bytes(), parameters.as_bytes(), record, labels).unwrap();
            let err = verify(text.as_bytes(), PARAMETERS.as_bytes(), RECORD, LABELS).unwrap_err();
            assert_eq!(
                err.to_string(),
                "package differs from the supplied parameters or provenance"
            );
        }
    }

    #[test]
    fn legacy_comments_cannot_hide_extra_bytes_in_the_external_parameters() {
        let text = package(PARAMETERS);
        verify(text.as_bytes(), PARAMETERS.as_bytes(), RECORD, LABELS).unwrap();
        let annotated = format!("{PARAMETERS}#sample=UklGRg==\n");
        for rate in RATES {
            let legacy = parse_physical_keyboard(&annotated, rate).unwrap();
            assert!(legacy.manifest.is_none());
            assert_eq!(
                encode_keyboard_package(&annotated, rate, &origin(RECORD, LABELS)),
                Err(ModelError::InvalidPackageManifest)
            );
        }
        let err = verify(text.as_bytes(), annotated.as_bytes(), RECORD, LABELS).unwrap_err();
        assert_eq!(
            err.downcast_ref::<ModelError>(),
            Some(&ModelError::InvalidPackageManifest)
        );
    }

    #[test]
    fn rejects_legacy_noncanonical_oversized_and_single_rate_inputs() {
        let text = package(PARAMETERS);
        for input in [
            PARAMETERS.to_owned(),
            text.replace('\n', "\r\n"),
            format!("{text}\n"),
        ] {
            assert!(verify(input.as_bytes(), PARAMETERS.as_bytes(), RECORD, LABELS).is_err());
        }
        let large = vec![b'x'; KEYBOARD_PACK_MAX_BYTES + 1];
        assert!(keyboard_text(large.as_slice()).is_err());
        let high = PARAMETERS.replacen("board_mode=52,", "board_mode=22000,", 1);
        let only_48k = package(&high);
        assert!(parse_physical_keyboard(&only_48k, 48_000).is_ok());
        assert!(verify(only_48k.as_bytes(), high.as_bytes(), RECORD, LABELS).is_err());
    }
}
