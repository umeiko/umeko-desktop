use super::*;
use std::io::Cursor;

fn opus(data: &[u8]) -> Option<Vec<f32>> {
    let mut reader = ogg::PacketReader::new(Cursor::new(data));
    let head = reader.read_packet().ok()??;
    let h = &head.data;
    if !h.starts_with(b"OpusHead") || *h.get(18)? != 0 || !(1..=2).contains(&h[9]) {
        return None;
    }
    let skip = u16::from_le_bytes([h[10], h[11]]) as usize;
    let gain = 10f32.powf(i16::from_le_bytes([h[16], h[17]]) as f32 / 5120.);
    if !reader.read_packet().ok()??.data.starts_with(b"OpusTags") {
        return None;
    }
    let channels = h[9] as usize;
    let mut decoder = opus_decoder::OpusDecoder::new(48000, channels).ok()?;
    let mut frame = vec![0.; 5760 * channels];
    let mut samples = Vec::new();
    let mut origin = None;
    while let Some(packet) = reader.read_packet().ok()? {
        if packet.stream_serial() != head.stream_serial() || packet.data.is_empty() {
            return None;
        }
        let n = decoder.decode_float(&packet.data, &mut frame, false).ok()?;
        samples.extend(
            frame[..n * channels]
                .chunks_exact(channels)
                .map(|c| (gain * c.iter().sum::<f32>() / channels as f32).clamp(-1., 1.)),
        );
        // RFC 7845 section 4.5: the first completed audio page can start
        // above zero. A single EOS page may also trim the final packet.
        if packet.last_in_page() && origin.is_none() {
            let gp = packet.absgp_page();
            if !packet.last_in_stream() && gp < samples.len() as u64 {
                return None;
            }
            origin = Some(gp.saturating_sub(samples.len() as u64));
        }
        if packet.last_in_stream() {
            let end = usize::try_from(packet.absgp_page().checked_sub(origin?)?).ok()?;
            samples.truncate(end);
            return (skip < end && end <= skip + 48000 * 120 && end == samples.len())
                .then(|| samples.split_off(skip));
        }
        if samples.len() > skip + 48000 * 120 {
            return None;
        }
    }
    None
}

pub(super) fn decode(data: &[u8], rate: usize) -> Option<Vec<f32>> {
    let (samples, source) = if data.starts_with(b"OggS") {
        (opus(data)?, 48000)
    } else {
        let mut wav = hound::WavReader::new(Cursor::new(data)).ok()?;
        let spec = wav.spec();
        if !(8000..=192000).contains(&spec.sample_rate)
            || spec.channels == 0
            || wav.duration() > spec.sample_rate * 120
        {
            return None;
        }
        let scale = 2f32.powi(spec.bits_per_sample as i32 - 1) * spec.channels as f32;
        let mut samples = Vec::new();
        let mut sum = 0.;
        for (i, v) in wav.samples::<i32>().enumerate() {
            sum += v.ok()? as f32;
            if (i + 1) % spec.channels as usize == 0 {
                samples.push((sum / scale).clamp(-1., 1.));
                sum = 0.;
            }
        }
        (samples, spec.sample_rate as usize)
    };
    if samples.is_empty() {
        return None;
    }
    if source == rate {
        return Some(samples);
    }
    let (source, rate) = (source as u64, rate as u64);
    let count = (samples.len() as u64 * rate / source).max(1);
    Some(
        (0..count)
            .map(|i| {
                let x = i * source;
                let index = (x / rate) as usize;
                let a = samples[index];
                let b = samples.get(index + 1).copied().unwrap_or(a);
                a + (b - a) * (x % rate) as f32 / rate as f32
            })
            .collect(),
    )
}

/// # Safety
/// Input must be readable for len bytes. Free the returned handle with umeko_pet_speech_free.
#[no_mangle]
pub unsafe extern "C" fn umeko_pet_speech_decode_audio(
    input: *const u8,
    len: usize,
    rate: u32,
    channels: u32,
    encoding: u32,
    view: *mut SpeechView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if input.is_null()
            || view.is_null()
            || len > 128 * 1024 * 1024
            || !(8000..=192000).contains(&rate)
            || !(1..=8).contains(&channels)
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
        let Some(samples) = decode(std::slice::from_raw_parts(input, len), rate as usize) else {
            return false;
        };
        let output = Box::new(Output {
            audio: pcm(&samples, encoding, channels as usize),
            cues: Vec::new(),
        });
        *view = SpeechView {
            audio: output.audio.as_ptr(),
            audio_len: output.audio.len(),
            cues: std::ptr::null(),
            cue_count: 0,
            handle: Box::into_raw(output).cast(),
        };
        true
    }))
    .unwrap_or(false)
}

#[test]
fn decode_opus_with_pre_skip_and_end_trim() {
    use ogg::writing::{
        PacketWriteEndInfo::{EndPage, EndStream},
        PacketWriter,
    };
    let mut writer = PacketWriter::new(Vec::new());
    writer
        .write_packet(
            &b"OpusHead\x01\x01\x38\x01\x80\xbb\0\0\0\0\0"[..],
            1,
            EndPage,
            0,
        )
        .unwrap();
    writer
        .write_packet(&b"OpusTags\0\0\0\0\0\0\0\0"[..], 1, EndPage, 0)
        .unwrap();
    // A single 20 ms Opus silence packet.
    writer
        .write_packet(vec![0xf8, 0xff, 0xfe], 1, EndStream, 912)
        .unwrap();
    let bytes = writer.into_inner();
    let mut shifted = PacketWriter::new(Vec::new());
    let mut reader = ogg::PacketReader::new(Cursor::new(&bytes));
    while let Some(packet) = reader.read_packet().unwrap() {
        let end = packet.last_in_stream();
        shifted
            .write_packet(
                packet.data,
                1,
                if end { EndStream } else { EndPage },
                if end { 48960 } else { 0 },
            )
            .unwrap();
    }
    assert_eq!(decode(&shifted.into_inner(), 48000).unwrap().len(), 648);
    assert_eq!(decode(&bytes, 48000).unwrap().len(), 600);
    assert_eq!(decode(&bytes, 16000).unwrap().len(), 200);
    assert!(decode(&bytes[..20], 48000).is_none());
}
