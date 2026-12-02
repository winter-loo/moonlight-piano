use std::fs::File;
use std::io::{self, BufWriter, Write};
use std::path::Path;

pub(crate) struct CycleTrace {
    writer: BufWriter<File>,
    samples: Vec<u64>,
}

impl CycleTrace {
    pub(crate) fn new(path: &Path, blocks: usize) -> io::Result<Self> {
        thread_cycles()?;
        let mut writer = BufWriter::new(File::create(path)?);
        writeln!(
            writer,
            "sampleRateHz,blockFrames,block,deadlineRatio,threadCycles"
        )?;
        Ok(Self {
            writer,
            samples: vec![0; blocks],
        })
    }

    pub(crate) fn record(&mut self, index: usize, before: u64, after: u64) -> io::Result<()> {
        self.samples[index] = after.checked_sub(before).ok_or_else(|| {
            io::Error::new(
                io::ErrorKind::InvalidData,
                "thread cycle count went backwards",
            )
        })?;
        Ok(())
    }

    pub(crate) fn write_case(
        &mut self,
        rate: u32,
        frames: usize,
        ratios: &[f64],
    ) -> io::Result<()> {
        for (block, (ratio, cycles)) in ratios.iter().zip(&self.samples).enumerate() {
            writeln!(self.writer, "{rate},{frames},{block},{ratio:.12},{cycles}")?;
        }
        self.writer.flush()
    }
}

#[cfg(windows)]
pub(crate) fn thread_cycles() -> io::Result<u64> {
    use std::ffi::c_void;
    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentThread() -> *mut c_void;
        fn QueryThreadCycleTime(thread: *mut c_void, cycles: *mut u64) -> i32;
    }
    let mut value = 0;
    // The current-thread pseudo-handle needs no release and value is writable for this call.
    let success = unsafe { QueryThreadCycleTime(GetCurrentThread(), &mut value) };
    if success == 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(value)
    }
}

#[cfg(not(windows))]
pub(crate) fn thread_cycles() -> io::Result<u64> {
    Err(io::Error::new(
        io::ErrorKind::Unsupported,
        "thread cycle tracing requires Windows",
    ))
}
