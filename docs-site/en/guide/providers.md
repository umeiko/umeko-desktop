# Accounts & models {#accounts-models}

## Three entry points {#three-entry-points}

In **Settings → Accounts and providers**, choose:

| Entry | Use it when |
| --- | --- |
| Common providers | A preset exists; enter its Key and an optional alias |
| API providers | You need to enter a protocol, Base URL and model configuration |
| Custom providers | A trusted provider ZIP implements sign-in and model access |

[![Three independent provider settings entries](/images/providers-en.png)](/images/providers-en.png)

*Common, API and custom providers have separate entry points. Use the plus button in Common providers to choose a brand.*

Common presets include Claude Code, Codex, Kimi Code, DeepSeek, GLM Coding Plan and MiniMax subscriptions. Where domestic and international sites are available, a dropdown changes the API address and Key application link together.

[![Common provider selection menu](/images/provider-choices-en.png)](/images/provider-choices-en.png)

1. Choose a brand, such as Kimi Code.
2. Follow Get API key to its console and enter the appropriate Key.
3. Optionally enter an alias, then select Add and use.

[![API Key and optional account alias form](/images/provider-key-en.png)](/images/provider-key-en.png)

::: tip Check the Key type
Common presets connect with an API Key. Claude Code / Codex presets take official API Keys. The Kimi Code preset takes a Kimi Code Key, which is a different Key from a Moonshot platform Key. Subscription Keys and pay-as-you-go endpoints each have their own scope. Check the selected site and your account permissions.
:::

## Multiple accounts and aliases {#multiple-accounts-and-aliases}

The first unnamed account appears as `Kimi`. An alias such as “Work” produces `Kimi(Work)`; a second unnamed account becomes `Kimi(2)`. You can add multiple accounts from one provider: unnamed accounts are numbered `(2)`, `(3)` and so on; an alias that is already taken shows a message asking for another.

After you save an account, Umeko reads its model catalog in the background and sends small requests to detect which reasoning parameters each model accepts. Then pick a model in the chat's model selector; the provider's permissions determine which models work.

## Network and model settings {#network-and-model-settings}

Use a provider card's small gear to choose the system proxy, a direct connection or a custom HTTP(S) proxy. Settings are saved per provider, separately from npm networking for Pi extensions.

Model settings allow context-length and vision overrides. The upstream service determines what a model can do, so set these within what it supports.

## Multimodal model options {#multimodal-models}

Open **Settings → Accounts & Providers → Multimodal model options** and choose a page for your task.

| Page | Settings and uses |
| --- | --- |
| Image understanding | Use a vision-capable chat model or an auxiliary model for image attachments and `analyze_image` requests |
| Image generation | Choose a default image model and set count, size, quality and format |
| Speech generation | Choose a default speech model and voice to generate audio with `voice_gen` |
| Speech transcription | Choose a speech-to-text model and optionally enable voice input, audio recognition and text correction |
| Video generation | Choose a default video model and set a duration or resolution |

Generation and transcription pages have a default model selector at the top and provider management below. Configure a compatible API or import a provider ZIP that declares the selected capability. Image generation also offers Volcengine Ark and Alibaba Cloud Model Studio presets.

Image generation defaults to one image. A compatible speech API requires a supported voice. A ZIP provider can supply its own default voice. Speech defaults to `mp3` and a speed of `1`. Video generation asks for confirmation before submission. Image and speech generation follow the conversation's permission mode and plugin requirements.

### Speech transcription and text correction {#speech-transcription}

1. On **Speech transcription**, add a compatible transcription API or import a provider ZIP with transcription support. Choose its model under **Speech to text**.
2. Under **Text correction**, optionally select a configured chat model to process the transcript after recording ends. Choose **No correction** to use the transcription directly.
3. Turn on **Enable voice input** and select and test your microphone. In chat, click the microphone to start or stop, or hold Right Alt (Right Option on macOS) while Umeko is in the foreground. The transcript goes into the composer as a draft you can review and send.
4. Click the current **Push to talk** shortcut and press a key combination or a function key such as F8. Press Esc to cancel. You can also change or reset the shortcut in **Settings → Shortcuts**.

You can save changes while an agent is running. Microphone, transcription and correction settings apply to the next recording. Active tasks keep their tool settings. New tasks use the latest saved configuration.

To let the agent transcribe an audio file, turn on **Enable audio recognition tool** on the same page. The agent can then call `audio_recognition` as needed.

### Video and generated files {#generated-files}

Video has optional duration (seconds) and resolution (for example `1280x720`) defaults; leave either blank for the provider default. `video_gen` creates an asynchronous provider job within one tool call. The tool header shows queued/generating state and the provider's progress percentage. The Stop button ends polling, discards the result and tries to delete the provider job; local cancellation takes effect either way. Running video jobs do not resume after an app restart.

Files are saved in the current chat workspace, adding a suffix if a name already exists. Images appear as thumbnails; audio and MP4 video appear as file cards that open in the default system app when clicked. Completed file cards are preserved in session history. The Agent receives only the paths of generated files; the media itself stays in the files.

The video default follows the [OpenAI Videos protocol](https://developers.openai.com/api/reference/resources/videos/methods/create): `POST /videos` to create, `GET /videos/{id}` to poll and `GET /videos/{id}/content` to download. The selected provider needs to offer this compatible protocol (OpenAI has shut down its own API). Other task protocols belong in provider plugins through the optional `video` capability.

Under **Image understanding**, configure automatic attachment analysis and the optional `analyze_image` tool independently. Native vision models receive the original images, and Umeko saves and reuses prior observations.

## Custom providers {#custom-providers}

A provider ZIP executes local code, so verify its source. To build one, export the SDK and development Skill from the import dialog, then see [Development & SDKs](../reference/development).

When a request fails, open **View request details**. Review prompts, code and file contents before sharing a report. Keys are redacted, but the report may still contain private data.
