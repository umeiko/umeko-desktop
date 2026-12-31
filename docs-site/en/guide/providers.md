# Accounts & models {#accounts-models}

Adding your first provider? Follow the illustrated guide for [DeepSeek’s official API](../start/quick-start#deepseek) or [a URL, key and model ID](../start/quick-start#custom-api), then [send a test message](../start/quick-start#test-provider).

## Three entry points {#three-entry-points}

In **Settings → Models & Providers**, choose:

| Entry | Use it when |
| --- | --- |
| Common providers | A preset exists. Enter its Key and an optional alias |
| API providers | You need to enter a protocol, Base URL and model configuration |
| Custom providers | A trusted provider ZIP implements sign-in and model access |

[![Three independent provider settings entries](/images/providers-en.png)](/images/providers-en.png)

*Common, API and custom providers have separate entry points. Use the plus button in Common providers to choose a brand.*

Common presets include Claude Code, OpenAI, Gemini (Google AI Studio), Kimi Code, DeepSeek, GLM Coding Plan and MiniMax subscriptions. Where domestic and international sites are available, a dropdown changes the API address and Key application link together.

[![Common provider selection menu](/images/provider-choices-en.png)](/images/provider-choices-en.png)

1. Choose a brand, such as Kimi Code.
2. Follow Get API key to its console and enter the appropriate Key.
3. Optionally enter an alias, then select Add and use.

[![API Key and optional account alias form](/images/provider-key-en.png)](/images/provider-key-en.png)

::: tip Check the Key type
Common presets connect with an API Key. Claude Code / OpenAI presets take official API Keys. The Kimi Code preset takes a Kimi Code Key, which is a different Key from a Moonshot platform Key. Subscription Keys and pay-as-you-go endpoints each have their own scope. Check the selected site and your account permissions.
:::

## Multiple accounts and aliases {#multiple-accounts-and-aliases}

Account aliases distinguish credentials. Model aliases identify models in chat and in the [API proxy](./api-proxy). To connect a custom endpoint, replace the examples below with your service details.

1. Under **API providers → Add provider**, choose the supported OpenAI or Anthropic protocol. Enter the API root, such as `https://api.example.com/v1`. Leave off request paths like `/chat/completions`.
2. Enter the key in its field and add at least one model. Copy the exact upstream ID and give it a unique alias such as `team-review`. Aliases must be unique across accounts and contain no spaces.
3. Save the provider, select `team-review` in chat and send a short test message. To update the list, choose the account under **Model mappings & options**, refresh its model information, review the changes and save the mappings.

The first unnamed account appears as `Kimi`. An alias such as “Work” produces `Kimi(Work)`. A second unnamed account becomes `Kimi(2)`. You can add multiple accounts from one provider: unnamed accounts are numbered `(2)`, `(3)` and so on. An alias that is already taken shows a message asking for another.

Supported presets can synchronize model lists. For example, Kimi Code offers model ID synchronization on setup and daily refreshes. Account permissions determine which models work.

## Network and model settings {#network-and-model-settings}

Open network settings from the account gear. Choose the system proxy, a direct connection or a custom HTTP(S) proxy. A trusted PEM CA file added here applies to this account on the next request. Extension downloads have separate npm settings.

Select the provider under **Model mappings & options** and check the following against the upstream service.

- **Context window** uses provider metadata first, then the original model name. Unknown models fall back to 128,000 tokens. Enter an integer, `256K` or `1M`. A larger value cannot raise the server limit.
- **Vision, Audio input and Video input** should match actual capabilities. Check the selected alias and its switches if attachments fail. For a missing saved model, check **Hide model**.
- **Reasoning levels** and the parameter format have separate automatic detection settings. Probing can send several requests. You can chat with reasoning off while detection runs. Manual levels survive refreshes.

### Check context limits {#check-context-limits}

After saving a model, choose **Check limits → Check again** next to its context window to query provider metadata. The total window includes input and output. An input limit is listed separately. Custom gateways that only list model names may show an estimate.

Automatic mode retains a lower limit explicitly reported by a failed request for the specific provider and model. Other members of a group keep their settings. For manual settings, Umeko shows a warning. Choose **Automatic** and save to use the detected limit. After a service upgrade, **Clear results** and check again.

**Test input** sends one synthetic prompt after confirmation. It excludes history and tools, and may incur charges. Umeko checks the first and last markers and the reported token count. Success establishes only a verified minimum input size.

## Model groups and failover {#model-groups}

In **Settings → Models & Providers → Model group**, add two models you have tested individually, order them, enable the group and select it in chat. Ordered failover starts with the first model. Round robin rotates the first choice per request. Both can try another member on network failure, rate limits or exhausted quota. Other providers in the group may receive the turn’s context. Include only accounts allowed to process it.

## Multimodal model options {#multimodal-models}

Choose models by task under **Settings → Multimodal capabilities**. For examples see [Media input and generation](./media).

| Goal | Settings page |
| --- | --- |
| Examine a screenshot or video | Image & video understanding, with separate image and video models |
| Recognize tone, sounds or speakers | Audio understanding, after enabling Audio input on a compatible chat model |
| Classify or score a fixed set of choices with `fast_decision` | Fast decision |
| Select a vector service for memory | Embedding models, then finish [memory setup](./memory) |
| Generate images, narration or video | Image generation, Speech generation and Video generation each have separate settings |
| Dictate a draft or transcribe a recording | Speech transcription |

### Speech transcription and text correction {#speech-transcription}

1. On **Speech transcription**, add a compatible transcription API or import a provider ZIP with transcription support. Choose its model under **Speech to text**.
2. Under **Text correction**, optionally select a configured chat model to process the transcript after recording ends. Choose **No correction** to use the transcription directly.
3. Turn on **Enable voice input** and select and test your microphone. In chat, click the microphone to start or stop, or hold Right Alt (Right Option on macOS) while Umeko is in the foreground. The transcript goes into the composer as a draft you can review and send.
4. Click the current **Push to talk** shortcut. Press and release Right Ctrl or Right Alt on its own, or try F8 or Ctrl+/. If another action uses the shortcut, its name appears next to the button. Press another key to retry or Esc to keep your previous setting. You can also change or reset the shortcut in **Settings → Shortcuts**.

Click **Send** or press Enter while recording to stop recording and send once transcription and any enabled correction finish. Editing the draft while you wait cancels the pending send. If correction fails, the transcript stays in the composer for review.

You can save changes while an agent is running. Microphone, transcription and correction settings apply to the next recording. Active tasks keep their tool settings. New tasks use the latest saved configuration.

To let the agent transcribe an audio file, turn on **Enable audio recognition tool** on the same page. The agent can then call `audio_recognition` as needed.

### Video and generated files {#generated-files}

Select a model and enable the tool under **Video generation**. Leave duration and resolution blank for provider defaults. Check parameters and charges before confirming. Stop ends local polling and attempts to cancel the remote job. Polling does not resume after a restart.

Generated files go in the current chat’s working directory, with a suffix for duplicate names. Back up the originals along with the project. See [artifact previews](./artifacts).

## Custom providers {#custom-providers}

A provider ZIP executes local code, so verify its source. To build one, export the SDK and development Skill from the import dialog, then see [Development & SDKs](../reference/development).

When a request fails, open **View request details**. Review prompts, code and file contents before sharing a report. Keys are redacted, but the report may still contain private data.
