//! Bibibobo by hakihakii (Lumoswitch), released under the MIT license.
//! Ported from https://github.com/hakihakii/bibibobo/blob/f16f57e17abaa03d0c23ed2df9506a8703c470fe/bibibobo.js
//! See app/qml/sounds/bibibobo-LICENSE.txt.

use std::f64::consts::{PI, TAU};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::{ffi::c_void, slice, str};

const VOWELS: [(f64, f64); 5] = [
    (800., 1200.),
    (400., 2200.),
    (350., 800.),
    (600., 1700.),
    (300., 2600.),
];
const SENTENCE_GAP: f64 = 0.22;

struct Voice {
    scale: &'static [i32],
    formant: f64,
    max_duration: f64,
    hold: f64,
    chirp: f64,
    fall: f64,
    gain: f64,
}

const FISH: Voice = Voice {
    scale: &[76, 79, 81, 83, 84],
    formant: 1.25,
    max_duration: 0.13,
    hold: 0.8,
    chirp: 1.5,
    fall: 0.,
    gain: 0.16,
};
const LUMO: Voice = Voice {
    scale: &[62, 64, 67, 69],
    formant: 0.9,
    max_duration: 0.2,
    hold: 0.7,
    chirp: 0.,
    fall: -2.,
    gain: 0.17,
};

#[repr(C)]
struct Cue {
    utf16_start: u32,
    frame: u32,
}

struct Token {
    utf16_start: u32,
    hash: usize,
}

struct Sentence {
    tokens: Vec<Token>,
    ending: Ending,
}

enum Ending {
    Plain,
    Question,
    Exclamation,
    Ellipsis,
}

fn is_punctuation(c: char) -> bool {
    "？?！!。.，,、；;…".contains(c)
}

fn is_ascii_token(c: char) -> bool {
    c.is_ascii_alphanumeric() || matches!(c, '_' | '/' | '.')
}

fn token_hash(text: &str) -> usize {
    text.chars().fold(7, |h, c| (h * 31 + c as usize) % 9973)
}

fn sentence_tokens(text: &str, offset: u32) -> Vec<Token> {
    let mut chars = text.char_indices().peekable();
    let mut tokens = Vec::new();
    let mut utf16 = offset;
    while let Some((begin, c)) = chars.next() {
        let start = utf16;
        utf16 += c.len_utf16() as u32;
        if is_ascii_token(c) {
            while let Some((_, next)) = chars.next_if(|(_, next)| is_ascii_token(*next)) {
                utf16 += next.len_utf16() as u32;
            }
            let end = chars.peek().map_or(text.len(), |(i, _)| *i);
            tokens.push(Token {
                utf16_start: start,
                hash: token_hash(&text[begin..end]),
            });
        } else if ('\u{4e00}'..='\u{9fff}').contains(&c) {
            tokens.push(Token {
                utf16_start: start,
                hash: (7 * 31 + c as usize) % 9973,
            });
        }
    }
    tokens
}

fn sentences(text: &str) -> Vec<Sentence> {
    let mut chars = text.char_indices().peekable();
    let mut output = Vec::new();
    let mut utf16 = 0;
    while let Some((start, c)) = chars.next() {
        let offset = utf16;
        utf16 += c.len_utf16() as u32;
        if c == '\n' || is_punctuation(c) {
            continue;
        }
        while let Some((_, next)) =
            chars.next_if(|(_, next)| *next != '\n' && !is_punctuation(*next))
        {
            utf16 += next.len_utf16() as u32;
        }
        while let Some((_, next)) = chars.next_if(|(_, next)| is_punctuation(*next)) {
            utf16 += next.len_utf16() as u32;
        }
        let end = chars.peek().map_or(text.len(), |(i, _)| *i);
        let phrase = &text[start..end];
        let tokens = sentence_tokens(phrase, offset);
        if tokens.is_empty() {
            continue;
        }
        let ending = match phrase.chars().last() {
            Some('?' | '？') => Ending::Question,
            Some('!' | '！') => Ending::Exclamation,
            Some('…') => Ending::Ellipsis,
            Some('.') if phrase.ends_with("...") => Ending::Ellipsis,
            _ => Ending::Plain,
        };
        output.push(Sentence { tokens, ending });
    }
    output
}

fn saw(phase: &mut f64, delta: f64) -> f64 {
    *phase += delta;
    if *phase >= 1. {
        *phase -= 1.;
    }
    let mut sample = 2. * *phase - 1.;
    if *phase < delta {
        let edge = *phase / delta;
        sample -= edge + edge - edge * edge - 1.;
    } else if *phase > 1. - delta {
        let edge = (*phase - 1.) / delta;
        sample -= edge * edge + edge + edge + 1.;
    }
    sample
}

struct Bandpass {
    low: f64,
    band: f64,
    coefficient: f64,
    q: f64,
}

impl Bandpass {
    fn new(rate: f64, frequency: f64, q: f64) -> Self {
        Self {
            low: 0.,
            band: 0.,
            coefficient: 2. * (PI * frequency.min(rate / 6.) / rate).sin(),
            q,
        }
    }

    fn sample(&mut self, input: f64) -> f64 {
        let high = input - self.low - self.band / self.q;
        self.band += self.coefficient * high;
        self.low += self.coefficient * self.band;
        self.band
    }
}

struct Note<'a> {
    voice: &'a Voice,
    pitch: i32,
    glide: f64,
    duration: f64,
    vowel: usize,
}

impl Note<'_> {
    fn mix(&self, output: &mut [f32], rate: f64) {
        let mut phase = 0.;
        let (a, b) = VOWELS[self.vowel];
        let mut first = Bandpass::new(rate, a * self.voice.formant, 4.);
        let mut second = Bandpass::new(rate, b * self.voice.formant, 5.);
        let frames = (self.duration * rate).floor() as usize;
        for (i, sample) in output.iter_mut().take(frames).enumerate() {
            let t = i as f64 / rate;
            let midi = self.pitch as f64
                + self.glide * (t / self.duration)
                + self.voice.chirp * (-t * 30.).exp();
            let hz = 440. * 2_f64.powf((midi - 69.) / 12.) * (1. + 0.012 * (TAU * 6. * t).sin());
            let input = saw(&mut phase, hz / rate);
            let env = (t * 200.).min(1.) * ((self.duration - t) * 40.).min(1.);
            *sample = (*sample as f64
                + (first.sample(input) + 0.7 * second.sample(input)) * env * self.voice.gain)
                as f32;
        }
    }
}

fn synth(text: &str, voice: &Voice, step: f64, rate: f64, shift: i32) -> (Vec<f32>, Vec<Cue>) {
    let phrases = sentences(text);
    let total = phrases.iter().fold(0., |total, s| {
        total + s.tokens.len() as f64 * step + SENTENCE_GAP
    }) + 0.4;
    let mut samples = vec![0.; (total * rate).ceil() as usize];
    let mut cues = Vec::new();
    let mut start = 0.02;
    for sentence in phrases {
        let count = sentence.tokens.len();
        for (index, token) in sentence.tokens.into_iter().enumerate() {
            let last = index == count - 1;
            let (shift_for_ending, glide, extra) = match sentence.ending {
                Ending::Question => (0, 5., 0.1),
                Ending::Exclamation => (3, voice.fall, 0.1),
                Ending::Ellipsis => (-3, -4., 0.1),
                Ending::Plain => (0, voice.fall, 0.),
            };
            let frame = ((start + index as f64 * step) * rate).floor() as usize;
            let note = Note {
                voice,
                pitch: voice.scale[token.hash % voice.scale.len()] + shift + shift_for_ending,
                glide: if last { glide } else { 0. },
                duration: (step * voice.hold).min(voice.max_duration)
                    + if last { extra } else { 0. },
                vowel: token.hash % VOWELS.len(),
            };
            note.mix(&mut samples[frame..], rate);
            cues.push(Cue {
                utf16_start: token.utf16_start,
                frame: frame as u32,
            });
        }
        start += count as f64 * step + SENTENCE_GAP;
    }
    for sample in &mut samples {
        *sample = (*sample as f64 * 2.4).tanh() as f32;
    }
    (samples, cues)
}

enum Encoding {
    I16,
    I32,
    F32,
    U8,
}

fn pcm(samples: &[f32], encoding: Encoding, channels: usize) -> Vec<u8> {
    let width = match encoding {
        Encoding::I16 => 2,
        Encoding::I32 | Encoding::F32 => 4,
        Encoding::U8 => 1,
    };
    let mut bytes = Vec::with_capacity(samples.len() * channels * width);
    for &sample in samples {
        for _ in 0..channels {
            match encoding {
                Encoding::I16 => bytes.extend_from_slice(
                    &((sample as f64 * 32767. + 0.5).floor() as i16).to_ne_bytes(),
                ),
                Encoding::I32 => bytes.extend_from_slice(
                    &((sample as f64 * 2147483647. + 0.5).floor() as i32).to_ne_bytes(),
                ),
                Encoding::F32 => bytes.extend_from_slice(&sample.to_ne_bytes()),
                Encoding::U8 => {
                    bytes.push(((sample as f64 * 0.5 + 0.5) * 255. + 0.5).floor() as u8)
                }
            }
        }
    }
    bytes
}

mod decode;
mod tts_sync;

struct Output {
    audio: Vec<u8>,
    cues: Vec<Cue>,
}

#[repr(C)]
pub struct SpeechView {
    handle: *mut c_void,
    audio: *const u8,
    audio_len: usize,
    cues: *const Cue,
    cue_count: usize,
}

/// # Safety
/// `text` must be readable for `text_len` bytes and `view` must be writable.
/// On success its pointers are valid until the handle is freed.
#[no_mangle]
pub unsafe extern "C" fn umeko_pet_speech_render(
    text: *const u8,
    text_len: usize,
    voice: u32,
    interval_ms: u32,
    pitch: i32,
    rate: u32,
    channels: u32,
    encoding: u32,
    view: *mut SpeechView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if text.is_null()
            || text_len > 4096
            || view.is_null()
            || !(50..=200).contains(&interval_ms)
            || !(-12..=12).contains(&pitch)
            || !(8000..=192000).contains(&rate)
            || !(1..=8).contains(&channels)
        {
            return false;
        }
        let Ok(text) = str::from_utf8(slice::from_raw_parts(text, text_len)) else {
            return false;
        };
        let voice = match voice {
            0 => &FISH,
            1 => &LUMO,
            _ => return false,
        };
        let encoding = match encoding {
            0 => Encoding::I16,
            1 => Encoding::I32,
            2 => Encoding::F32,
            3 => Encoding::U8,
            _ => return false,
        };
        let (samples, cues) = synth(text, voice, interval_ms as f64 / 1000., rate as f64, pitch);
        let output = Box::new(Output {
            audio: pcm(&samples, encoding, channels as usize),
            cues,
        });
        view.write(SpeechView {
            audio: output.audio.as_ptr(),
            audio_len: output.audio.len(),
            cues: output.cues.as_ptr(),
            cue_count: output.cues.len(),
            handle: Box::into_raw(output).cast(),
        });
        true
    }))
    .unwrap_or(false)
}

#[no_mangle]
/// # Safety
/// A non-null handle must come from a successful render and be freed only once.
pub unsafe extern "C" fn umeko_pet_speech_free(handle: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !handle.is_null() {
            drop(Box::from_raw(handle.cast::<Output>()));
        }
    }));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fish_matches_upstream_question_and_sentence_pause() {
        let (samples, cues) = synth("你好，今天的任务完成了吗？", &FISH, 0.095, 48000., 0);
        assert_eq!(samples.len(), 90481);
        assert_eq!(cues.len(), 11);
        assert_eq!((cues[0].utf16_start, cues[0].frame), (0, 960));
        assert_eq!((cues[2].utf16_start, cues[2].frame), (3, 20640));
        check_samples(
            &samples,
            &[(970, -1), (1080, 3093), (57320, -7971), (58320, 16439)],
        );
    }

    #[test]
    fn lumo_matches_upstream_grouped_words_and_punctuation() {
        let (samples, cues) = synth("你好！DeepSeek 2.6……真的？", &LUMO, 0.14, 44100., 7);
        assert_eq!(samples.len(), 99667);
        assert_eq!(cues.len(), 7);
        assert_eq!((cues[2].utf16_start, cues[2].frame), (3, 22932));
        check_samples(
            &samples,
            &[(892, -146), (1002, -4410), (67232, 19753), (68232, -19754)],
        );
    }

    #[test]
    fn cue_offsets_use_utf16_for_the_desktop_renderer() {
        let (_, cues) = synth("👩‍🚀你好， hello world!", &FISH, 0.095, 48000., 0);
        let offsets: Vec<_> = cues.iter().map(|cue| cue.utf16_start).collect();
        assert_eq!(offsets, [5, 6, 9, 15]);
    }

    fn check_samples(samples: &[f32], reference: &[(usize, i32)]) {
        let encoded = pcm(samples, Encoding::I16, 1);
        for &(index, expected) in reference {
            let offset = index * 2;
            let sample = i16::from_ne_bytes([encoded[offset], encoded[offset + 1]]);
            assert!(
                (i32::from(sample) - expected).abs() <= 1,
                "sample {index}: {sample}"
            );
        }
    }
}
