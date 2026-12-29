# Troubleshooting {#troubleshooting}

Note the version and reproduction steps, then start with the part that is failing. Your profile holds settings, provider configuration and session history. Keep it in place while you troubleshoot.

## Model connection failures {#model-connection-failures}

Choose a single model in a new chat and send a short message without attachments. If only a long chat fails, keep the original session and narrow down the cause below.

| Symptom | First check |
| --- | --- |
| 401 or 403 | Match the account, key type and issuing site. External clients need a [proxy key](./guide/api-proxy#manage-keys). |
| 404 | Look for a duplicated API path or a model ID entered in the alias field. |
| 429 | Check rate or quota messages, pause concurrent work and follow the service’s retry guidance. |
| Certificate validation fails | Verify the hostname, expiry and trust chain. Add a private CA in the account’s network settings if needed. |
| Context too long | Check the [context window](./guide/providers#network-and-model-settings), compact when idle, reduce large attachments and leave room for the answer. |

## Auto-fix and long conversation recovery {#repair}

For a regular chat error, check the model and status under **View request and response**. The details may include conversations and source code. Redact sensitive information before sharing them.

When **Try auto-fix** appears, confirming opens a regular chat in the same directory. It receives the original node ID, model and redacted error. The new chat can inspect settings and attempt a repair under normal approvals. If even a short message fails on this model, switch to a working model first.

To recover from a context overflow, try the following in another regular chat. Replace NODE_ID with the actual ID.

> Compare the provider’s context limit with the local setting for node NODE_ID. Preserve its history and draft. Check the node status first. If context overflow is confirmed, use sessions.recover to summarize the history in chunks and verify it. Do not repeat the original task.

The original node must be idle, writable and unarchived. Recovery uses model calls. After verification, return to the original chat and check what was completed before continuing. See the [session reference](https://github.com/umeiko/umeko-desktop/blob/main/runtime/umeko-docs/sessions.md).

## A task stopped on restart or files already changed {#interrupted-work}

In the original chat, check the last tool result, pending approvals and [automatic resumption](./guide/conversations#closing-and-notifications). Check Background tasks for commands still running. If files changed, open [Turn review](./guide/widgets#review-and-schedule) below the reply before deciding where to resume. Video generation polling does not resume after a restart.

## The model cannot analyze an attachment {#attachment-access}

- If an image or recording opens locally, check the current model’s input switches and [auxiliary models](./guide/media). Transcription and audio understanding have separate settings.
- The XLSX preview only shows part of the first sheet. For full-table queries, check that [Database](./guide/database) is enabled in this conversation and that the target data has been imported.
- If a page opens externally, check **Settings → General → Open webpages with**. On Linux, embedded previews also need the [web component](./guide/artifacts#linux-webpage-component).

Open **View request details** on the failed message. Check HTTP status, model ID, Key type and selected site. Common causes include insufficient permissions, incorrect aliases or regions, an unreachable proxy and upstream rate limits.

Confirm the account works in an Umeko conversation before debugging an external API-proxy client. Request details redact keys but can contain prompts and code. Review them before sharing.

## Slow downloads or failed checksums {#slow-downloads-or-failed-checksums}

For engine or weight downloads, check the component status, destination and free space in [Local capability manager](./guide/local-capabilities). Resume or retry the original item first. Application updates and local engines are managed separately.

The updater follows the system proxy. Check that the proxy works, disk space is sufficient, and the download is the package itself rather than a network gateway's error page. If the SHA-256 check fails, download again or get the complete matching package from the official Release.

If GitHub is unreliable, use another network or device and transfer the package to this machine. Install over an existing copy only with the official package for the same edition and CPU.

## Extension installation failures {#extension-installation-failures}

Model-provider proxies and npm configuration are separate. Search for npm under **Settings → Kernel & Advanced**, then check the registry, `.npmrc` and CA in npm and networking. On corporate networks with their own certificates, add the CA file there and keep certificate verification on.

Confirm the package exists, the network can reach it, and installation targets this embedded Pi. See the [extension guide](./guide/skills).

## Linux input methods {#linux-input-methods}

Fcitx5 and its input engine must run in the current desktop session. Packages include an input plugin matching their own Qt. Keep the bundled plugin in place.

Check input in another app first. If you selected an input frontend manually, inspect the startup environment. Source launches accept `UMEKO_QT_IM_MODULE=fcitx` or `ibus`. An empty value uses the platform default. Include X11 / Wayland, input method and Qt versions when reporting.

[Detailed build and verification notes](https://github.com/umeiko/umeko-desktop/blob/main/docs/linux-ime-fcitx5.md)

## Unavailable keyring {#unavailable-keyring}

Linux needs an unlocked Secret Service / KWallet in the current login session. MacOS needs an accessible login Keychain. When the app reports it unavailable, check that the desktop credential service is running and watch for OS prompts. Umeko stores Keys only in this OS-protected storage, so the service needs to be available.

Sign in again after moving to another machine or OS.

## An extension prevents kernel startup {#an-extension-prevents-kernel-startup}

Use **Settings → Kernel & Advanced → Management and recovery** and choose **Restore bundled engine**. The confirmation lists the scope: it backs up relevant Pi configuration, enables recovery mode to skip third-party resources, and keeps projects, sessions and provider settings.

Let running tasks finish before recovery. Once startup works, check the original extensions one at a time.

## Report a problem {#report-a-problem}

Copy project information from **Settings → About & Updates**, then report to the relevant edition:

[![Version and Copy project information on the About page](/images/about-en.png)](/images/about-en.png)

*This demo runs from main source. Your installed build displays its own version and provenance.*

[Open an Umeko Desktop issue](https://github.com/umeiko/umeko-desktop/issues/new)

Include version and commit, OS and CPU, reliable steps, expected versus actual behavior, screenshots or a short recording, and relevant error details. For Linux UI problems include the desktop environment and X11 / Wayland. Remove keys, cookies, private conversations and project contents before posting publicly.
