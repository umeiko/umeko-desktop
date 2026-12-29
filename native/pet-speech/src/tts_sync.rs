use super::*;

pub(crate) struct PreparedOutput {
    audio: Vec<u8>,
    envelope: Vec<f32>,
}

#[repr(C)]
pub struct PreparedAudioView {
    handle: *mut c_void,
    audio: *const u8,
    audio_len: usize,
    envelope: *const f32,
    envelope_len: usize,
    duration_ms: u32,
}

pub(crate) fn trim_silence(samples: &[f32], rate: usize) -> Vec<f32> {
    if samples.is_empty() || rate == 0 {
        return samples.to_vec();
    }
    let hop = (rate / 100).max(1); // 10ms analysis hops
    if samples.len() < hop * 6 {
        return samples.to_vec();
    }
    let mut rms_list = Vec::with_capacity(samples.len().div_ceil(hop));
    let mut peak = 0.0_f32;
    for chunk in samples.chunks(hop) {
        let sum_sq: f64 = chunk.iter().map(|&v| (v as f64) * (v as f64)).sum();
        let rms = (sum_sq / chunk.len() as f64).sqrt() as f32;
        if rms > peak {
            peak = rms;
        }
        rms_list.push(rms);
    }
    if peak < 1e-3 {
        return samples.to_vec();
    }
    let lead_thresh = (peak * 0.06).max(0.015);
    let trail_thresh = (peak * 0.04).max(0.010);
    let Some(first_voiced) = rms_list.iter().position(|&v| v >= lead_thresh) else {
        return samples.to_vec();
    };
    let last_voiced = rms_list
        .iter()
        .rposition(|&v| v >= trail_thresh)
        .unwrap_or(first_voiced);

    // Keep 20ms lead-in and 120ms natural decay tail.
    let start = first_voiced.saturating_sub(2) * hop;
    let end = ((last_voiced + 13) * hop).min(samples.len());
    if end <= start + hop * 3 || (start == 0 && end == samples.len()) {
        return samples.to_vec();
    }
    let mut trimmed = samples[start..end].to_vec();
    // Apply a 5ms soft linear fade-in when leading silence was trimmed so zero click.
    if start > 0 {
        let fade = ((rate / 200).max(1)).min(trimmed.len());
        for (i, sample) in trimmed.iter_mut().take(fade).enumerate() {
            *sample *= i as f32 / fade as f32;
        }
    }
    trimmed
}

pub(crate) fn build_envelope(samples: &[f32], rate: usize, hop_ms: usize) -> Vec<f32> {
    if samples.is_empty() || rate == 0 || hop_ms == 0 {
        return Vec::new();
    }
    let hop = ((rate as u64 * hop_ms as u64 + 500) / 1000).max(1) as usize;
    let mut raw = Vec::with_capacity(samples.len().div_ceil(hop));
    let mut peak = 0.0_f32;
    for chunk in samples.chunks(hop) {
        let sum_sq: f64 = chunk.iter().map(|&v| (v as f64) * (v as f64)).sum();
        let rms = (sum_sq / chunk.len() as f64).sqrt() as f32;
        if rms > peak {
            peak = rms;
        }
        raw.push(rms);
    }
    if peak < 1e-4 {
        return vec![0.0; raw.len()];
    }
    let inv = 1.0 / peak;
    raw.into_iter()
        .map(|v| (v * inv).powf(0.65).min(1.0))
        .collect()
}

pub(crate) fn align_timeline(
    weights: &[f32],
    duration_ms: u32,
    envelope: &[f32],
    hop_ms: u32,
) -> Vec<u32> {
    let n = weights.len();
    if n == 0 || duration_ms == 0 {
        return Vec::new();
    }
    let hop = hop_ms.max(1);
    let total_w: f64 = {
        let s: f64 = weights
            .iter()
            .map(|&w| if w.is_finite() && w > 0.0 { w as f64 } else { 0.0 })
            .sum();
        if s > 0.0 {
            s
        } else {
            n as f64
        }
    };

    let mut start_idx = 0usize;
    let mut end_idx = envelope.len().saturating_sub(1);
    if !envelope.is_empty() {
        let first = envelope.iter().position(|&v| v >= 0.08).unwrap_or(0);
        let last = envelope
            .iter()
            .rposition(|&v| v >= 0.06)
            .unwrap_or(envelope.len() - 1);
        start_idx = first.min(envelope.len() / 3);
        end_idx = last.max(start_idx);
    }

    let mut speech_start_ms = (start_idx as u32).saturating_mul(hop);
    let mut speech_end_ms = if !envelope.is_empty() {
        ((end_idx as u32).saturating_add(1).saturating_mul(hop)).min(duration_ms)
    } else {
        duration_ms
    };
    if speech_end_ms <= speech_start_ms.saturating_add(40) {
        speech_start_ms = 0;
        speech_end_ms = duration_ms;
    }

    let mut timeline = Vec::with_capacity(n);
    if !envelope.is_empty() && end_idx > start_idx {
        let mut cum = Vec::with_capacity(end_idx - start_idx + 2);
        cum.push(0.0_f64);
        for &amp in &envelope[start_idx..=end_idx] {
            let energy = if amp >= 0.07 { 1.0 } else { 0.06 };
            cum.push(cum.last().copied().unwrap_or(0.0) + energy);
        }
        let total_e = cum.last().copied().unwrap_or(1.0).max(1e-6);
        let mut acc = 0.0_f64;
        for &w in weights {
            let clean_w = if w.is_finite() && w > 0.0 { w as f64 } else { 0.0 };
            let target_e = (acc / total_w) * total_e;
            acc += clean_w;
            let pos = cum.partition_point(|&v| v < target_e);
            let ms = if pos == 0 {
                speech_start_ms
            } else if pos >= cum.len() - 1 {
                speech_end_ms
            } else {
                let e0 = cum[pos - 1];
                let e1 = cum[pos];
                let frac = (target_e - e0) / (e1 - e0).max(1e-6);
                let raw = speech_start_ms as f64 + ((pos - 1) as f64 + frac) * hop as f64;
                raw.round().clamp(0.0, speech_end_ms as f64) as u32
            };
            let prev = timeline.last().copied().unwrap_or(0);
            timeline.push(ms.max(prev).min(speech_end_ms));
        }
        return timeline;
    }

    let span = speech_end_ms.saturating_sub(speech_start_ms).max(1) as f64;
    let mut acc = 0.0_f64;
    for &w in weights {
        let clean_w = if w.is_finite() && w > 0.0 { w as f64 } else { 0.0 };
        let ms = (speech_start_ms as f64 + (acc / total_w) * span)
            .round()
            .clamp(0.0, duration_ms as f64) as u32;
        acc += clean_w;
        let prev = timeline.last().copied().unwrap_or(0);
        timeline.push(ms.max(prev).min(duration_ms));
    }
    timeline
}

/// Decode WAV/Opus, resample, trim leading/trailing dead silence, and compute 30Hz RMS envelope in one native pass.
///
/// # Safety
/// `input` must be readable for `len` bytes and `view` must be writable.
/// Free the returned handle with `umeko_pet_speech_free_prepared`.
#[no_mangle]
pub unsafe extern "C" fn umeko_pet_speech_prepare_tts(
    input: *const u8,
    len: usize,
    rate: u32,
    channels: u32,
    encoding: u32,
    hop_ms: u32,
    view: *mut PreparedAudioView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if input.is_null()
            || view.is_null()
            || len == 0
            || len > 128 * 1024 * 1024
            || !(8000..=192000).contains(&rate)
            || !(1..=8).contains(&channels)
            || !(5..=250).contains(&hop_ms)
        {
            return false;
        }
        let encoding = match encoding {
            0 => Encoding::I16,
            1 => Encoding::I32,
            2 => Encoding::F32,
            3 => Encoding::U8,
            _ => return false,
        };
        let bytes = slice::from_raw_parts(input, len);
        let Some(samples) = decode::decode(bytes, rate as usize) else {
            return false;
        };
        let trimmed = trim_silence(&samples, rate as usize);
        if trimmed.is_empty() {
            return false;
        }
        let duration_ms = ((trimmed.len() as u64 * 1000 + (rate as u64 / 2)) / rate as u64)
            .max(1)
            .min(u32::MAX as u64) as u32;
        let envelope = build_envelope(&trimmed, rate as usize, hop_ms as usize);
        let audio = pcm(&trimmed, encoding, channels as usize);
        let output = Box::new(PreparedOutput { audio, envelope });
        view.write(PreparedAudioView {
            audio: output.audio.as_ptr(),
            audio_len: output.audio.len(),
            envelope: output.envelope.as_ptr(),
            envelope_len: output.envelope.len(),
            duration_ms,
            handle: Box::into_raw(output).cast(),
        });
        true
    }))
    .unwrap_or(false)
}

/// # Safety
/// A non-null handle must come from `umeko_pet_speech_prepare_tts` and be freed only once.
#[no_mangle]
pub unsafe extern "C" fn umeko_pet_speech_free_prepared(handle: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !handle.is_null() {
            drop(Box::from_raw(handle.cast::<PreparedOutput>()));
        }
    }));
}

/// Compute pause-aware character reveal timestamps locked to the audio amplitude envelope.
///
/// # Safety
/// `weights` and `out_ms` must each be valid for `weight_count` elements.
/// If `envelope_len > 0`, `envelope` must be readable for `envelope_len` elements.
#[no_mangle]
pub unsafe extern "C" fn umeko_pet_speech_align_timeline(
    weights: *const f32,
    weight_count: usize,
    duration_ms: u32,
    envelope: *const f32,
    envelope_len: usize,
    hop_ms: u32,
    out_ms: *mut u32,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if weights.is_null()
            || out_ms.is_null()
            || weight_count == 0
            || weight_count > 4096
            || duration_ms == 0
            || !(5..=250).contains(&hop_ms)
            || (envelope_len > 0 && envelope.is_null())
            || envelope_len > 100_000
        {
            return false;
        }
        let weight_slice = slice::from_raw_parts(weights, weight_count);
        let env_slice = if envelope_len > 0 {
            slice::from_raw_parts(envelope, envelope_len)
        } else {
            &[]
        };
        let aligned = align_timeline(weight_slice, duration_ms, env_slice, hop_ms);
        if aligned.len() != weight_count {
            return false;
        }
        slice::from_raw_parts_mut(out_ms, weight_count).copy_from_slice(&aligned);
        true
    }))
    .unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    fn make_wav(samples: &[f32], rate: u32) -> Vec<u8> {
        let mut buf = Cursor::new(Vec::new());
        let spec = hound::WavSpec {
            channels: 1,
            sample_rate: rate,
            bits_per_sample: 16,
            sample_format: hound::SampleFormat::Int,
        };
        let mut writer = hound::WavWriter::new(&mut buf, spec).unwrap();
        for &s in samples {
            writer.write_sample((s.clamp(-1.0, 1.0) * 32767.0) as i16).unwrap();
        }
        writer.finalize().unwrap();
        buf.into_inner()
    }

    fn tone(rate: usize, ms: usize, amp: f32) -> Vec<f32> {
        let n = rate * ms / 1000;
        (0..n)
            .map(|i| amp * (TAU as f32 * 440.0 * i as f32 / rate as f32).sin())
            .collect()
    }

    #[test]
    fn trims_dead_silence_and_aligns_across_mid_pause() {
        let rate = 24000usize;
        let mut raw = vec![0.0_f32; rate * 400 / 1000];
        raw.extend(tone(rate, 400, 0.45));
        raw.extend(vec![0.0_f32; rate * 350 / 1000]);
        raw.extend(tone(rate, 400, 0.45));
        raw.extend(vec![0.0_f32; rate * 450 / 1000]);

        let wav = make_wav(&raw, rate as u32);
        let mut view = PreparedAudioView {
            handle: std::ptr::null_mut(),
            audio: std::ptr::null(),
            audio_len: 0,
            envelope: std::ptr::null(),
            envelope_len: 0,
            duration_ms: 0,
        };
        let ok = unsafe {
            umeko_pet_speech_prepare_tts(wav.as_ptr(), wav.len(), rate as u32, 1, 0, 33, &mut view)
        };
        assert!(ok);
        assert!(view.duration_ms > 1050 && view.duration_ms < 1500, "duration={}", view.duration_ms);
        assert!(!view.handle.is_null() && view.audio_len > 0 && view.envelope_len > 20);

        let env = unsafe { slice::from_raw_parts(view.envelope, view.envelope_len) };
        let weights = [1.0_f32, 1.0, 1.0, 0.55, 1.0, 1.0, 1.0, 0.35];
        let mut out = vec![0u32; weights.len()];
        let aligned_ok = unsafe {
            umeko_pet_speech_align_timeline(
                weights.as_ptr(),
                weights.len(),
                view.duration_ms,
                env.as_ptr(),
                env.len(),
                33,
                out.as_mut_ptr(),
            )
        };
        assert!(aligned_ok);
        assert!(out.windows(2).all(|w| w[0] <= w[1]));
        assert!(out[0] <= 100);
        assert!(out[out.len() - 1] <= view.duration_ms);
        // Pause gap between clause 1 and clause 2 stretches naturally.
        let pause_gap = out[4] - out[3];
        let avg_intra = (out[2] - out[0]) / 2;
        assert!(pause_gap > avg_intra, "timeline={out:?}");

        unsafe { umeko_pet_speech_free_prepared(view.handle) };
    }

    #[test]
    fn rejects_invalid_ffi_arguments_safely() {
        let mut view = PreparedAudioView {
            handle: std::ptr::null_mut(),
            audio: std::ptr::null(),
            audio_len: 0,
            envelope: std::ptr::null(),
            envelope_len: 0,
            duration_ms: 0,
        };
        assert!(!unsafe {
            umeko_pet_speech_prepare_tts(std::ptr::null(), 10, 24000, 1, 0, 33, &mut view)
        });
        assert!(!unsafe {
            umeko_pet_speech_align_timeline(std::ptr::null(), 4, 1000, std::ptr::null(), 0, 33, std::ptr::null_mut())
        });
        unsafe { umeko_pet_speech_free_prepared(std::ptr::null_mut()) };
    }
}
