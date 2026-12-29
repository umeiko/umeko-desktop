# Connect another messaging platform {#custom}

The **Custom** channel loads a local messaging adapter. It needs code for authentication, incoming messages and replies. A webhook URL alone cannot supply those operations.

[![Custom channel showing the local adapter picker and optional credentials](/images/im-custom-en.png)](/images/im-custom-en.png)

## Try a local mailbox {#mailbox}

The [mailbox example](https://github.com/umeiko/umeko-desktop/blob/main/umeko-plugins/im-bot/examples/mailbox.mjs) uses files to simulate direct messages without connecting to an IM platform. Requests still reach the selected model.

1. Copy `mailbox.mjs` into a new directory only you can write to. The Widget SDK also includes it under `examples/im-bot/examples/`.
2. In **Settings → IMBot → Custom**, choose a [Super Agent](./overview#agent) and the entry file. Leave the credentials blank for this example. Review the code and select **Trust and load adapter**.
3. Save only the pairing code to `mailbox/in.txt` beside the entry file. Use the code within five minutes and keep it private.
4. Wait for **Online**, replace the contents of `in.txt` with “Reply with test passed” and save. Look for the reply in `mailbox/out.jsonl`. Each save acts as a direct message. Wait for the previous message to be read before changing the file.

## Use your own adapter {#adapter}

Declare `apiVersion = 1` and establish the connection in `connect`. Call `receive` only for authenticated direct messages. Return a `send` method that replies to the original sender. Umeko handles pairing, queues and `IM_reply`. See the [adapter API](https://github.com/umeiko/umeko-desktop/blob/main/umeko-plugins/im-bot/README.en.md) for signatures, attachments and shutdown.

::: warning Review the code first
The adapter and dependencies run with your local privileges and can access files and credentials. Disconnect, review and reload after the entry file changes. Keep secrets out of example code and chat.
:::
