# Images, speech and video {#media}

Open **Settings → Multimodal capabilities**. Decide what you want to supply and what you want Umeko to produce. Each purpose can use a different model. After setting up a chat model, check the account, model and tool switch for the relevant capability.

[![Multimodal settings for visual and audio understanding, embeddings and generation](/images/media-en.png)](/images/media-en.png)

## Choose an entry point {#choose}

| Goal | Setting or tool | First check |
| --- | --- | --- |
| Understand an image | Image and video understanding, `analyze_image` | Ask where a button is in a non-sensitive screenshot |
| Extract exact text | [Quick OCR](/en/guide/cowork) | Check the numbers in a short sample |
| Dictate into the composer | Transcription → voice input | Test the microphone and say a sentence |
| Transcribe a recording | Transcription → `audio_recognition` | Check proper names in a short local file |
| Generate an image | Image generation → `image_gen` | Check the aspect ratio of one draft |
| Read text aloud | Speech generation → `voice_gen` | Preview a sentence with dates and numbers |
| Make a short clip | Video generation → `video_gen` | Check supported durations and resolutions |

For local inference, install the provider and weights in [local capabilities](/en/guide/local-capabilities). Before using an external service, check that you can share the input, attachments and reference material with it. Check usage charges as well.

## Microphone or audio file {#speech-input}

Save a transcription model. Enable voice input, select a device and test the microphone. The level meter should respond. Click the microphone in chat to start recording. Click it again to keep the draft, or click **Send** to send after transcription and optional correction. In **Shortcuts**, you can change the default push-to-talk key from Right Alt to Right Ctrl.

Text correction applies only to dictation. It sends the transcript to the selected chat model. Choose no correction to keep the original transcription. Enable `audio_recognition` separately for recordings. It returns the transcription provider’s text directly.

## Choose a voice and language {#voice}

Select a provider and speech model. Preview a short sentence in a language supported by the engine, including a date and time. If it sounds wrong, check the selected language, voice and speed. Ask Umeko to list and switch available voices using `voice_gen`.

- For a managed local installation, choose Haidass Irodori-TTS v5 where available. The external Irodori-TTS option needs a running service address or a local executable and model folder. Test connectivity and listen before enabling it.
- For engines with custom voices, use a clear single-speaker recording of yourself or one you have permission to use. Check duration and format, then preview the result. External services may upload the reference recording.

## Save image instructions {#image}

Edit the image provider’s prompt instructions. For example, “Describe the subject and composition first. Specify landscape or portrait and leave titles out of the image.” The provider editor and generation settings share this text for the account.

When configured, the first `image_gen` call for that provider in a conversation returns the instructions. The agent can then prepare the prompt and generate the image. Ask for the file path and a [preview in chat](/en/guide/artifacts).
