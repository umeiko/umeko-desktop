# Quick start {#quick-start}

Umeko brings Pi Coding Agent into a native desktop app: chat around projects, use your own model providers, and inspect tools and subagents as they work.

## 1. Install the app {#_1-install-the-app}

Choose your platform and edition in [Install & update](./install). Complete packages include their runtimes. You do not need to install Python, Node.js or a global `pi` first.

## 2. Add a provider {#_2-connect-a-model}

A provider runs the model you chat with. Choose **one** example based on who issued your API key.

- You want to get your first key or already have one from DeepSeek → [Example A · DeepSeek’s official API](#deepseek).
- A service or teammate gave you a URL, a key and a model ID → [Example B · Enter the three values](#custom-api). Use this route even if the model name includes DeepSeek.

[![Welcome to Umeko, with Add common provider on the left and Add a custom provider on the right](/images/setup-welcome-en.png)](/images/setup-welcome-en.png)

::: details Already clicked Skip?
Open **Settings → Models & Providers** from the bottom left. For example A, click **+** next to **Common providers**. For example B, choose **API providers → Add provider**. The **Custom providers** section in Settings is for [importing ZIP plugins](../guide/providers#custom-providers).

[![The plus button beside Common providers and the Add provider button beside API providers](/images/providers-en.png)](/images/providers-en.png)
:::

An API key grants access to your account. Paste it only into the **API Key** field. Keep it out of chats and screenshots. Even a test message may incur a charge.

### A · DeepSeek API {#deepseek}

Click **Add common provider** on the welcome screen, or click **+** next to **Common providers** in **Settings → Models & Providers**. Choose **DeepSeek** next to the blue whale. Umeko supplies the API address and model list.

::: details Where is DeepSeek in the list?
[![DeepSeek in the list of common providers, just below Kimi Code](/images/setup-presets-en.png)](/images/setup-presets-en.png)
:::

1. Click **Get API key** and sign in to the [DeepSeek Platform](https://platform.deepseek.com/api_keys). If you have your full key, skip to step 3.
2. Create a key on the **API keys** page. You can name it `Umeko`. Copy the full key. DeepSeek [charges for API usage](https://api-docs.deepseek.com/quick_start/pricing/), so check that your API account has credit.
3. Back in Umeko, paste the key into **API Key**. The dots hide the characters. Leave **Account alias** blank and keep automatic model sync checked.
4. Click **Add and use**, then [send a test message](#test-provider).

[![DeepSeek setup showing the Get API key link, a masked key, a blank alias and Add and use](/images/setup-deepseek-en.png)](/images/setup-deepseek-en.png)

### B · URL, key and model ID {#custom-api}

Click **Add a custom provider** on the welcome screen or go to **Settings → Models & Providers → API providers → Add provider**. Already have your three values? [Match them to the form fields](#api-fields).

This example uses **Qwen** through Alibaba Cloud Model Studio. [Create a Model Studio API key](https://www.alibabacloud.com/help/en/model-studio/get-api-key) in **China (Beijing)** and copy the full key as soon as it appears.

**Step 1. Connect the service.** Enter `Model Studio` as the provider name. Select **OpenAI compatible** for the API protocol. This describes the request format. Use your Model Studio key.

First paste the key you copied into **API Key**. Then use the copy button on the right and paste the address below into **Base URL**.

<div class="provider-url">

```text
https://dashscope.aliyuncs.com/compatible-mode/v1
```

</div>

**Step 2. Choose the model.** Enter `qwen-plus` in the first **Model ID** field. Leave **Alias** blank. Check your entries against the screenshot and click **Save provider**.

[![Model Studio using the OpenAI compatible protocol, a Base URL ending in compatible-mode/v1 and the model ID qwen-plus](/images/setup-api-en.png)](/images/setup-api-en.png)

#### Where do my three values go? {#api-fields}

Give the provider a name you recognize. Select the protocol it supports and use the three values it supplied.

- `OPENAI_BASE_URL` → **Base URL**. Keep the required path, such as `/v1`. Remove a trailing `/chat/completions`.
- `OPENAI_API_KEY` → **API Key**. Paste only the key, without the `Bearer` prefix or space.
- `OPENAI_MODEL` → **Model ID**. Copy the exact ID, including capitalization, slashes and version numbers.

For example, if you received `OPENAI_MODEL=qwen-plus`, paste only `qwen-plus`. For a Model Studio key issued in another region, use the [matching regional URL](https://www.alibabacloud.com/help/en/model-studio/compatibility-of-openai-with-dashscope).

You can leave **Alias** blank. Click **Save provider** when you’re done.

### Send a test message {#test-provider}

1. If you see “Open your first project”, click **Next → Start chatting**. You can pick a project later.
2. Check the model below the message box. Choose **DeepSeek / deepseek-flash** for example A or **Model Studio / qwen-plus** for example B. If you used your own service, click the model name to select the one you added.
3. Type `Reply with just the word ready.` without attachments and click the send arrow at the bottom right. A text reply confirms the connection.

[![The test message with Model Studio and qwen-plus selected below the input and the send arrow on the right](/images/setup-test-en.png)](/images/setup-test-en.png)

::: details Saved the provider but got an error?
- **401 or 403** — Copy the full key again. Check the issuer, region and access to the model.
- **DeepSeek 402** — Check your [DeepSeek API balance](https://api-docs.deepseek.com/quick_start/error_codes/).
- **404 or model not found** — Check for an extra `/v1` or `/chat/completions` at the end of the URL, then check the model ID.

For more help, see [Model connection failures](../troubleshooting#model-connection-failures).
:::

## 3. Open a project {#_3-open-a-project}

Before asking the agent to change files, consider **Settings → Permissions & Tools → Tool permissions → Ask every time**. The default, **Fully automatic**, runs routine operations automatically. Ask every time prompts before commands, edits and writes. Reads and searches still run directly.

For spreadsheets, documents or study material, open [Cowork](../guide/cowork), choose a workflow and try it with a sample file. The steps below use a regular project chat.

Add a project from the sidebar or drop its folder there. Open a conversation, check the working directory and model, then describe your task.

Try a small first task:

> Read this project and explain how to run it, what its main directories do, and three improvements you would suggest. Do not edit any files yet.

[![Projects and chat in the pure-white theme](/images/chat-en.png)](/images/chat-en.png)

*Choose a project and conversation on the left, then a model and task at the bottom. Click screenshots to view them at full size.*

::: tip About the screenshots
Screenshots show the Umeko Desktop interface from current `main` with demo data and the pure-white theme. English pages use separately captured English UI.
:::

## 4. Follow along and steer {#_4-follow-along-and-steer}

After reviewing the project summary, try a task with a concrete result.

> Create `project-tour.md` here with the verified startup steps and their sources. Stop if the file already exists. Show the file using `submit_to_chatbox`.

Click the card to check the rendered document and its source, then locate it in your project folder.

- Expand thinking and tool records to inspect them. The thinking section shows reasoning the model returns and stays hidden when there is none.
- While busy, **Enter** queues by default. **Ctrl+S** sends immediately and stops the current output. See [delivery options](../guide/conversations#queue-and-steer).
- After an agent produces a report, image or code, ask it to “show it with submit” to view the artifact in chat or the side pane.

## Next steps {#next-steps}

[Manage conversations](../guide/conversations) · [Try subagents](../guide/subagents) · [Things to try](../guide/tips)
