# Long-term memory with QuoteMem {#memory}

Enable memory in **Settings → Long-term memory (QuoteMem)** to carry preferences across chats. Memory is shared across projects. Keep repository-specific rules in that project’s instructions.

[![Long-term memory switch, component status, extraction model and vector retrieval settings](/images/memory-en.png)](/images/memory-en.png)

## Configure two model roles {#models}

| Setting | Purpose | Choice |
| --- | --- | --- |
| Memory extraction and review | Decide what to retain | A configured chat model that can answer a test prompt |
| Vector retrieval | Index information and retrieve it by meaning | The default embedding model, a specified embedding service or local Haidass embeddings |

1. Check both model choices. If following the default, check the account and dimensions under **Multimodal → Embedding model**.
2. Download the required components. The QuoteMem service and local embedding components are separate packages. Only local embeddings need the latter. See [local capabilities](/en/guide/local-capabilities) for availability.
3. Save, enable memory and wait for the service to become ready. Initial indexing may make several model calls. External services receive the relevant text and may charge for it.

Start with default privacy settings. Check whether keeping unredacted text locally is acceptable before enabling that option. Even with local embeddings, extraction can still use an external chat model.

## Verify a memory {#recall}

In a regular desktop conversation, send “Remember that I like weekly reports to start with conclusions, followed by action items.” After processing, start another chat and ask “How do I usually organize my weekly reports?”

Hover over your question. When memories were recalled or a forget request produced a receipt, open the memory icon to inspect it. You can inspect the full text supplied to the model. This preview history is bounded and clears on restart.

To remove the preference, ask “Forget my preference for weekly report order” and check the receipt. Switching memory off or deleting a chat leaves stored memories intact.

## Updates and troubleshooting {#updates}

- Changing the embedding account, model or dimensions selects a separate memory database. If memories seem to disappear, switch back to the original configuration.
- Use **Check for updates** for the installed service. Automatic updates cover stable patches within a major and minor series. Review the [release notes](https://github.com/QuoteMem/QuoteMem/releases) for migration requirements before switching series.
- After a new service passes readiness checks, Umeko cleans eligible older engines and cached downloads when idle. If startup fails, check the service version, model IDs and connectivity before making changes to your memory database.
