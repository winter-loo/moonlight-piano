//! Assemble a parameter-only keyboard package without embedding the provenance file.
use moonlight_model::{encode_keyboard_package, KeyboardOrigin, KEYBOARD_PACK_MAX_BYTES};
use sha2::{Digest, Sha256};
use std::error::Error;
use std::fs::File;
use std::io::{Read, Write};

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [input, output, rate, voicing, capture, generator, license, record] = args.as_slice()
    else {
        return Err("usage: package_keyboard INPUT OUTPUT RATE VOICING CAPTURE GENERATOR SOURCE_LICENSE PROVENANCE_FILE".into());
    };
    let mut parameters = String::new();
    File::open(input)?
        .take(KEYBOARD_PACK_MAX_BYTES as u64 + 1)
        .read_to_string(&mut parameters)?;
    if parameters.len() > KEYBOARD_PACK_MAX_BYTES {
        return Err("input exceeds the keyboard byte limit".into());
    }
    let mut provenance = File::open(record)?;
    let mut hash = Sha256::new();
    let mut buffer = [0; 16_384];
    if provenance.metadata()?.len() == 0 {
        return Err("empty provenance record".into());
    }
    loop {
        let n = provenance.read(&mut buffer)?;
        if n == 0 {
            break;
        }
        hash.update(&buffer[..n]);
    }
    let origin = KeyboardOrigin {
        voicing_id: voicing.clone(),
        capture_id: capture.clone(),
        generator: generator.clone(),
        source_license: license.clone(),
        provenance_sha256: format!("{:x}", hash.finalize()),
    };
    let package =
        encode_keyboard_package(&parameters.replace("\r\n", "\n"), rate.parse()?, &origin)?;
    File::create_new(output)?.write_all(package.as_bytes())?;
    println!("Wrote {} bytes to {output}", package.len());
    Ok(())
}
