use crate::realtime::{
    process_block, BlockReport, KeyAction, PianoEvent, PianoEventKind, RenderError,
    RenderInstrument, HAMMER_SUBSTEPS,
};
use moonlight_physics::soundboard::{BoardState, BridgePort, BridgeSpring, Mode};

pub(super) use moonlight_physics::unison::MAX_COUPLED_PARTIALS as COUPLED_MODE_CAPACITY;

#[path = "unison/storage.rs"]
mod storage;
pub use storage::{
    CabinetSpatializer, CaptureColumn, CaptureMode, Courses, DamperContact, DryCapture, DuplexBank,
    FreeChunk, FreeColdChunk, ImpactTransientBank, LongitudinalMode, LongitudinalPair, Partial,
    Ray, SoundboardConvolver, SoundboardTailFdn, StringGroup, SympatheticHarpBank, BRIDGE_ZONES,
    CAPTURE_COLUMNS, CAPTURE_ROWS, CONV_BINS1, CONV_BINS2, CONV_BLOCK, CONV_BLOCK2, CONV_FFT1,
    CONV_FFT2, CONV_IR_LEN, CONV_PARTS1, CONV_PARTS2, FREE_LANES, HARP_CHUNKS, HARP_KEYS,
    HARP_LANES, HARP_MODES_PER_KEY, IMPACT_MODES, SPATIAL_RAYS, TAIL_FDN_LINES,
};

const ENERGY_FLUSH_J: f64 = 1.0e-20;
const SYMPATHETIC_OPEN_WAKE_J: f64 = 5.0e-16;
const SYMPATHETIC_OPEN_EXPAND_J: f64 = 1.0e-13;
const SYMPATHETIC_CLOSED_WAKE_J: f64 = 1.0e-15;
const ENERGY_SCAN_INTERVAL: u8 = 64;

#[inline]
fn flush_denormal_f32(x: f32) -> f32 {
    if x > -1.0e-20 && x < 1.0e-20 {
        0.0
    } else {
        x
    }
}

#[allow(clippy::too_many_arguments)]
fn radix2_fft_slice(
    re: &mut [f32],
    im: &mut [f32],
    bitrev: &[u16],
    tw_cos: &[f32],
    tw_sin: &[f32],
    n: usize,
    inverse: bool,
) {
    let (Some(re), Some(im)) = (re.get_mut(..n), im.get_mut(..n)) else {
        return;
    };
    for (i, &rev) in bitrev.iter().take(n).enumerate() {
        let j = usize::from(rev);
        if i < j && j < n {
            re.swap(i, j);
            im.swap(i, j);
        }
    }
    let sign = if inverse { 1.0_f32 } else { -1.0_f32 };
    let mut len = 2_usize;
    while len <= n {
        let half = len / 2;
        let step = n / len;
        for (re_blk, im_blk) in re.chunks_exact_mut(len).zip(im.chunks_exact_mut(len)) {
            let (re0, re1) = re_blk.split_at_mut(half);
            let (im0, im1) = im_blk.split_at_mut(half);
            for (k, (((r0, i0), r1), i1)) in re0
                .iter_mut()
                .zip(im0.iter_mut())
                .zip(re1.iter_mut())
                .zip(im1.iter_mut())
                .enumerate()
            {
                let tw = k * step;
                let (wr, wi) = match (tw_cos.get(tw), tw_sin.get(tw)) {
                    (Some(&c), Some(&s)) => (c, sign * s),
                    _ => (1.0, 0.0),
                };
                let ar = *r0;
                let ai = *i0;
                let br = *r1;
                let bi = *i1;
                let tr = br * wr - bi * wi;
                let ti = br * wi + bi * wr;
                *r0 = ar + tr;
                *i0 = ai + ti;
                *r1 = ar - tr;
                *i1 = ai - ti;
            }
        }
        len <<= 1;
    }
    if inverse && n > 0 {
        let scale = 1.0_f32 / n as f32;
        for (r, i) in re.iter_mut().zip(im.iter_mut()) {
            *r *= scale;
            *i *= scale;
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn reconstruct_and_overlap_slice(
    acc_re: &[f32],
    acc_im: &[f32],
    overlap: &mut [f32],
    ready: &mut [f32],
    fft_re: &mut [f32],
    fft_im: &mut [f32],
    bitrev: &[u16],
    tw_cos: &[f32],
    tw_sin: &[f32],
    block: usize,
    fft_n: usize,
    bins: usize,
) {
    let nyq = fft_n / 2;
    for bin in 0..bins {
        let r = acc_re.get(bin).copied().unwrap_or(0.0);
        let i = if bin == 0 || bin == nyq {
            0.0
        } else {
            acc_im.get(bin).copied().unwrap_or(0.0)
        };
        if let Some(dst) = fft_re.get_mut(bin) {
            *dst = r;
        }
        if let Some(dst) = fft_im.get_mut(bin) {
            *dst = i;
        }
    }
    for bin in 1..nyq {
        let r = acc_re.get(bin).copied().unwrap_or(0.0);
        let i = acc_im.get(bin).copied().unwrap_or(0.0);
        let mirror = fft_n - bin;
        if let Some(dst) = fft_re.get_mut(mirror) {
            *dst = r;
        }
        if let Some(dst) = fft_im.get_mut(mirror) {
            *dst = -i;
        }
    }
    radix2_fft_slice(fft_re, fft_im, bitrev, tw_cos, tw_sin, fft_n, true);
    for k in 0..block {
        let y0 = fft_re.get(k).copied().unwrap_or(0.0);
        let y1 = fft_re.get(k + block).copied().unwrap_or(0.0);
        let prev = overlap.get(k).copied().unwrap_or(0.0);
        if let Some(dst) = ready.get_mut(k) {
            *dst = y0 + prev;
        }
        if let Some(dst) = overlap.get_mut(k) {
            *dst = y1;
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn convolve_stage(
    input: &[f32],
    x_spec_ring: &mut [f32],
    ir_spec_l: &[f32],
    ir_spec_r: &[f32],
    overlap_l: &mut [f32],
    overlap_r: &mut [f32],
    ready_l: &mut [f32],
    ready_r: &mut [f32],
    fft_re: &mut [f32],
    fft_im: &mut [f32],
    acc_l_re: &mut [f32],
    acc_l_im: &mut [f32],
    acc_r_re: &mut [f32],
    acc_r_im: &mut [f32],
    bitrev: &[u16],
    tw_cos: &[f32],
    tw_sin: &[f32],
    part_pos: &mut usize,
    block: usize,
    fft_n: usize,
    bins: usize,
    parts: usize,
) {
    let zone_spec_stride = bins * 2;
    let part_stride = BRIDGE_ZONES * zone_spec_stride;
    let part_base = *part_pos * part_stride;
    for z in 0..BRIDGE_ZONES {
        let src_base = z * block;
        let spec_base = part_base + z * zone_spec_stride;
        let mut nonzero = false;
        if let Some(src) = input.get(src_base..src_base + block) {
            for &sample in src {
                if sample != 0.0 {
                    nonzero = true;
                    break;
                }
            }
            if !nonzero {
                if let Some(dst) = x_spec_ring.get_mut(spec_base..spec_base + zone_spec_stride) {
                    dst.fill(0.0);
                }
                continue;
            }
            if let Some(dst) = fft_re.get_mut(..block) {
                dst.copy_from_slice(src);
            }
        }
        if let Some(tail) = fft_re.get_mut(block..fft_n) {
            tail.fill(0.0);
        }
        if let Some(im) = fft_im.get_mut(..fft_n) {
            im.fill(0.0);
        }
        radix2_fft_slice(fft_re, fft_im, bitrev, tw_cos, tw_sin, fft_n, false);
        for bin in 0..bins {
            let vr = fft_re.get(bin).copied().unwrap_or(0.0);
            let vi = fft_im.get(bin).copied().unwrap_or(0.0);
            if let Some(dst) = x_spec_ring.get_mut(spec_base + bin * 2) {
                *dst = vr;
            }
            if let Some(dst) = x_spec_ring.get_mut(spec_base + bin * 2 + 1) {
                *dst = vi;
            }
        }
    }
    acc_l_re.fill(0.0);
    acc_l_im.fill(0.0);
    acc_r_re.fill(0.0);
    acc_r_im.fill(0.0);
    for p in 0..parts {
        let ring_p = if *part_pos >= p {
            *part_pos - p
        } else {
            *part_pos + parts - p
        };
        let x_p_base = ring_p * part_stride;
        let h_p_base = p * part_stride;
        let (Some(x_part), Some(hl_part), Some(hr_part)) = (
            x_spec_ring.get(x_p_base..x_p_base + part_stride),
            ir_spec_l.get(h_p_base..h_p_base + part_stride),
            ir_spec_r.get(h_p_base..h_p_base + part_stride),
        ) else {
            continue;
        };
        for ((x_zone, hl_zone), hr_zone) in x_part
            .chunks_exact(zone_spec_stride)
            .zip(hl_part.chunks_exact(zone_spec_stride))
            .zip(hr_part.chunks_exact(zone_spec_stride))
        {
            for ((((lr, li), (rr, ri)), x_pair), (hl_pair, hr_pair)) in acc_l_re
                .iter_mut()
                .zip(acc_l_im.iter_mut())
                .zip(acc_r_re.iter_mut().zip(acc_r_im.iter_mut()))
                .zip(x_zone.chunks_exact(2))
                .zip(hl_zone.chunks_exact(2).zip(hr_zone.chunks_exact(2)))
            {
                if let (&[xr, xi], &[hlr, hli], &[hrr, hri]) = (x_pair, hl_pair, hr_pair) {
                    *lr += xr * hlr - xi * hli;
                    *li += xr * hli + xi * hlr;
                    *rr += xr * hrr - xi * hri;
                    *ri += xr * hri + xi * hrr;
                }
            }
        }
    }
    reconstruct_and_overlap_slice(
        acc_l_re, acc_l_im, overlap_l, ready_l, fft_re, fft_im, bitrev, tw_cos, tw_sin, block,
        fft_n, bins,
    );
    reconstruct_and_overlap_slice(
        acc_r_re, acc_r_im, overlap_r, ready_r, fft_re, fft_im, bitrev, tw_cos, tw_sin, block,
        fft_n, bins,
    );
    let next = *part_pos + 1;
    *part_pos = if next >= parts { 0 } else { next };
}

impl SoundboardConvolver {
    pub fn reset(&mut self) {
        self.head_ring.fill(0.0);
        self.head_pos = 0;

        self.x_spec1_ring.fill(0.0);
        self.input1.fill(0.0);
        self.overlap1_l.fill(0.0);
        self.overlap1_r.fill(0.0);
        self.ready1_l.fill(0.0);
        self.ready1_r.fill(0.0);
        self.fft1_re.fill(0.0);
        self.fft1_im.fill(0.0);
        self.acc1_l_re.fill(0.0);
        self.acc1_l_im.fill(0.0);
        self.acc1_r_re.fill(0.0);
        self.acc1_r_im.fill(0.0);
        self.pos1 = 0;
        self.part1 = 0;

        self.x_spec2_ring.fill(0.0);
        self.input2.fill(0.0);
        self.overlap2_l.fill(0.0);
        self.overlap2_r.fill(0.0);
        self.ready2_l.fill(0.0);
        self.ready2_r.fill(0.0);
        self.fft2_re.fill(0.0);
        self.fft2_im.fill(0.0);
        self.acc2_l_re.fill(0.0);
        self.acc2_l_im.fill(0.0);
        self.acc2_r_re.fill(0.0);
        self.acc2_r_im.fill(0.0);
        self.pos2 = 0;
        self.part2 = 0;

        self.prev_capture_zones.fill(0.0);
        self.zone_idle = [0; BRIDGE_ZONES];
        self.idle_frames_left = 0;
    }

    pub fn step(&mut self, zones: &[f32; BRIDGE_ZONES], coupling: f32) -> [f32; 2] {
        let any_nonzero = coupling != 0.0 && zones.iter().any(|&v| v != 0.0);
        if any_nonzero {
            self.idle_frames_left = (CONV_IR_LEN + CONV_BLOCK2) as u32;
        } else if self.idle_frames_left == 0 {
            return [0.0, 0.0];
        } else {
            self.idle_frames_left -= 1;
        }
        let mut out_l = 0.0_f32;
        let mut out_r = 0.0_f32;
        let head_pos = self.head_pos;
        let pos1 = self.pos1;
        let pos2 = self.pos2;
        let mask = CONV_BLOCK - 1;
        for (z, &raw) in zones.iter().enumerate() {
            let x = raw * coupling;
            let z_base = z * CONV_BLOCK;
            if let Some(slot) = self.head_ring.get_mut(z_base + head_pos) {
                *slot = x;
            }
            if let Some(slot) = self.input1.get_mut(z_base + pos1) {
                *slot = x;
            }
            if let Some(slot) = self.input2.get_mut(z * CONV_BLOCK2 + pos2) {
                *slot = x;
            }
            if let Some(idle) = self.zone_idle.get_mut(z) {
                if x != 0.0 {
                    *idle = CONV_BLOCK as u8;
                } else if *idle == 0 {
                    continue;
                } else {
                    *idle -= 1;
                }
            }
            if let (Some(ring), Some(hl), Some(hr)) = (
                self.head_ring.get(z_base..z_base + CONV_BLOCK),
                self.head_ir_l.get(z_base..z_base + CONV_BLOCK),
                self.head_ir_r.get(z_base..z_base + CONV_BLOCK),
            ) {
                let split = head_pos + 1;
                if let (Some(recent), Some(older)) = (ring.get(..split), ring.get(split..)) {
                    let recent_len = recent.len();
                    if let (Some(hl0), Some(hl1), Some(hr0), Some(hr1)) = (
                        hl.get(..recent_len),
                        hl.get(recent_len..),
                        hr.get(..recent_len),
                        hr.get(recent_len..),
                    ) {
                        for ((&s, &wl), &wr) in recent.iter().rev().zip(hl0).zip(hr0) {
                            out_l += s * wl;
                            out_r += s * wr;
                        }
                        for ((&s, &wl), &wr) in older.iter().rev().zip(hl1).zip(hr1) {
                            out_l += s * wl;
                            out_r += s * wr;
                        }
                    }
                }
            }
        }
        let tl1 = self.ready1_l.get(pos1).copied().unwrap_or(0.0);
        let tr1 = self.ready1_r.get(pos1).copied().unwrap_or(0.0);
        let tl2 = self.ready2_l.get(pos2).copied().unwrap_or(0.0);
        let tr2 = self.ready2_r.get(pos2).copied().unwrap_or(0.0);
        self.head_pos = (head_pos + 1) & mask;
        self.pos1 = pos1 + 1;
        if self.pos1 >= CONV_BLOCK {
            self.pos1 = 0;
            convolve_stage(
                &self.input1,
                &mut self.x_spec1_ring,
                &self.ir_spec1_l,
                &self.ir_spec1_r,
                &mut self.overlap1_l,
                &mut self.overlap1_r,
                &mut self.ready1_l,
                &mut self.ready1_r,
                &mut self.fft1_re,
                &mut self.fft1_im,
                &mut self.acc1_l_re,
                &mut self.acc1_l_im,
                &mut self.acc1_r_re,
                &mut self.acc1_r_im,
                &self.bitrev1,
                &self.tw_cos1,
                &self.tw_sin1,
                &mut self.part1,
                CONV_BLOCK,
                CONV_FFT1,
                CONV_BINS1,
                CONV_PARTS1,
            );
        }
        self.pos2 = pos2 + 1;
        if self.pos2 >= CONV_BLOCK2 {
            self.pos2 = 0;
            convolve_stage(
                &self.input2,
                &mut self.x_spec2_ring,
                &self.ir_spec2_l,
                &self.ir_spec2_r,
                &mut self.overlap2_l,
                &mut self.overlap2_r,
                &mut self.ready2_l,
                &mut self.ready2_r,
                &mut self.fft2_re,
                &mut self.fft2_im,
                &mut self.acc2_l_re,
                &mut self.acc2_l_im,
                &mut self.acc2_r_re,
                &mut self.acc2_r_im,
                &self.bitrev2,
                &self.tw_cos2,
                &self.tw_sin2,
                &mut self.part2,
                CONV_BLOCK2,
                CONV_FFT2,
                CONV_BINS2,
                CONV_PARTS2,
            );
        }
        [
            self.gain * (out_l + tl1 + tl2),
            self.gain * (out_r + tr1 + tr2),
        ]
    }
}

impl DuplexBank {
    pub fn reset(&mut self) {
        self.y1.fill(0.0);
        self.y2.fill(0.0);
        self.idle_frames_left = 0;
    }

    pub fn step(
        &mut self,
        zones: &[f32; BRIDGE_ZONES],
        pedal_lift: f32,
        coupling: f32,
    ) -> [f32; 2] {
        let any_nonzero = coupling != 0.0 && zones.iter().any(|&v| v != 0.0);
        if any_nonzero {
            self.idle_frames_left = 48_000 * 6;
        } else if self.idle_frames_left == 0 {
            return [0.0, 0.0];
        } else {
            self.idle_frames_left -= 1;
        }
        let mut out_l = 0.0_f32;
        let mut out_r = 0.0_f32;
        let lift = pedal_lift.clamp(0.0, 1.0);
        for ((((((&a1b, &a2b), (&a1p, &a2p)), &z_idx), (&bl, &br)), y1_slot), y2_slot) in self
            .a1_base
            .iter()
            .zip(self.a2_base.iter())
            .zip(self.a1_pedal.iter().zip(self.a2_pedal.iter()))
            .zip(self.zone_index.iter())
            .zip(self.b0_l.iter().zip(self.b0_r.iter()))
            .zip(self.y1.iter_mut())
            .zip(self.y2.iter_mut())
        {
            let a1 = a1b + lift * (a1p - a1b);
            let a2 = a2b + lift * (a2p - a2b);
            let x = zones.get(usize::from(z_idx)).copied().unwrap_or(0.0) * coupling;
            let y1 = *y1_slot;
            let y2 = *y2_slot;
            let y = flush_denormal_f32(a1 * y1 + a2 * y2 + x);
            *y2_slot = y1;
            *y1_slot = y;
            out_l += y * bl;
            out_r += y * br;
        }
        [self.gain * out_l, self.gain * out_r]
    }
}

impl SoundboardTailFdn {
    pub fn reset(&mut self) {
        self.buffer.fill(0.0);
        self.lp_state.fill(0.0);
        self.hp_x1 = [0.0; 2];
        self.hp_y1 = [0.0; 2];
        self.hp_x2 = [0.0; 2];
        self.hp_y2 = [0.0; 2];
        self.cursor = 0;
        self.idle_frames_left = 0;
    }

    pub fn step(
        &mut self,
        zones: &[f32; BRIDGE_ZONES],
        radiated: [f32; 2],
        coupling: f32,
    ) -> [f32; 2] {
        let any_nonzero = coupling != 0.0
            && (radiated[0] != 0.0 || radiated[1] != 0.0 || zones.iter().any(|&v| v != 0.0));
        if any_nonzero {
            self.idle_frames_left = 48_000 * 6;
        } else if self.idle_frames_left == 0 {
            return [0.0, 0.0];
        } else {
            self.idle_frames_left -= 1;
        }
        let stride = self.mask + 1;
        let cursor = self.cursor;
        let mut inputs = [0.0_f32; TAIL_FDN_LINES];
        let z0 = zones[0] * coupling * 0.22;
        let z1 = zones[1] * coupling * 0.22;
        let z2 = zones[2] * coupling * 0.22;
        let z3 = zones[3] * coupling * 0.22;
        let z4 = zones[4] * coupling * 0.22;
        let z5 = zones[5] * coupling * 0.22;
        let rl = radiated[0] * coupling * 0.44;
        let rr = radiated[1] * coupling * 0.44;
        let m_in = 0.707_106_77_f32 * (rl + rr);
        let s_in = 0.707_106_77_f32 * (rl - rr);
        // Positive-energy injection across delay lines avoids common-mode antiphase cancellation.
        inputs[0] = m_in + 0.35 * s_in + z0;
        inputs[1] = m_in - 0.35 * s_in + z1;
        inputs[2] = 0.85 * m_in + 0.65 * s_in + z2;
        inputs[3] = 0.85 * m_in - 0.65 * s_in + z3;
        inputs[4] = 0.70 * m_in + 0.50 * s_in + z4;
        inputs[5] = 0.70 * m_in - 0.50 * s_in + z5;
        inputs[6] = 0.50 * (z0 + z2 + z4) - 0.45 * s_in;
        inputs[7] = 0.50 * (z1 + z3 + z5) + 0.45 * s_in;

        let mut filtered = [0.0_f32; TAIL_FDN_LINES];
        let lp_c = self.lp_coeff;
        for (line, &delay) in self.delays.iter().enumerate() {
            let read_idx = cursor.wrapping_sub(delay) & self.mask;
            let raw = self
                .buffer
                .get(line * stride + read_idx)
                .copied()
                .unwrap_or(0.0);
            let lp_prev = self.lp_state.get(line).copied().unwrap_or(0.0);
            let lp = flush_denormal_f32(lp_prev + lp_c * (raw - lp_prev));
            if let Some(slot) = self.lp_state.get_mut(line) {
                *slot = lp;
            }
            // Jot two-band proportional shelf keeps 400-4600 Hz studio air alive across decays.
            let gl = self.g_low.get(line).copied().unwrap_or(0.0);
            let gh = self.g_high.get(line).copied().unwrap_or(0.0);
            let fb = gl * lp + gh * (raw - lp);
            if let Some(slot) = filtered.get_mut(line) {
                *slot = fb;
            }
        }
        // Unitary 8x8 Walsh-Hadamard orthogonal diffusion (3 butterfly stages, scale 1/sqrt(8)).
        let mut h = filtered;
        let mut i = 0;
        while i < TAIL_FDN_LINES {
            let a = h[i];
            let b = h[i + 1];
            h[i] = a + b;
            h[i + 1] = a - b;
            i += 2;
        }
        let mut base = 0;
        while base < TAIL_FDN_LINES {
            for j in 0..2 {
                let a = h[base + j];
                let b = h[base + j + 2];
                h[base + j] = a + b;
                h[base + j + 2] = a - b;
            }
            base += 4;
        }
        const H_SCALE: f32 = 0.353_553_4;
        for j in 0..4 {
            let a = h[j];
            let b = h[j + 4];
            h[j] = (a + b) * H_SCALE;
            h[j + 4] = (a - b) * H_SCALE;
        }
        for (line, (&mix_v, &inp)) in h.iter().zip(inputs.iter()).enumerate() {
            let write_val = flush_denormal_f32(mix_v + inp);
            if let Some(slot) = self.buffer.get_mut(line * stride + cursor) {
                *slot = write_val;
            }
        }
        self.cursor = (cursor + 1) & self.mask;
        // Strictly orthogonal equal-norm Mid/Side readout vectors (dot = 0):
        // yields theoretical diffuse S-M ~ -2.2 dB and L/R corr ~ +0.24.
        let m_out = H_SCALE
            * (filtered[0] + filtered[1] - filtered[2] - filtered[3] + filtered[4] - filtered[5]
                + filtered[6]
                - filtered[7]);
        let s_out = H_SCALE
            * (filtered[0] - filtered[1] + filtered[2] - filtered[3] - filtered[4]
                + filtered[5]
                + filtered[6]
                - filtered[7]);
        let raw_l = m_out + 0.94 * s_out;
        let raw_r = m_out - 0.94 * s_out;
        // Two cascaded 1st-order HPFs (12 dB/oct @ 480 Hz) suppress muddy bass boom in tail
        // so >400 Hz studio air holds ~35-60% of release/pedal diffusion energy.
        let hp = self.hp_coeff;
        let y1l = flush_denormal_f32(hp * (self.hp_y1[0] + raw_l - self.hp_x1[0]));
        let y1r = flush_denormal_f32(hp * (self.hp_y1[1] + raw_r - self.hp_x1[1]));
        self.hp_x1 = [raw_l, raw_r];
        self.hp_y1 = [y1l, y1r];
        let y2l = flush_denormal_f32(hp * (self.hp_y2[0] + y1l - self.hp_x2[0]));
        let y2r = flush_denormal_f32(hp * (self.hp_y2[1] + y1r - self.hp_x2[1]));
        self.hp_x2 = [y1l, y1r];
        self.hp_y2 = [y2l, y2r];
        [self.gain * y2l, self.gain * y2r]
    }
}

impl SympatheticHarpBank {
    pub fn reset(&mut self) {
        self.u = [[0.0; HARP_LANES]; HARP_CHUNKS];
        self.v = [[0.0; HARP_LANES]; HARP_CHUNKS];
        self.key_lift = [0.0; HARP_KEYS];
        self.chunk_active = [0; HARP_CHUNKS];
    }

    #[inline]
    pub fn set_key_lift(&mut self, note_idx: usize, lift: f32) {
        let clamped = lift.clamp(0.0, 1.0);
        if let Some(slot) = self.key_lift.get_mut(note_idx) {
            if *slot == clamped {
                return;
            }
            *slot = clamped;
        }
        if clamped > 0.0 {
            let chunk = note_idx / 2;
            if let Some(flag) = self.chunk_active.get_mut(chunk) {
                *flag = 1;
            }
        }
    }

    /// Advance all active or open-damper secondary sympathetic resonators (never pruned when open).
    #[allow(clippy::needless_range_loop)]
    pub fn step(&mut self, zones: &[f32; BRIDGE_ZONES], coupling: f32) -> [f32; 2] {
        if self.gain <= 0.0 || coupling == 0.0 {
            return [0.0, 0.0];
        }
        let mut out_l = 0.0_f32;
        let mut out_r = 0.0_f32;
        for ci in 0..HARP_CHUNKS {
            if self.chunk_active[ci] == 0 {
                continue;
            }
            let u_row = &mut self.u[ci];
            let v_row = &mut self.v[ci];
            let co_row = &self.c_open[ci];
            let so_row = &self.s_open[ci];
            let cd_row = &self.c_damped[ci];
            let sd_row = &self.s_damped[ci];
            let bin_row = &self.b_in[ci];
            let ol_row = &self.out_l[ci];
            let or_row = &self.out_r[ci];
            let kz_row = &self.key_zone[ci];
            let ki_row = &self.key_idx[ci];
            let mut any_open = false;
            let mut max_abs = 0.0_f32;
            for l in 0..HARP_LANES {
                let k = usize::from(ki_row[l]);
                let lift = self.key_lift.get(k).copied().unwrap_or(0.0);
                if lift > 0.0 {
                    any_open = true;
                }
                let c = cd_row[l] + lift * (co_row[l] - cd_row[l]);
                let s = sd_row[l] + lift * (so_row[l] - sd_row[l]);
                let z = usize::from(kz_row[l]);
                let x = zones.get(z).copied().unwrap_or(0.0) * coupling * lift;
                let u0 = u_row[l];
                let v0 = v_row[l];
                let u1 = flush_denormal_f32(c * u0 - s * v0 + bin_row[l] * x);
                let v1 = flush_denormal_f32(s * u0 + c * v0);
                u_row[l] = u1;
                v_row[l] = v1;
                let au = if u1 < 0.0 { -u1 } else { u1 };
                let av = if v1 < 0.0 { -v1 } else { v1 };
                if au > max_abs {
                    max_abs = au;
                }
                if av > max_abs {
                    max_abs = av;
                }
                out_l += ol_row[l] * v1;
                out_r += or_row[l] * v1;
            }
            if !any_open && max_abs < 1.0e-12 {
                *u_row = [0.0; HARP_LANES];
                *v_row = [0.0; HARP_LANES];
                self.chunk_active[ci] = 0;
            }
        }
        [self.gain * out_l, self.gain * out_r]
    }
}

impl ImpactTransientBank {
    pub fn reset(&mut self) {
        self.u_l = [0.0; IMPACT_MODES];
        self.v_l = [0.0; IMPACT_MODES];
        self.u_r = [0.0; IMPACT_MODES];
        self.v_r = [0.0; IMPACT_MODES];
        self.prev_force = [0.0; HARP_KEYS];
        self.click_rem = [0; HARP_KEYS];
        self.click_amp = [0.0; HARP_KEYS];
        self.click_pan_l = [0.707_106_77; HARP_KEYS];
        self.click_pan_r = [0.707_106_77; HARP_KEYS];
        self.active_clicks = 0;
        self.rng = 0x517c_c1b7;
        self.idle_frames_left = 0;
    }

    #[inline]
    pub fn excite_key(&mut self, port: usize, force_newtons: f64) {
        if port >= HARP_KEYS {
            return;
        }
        let f_now = force_newtons as f32;
        let f_prev = self.prev_force[port];
        self.prev_force[port] = f_now;
        let df = f_now - f_prev;
        if df <= 0.02 {
            return;
        }
        let x = port as f32 / 87.0;
        let pan = 0.22 + 0.56 * x;
        let w_l = (1.0 - pan).sqrt();
        let w_r = pan.sqrt();
        let impulse = (df * 3.6e-5).min(0.045);
        // Tone tilt from Hammer Tone (-1 warm wood .. +1 crisp felt/shank attack).
        let tone_lo = 1.0 - 0.35 * self.hammer_tone;
        let tone_hi = 1.0 + 0.65 * self.hammer_tone;
        let bass_w = (1.0 - 0.65 * x) * self.low_thump * tone_lo;
        let mid_w = (0.75 + 0.35 * (1.0 - (2.0 * x - 1.0).abs())) * self.shell_knock;
        let hi_w = (0.28 + 1.45 * x * x) * self.treble_click * tone_hi;
        let weights = [
            bass_w,
            bass_w * 0.72,
            mid_w,
            mid_w * 0.68,
            hi_w,
            hi_w * 0.58,
        ];
        for (m, w) in weights.into_iter().enumerate() {
            let exc = impulse * w * self.mode_gain[m];
            self.u_l[m] += exc * w_l;
            self.u_r[m] += exc * w_r;
        }
        // Track peak rising force derivative so initial grazing outer-wool contact does not mask ff impact.
        let cand = (df * 2.4e-5 * hi_w).min(0.0065);
        let prev_rem = self.click_rem[port];
        let cur_eff = self.click_amp[port] * (prev_rem as f32 * (1.0 / 56.0));
        if cand > cur_eff {
            if prev_rem == 0 {
                self.active_clicks = self.active_clicks.saturating_add(1);
            }
            self.click_rem[port] = 56;
            self.click_amp[port] = cand;
            self.click_pan_l[port] = w_l;
            self.click_pan_r[port] = w_r;
        }
        self.idle_frames_left = 48_000 / 2;
    }

    pub fn step(&mut self) -> [f32; 2] {
        if self.idle_frames_left == 0 {
            return [0.0, 0.0];
        }
        self.idle_frames_left -= 1;
        let mut out_l = 0.0_f32;
        let mut out_r = 0.0_f32;
        for m in 0..IMPACT_MODES {
            let c = self.c[m];
            let s = self.s[m];
            let ul = self.u_l[m];
            let vl = self.v_l[m];
            let ur = self.u_r[m];
            let vr = self.v_r[m];
            let nul = flush_denormal_f32(c * ul - s * vl);
            let nvl = flush_denormal_f32(s * ul + c * vl);
            let nur = flush_denormal_f32(c * ur - s * vr);
            let nvr = flush_denormal_f32(s * ur + c * vr);
            self.u_l[m] = nul;
            self.v_l[m] = nvl;
            self.u_r[m] = nur;
            self.v_r[m] = nvr;
            out_l += nvl;
            out_r += nvr;
        }
        // Deterministic sparse velvet-like micro-noise burst for early treble felt impact.
        if self.active_clicks > 0 {
            for port in 0..HARP_KEYS {
                let rem = self.click_rem[port];
                if rem == 0 {
                    continue;
                }
                let next_rem = rem - 1;
                self.click_rem[port] = next_rem;
                if next_rem == 0 {
                    self.active_clicks = self.active_clicks.saturating_sub(1);
                }
                let mut r = self.rng;
                r ^= r << 13;
                r ^= r >> 17;
                r ^= r << 5;
                let w0 = (r as f32 / u32::MAX as f32) * 2.0 - 1.0;
                r ^= r << 13;
                r ^= r >> 17;
                r ^= r << 5;
                self.rng = r;
                let w1 = (r as f32 / u32::MAX as f32) * 2.0 - 1.0;
                // Zero-state first-difference high-pass noise peaks cleanly in 7..16 kHz.
                let hp_white = 0.55 * (w1 - w0);
                let env = rem as f32 * (1.0 / 56.0);
                let amp = self.click_amp[port] * env * env * hp_white;
                out_l += amp * self.click_pan_l[port];
                out_r += amp * self.click_pan_r[port];
            }
        }
        [out_l, out_r]
    }
}

impl CabinetSpatializer {
    pub fn reset(&mut self) {
        self.ring.fill(0.0);
        self.bridge_lp_state = [0.0; SPATIAL_RAYS];
        self.lid_lp_state = [[0.0; 2]; SPATIAL_RAYS];
        self.baffle_lp_state = [[0.0; 2]; SPATIAL_RAYS];
        self.ray_idle = [0; SPATIAL_RAYS];
        self.room_ring_l.fill(0.0);
        self.room_ring_r.fill(0.0);
        self.room_cursor = 0;
        self.room_lp_l = 0.0;
        self.room_lp_r = 0.0;
        self.binaural_x_l = 0.0;
        self.binaural_x_r = 0.0;
        self.idle_frames_left = 0;
        self.cursor = 0;
    }

    pub fn step(&mut self, rays: &[f32; SPATIAL_RAYS], coupling: f32) -> [f32; 2] {
        let stride = self.mask + 1;
        let ray_tail = (stride + self.room_d2 + 256).min(u16::MAX as usize) as u16;
        let any_nonzero = rays.iter().any(|&v| v != 0.0);
        if any_nonzero {
            self.idle_frames_left = u32::from(ray_tail);
        } else if self.idle_frames_left == 0 {
            return [0.0, 0.0];
        } else {
            self.idle_frames_left -= 1;
        }
        let cursor = self.cursor;
        let mask = self.mask;
        let br_c = self.bridge_lp_coeff;
        let br_shelf = self.bridge_shelf;
        let lid_c = self.lid_lp_coeff;
        let baf_c = self.baffle_lp_coeff;
        let drive = 0.55 + 0.45 * coupling;
        let mut out = [0.0_f32; 2];
        for (z, &raw) in rays.iter().enumerate() {
            if let Some(idle) = self.ray_idle.get_mut(z) {
                if raw != 0.0 {
                    *idle = ray_tail;
                } else if *idle == 0 {
                    continue;
                } else {
                    *idle -= 1;
                }
            }
            let prev_br = self.bridge_lp_state.get(z).copied().unwrap_or(0.0);
            let br_lp = flush_denormal_f32(prev_br + br_c * (raw * drive - prev_br));
            if let Some(slot) = self.bridge_lp_state.get_mut(z) {
                *slot = br_lp;
            }
            let x = br_lp + br_shelf * (raw * drive - br_lp);
            let base = z * stride;
            let Some(ray_ring) = self.ring.get_mut(base..base + stride) else {
                continue;
            };
            if let Some(slot) = ray_ring.get_mut(cursor) {
                *slot = x;
            }
            for (ch, out_ch) in out.iter_mut().enumerate() {
                let d_delay = self.direct_delay[z][ch];
                let d_int = d_delay as usize;
                let d_frac = d_delay - d_int as f32;
                let idx_a = cursor.wrapping_sub(d_int) & mask;
                let idx_b = idx_a.wrapping_sub(1) & mask;
                let sa = ray_ring.get(idx_a).copied().unwrap_or(0.0);
                let sb = ray_ring.get(idx_b).copied().unwrap_or(0.0);
                let direct_raw = (sa + d_frac * (sb - sa)) * self.direct_gain[z][ch];

                let b_prev = self.baffle_lp_state[z][ch];
                let b_lp = flush_denormal_f32(b_prev + baf_c * (direct_raw - b_prev));
                self.baffle_lp_state[z][ch] = b_lp;
                let shelf = self.baffle_shelf[z][ch];
                let direct = shelf * direct_raw + (1.0 - shelf) * b_lp;

                let l_delay = self.lid_delay[z][ch];
                let l_int = l_delay as usize;
                let l_frac = l_delay - l_int as f32;
                let l_idx_a = cursor.wrapping_sub(l_int) & mask;
                let l_idx_b = l_idx_a.wrapping_sub(1) & mask;
                let la = ray_ring.get(l_idx_a).copied().unwrap_or(0.0);
                let lb = ray_ring.get(l_idx_b).copied().unwrap_or(0.0);
                let lid_raw = (la + l_frac * (lb - la)) * self.lid_gain[z][ch];
                let lp_prev = self.lid_lp_state[z][ch];
                let lid_lp = flush_denormal_f32(lp_prev + lid_c * (lid_raw - lp_prev));
                self.lid_lp_state[z][ch] = lid_lp;
                *out_ch += direct + lid_lp;
            }
        }
        self.cursor = (cursor + 1) & mask;
        // Studio boundary early reflections (12.7 ms & 21.9 ms, stereo-decorrelated & warm).
        if self.room_g1 > 0.0 || self.room_g2 > 0.0 {
            let rc = self.room_cursor;
            let rmask = self.room_mask;
            if let (Some(sl), Some(sr)) =
                (self.room_ring_l.get_mut(rc), self.room_ring_r.get_mut(rc))
            {
                *sl = out[0];
                *sr = out[1];
            }
            let r1 = rc.wrapping_sub(self.room_d1) & rmask;
            let r2 = rc.wrapping_sub(self.room_d2) & rmask;
            let l1 = self.room_ring_l.get(r1).copied().unwrap_or(0.0);
            let r1v = self.room_ring_r.get(r1).copied().unwrap_or(0.0);
            let l2 = self.room_ring_l.get(r2).copied().unwrap_or(0.0);
            let r2v = self.room_ring_r.get(r2).copied().unwrap_or(0.0);
            let er_l = self.room_g1 * l1 - self.room_g2 * (0.42 * r2v + 0.25 * l2);
            let er_r = self.room_g2 * r2v + self.room_g1 * (0.42 * l1 + 0.25 * r1v);
            self.room_lp_l =
                flush_denormal_f32(self.room_lp_l + self.room_lp_coeff * (er_l - self.room_lp_l));
            self.room_lp_r =
                flush_denormal_f32(self.room_lp_r + self.room_lp_coeff * (er_r - self.room_lp_r));
            out[0] += self.room_lp_l;
            out[1] += self.room_lp_r;
            self.room_cursor = (rc + 1) & rmask;
        }
        // Optional subtle binaural head-shadow crossfeed.
        if self.binaural_blend > 0.0 {
            let b = self.binaural_blend;
            let c = self.binaural_lp_coeff;
            self.binaural_x_l =
                flush_denormal_f32(self.binaural_x_l + c * (out[0] - self.binaural_x_l));
            self.binaural_x_r =
                flush_denormal_f32(self.binaural_x_r + c * (out[1] - self.binaural_x_r));
            let mix_l = out[0] * (1.0 - 0.30 * b) + self.binaural_x_r * (0.30 * b);
            let mix_r = out[1] * (1.0 - 0.30 * b) + self.binaural_x_l * (0.30 * b);
            out = [mix_l, mix_r];
        }
        out
    }
}

impl DryCapture {
    fn microphone_output_with_zones(
        &mut self,
        velocities: impl Iterator<Item = f64>,
        zones: Option<&[f64; BRIDGE_ZONES]>,
    ) -> [f64; 2] {
        let mut sources = [0.; CAPTURE_COLUMNS];
        for (mode, velocity) in self.modes.iter_mut().zip(velocities) {
            let difference = velocity - mode.previous_velocity;
            mode.previous_velocity = velocity;
            for (source, weight) in sources.iter_mut().zip(mode.shapes.iter()) {
                *source += difference * weight;
            }
        }
        if let Some(zones) = zones {
            for ((shapes, prev), &z) in self
                .zone_shapes
                .iter()
                .zip(self.prev_zones.iter_mut())
                .zip(zones.iter())
            {
                let dz = z - *prev;
                *prev = z;
                if dz != 0.0 {
                    for (source, &weight) in sources.iter_mut().zip(shapes.iter()) {
                        *source += dz * weight;
                    }
                }
            }
        }
        let mut pressure = [0.; 2];
        for (column, source) in self.columns.iter_mut().zip(sources) {
            if let Some(slot) = column.history.get_mut(self.cursor) {
                *slot = source;
            }
            for row in &column.rays {
                for (output, ray) in pressure.iter_mut().zip(row) {
                    let delay = ray.delay as usize;
                    let alpha = ray.delay - delay as f64;
                    let recent = self.cursor.wrapping_sub(delay);
                    if let (Some(a), Some(b)) = (
                        column.history.get(recent & self.mask),
                        column.history.get(recent.wrapping_sub(1) & self.mask),
                    ) {
                        *output += ray.gain * (a + alpha * (b - a));
                    }
                }
            }
            match self.remaining {
                0 => {}
                1 => column.rays = column.targets,
                _ => {
                    for (ray, step) in column
                        .rays
                        .iter_mut()
                        .flatten()
                        .zip(column.increments.iter().flatten())
                    {
                        ray.delay += step.delay;
                        ray.gain += step.gain;
                    }
                }
            }
        }
        self.remaining = self.remaining.saturating_sub(1);
        self.cursor = (self.cursor + 1) & self.mask;
        // Retain the original float32 pressure readout, then apply a fixed digital trim.
        const PCM_PER_PRESSURE_UNIT: f32 = 3. / 32.;
        pressure.map(|sample| f64::from(sample as f32 * PCM_PER_PRESSURE_UNIT))
    }

    fn reset(&mut self) {
        self.cursor = 0;
        self.prev_zones = [0.0; BRIDGE_ZONES];
        for mode in self.modes.iter_mut() {
            mode.previous_velocity = 0.0;
        }
        for column in self.columns.iter_mut() {
            column.history.fill(0.);
        }
    }
}

#[inline]
#[allow(clippy::needless_range_loop)]
fn step_free_chunk<const N: usize, const BOARD: bool>(chunk: &mut FreeChunk<N>) -> (f64, f64, f64) {
    let mut mid = [[0.0_f64; FREE_LANES]; N];
    let mut proj = [0.0_f64; FREE_LANES];
    for i in 0..N {
        for l in 0..FREE_LANES {
            let m =
                chunk.frame_inv[i][l] * chunk.v[i][l] + chunk.frame_pos_scale[i][l] * chunk.q[i][l];
            mid[i][l] = m;
            proj[l] += chunk.bridge[i][l] * m;
        }
    }
    let mut force = [0.0_f64; FREE_LANES];
    for l in 0..FREE_LANES {
        force[l] = chunk.frame_br_factor[l] * proj[l];
    }
    let hf = chunk.hf;
    let mut br_end = [0.0_f64; FREE_LANES];
    let mut loss = [0.0_f64; FREE_LANES];
    for i in 0..N {
        for l in 0..FREE_LANES {
            let vm = mid[i][l] - chunk.frame_br_scale[i][l] * force[l];
            let q = chunk.q[i][l] + hf * vm;
            let u = vm + vm - chunk.v[i][l];
            chunk.q[i][l] = q;
            chunk.v[i][l] = u;
            loss[l] += chunk.hf_res[i][l] * vm * vm;
            if BOARD {
                br_end[l] += chunk.bridge[i][l] * u;
            }
        }
    }
    let mut total_loss = 0.0;
    let mut output = 0.0;
    let mut bridge_vel = 0.0;
    for l in 0..FREE_LANES {
        total_loss += loss[l] + chunk.hf_inv_br_res[l] * force[l] * force[l];
        if BOARD {
            output += chunk.radiation[l] * br_end[l];
            bridge_vel += chunk.bridge_shape[l] * br_end[l];
        } else {
            let mut end_v = 0.0;
            for i in 0..N {
                end_v += chunk.bridge[i][l] * chunk.v[i][l];
            }
            output += chunk.radiation[l] * end_v;
        }
    }
    (output, bridge_vel, total_loss)
}

#[inline]
#[allow(clippy::too_many_arguments)]
fn rotate_blooming_lanes<const N: usize, const BOARD: bool>(
    a: &mut FreeChunk<N>,
    ac: &FreeColdChunk<N>,
    la: usize,
    b: &mut FreeChunk<N>,
    bc: &FreeColdChunk<N>,
    lb: usize,
    g: f64,
    ratio_cap: f64,
    bridge_velocity: &mut f64,
) {
    if g == 0.0 {
        return;
    }
    let mut old_va = 0.0;
    let mut old_vb = 0.0;
    let mut new_va = 0.0;
    let mut new_vb = 0.0;
    for i in 0..N {
        let m_low = ac.mass[i][la];
        let m_high = bc.mass[i][lb];
        if m_low > 0.0 && m_high > 0.0 {
            let diff = m_low - m_high;
            let abs_diff = if diff < 0.0 { -diff } else { diff };
            if abs_diff <= 1.0e-15 * m_low {
                let vl = a.v[i][la];
                let vu = b.v[i][lb];
                let el = vl * vl;
                let eu = vu * vu;
                let excess = el - ratio_cap * eu;
                if excess <= 0.0 {
                    continue;
                }
                let inv_sum = 1.0 / (el + eu + 1.0e-30);
                let gate = excess * inv_sum;
                let phase_align = (2.0 * vl * vu + 0.12 * el) * inv_sum;
                let g_eff = g * gate * phase_align;
                let g2 = g_eff * g_eff;
                let inv_d = 1.0 / (1.0 + g2);
                let c = (1.0 - g2) * inv_d;
                let s = (2.0 * g_eff) * inv_d;
                let nl = c * vl - s * vu;
                let nu = s * vl + c * vu;
                if BOARD {
                    old_va += a.bridge[i][la] * vl;
                    old_vb += b.bridge[i][lb] * vu;
                    new_va += a.bridge[i][la] * nl;
                    new_vb += b.bridge[i][lb] * nu;
                }
                a.v[i][la] = nl;
                b.v[i][lb] = nu;
            }
        }
    }
    if BOARD {
        *bridge_velocity +=
            a.bridge_shape[la] * (new_va - old_va) + b.bridge_shape[lb] * (new_vb - old_vb);
    }
}

#[inline]
#[allow(clippy::too_many_arguments)]
fn rotate_blooming_same_chunk<const N: usize, const BOARD: bool>(
    chunk: &mut FreeChunk<N>,
    cold: &FreeColdChunk<N>,
    la: usize,
    lb: usize,
    g: f64,
    ratio_cap: f64,
    bridge_velocity: &mut f64,
) {
    if g == 0.0 {
        return;
    }
    let mut old_va = 0.0;
    let mut old_vb = 0.0;
    let mut new_va = 0.0;
    let mut new_vb = 0.0;
    for i in 0..N {
        let m_low = cold.mass[i][la];
        let m_high = cold.mass[i][lb];
        if m_low > 0.0 && m_high > 0.0 {
            let diff = m_low - m_high;
            let abs_diff = if diff < 0.0 { -diff } else { diff };
            if abs_diff <= 1.0e-15 * m_low {
                let vl = chunk.v[i][la];
                let vu = chunk.v[i][lb];
                let el = vl * vl;
                let eu = vu * vu;
                let excess = el - ratio_cap * eu;
                if excess <= 0.0 {
                    continue;
                }
                let inv_sum = 1.0 / (el + eu + 1.0e-30);
                let gate = excess * inv_sum;
                let phase_align = (2.0 * vl * vu + 0.12 * el) * inv_sum;
                let g_eff = g * gate * phase_align;
                let g2 = g_eff * g_eff;
                let inv_d = 1.0 / (1.0 + g2);
                let c = (1.0 - g2) * inv_d;
                let s = (2.0 * g_eff) * inv_d;
                let nl = c * vl - s * vu;
                let nu = s * vl + c * vu;
                if BOARD {
                    old_va += chunk.bridge[i][la] * vl;
                    old_vb += chunk.bridge[i][lb] * vu;
                    new_va += chunk.bridge[i][la] * nl;
                    new_vb += chunk.bridge[i][lb] * nu;
                }
                chunk.v[i][la] = nl;
                chunk.v[i][lb] = nu;
            }
        }
    }
    if BOARD {
        *bridge_velocity +=
            chunk.bridge_shape[la] * (new_va - old_va) + chunk.bridge_shape[lb] * (new_vb - old_vb);
    }
}

impl<const N: usize> BridgePort for StringGroup<N> {
    fn velocity_mps(&self) -> f64 {
        self.bridge_velocity
    }
    fn inverse_mass_per_kg(&self) -> f64 {
        self.bridge_inverse_mass
    }
    #[allow(clippy::needless_range_loop)]
    fn apply_impulse(&mut self, impulse_ns: f64) {
        if impulse_ns == 0.0 || self.radiating_partials == 0 {
            self.bridge_velocity += impulse_ns * self.bridge_inverse_mass;
            return;
        }
        let rad = self.radiating_partials.min(self.partials.len());
        if self.in_hammer_contact {
            self.bridge_velocity += impulse_ns * self.bridge_inverse_mass;
            if let Some(radiating) = self.partials.get_mut(..rad) {
                for partial in radiating.iter_mut() {
                    partial
                        .model
                        .apply_bridge_impulse(partial.bridge_shape * impulse_ns);
                }
            }
            return;
        }
        let e_total = 0.5 * impulse_ns * impulse_ns * self.bridge_inverse_mass;
        let symp = self.sympathetic_partials.min(rad);
        let wake_len = if self.dormant {
            if self.damper_open {
                if e_total >= SYMPATHETIC_OPEN_WAKE_J {
                    symp
                } else {
                    0
                }
            } else if e_total >= SYMPATHETIC_CLOSED_WAKE_J {
                2.min(rad)
            } else {
                0
            }
        } else if self.damper_open && e_total >= SYMPATHETIC_OPEN_EXPAND_J {
            self.active_partials.max(symp).min(rad)
        } else {
            self.active_partials.min(rad)
        };
        if wake_len == 0 {
            self.pending_bridge_loss_j += e_total;
            return;
        }
        self.dormant = false;
        self.active_partials = wake_len;
        let m_inv_active = self
            .prefix_bridge_inv_mass
            .get(wake_len)
            .copied()
            .unwrap_or(self.bridge_inverse_mass);
        let missing = self.bridge_inverse_mass - m_inv_active;
        if missing > 0.0 {
            self.pending_bridge_loss_j += 0.5 * impulse_ns * impulse_ns * missing;
        }
        self.bridge_velocity += impulse_ns * m_inv_active;
        let full_chunks = wake_len / FREE_LANES;
        let rem = wake_len % FREE_LANES;
        if let Some(chunks) = self.free_chunks.get_mut(..full_chunks) {
            for chunk in chunks.iter_mut() {
                let mut scaled = [0.0_f64; FREE_LANES];
                for l in 0..FREE_LANES {
                    scaled[l] = chunk.bridge_shape[l] * impulse_ns;
                }
                for i in 0..N {
                    for l in 0..FREE_LANES {
                        chunk.v[i][l] += scaled[l] * chunk.imp_scale[i][l];
                    }
                }
            }
        }
        if rem > 0 {
            if let Some(chunk) = self.free_chunks.get_mut(full_chunks) {
                for l in 0..rem {
                    let s = chunk.bridge_shape[l] * impulse_ns;
                    for i in 0..N {
                        chunk.v[i][l] += s * chunk.imp_scale[i][l];
                    }
                }
            }
        }
    }
}

impl DamperContact {
    fn clear(&mut self) -> bool {
        self.initial_energy = 0.0;
        self.remaining = 0;
        let changed = self.factor != 1.0;
        self.factor = 1.0;
        changed
    }

    #[inline]
    fn needs_energy(&self, action: &KeyAction, previous: f64, inverse_clearance: f64) -> bool {
        let lift = action.damper_lift;
        let moving = lift != previous;
        if !moving && self.initial_energy == 0.0 {
            return false;
        }
        let overlap = 1.0 - lift * inverse_clearance;
        if lift <= 0.0 || overlap <= 0.0 || action.pedal_lift <= 0.0 {
            return false;
        }
        if self.initial_energy == 0.0 {
            return lift < previous && lift == action.pedal_lift;
        }
        moving || self.remaining == 0
    }

    fn advance(
        &mut self,
        action: &KeyAction,
        previous: f64,
        inverse_clearance: f64,
        energy: f64,
    ) -> bool {
        let lift = action.damper_lift;
        let moving = lift != previous;
        if !moving && self.initial_energy == 0.0 {
            return false;
        }
        let overlap = 1.0 - lift * inverse_clearance;
        if lift <= 0.0 || overlap <= 0.0 || action.pedal_lift <= 0.0 {
            return self.clear();
        }
        if self.initial_energy == 0.0 {
            if lift >= previous || lift != action.pedal_lift || energy <= 1.0e-28 {
                return false;
            }
            self.initial_energy = energy;
        }
        if !moving && self.remaining > 0 {
            self.remaining -= 1;
            return false;
        }
        self.remaining = self.interval.saturating_sub(1);

        let gap = self.gap_ratio * (1.0 - overlap);
        let threshold = (self.initial_energy * gap * gap).max(1.0e-30);
        let relative = energy * overlap * overlap / threshold;
        let fraction = ((relative - 1.0) * 0.8).clamp(0.0, 1.0);
        let floor = overlap * overlap;
        let contact = floor + (1.0 - floor) * (1.0 + 0.45 * (1.0 - overlap)) * fraction;
        let factor = contact * (self.coverage + (1.0 - self.coverage) * floor * floor);
        let changed = self.factor != factor;
        self.factor = factor;
        changed
    }
}

impl<const N: usize> StringGroup<N> {
    #[inline]
    fn damping_scale_at_lift(&self, lift: f64) -> f64 {
        let factor = self
            .damper_contact
            .as_ref()
            .map_or(1.0, |contact| contact.factor);
        match self.inverse_damper_clearance {
            Some(inverse) => (1.0 - lift * inverse).max(0.0) * factor,
            None => {
                let depth = 1.0 - lift;
                depth * depth
            }
        }
    }

    #[allow(clippy::needless_range_loop)]
    fn update_free_chunks_damping(&mut self, start_chunk: usize, end_chunk: usize) {
        let end = end_chunk.min(self.free_chunks.len());
        if start_chunk >= end {
            self.synced_free_chunks = self.synced_free_chunks.max(end);
            return;
        }
        let scale = self.damping_scale;
        if let (Some(chunks), Some(colds)) = (
            self.free_chunks.get_mut(start_chunk..end),
            self.free_cold.get(start_chunk..end),
        ) {
            for (chunk, cold) in chunks.iter_mut().zip(colds.iter()) {
                let hf = chunk.hf;
                let half_hf = 0.5 * hf;
                let quarter_hf2 = 0.25 * hf * hf;
                let mut br_adm = [0.0_f64; FREE_LANES];
                for i in 0..N {
                    for l in 0..FREE_LANES {
                        let mass = cold.mass[i][l];
                        if mass <= 0.0 {
                            continue;
                        }
                        let rate = cold.damper_rate[l] * scale;
                        let loss = if i % 2 == 0 {
                            rate
                        } else {
                            rate * cold.sec_ratio[l]
                        };
                        let res = cold.free_res[i][l] + mass * loss.clamp(0.0, 1.0e5);
                        let stiff = cold.stiffness[i][l];
                        let br = chunk.bridge[i][l];
                        let inv_m = 1.0 / (mass + half_hf * res + quarter_hf2 * stiff);
                        let br_scale = half_hf * br * inv_m;
                        chunk.frame_inv[i][l] = mass * inv_m;
                        chunk.frame_pos_scale[i][l] = -half_hf * stiff * inv_m;
                        chunk.frame_br_scale[i][l] = br_scale;
                        chunk.hf_res[i][l] = hf * res;
                        br_adm[l] += br * br_scale;
                    }
                }
                for l in 0..FREE_LANES {
                    let br_res = cold.br_res[l];
                    chunk.frame_br_factor[l] = br_res / (1.0 + br_res * br_adm[l]);
                }
            }
        }
        self.synced_free_chunks = end;
    }

    fn flush_partials_damping(&mut self) {
        if !self.partials_damping_dirty {
            return;
        }
        let scale = self.damping_scale;
        for p in self.partials.iter_mut() {
            p.model.set_damper_rate(p.damper_rate * scale);
        }
        self.partials_damping_dirty = false;
    }

    fn sync_free_params_from_partials(&mut self) {
        let rad = self.radiating_partials.min(self.partials.len());
        for (idx, p) in self.partials.iter().take(rad).enumerate() {
            let ci = idx / FREE_LANES;
            let lane = idx % FREE_LANES;
            let snap = p.model.free_lane_snapshot();
            if let (Some(chunk), Some(cold)) =
                (self.free_chunks.get_mut(ci), self.free_cold.get_mut(ci))
            {
                for i in 0..N {
                    chunk.frame_inv[i][lane] = snap.frame_inv[i];
                    chunk.frame_pos_scale[i][lane] = snap.frame_pos_scale[i];
                    chunk.frame_br_scale[i][lane] = snap.frame_br_scale[i];
                    chunk.hf_res[i][lane] = snap.hf_res[i];
                    cold.stiffness[i][lane] = snap.stiffness[i];
                    cold.hammer[i][lane] = snap.hammer[i];
                    cold.free_res[i][lane] = snap.free_res[i];
                    let w = if snap.mass[i] > 0.0 && snap.stiffness[i] > 0.0 {
                        (snap.stiffness[i] / snap.mass[i]).sqrt()
                    } else {
                        0.0
                    };
                    cold.omega[i][lane] = w;
                    cold.inv_omega[i][lane] = if w > 0.0 { 1.0 / w } else { 0.0 };
                }
                cold.damper_rate[lane] = p.damper_rate;
                cold.sec_ratio[lane] = snap.sec_ratio;
                cold.br_res[lane] = snap.br_res;
                chunk.frame_br_factor[lane] = snap.frame_br_factor;
            }
        }
        self.synced_free_chunks = self.free_chunks.len();
        self.partials_damping_dirty = false;
    }

    fn sync_state_partials_to_free(&mut self) {
        let rad = self.radiating_partials.min(self.partials.len());
        for (idx, p) in self.partials.iter().take(rad).enumerate() {
            let ci = idx / FREE_LANES;
            let lane = idx % FREE_LANES;
            let (q, v) = p.model.position_and_velocity();
            if let Some(chunk) = self.free_chunks.get_mut(ci) {
                for i in 0..N {
                    chunk.q[i][lane] = q[i];
                    chunk.v[i][lane] = v[i];
                }
            }
        }
    }

    fn sync_state_free_to_partials(&mut self) {
        self.flush_partials_damping();
        let rad = self.radiating_partials.min(self.partials.len());
        for (idx, p) in self.partials.iter_mut().take(rad).enumerate() {
            let ci = idx / FREE_LANES;
            let lane = idx % FREE_LANES;
            if let Some(chunk) = self.free_chunks.get(ci) {
                let q = core::array::from_fn(|i| chunk.q[i][lane]);
                let v = core::array::from_fn(|i| chunk.v[i][lane]);
                p.model.set_state(q, v);
            }
        }
    }

    fn counts(&self) -> (usize, usize, usize) {
        let mut active_strings = [false; N];
        let mut active = 0;
        let configured = self.partials.len() * N;
        let rad = self.radiating_partials.min(self.partials.len());
        if self.in_hammer_contact {
            for p in self.partials.iter() {
                for (i, energy) in p.model.coordinate_energies_j().into_iter().enumerate() {
                    if energy > 0.0 {
                        if let Some(slot) = active_strings.get_mut(i / 2) {
                            *slot = true;
                        }
                        active += 1;
                    }
                }
            }
        } else {
            let scan_chunks = self.active_partials.min(rad).div_ceil(FREE_LANES);
            for (chunk, cold) in self
                .free_chunks
                .iter()
                .zip(self.free_cold.iter())
                .take(scan_chunks)
            {
                for l in 0..FREE_LANES {
                    for i in 0..N {
                        let e = 0.5
                            * (cold.mass[i][l] * chunk.v[i][l] * chunk.v[i][l]
                                + cold.stiffness[i][l] * chunk.q[i][l] * chunk.q[i][l]);
                        if e > 0.0 {
                            if let Some(slot) = active_strings.get_mut(i / 2) {
                                *slot = true;
                            }
                            active += 1;
                        }
                    }
                }
            }
            if self.contact_active_end > rad {
                if let Some(tail) = self
                    .partials
                    .get(rad..self.contact_active_end.min(self.partials.len()))
                {
                    for p in tail {
                        for (i, energy) in p.model.coordinate_energies_j().into_iter().enumerate() {
                            if energy > 0.0 {
                                if let Some(slot) = active_strings.get_mut(i / 2) {
                                    *slot = true;
                                }
                                active += 1;
                            }
                        }
                    }
                }
            }
        }
        (
            configured,
            active,
            active_strings.into_iter().filter(|active| *active).count(),
        )
    }

    fn position(&self) -> f64 {
        if self.in_hammer_contact {
            return self
                .partials
                .iter()
                .map(|p| p.model.contact_position_m())
                .sum();
        }
        let rad = self.radiating_partials.min(self.partials.len());
        let scan_chunks = self.active_partials.min(rad).div_ceil(FREE_LANES);
        let mut pos = 0.0;
        for (chunk, cold) in self
            .free_chunks
            .iter()
            .zip(self.free_cold.iter())
            .take(scan_chunks)
        {
            for i in 0..N {
                for l in 0..FREE_LANES {
                    pos += cold.hammer[i][l] * chunk.q[i][l];
                }
            }
        }
        if self.contact_active_end > rad {
            if let Some(tail) = self
                .partials
                .get(rad..self.contact_active_end.min(self.partials.len()))
            {
                for p in tail {
                    pos += p.model.contact_position_m();
                }
            }
        }
        pos
    }

    fn retune(&mut self, width: f64, lift: f64) -> f64 {
        if !self.in_hammer_contact {
            self.sync_state_free_to_partials();
        }
        let scale = self.damping_scale_at_lift(lift);
        self.damping_scale = scale;
        let work = self
            .partials
            .iter_mut()
            .map(|p| p.model.set_width_and_damper(width, p.damper_rate * scale))
            .sum();
        self.sync_free_params_from_partials();
        work
    }

    fn scan_energy_and_flush(&mut self, action: &mut KeyAction, extra_energy: f64, extra_pos: f64) {
        let rad = self.radiating_partials.min(self.partials.len());
        let scan_chunks = self.active_partials.min(rad).div_ceil(FREE_LANES);
        let mut total_energy = extra_energy;
        let mut total_loss = 0.0;
        let mut position = extra_pos;
        let mut new_active = 0_usize;
        if let (Some(chunks), Some(colds)) = (
            self.free_chunks.get_mut(..scan_chunks),
            self.free_cold.get(..scan_chunks),
        ) {
            for (ci, (chunk, cold)) in chunks.iter_mut().zip(colds.iter()).enumerate() {
                // Order-progressive audibility pruning (<-123 dBFS on n>=25, <-130 dBFS on n>=17,
                // <-158 dBFS on n>=13, -200 dBFS on n<=12) sheds decaying HF overtones after early shimmer
                // while booking exact energy into dissipated_energy_joules.
                let flush_j = if ci >= 6 {
                    3.0e-12
                } else if ci >= 4 {
                    5.0e-13
                } else if ci >= 3 {
                    1.0e-15
                } else {
                    ENERGY_FLUSH_J
                };
                for l in 0..FREE_LANES {
                    let mut lane_e = 0.0;
                    let mut lane_pos = 0.0;
                    let mut any = false;
                    for i in 0..N {
                        let q = chunk.q[i][l];
                        let v = chunk.v[i][l];
                        any |= q != 0.0 || v != 0.0;
                        lane_e += 0.5 * (cold.mass[i][l] * v * v + cold.stiffness[i][l] * q * q);
                        lane_pos += cold.hammer[i][l] * q;
                    }
                    if lane_e > 0.0 && lane_e < flush_j {
                        for i in 0..N {
                            chunk.q[i][l] = 0.0;
                            chunk.v[i][l] = 0.0;
                        }
                        total_loss += lane_e;
                    } else if any {
                        total_energy += lane_e;
                        position += lane_pos;
                        let p_idx = ci * FREE_LANES + l + 1;
                        if p_idx > new_active {
                            new_active = p_idx;
                        }
                    }
                }
            }
        }
        self.active_partials = new_active.min(rad);
        self.dormant = self.active_partials == 0 && self.contact_active_end <= rad;
        if self.dormant {
            self.bridge_velocity = 0.0;
        }
        self.cached_energy_j = total_energy;
        self.energy_scan_countdown = ENERGY_SCAN_INTERVAL;
        action.diagnostics.dissipated_energy_joules += total_loss;
        action.finish_contact(0.0, position, total_energy, 0.0);
    }

    /// Pure read-only diagnostics sync at block boundaries so block partitioning
    /// never alters modal state, dormancy, energy flushing cadence, or PCM output.
    fn sync_diagnostics(&mut self, action: &mut KeyAction) {
        if self.pending_bridge_loss_j != 0.0 {
            action.diagnostics.dissipated_energy_joules += self.pending_bridge_loss_j;
            self.pending_bridge_loss_j = 0.0;
        }
        if self.in_hammer_contact {
            return;
        }
        let rad = self.radiating_partials.min(self.partials.len());
        if self.dormant && self.contact_active_end <= rad {
            if action.diagnostics.string_energy_joules != 0.0 {
                action.finish_contact(0.0, 0.0, 0.0, 0.0);
            }
            return;
        }
        let scan_chunks = self.active_partials.min(rad).div_ceil(FREE_LANES);
        let mut total_energy = 0.0;
        let mut position = 0.0;
        for (chunk, cold) in self
            .free_chunks
            .iter()
            .zip(self.free_cold.iter())
            .take(scan_chunks)
        {
            for l in 0..FREE_LANES {
                for i in 0..N {
                    let q = chunk.q[i][l];
                    let v = chunk.v[i][l];
                    total_energy += 0.5 * (cold.mass[i][l] * v * v + cold.stiffness[i][l] * q * q);
                    position += cold.hammer[i][l] * q;
                }
            }
        }
        if self.contact_active_end > rad {
            if let Some(tail) = self
                .partials
                .get(rad..self.contact_active_end.min(self.partials.len()))
            {
                for p in tail {
                    total_energy += p.model.total_energy_j();
                    position += p.model.contact_position_m();
                }
            }
        }
        action.finish_contact(0.0, position, total_energy, 0.0);
    }

    fn free_frame<const BOARD: bool>(&mut self, action: &mut KeyAction) -> (f64, f64) {
        let rad = self.radiating_partials.min(self.partials.len());
        let has_contact_tail = self.contact_active_end > rad;
        if self.dormant && !has_contact_tail {
            self.bridge_velocity = 0.0;
            let long_out = self.step_longitudinal(&[0.0; 5]);
            return (0.0, long_out);
        }
        let active_chunks = self.active_partials.min(rad).div_ceil(FREE_LANES);
        if active_chunks > self.synced_free_chunks {
            self.update_free_chunks_damping(self.synced_free_chunks, active_chunks);
        }
        let mut total_loss = 0.0;
        let mut output = 0.0;
        let mut bridge_vel = 0.0;
        let mut strain = 0.0_f32;
        let mut long_drives = [0.0_f32; 5];

        if let Some(chunks) = self.free_chunks.get_mut(..active_chunks) {
            for chunk in chunks.iter_mut() {
                let (o, bv, l) = step_free_chunk::<N, BOARD>(chunk);
                output += o;
                bridge_vel += bv;
                total_loss += l;
            }
        }

        // Exact energy-conserving symplectic tension-modulation pitch shift + phase-locked blooming.
        // Pre-gate on dimensionless strike energy and step every 2 frames (24 kHz, block-size invariant)
        // to avoid cold-chunk scans and scalar divisions on decaying or mp/pp strings.
        let e_ref = (0.5
            * action.hammer_parameters.mass_kg
            * action.hammer_parameters.loudest_velocity_mps
            * action.hammer_parameters.loudest_velocity_mps)
            .max(1.0e-3);
        let sub_step = (self.energy_scan_countdown & 3) == 0;
        let bloom_min_j = 0.030 * e_ref;
        let tension_min_j = 0.020 * e_ref;
        let do_bloom = sub_step
            && self.blooming_coeff > 0.0
            && self.cached_energy_j > bloom_min_j
            && self.active_partials >= 4
            && active_chunks >= 1;
        let do_tension = sub_step
            && self.tension_pitch_coeff > 0.0
            && self.cached_energy_j > tension_min_j
            && active_chunks >= 1;
        if do_bloom || do_tension {
            let dt_nl = 4.0 * (HAMMER_SUBSTEPS as f64 * action.step_seconds);
            let mut e_low = 0.0_f64;
            if let (Some(c0), Some(cold0)) = (self.free_chunks.first(), self.free_cold.first()) {
                for l in 0..FREE_LANES {
                    for i in 0..N {
                        let q = c0.q[i][l];
                        let v = c0.v[i][l];
                        e_low += 0.5 * (cold0.mass[i][l] * v * v + cold0.stiffness[i][l] * q * q);
                    }
                }
            }
            if do_tension && e_low > tension_min_j {
                const SQRT_ORDER: [f64; 8] = [
                    1.0,
                    core::f64::consts::SQRT_2,
                    1.732_050_807_568_877_2,
                    2.0,
                    2.236_067_977_499_79,
                    2.449_489_742_783_178,
                    2.645_751_311_064_590_7,
                    2.828_427_124_746_190_3,
                ];
                let t_drive = ((e_low / e_ref - 0.020).max(0.0) * 12.0).min(3.5);
                let max_t_chunks = active_chunks.min(2);
                for (ci, (chunk, cold)) in self
                    .free_chunks
                    .iter_mut()
                    .zip(self.free_cold.iter())
                    .take(max_t_chunks)
                    .enumerate()
                {
                    for l in 0..FREE_LANES {
                        let sq_ord = SQRT_ORDER
                            .get(ci * FREE_LANES + l)
                            .copied()
                            .unwrap_or(2.828_427_124_746_190_3);
                        // Sample-rate-invariant small ff pitch glide (<= +0.38% ~ +6.6 cents, Steinway D physical range).
                        let df_frac =
                            (sq_ord * self.tension_pitch_coeff * 0.0042 * t_drive).min(0.0038);
                        let g_t_base = 0.5 * df_frac * dt_nl;
                        if g_t_base <= 1.0e-9 {
                            continue;
                        }
                        for i in 0..N {
                            let w = cold.omega[i][l];
                            let iw = cold.inv_omega[i][l];
                            if w <= 0.0 || iw <= 0.0 {
                                continue;
                            }
                            let g_t = (g_t_base * w).min(0.004);
                            let g2 = g_t * g_t;
                            let inv_d = 1.0 / (1.0 + g2);
                            let ct = (1.0 - g2) * inv_d;
                            let st = (2.0 * g_t) * inv_d;
                            let q0 = chunk.q[i][l];
                            let v0 = chunk.v[i][l];
                            let nq = ct * q0 + st * iw * v0;
                            let nv = -st * w * q0 + ct * v0;
                            if BOARD {
                                bridge_vel +=
                                    chunk.bridge_shape[l] * chunk.bridge[i][l] * (nv - v0);
                            }
                            chunk.q[i][l] = nq;
                            chunk.v[i][l] = nv;
                        }
                    }
                }
            }
            if do_bloom {
                // Register-invariant dimensionless strike-energy drive leaves pp/mp untouched while blooming f/ff.
                let e_norm = e_low / e_ref;
                let bloom_drive = (e_norm - 0.030).max(0.0);
                let g = (self.blooming_coeff * 0.018 * bloom_drive * (48_000.0 * dt_nl))
                    .clamp(0.0, 0.0032);
                if g > 1.0e-5 {
                    if let (Some(c0), Some(cold0)) =
                        (self.free_chunks.first_mut(), self.free_cold.first())
                    {
                        rotate_blooming_same_chunk::<N, BOARD>(
                            c0,
                            cold0,
                            0,
                            1,
                            0.40 * g,
                            4.5,
                            &mut bridge_vel,
                        );
                        rotate_blooming_same_chunk::<N, BOARD>(
                            c0,
                            cold0,
                            1,
                            2,
                            g,
                            2.0,
                            &mut bridge_vel,
                        );
                        if self.active_partials > 3 {
                            rotate_blooming_same_chunk::<N, BOARD>(
                                c0,
                                cold0,
                                2,
                                3,
                                g,
                                2.0,
                                &mut bridge_vel,
                            );
                        }
                    }
                    let max_chunk = active_chunks.min(3);
                    let mut ci = 0;
                    while ci + 1 < max_chunk {
                        let next_base = (ci + 1) * FREE_LANES;
                        if self.active_partials > next_base {
                            if let (Some((left, right)), Some((cl, cr))) = (
                                self.free_chunks.split_at_mut_checked(ci + 1),
                                self.free_cold.split_at_checked(ci + 1),
                            ) {
                                if let (Some(a), Some(b), Some(ca), Some(cb)) =
                                    (left.last_mut(), right.first_mut(), cl.last(), cr.first())
                                {
                                    rotate_blooming_lanes::<N, BOARD>(
                                        a,
                                        ca,
                                        3,
                                        b,
                                        cb,
                                        0,
                                        g,
                                        2.0,
                                        &mut bridge_vel,
                                    );
                                }
                            }
                        }
                        if let (Some(c_next), Some(cold_next)) =
                            (self.free_chunks.get_mut(ci + 1), self.free_cold.get(ci + 1))
                        {
                            if self.active_partials > next_base + 1 {
                                rotate_blooming_same_chunk::<N, BOARD>(
                                    c_next,
                                    cold_next,
                                    0,
                                    1,
                                    g,
                                    2.0,
                                    &mut bridge_vel,
                                );
                            }
                            if self.active_partials > next_base + 2 {
                                rotate_blooming_same_chunk::<N, BOARD>(
                                    c_next,
                                    cold_next,
                                    1,
                                    2,
                                    g,
                                    2.0,
                                    &mut bridge_vel,
                                );
                            }
                            if self.active_partials > next_base + 3 {
                                rotate_blooming_same_chunk::<N, BOARD>(
                                    c_next,
                                    cold_next,
                                    2,
                                    3,
                                    g,
                                    2.0,
                                    &mut bridge_vel,
                                );
                            }
                        }
                        ci += 1;
                    }
                }
            }
        }
        // Anti-aliased cross-product transverse-to-longitudinal excitation (k = m +/- n, Bank 2010).
        if !self.longitudinal.is_empty() && active_chunks > 0 {
            if !self.long_pairs.is_empty() {
                for pair in self.long_pairs.iter() {
                    let mi = usize::from(pair.m_idx);
                    let ni = usize::from(pair.n_idx);
                    let km = usize::from(pair.k_mode);
                    let (Some(cm), Some(cn)) = (
                        self.free_chunks.get(mi / FREE_LANES),
                        self.free_chunks.get(ni / FREE_LANES),
                    ) else {
                        continue;
                    };
                    let ym = cm.q[0][mi % FREE_LANES] as f32;
                    let yn = cn.q[0][ni % FREE_LANES] as f32;
                    if let Some(slot) = long_drives.get_mut(km) {
                        *slot += pair.weight * ym * yn;
                    }
                }
            } else if let Some(c0) = self.free_chunks.first() {
                for l in 0..FREE_LANES {
                    let order = (l + 1) as f32;
                    let q = c0.q[0][l] as f32;
                    strain += order * order * q * q;
                }
                long_drives[0] = strain;
            }
        }

        let mut extra_energy = 0.0;
        let mut extra_pos = 0.0;
        if has_contact_tail {
            let end = self.contact_active_end.min(self.partials.len());
            let mut new_end = rad;
            if let Some(tail) = self.partials.get_mut(rad..end) {
                for (offset, p) in tail.iter_mut().enumerate() {
                    let (e, l, pos, _, silent) = p.model.free_frame_step_fused(ENERGY_FLUSH_J);
                    extra_energy += e;
                    total_loss += l;
                    extra_pos += pos;
                    if !silent {
                        new_end = rad + offset + 1;
                    }
                }
            }
            self.contact_active_end = new_end;
        }

        self.bridge_velocity = if BOARD { bridge_vel } else { 0.0 };
        action.diagnostics.dissipated_energy_joules += total_loss;
        if self.energy_scan_countdown <= 1 {
            self.scan_energy_and_flush(action, extra_energy, extra_pos);
        } else {
            self.energy_scan_countdown -= 1;
        }
        let long_out = self.step_longitudinal(&long_drives);
        (output, long_out)
    }

    fn step_longitudinal(&mut self, drives: &[f32; 5]) -> f64 {
        let mut out = 0.0_f32;
        for (k, mode) in self.longitudinal.iter_mut().enumerate() {
            let inp = drives.get(k).copied().unwrap_or(0.0);
            // High-pass longitudinal resonator removes static DC displacement offset.
            let diff = inp - mode.prev_in;
            mode.prev_in = inp;
            if diff == 0.0 && mode.y1 == 0.0 && mode.y2 == 0.0 {
                continue;
            }
            let y = flush_denormal_f32(mode.c1 * mode.y1 + mode.c2 * mode.y2 + diff * mode.gain);
            mode.y2 = mode.y1;
            mode.y1 = y;
            out += y;
        }
        f64::from(out)
    }

    fn current_string_energy_j(&self, action: &KeyAction) -> f64 {
        if self.in_hammer_contact {
            return action.diagnostics.string_energy_joules;
        }
        let rad = self.radiating_partials.min(self.partials.len());
        if self.dormant && self.contact_active_end <= rad {
            return 0.0;
        }
        let scan_chunks = self.active_partials.min(rad).div_ceil(FREE_LANES);
        let mut total_energy = 0.0;
        for (chunk, cold) in self
            .free_chunks
            .iter()
            .zip(self.free_cold.iter())
            .take(scan_chunks)
        {
            for l in 0..FREE_LANES {
                for i in 0..N {
                    let q = chunk.q[i][l];
                    let v = chunk.v[i][l];
                    total_energy += 0.5 * (cold.mass[i][l] * v * v + cold.stiffness[i][l] * q * q);
                }
            }
        }
        if self.contact_active_end > rad {
            if let Some(tail) = self
                .partials
                .get(rad..self.contact_active_end.min(self.partials.len()))
            {
                for p in tail {
                    total_energy += p.model.total_energy_j();
                }
            }
        }
        total_energy
    }

    fn frame<const BOARD: bool>(
        &mut self,
        action: &mut KeyAction,
        sounded: bool,
        width: f64,
        tuning_changed: bool,
    ) -> (f64, f64, f64) {
        if self.pending_bridge_loss_j != 0.0 {
            action.diagnostics.dissipated_energy_joules += self.pending_bridge_loss_j;
            self.pending_bridge_loss_j = 0.0;
        }
        let previous_lift = action.damper_lift;
        let lift_changed = action.move_damper();
        self.damper_open = !action.has_damper || action.damper_lift > 0.015;
        let need_contact_energy = match (&self.damper_contact, self.inverse_damper_clearance) {
            (Some(c), Some(inverse)) => c.needs_energy(action, previous_lift, inverse),
            _ => false,
        };
        let contact_energy = if need_contact_energy {
            self.current_string_energy_j(action)
        } else {
            0.0
        };
        let contact_changed = match (&mut self.damper_contact, self.inverse_damper_clearance) {
            (Some(contact), Some(inverse)) => {
                contact.advance(action, previous_lift, inverse, contact_energy)
            }
            _ => false,
        };
        if tuning_changed {
            action.diagnostics.tuning_work_joules += self.retune(width, action.damper_lift);
        } else if contact_changed
            || (lift_changed
                && self
                    .inverse_damper_clearance
                    .is_none_or(|inverse| previous_lift.min(action.damper_lift) * inverse < 1.0))
        {
            let new_scale = self.damping_scale_at_lift(action.damper_lift);
            if new_scale != self.damping_scale {
                self.damping_scale = new_scale;
                self.synced_free_chunks = 0;
                if self.in_hammer_contact {
                    for p in self.partials.iter_mut() {
                        p.model.set_damper_rate(p.damper_rate * new_scale);
                    }
                    self.partials_damping_dirty = false;
                } else {
                    self.partials_damping_dirty = true;
                    let rad = self.radiating_partials.min(self.partials.len());
                    if self.contact_active_end > rad {
                        let end = self.contact_active_end.min(self.partials.len());
                        if let Some(tail) = self.partials.get_mut(rad..end) {
                            for p in tail {
                                p.model.set_damper_rate(p.damper_rate * new_scale);
                            }
                        }
                    }
                }
            }
        }
        if !sounded {
            return (0.0, 0.0, 0.0);
        }
        if !action.hammer_active {
            if self.in_hammer_contact {
                self.sync_state_partials_to_free();
                self.in_hammer_contact = false;
                self.cached_energy_j = action.diagnostics.string_energy_joules;
                self.energy_scan_countdown = ENERGY_SCAN_INTERVAL;
            }
            let (sound, long_out) = self.free_frame::<BOARD>(action);
            return (sound, 0.0, long_out);
        }
        // Fast 1x free-flight bypass after separation when hammer cannot reach string this frame.
        if action.contacted && !action.diagnostics.in_contact {
            let string_pos = self.position();
            let frame_h = 4.0 * action.step_seconds;
            let tip_reach = action.hammer_position + frame_h * action.hammer_velocity.max(0.0);
            let hub_clear = action.shank_stiffness_n_per_m <= 0.0
                || action.hub_position + frame_h * action.hub_velocity.max(0.0)
                    < string_pos - 2.0e-5;
            if tip_reach < string_pos - 2.0e-5 && hub_clear {
                if self.in_hammer_contact {
                    self.sync_state_partials_to_free();
                    self.in_hammer_contact = false;
                    self.cached_energy_j = action.diagnostics.string_energy_joules;
                    self.energy_scan_countdown = ENERGY_SCAN_INTERVAL;
                }
                let (sound, long_out) = self.free_frame::<BOARD>(action);
                let e_str = self.cached_energy_j;
                for _ in 0..HAMMER_SUBSTEPS {
                    if !action.hammer_active {
                        break;
                    }
                    action.advance_free_flight(string_pos, e_str);
                }
                return (sound, 0.0, long_out);
            }
        }
        if !self.in_hammer_contact {
            self.sync_state_free_to_partials();
            self.in_hammer_contact = true;
        }
        let rad = self.radiating_partials.min(self.partials.len());
        self.dormant = false;
        self.active_partials = rad;
        self.contact_active_end = self.partials.len();
        const SMALL: usize = 32;
        let contact = if self.partials.len() <= SMALL {
            self.hammer_frame::<SMALL>(action)
        } else {
            self.hammer_frame::<COUPLED_MODE_CAPACITY>(action)
        };
        let mut output = 0.0;
        let mut long_drives = [0.0_f32; 5];
        self.bridge_velocity = 0.0;
        for (i, p) in self.partials.iter().enumerate() {
            let velocity = p.model.bridge_velocity_mps();
            output += p.radiation * velocity;
            if BOARD {
                self.bridge_velocity += p.bridge_shape * velocity;
            }
            if !self.longitudinal.is_empty() && self.long_pairs.is_empty() && i < 6 {
                let q = p.model.primary_position_m() as f32;
                let order = (i + 1) as f32;
                long_drives[0] += order * order * q * q;
            }
        }
        if !self.longitudinal.is_empty() && !self.long_pairs.is_empty() {
            for pair in self.long_pairs.iter() {
                if let (Some(pm), Some(pn), Some(slot)) = (
                    self.partials.get(usize::from(pair.m_idx)),
                    self.partials.get(usize::from(pair.n_idx)),
                    long_drives.get_mut(usize::from(pair.k_mode)),
                ) {
                    *slot += pair.weight
                        * pm.model.primary_position_m() as f32
                        * pn.model.primary_position_m() as f32;
                }
            }
        }
        if !action.hammer_active {
            self.sync_state_partials_to_free();
            self.in_hammer_contact = false;
            self.cached_energy_j = action.diagnostics.string_energy_joules;
            self.energy_scan_countdown = ENERGY_SCAN_INTERVAL;
        }
        let long_out = self.step_longitudinal(&long_drives);
        (output, contact, long_out)
    }

    fn hammer_frame<const CAPACITY: usize>(&mut self, action: &mut KeyAction) -> f64 {
        let h = action.step_seconds;
        let mut contact = 0.0;
        for _ in 0..HAMMER_SUBSTEPS {
            let mut before = 0.0;
            let mut free_position = 0.0;
            let mut compliance = action.hammer_compliance(h);
            let mut motions: [_; CAPACITY] = core::array::from_fn(|_| None);
            for (slot, p) in motions.iter_mut().zip(self.partials.iter_mut()) {
                let motion = p.model.free_motion();
                before += motion.contact_position_before_m;
                free_position += motion.contact_position_after_m;
                compliance += motion.contact_compliance_m_per_n;
                *slot = Some(motion);
            }
            let compression = action.hammer_position - before;
            let force = action.advance_hammer(compression, free_position, compliance);
            contact += force;
            let mut energy = 0.0;
            let mut position = 0.0;
            for motion in motions.into_iter().flatten() {
                let work = motion.advance(force);
                position += work.contact_position_m;
                energy += work.stored_joules;
                action.diagnostics.dissipated_energy_joules +=
                    work.string_loss_joules + work.bridge_loss_joules;
            }
            action.finish_contact(compression, position, energy, force);
        }
        contact / HAMMER_SUBSTEPS as f64
    }

    fn strike_position(&mut self, action: &mut KeyAction, shift: Option<f32>) -> f64 {
        if let Some(shift) = shift {
            if !self.in_hammer_contact {
                self.sync_state_free_to_partials();
            }
            if action.hammer_active {
                action.catch_hammer(self.position());
            }
            for partial in self.partials.iter_mut() {
                partial.model.set_grand_shift(f64::from(shift));
            }
            self.sync_free_params_from_partials();
        }
        self.position()
    }

    fn reset(&mut self, width: f64, has_damper: bool) {
        self.bridge_velocity = 0.0;
        self.active_partials = 0;
        self.contact_active_end = 0;
        self.dormant = true;
        self.in_hammer_contact = false;
        self.damper_open = !has_damper;
        self.energy_scan_countdown = 0;
        self.pending_bridge_loss_j = 0.0;
        self.cached_energy_j = 0.0;
        self.prev_strain = 0.0;
        for chunk in self.free_chunks.iter_mut() {
            chunk.q = [[0.0; FREE_LANES]; N];
            chunk.v = [[0.0; FREE_LANES]; N];
        }
        for mode in self.longitudinal.iter_mut() {
            mode.y1 = 0.0;
            mode.y2 = 0.0;
            mode.prev_in = 0.0;
        }
        if let Some(contact) = &mut self.damper_contact {
            contact.clear();
        }
        for p in self.partials.iter_mut() {
            p.model.reset();
        }
        self.retune(width, 0.0);
    }
}

pub struct UnisonKey {
    pub action: KeyAction,
    pub group: Courses,
    pub gain: f64,
    pub sounded: bool,
    pub width: f64,
    pub target_width: f64,
    pub default_width: f64,
    pub shift_position: f32,
    pub applied_shift: f32,
}

impl UnisonKey {
    pub fn counts(&self) -> (usize, usize, usize) {
        match &self.group {
            Courses::Single(g) => g.counts(),
            Courses::Double(g) => g.counts(),
            Courses::Triple(g) => g.counts(),
        }
    }
    pub fn sync_diagnostics(&mut self) {
        match &mut self.group {
            Courses::Single(g) => g.sync_diagnostics(&mut self.action),
            Courses::Double(g) => g.sync_diagnostics(&mut self.action),
            Courses::Triple(g) => g.sync_diagnostics(&mut self.action),
        }
    }
    pub fn reset(&mut self) {
        let has_damper = self.action.has_damper;
        self.action.reset();
        self.shift_position = 0.0;
        self.sounded = false;
        self.width = self.default_width;
        self.target_width = self.default_width;
        match &mut self.group {
            Courses::Single(group) => group.reset(self.width, has_damper),
            Courses::Double(group) => group.reset(self.width, has_damper),
            Courses::Triple(group) => group.reset(self.width, has_damper),
        }
    }
    fn event(&mut self, event: PianoEvent) {
        let position = if matches!(event.kind, PianoEventKind::NoteOn { .. }) {
            self.sync_diagnostics();
            let shift = (self.shift_position != self.applied_shift).then_some(self.shift_position);
            self.applied_shift = self.shift_position;
            match &mut self.group {
                Courses::Single(group) => group.position(),
                Courses::Double(group) => group.strike_position(&mut self.action, shift),
                Courses::Triple(group) => group.strike_position(&mut self.action, shift),
            }
        } else {
            0.0
        };
        self.action.apply_event(event, position);
        if self.action.hammer_active {
            self.sounded = true;
            match &mut self.group {
                Courses::Single(group) => {
                    if !group.in_hammer_contact {
                        group.sync_state_free_to_partials();
                        group.in_hammer_contact = true;
                    }
                    group.dormant = false;
                    group.active_partials = group.radiating_partials.min(group.partials.len());
                    group.contact_active_end = group.partials.len();
                }
                Courses::Double(group) => {
                    if !group.in_hammer_contact {
                        group.sync_state_free_to_partials();
                        group.in_hammer_contact = true;
                    }
                    group.dormant = false;
                    group.active_partials = group.radiating_partials.min(group.partials.len());
                    group.contact_active_end = group.partials.len();
                }
                Courses::Triple(group) => {
                    if !group.in_hammer_contact {
                        group.sync_state_free_to_partials();
                        group.in_hammer_contact = true;
                    }
                    group.dormant = false;
                    group.active_partials = group.radiating_partials.min(group.partials.len());
                    group.contact_active_end = group.partials.len();
                }
            }
        }
    }
    fn frame<const BOARD: bool>(&mut self) -> (f64, f64, f64) {
        let changing = self.width != self.target_width;
        if changing {
            let increment = 50.0 * self.action.step_seconds * HAMMER_SUBSTEPS as f64;
            self.width = if self.width < self.target_width {
                (self.width + increment).min(self.target_width)
            } else {
                (self.width - increment).max(self.target_width)
            };
        }
        let (value, contact, long_out) = match &mut self.group {
            Courses::Single(group) => {
                group.frame::<BOARD>(&mut self.action, self.sounded, self.width, changing)
            }
            Courses::Double(group) => {
                group.frame::<BOARD>(&mut self.action, self.sounded, self.width, changing)
            }
            Courses::Triple(group) => {
                group.frame::<BOARD>(&mut self.action, self.sounded, self.width, changing)
            }
        };
        (self.gain * value, contact, self.gain * long_out)
    }
    fn zone_and_ray_mapping(&self) -> (usize, f32, usize, f32) {
        match &self.group {
            Courses::Single(g) => (g.bridge_zone, g.zone_blend, g.spatial_ray, g.spatial_blend),
            Courses::Double(g) => (g.bridge_zone, g.zone_blend, g.spatial_ray, g.spatial_blend),
            Courses::Triple(g) => (g.bridge_zone, g.zone_blend, g.spatial_ray, g.spatial_blend),
        }
    }
    #[inline]
    fn is_port_active(&self, spring: Option<&BridgeSpring>) -> bool {
        let spring_charged = spring.is_some_and(|s| s.energy_j() > 0.0);
        if spring_charged || self.action.hammer_active {
            return true;
        }
        match &self.group {
            Courses::Single(g) => {
                !g.dormant || g.damper_open || g.contact_active_end > g.radiating_partials
            }
            Courses::Double(g) => {
                !g.dormant || g.damper_open || g.contact_active_end > g.radiating_partials
            }
            Courses::Triple(g) => {
                !g.dormant || g.damper_open || g.contact_active_end > g.radiating_partials
            }
        }
    }
}

pub struct UnisonKeyboard<'a> {
    pub keys: &'a mut [UnisonKey],
}
impl UnisonKeyboard<'_> {
    pub fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
    ) -> Result<BlockReport, RenderError> {
        let report = process_block(self, start, events, output)?;
        for key in self.keys.iter_mut() {
            key.sync_diagnostics();
        }
        Ok(report)
    }
    fn index(&self, note: u8) -> Option<usize> {
        Some(usize::from(
            note.checked_sub(self.keys.first()?.action.note)?,
        ))
    }
}
impl RenderInstrument for UnisonKeyboard<'_> {
    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        if let PianoEventKind::UnaCorda { position } = event.kind {
            return if (0.0..=1.0).contains(&position) {
                Ok(())
            } else {
                Err(RenderError::InvalidPedalPosition)
            };
        }
        if let PianoEventKind::UnisonWidth { width } = event.kind {
            return if (0.0..=2.0).contains(&width) {
                Ok(())
            } else {
                Err(RenderError::UnsupportedControl)
            };
        }
        let key = match event.kind {
            PianoEventKind::SilentKeyDown { note }
            | PianoEventKind::NoteOn { note, .. }
            | PianoEventKind::NoteOff { note, .. } => self
                .index(note)
                .and_then(|i| self.keys.get(i))
                .ok_or(RenderError::UnsupportedNote(note))?,
            _ => self.keys.first().ok_or(RenderError::UnsupportedNote(0))?,
        };
        key.action.validate_event(event)
    }
    fn apply_event(&mut self, event: PianoEvent) {
        match event.kind {
            PianoEventKind::SilentKeyDown { note }
            | PianoEventKind::NoteOn { note, .. }
            | PianoEventKind::NoteOff { note, .. } => {
                if let Some(key) = self.index(note).and_then(|i| self.keys.get_mut(i)) {
                    key.event(event);
                }
            }
            PianoEventKind::UnisonWidth { width } => {
                for key in self.keys.iter_mut() {
                    key.target_width = f64::from(width);
                }
            }
            PianoEventKind::UnaCorda { position } => {
                for key in self.keys.iter_mut() {
                    key.shift_position = position;
                }
            }
            PianoEventKind::BoardCoupling { .. } => {}
            PianoEventKind::Reset => self.reset(),
            PianoEventKind::Sustain { .. } | PianoEventKind::Sostenuto { .. } => {
                for key in self.keys.iter_mut() {
                    key.event(event);
                }
            }
        }
    }
    fn render_frame(&mut self) -> f64 {
        self.keys.iter_mut().map(|key| key.frame::<false>().0).sum()
    }
    fn key_down(&self) -> bool {
        self.keys.iter().any(|key| key.action.key_down)
    }
    fn reset(&mut self) {
        for key in self.keys.iter_mut() {
            key.reset();
        }
    }
}

pub struct CouplingControl {
    pub amount: f64,
    pub target: f64,
    pub increment: f64,
}

/// Read-only projection of hammer reaction onto a damped radiating mode.
pub struct HammerRadiator<const P: usize> {
    pub projections: [f64; P],
    pub pickups: [f64; 2],
    pub pole: [f64; 2],
    pub loss_over_omega: f64,
    pub phase: [f64; 2],
    pub previous_velocity: f64,
    pub force: f64,
}

impl<const P: usize> HammerRadiator<P> {
    pub(super) fn pressure_step(&mut self) -> f64 {
        let [c, s] = self.pole;
        let a = self.phase[0] + self.force;
        let b = self.phase[1];
        self.force = 0.0;
        self.phase = [c * a - s * b, s * a + c * b];
        let velocity = self.phase[0] - self.loss_over_omega * self.phase[1];
        let pressure = velocity - self.previous_velocity;
        self.previous_velocity = velocity;
        pressure
    }
}

pub struct BoardKeyboard<'a, const P: usize = 13> {
    pub capture: Option<&'a mut DryCapture>,
    pub hammer_radiation: &'a mut [HammerRadiator<P>],
    pub strings: UnisonKeyboard<'a>,
    pub board: BoardState<P, &'a mut [Mode<P>]>,
    pub springs: Option<&'a mut [BridgeSpring; P]>,
    pub convolver: Option<&'a mut SoundboardConvolver>,
    pub duplex: Option<&'a mut DuplexBank>,
    pub tail_fdn: Option<&'a mut SoundboardTailFdn>,
    pub spatializer: Option<&'a mut CabinetSpatializer>,
    pub harp: Option<&'a mut SympatheticHarpBank>,
    pub impact: Option<&'a mut ImpactTransientBank>,
    pub midpoint_pickup: bool,
    pub gain: f64,
    pub dissipated: &'a mut f64,
    pub coupling: &'a mut CouplingControl,
}

impl<const P: usize> BoardKeyboard<'_, P> {
    fn finalize_diagnostics(&mut self) {
        for key in self.strings.keys.iter_mut() {
            key.sync_diagnostics();
        }
    }

    fn stereo_frame(&mut self) -> [f64; 2] {
        let control = &mut self.coupling;
        if control.amount < control.target {
            control.amount = (control.amount + control.increment).min(control.target);
        } else if control.amount > control.target {
            control.amount = (control.amount - control.increment).max(control.target);
        }
        let coupling_amount = control.amount;
        let pedal_lift = self
            .strings
            .keys
            .first()
            .map_or(0.0, |key| key.action.pedal_lift as f32);
        let mut dry = 0.0;
        let mut zones_f32 = [0.0_f32; BRIDGE_ZONES];
        let mut zones_f64 = [0.0_f64; BRIDGE_ZONES];
        let mut rays_f32 = [0.0_f32; SPATIAL_RAYS];
        let has_zones = self.convolver.is_some()
            || self.duplex.is_some()
            || self.tail_fdn.is_some()
            || self.harp.is_some();
        let has_rays = self.spatializer.is_some();
        let board_silent = self.board.is_silent();
        for (port, key) in self.strings.keys.iter_mut().enumerate() {
            let spring = self
                .springs
                .as_mut()
                .and_then(|springs| springs.get_mut(port));
            let should_couple = key.is_port_active(spring.as_deref())
                && !(board_silent
                    && !key.sounded
                    && spring.as_deref().is_none_or(|s| s.energy_j() == 0.0));
            if should_couple {
                let exchange = match &mut key.group {
                    Courses::Single(g) => self.board.couple_joint(port, g, coupling_amount, spring),
                    Courses::Double(g) => self.board.couple_joint(port, g, coupling_amount, spring),
                    Courses::Triple(g) => self.board.couple_joint(port, g, coupling_amount, spring),
                };
                if let Some(work) = exchange {
                    if work.impulse_ns != 0.0 {
                        let woke = match &key.group {
                            Courses::Single(g) => !g.dormant,
                            Courses::Double(g) => !g.dormant,
                            Courses::Triple(g) => !g.dormant,
                        };
                        key.sounded |= woke;
                    }
                    key.action.diagnostics.bridge_work_joules += work.string_work_j;
                    *self.dissipated += work.loss_j;
                }
            }
            let (sound, force, long_out) = key.frame::<true>();
            if let Some(harp) = &mut self.harp {
                let lift = if !key.action.has_damper {
                    1.0
                } else {
                    key.action.damper_lift as f32
                };
                harp.set_key_lift(port, lift);
            }
            if let Some(impact) = &mut self.impact {
                if force != 0.0 || impact.prev_force.get(port).copied().unwrap_or(0.0) != 0.0 {
                    impact.excite_key(port, force);
                }
            }
            let total_key = sound + long_out;
            dry += total_key;
            if (has_zones || has_rays) && total_key != 0.0 {
                let (z, z_blend, ray, r_blend) = key.zone_and_ray_mapping();
                if has_zones {
                    let next_z = if z + 1 < BRIDGE_ZONES { z + 1 } else { z };
                    let w0 = f64::from(1.0 - z_blend);
                    let w1 = f64::from(z_blend);
                    if let Some(slot) = zones_f64.get_mut(z) {
                        *slot += total_key * w0;
                    }
                    if let Some(slot) = zones_f64.get_mut(next_z) {
                        *slot += total_key * w1;
                    }
                    if let Some(slot) = zones_f32.get_mut(z) {
                        *slot += (total_key * w0) as f32;
                    }
                    if let Some(slot) = zones_f32.get_mut(next_z) {
                        *slot += (total_key * w1) as f32;
                    }
                }
                if has_rays {
                    let next_r = if ray + 1 < SPATIAL_RAYS { ray + 1 } else { ray };
                    let rw0 = 1.0 - r_blend;
                    let tk_f32 = total_key as f32;
                    if let Some(slot) = rays_f32.get_mut(ray) {
                        *slot += tk_f32 * rw0;
                    }
                    if let Some(slot) = rays_f32.get_mut(next_r) {
                        *slot += tk_f32 * r_blend;
                    }
                }
            }
            if force != 0.0 {
                for mode in self.hammer_radiation.iter_mut() {
                    if let Some(weight) = mode.projections.get(port) {
                        mode.force += weight * force;
                    }
                }
            }
        }
        if let Some(capture) = &mut self.capture {
            *self.dissipated += self.board.step();
            let delayed_zones = self.convolver.as_mut().map(|conv| {
                let out = conv.prev_capture_zones;
                for (dst, &src) in conv.prev_capture_zones.iter_mut().zip(zones_f64.iter()) {
                    *dst = src * coupling_amount;
                }
                out
            });
            return capture.microphone_output_with_zones(
                self.board.mode_velocities_mps(),
                delayed_zones.as_ref(),
            );
        }
        let (loss, pickup) = if board_silent && self.board.is_silent() {
            (0.0, [0.0, 0.0])
        } else if self.midpoint_pickup {
            self.board.step_with_midpoint_pickup()
        } else {
            (self.board.step(), self.board.stereo_velocity_mps())
        };
        *self.dissipated += loss;
        let c_f32 = coupling_amount as f32;
        let mut stereo = if let Some(spatializer) = &mut self.spatializer {
            let direct = spatializer.step(&rays_f32, c_f32);
            [
                f64::from(direct[0]) + self.gain * pickup[0],
                f64::from(direct[1]) + self.gain * pickup[1],
            ]
        } else {
            pickup.map(|v| dry + self.gain * v)
        };
        if let Some(convolver) = &mut self.convolver {
            let conv = convolver.step(&zones_f32, c_f32);
            stereo[0] += f64::from(conv[0]);
            stereo[1] += f64::from(conv[1]);
        }
        if let Some(duplex) = &mut self.duplex {
            let dup = duplex.step(&zones_f32, pedal_lift, c_f32);
            stereo[0] += f64::from(dup[0]);
            stereo[1] += f64::from(dup[1]);
        }
        if let Some(tail_fdn) = &mut self.tail_fdn {
            let radiated = [stereo[0] as f32, stereo[1] as f32];
            let tail = tail_fdn.step(&zones_f32, radiated, c_f32);
            stereo[0] += f64::from(tail[0]);
            stereo[1] += f64::from(tail[1]);
        }
        if let Some(harp) = &mut self.harp {
            let symp = harp.step(&zones_f32, c_f32);
            stereo[0] += f64::from(symp[0]);
            stereo[1] += f64::from(symp[1]);
        }
        if let Some(impact) = &mut self.impact {
            let imp = impact.step();
            stereo[0] += f64::from(imp[0]);
            stereo[1] += f64::from(imp[1]);
        }
        for mode in self.hammer_radiation.iter_mut() {
            let pressure = mode.pressure_step();
            for (out, weight) in stereo.iter_mut().zip(mode.pickups) {
                *out += pressure * weight;
            }
        }
        stereo
    }

    pub fn process_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        output: &mut [f32],
    ) -> Result<BlockReport, RenderError> {
        let report = process_block(self, start, events, output)?;
        self.finalize_diagnostics();
        Ok(report)
    }

    pub fn process_stereo_block(
        &mut self,
        start: u64,
        events: &[PianoEvent],
        left: &mut [f32],
        right: &mut [f32],
    ) -> Result<BlockReport, RenderError> {
        if left.len() != right.len() {
            return Err(RenderError::ChannelLengthMismatch);
        }
        let mut right = right.iter_mut();
        let report =
            crate::realtime::process_frames(self, start, events, left, |instrument, l| {
                let [lv, rv] = instrument.stereo_frame();
                *l = lv as f32;
                if let Some(r) = right.next() {
                    *r = rv as f32;
                    return l.is_finite() && r.is_finite();
                }
                false
            })?;
        self.finalize_diagnostics();
        Ok(report)
    }
}

impl<const P: usize> RenderInstrument for BoardKeyboard<'_, P> {
    fn validate_event(&self, event: PianoEvent) -> Result<(), RenderError> {
        if let PianoEventKind::BoardCoupling { amount } = event.kind {
            return if (0.0..=1.0).contains(&amount) {
                Ok(())
            } else {
                Err(RenderError::UnsupportedControl)
            };
        }
        self.strings.validate_event(event)
    }
    fn apply_event(&mut self, event: PianoEvent) {
        if let PianoEventKind::BoardCoupling { amount } = event.kind {
            self.coupling.target = f64::from(amount);
        } else if matches!(event.kind, PianoEventKind::Reset) {
            self.reset();
        } else {
            self.strings.apply_event(event);
        }
    }
    fn render_frame(&mut self) -> f64 {
        let [l, r] = self.stereo_frame();
        0.5 * (l + r)
    }
    fn key_down(&self) -> bool {
        self.strings.key_down()
    }
    fn reset(&mut self) {
        self.strings.reset();
        self.board.reset();
        for mode in self.hammer_radiation.iter_mut() {
            mode.force = 0.0;
            mode.phase = [0.0; 2];
            mode.previous_velocity = 0.0;
        }
        if let Some(capture) = &mut self.capture {
            capture.reset();
        }
        if let Some(springs) = &mut self.springs {
            for spring in springs.iter_mut() {
                spring.reset();
            }
        }
        if let Some(convolver) = &mut self.convolver {
            convolver.reset();
        }
        if let Some(duplex) = &mut self.duplex {
            duplex.reset();
        }
        if let Some(tail_fdn) = &mut self.tail_fdn {
            tail_fdn.reset();
        }
        if let Some(spatializer) = &mut self.spatializer {
            spatializer.reset();
        }
        if let Some(harp) = &mut self.harp {
            harp.reset();
        }
        if let Some(impact) = &mut self.impact {
            impact.reset();
        }
        self.coupling.amount = 1.0;
        self.coupling.target = 1.0;
        *self.dissipated = 0.0;
    }
}
