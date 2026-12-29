# API proxy {#api-proxy}

The optional API proxy lets other clients request models through providers configured in Umeko. It runs separately from the local channel the embedded agent uses.

## Map models {#map-models}

Test the model in a chat first. Open **Settings → Models & Providers → Model mappings & options** or go to the mapping section in **API Proxy Service**. For example, give the same upstream ID the alias `review-test` on a test account and `review-main` on your regular account.

Select a provider and open its submenu to set model aliases. Return to configure other providers, then save all mappings. Public model aliases must be unique across accounts.

[![Model mappings inside a provider submenu](/images/model-mapping-en.png)](/images/model-mapping-en.png)

*Select a provider, then edit its model aliases. After saving mappings, start the service separately.*

## Copy connection details {#copy-connection-details}

Open **Settings → API Proxy Service**. The default port is `8787`, both protocol formats are enabled and LAN access is off.

1. Save mappings and create an API Key for the client.
2. Start the service and copy its OpenAI or Anthropic **Base URL**.
3. In the client, enter that address, the proxy API Key and the mapped model alias.

Clients use a Key created by the proxy. The upstream provider's own Key stays inside Umeko.

[![API proxy settings and copyable Base URLs](/images/api-proxy-en.png)](/images/api-proxy-en.png)

*Configure the connection and copy a Base URL after starting the service.*

## Local and LAN modes {#local-and-lan-modes}

With local defaults, use `http://127.0.0.1:8787/v1` for an OpenAI client or `http://127.0.0.1:8787` for Anthropic. Send a short message to `review-test`. For a path error, check whether the client adds a second `/v1`. Copy the URL again after a port change.

Local mode displays `127.0.0.1`. After saving LAN mode, copyable addresses use an available local IPv4 address. If none is available, Umeko shows a hint. Clients use a specific IP address. `0.0.0.0` is only the listening address.

Turn on LAN mode when another device on the network needs access, and check your OS firewall. LAN mode listens on all IPv4 interfaces over HTTP, so use it only on trusted networks. Clients always need a Key. Switching back to local mode restores loopback addresses.

## Manage Keys {#manage-keys}

The full key appears once after saving. Copy it into the client’s secret field. If you lose it, edit the entry, generate a replacement and update the client. To run the service automatically after sign-in, enable **Start API proxy at login** where available.

Use named Keys for separate clients and disable or revoke unused ones. To troubleshoot, check that the service is running, the port is reachable and the model alias matches, then verify the provider itself works in an Umeko conversation.
