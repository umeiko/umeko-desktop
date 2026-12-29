import { lookup } from "node:dns/promises";
import { registerHooks } from "node:module";
import { BlockList, isIP } from "node:net";
import { Agent, buildConnector, fetch as dispatchFetch } from "undici";
import { checkGatewayRedirect, desktopWebRoute, publicWebUrl, webCertificates, webDnsRoute, webToolPreferences } from "./cowork-tools.mjs";
import { proxyTunnel, webTlsOptions } from "./update-engine.mjs";

const syntheticDns = new BlockList();
syntheticDns.addSubnet("198.18.0.0", 15, "ipv4");
syntheticDns.addSubnet("2001:2::", 48, "ipv6");
let network;

function isLocalHost(host) {
  return /^(?:localhost|.*\.localhost|127(?:\.\d+){3}|\[::1\])$/i.test(host);
}

export function createPiWebNetwork(config, { lookupHost = lookup } = {}) {
  const desktopRoute = desktopWebRoute(config);
  const routeFor = async (url, signal) => {
    const [route, preferences] = await Promise.all([desktopRoute(url, signal), webToolPreferences(config, {}, signal)]);
    return webDnsRoute(route, preferences.proxyDns, url);
  };
  const dispatcher = new Agent({
    pipelining: 0,
    connect(options, callback) {
      const hostname = options.hostname;
      const address = isIP(hostname) === 6 ? "[" + hostname + "]" : hostname;
      const url = new URL(options.protocol + "//" + address + (options.port ? ":" + options.port : ""));
      const signal = AbortSignal.timeout(10000);
      async function connect() {
        const route = await routeFor(url, signal);
        const ca = await webCertificates(route.caFile);
        let socket;
        if (route.proxy) {
          const target = new URL(url);
          if (!route.proxyDns || target.protocol !== "https:") {
            const resolved = await lookupHost(hostname);
            target.hostname = resolved.family === 6 ? "[" + resolved.address + "]" : resolved.address;
          }
          try {
            socket = route.openTunnel ? await route.openTunnel(target, signal, 7000)
              : await proxyTunnel(new URL(route.proxy), target, signal, 7000, ca, {}, route.tlsVersion);
          } catch (error) {
            if (error.code === "PROXY_SSPI") throw error;
            if (error.proxyStatus === 407)
              throw new Error("Proxy authentication failed (HTTP 407). Offered: " + (error.authSchemes?.join(", ") || "unknown")
                + ". Diagnose this URL with web_tools_config and check proxyAuth in Umeko web network settings");
            throw new Error(error.proxyStatus
              ? "Proxy refused the connection (HTTP " + error.proxyStatus + ")"
              : "Could not connect to the configured proxy. Check the proxy address and trusted CA");
          }
          if (url.protocol === "http:") return callback(null, socket);
        }
        buildConnector({ca, timeout: 8000, ...webTlsOptions(route.tlsVersion)})({...options, httpSocket: socket}, (error, connected) => {
          if (error) socket?.destroy();
          callback(error, connected);
        });
      }
      connect().catch(error => callback(error, null));
    },
  });
  function legacyFetch(input, init) { return globalThis.fetch(input, init); }
  return {
    async fetch(input, init, extensionProxy) {
      const url = new URL(typeof input === "string" || input instanceof URL ? input : input.url);
      if (extensionProxy || !["http:", "https:"].includes(url.protocol) || isLocalHost(url.hostname) || init?.__proxy !== undefined)
        return legacyFetch(input, init);
      const signal = init?.signal ?? (input instanceof Request ? input.signal : undefined);
      const deadline = AbortSignal.timeout(5000);
      const route = await routeFor(url, signal ? AbortSignal.any([deadline, signal]) : deadline);
      if (route.mode === "system" && !route.proxy && !route.caFile && !route.dnsMode && route.tlsVersion !== "1.2")
        return legacyFetch(input, init);
      const request = input instanceof Request ? {
        method:input.method, headers:[...input.headers], body:input.body, duplex:input.duplex,
        signal:input.signal, redirect:input.redirect, credentials:input.credentials,
        cache:input.cache, integrity:input.integrity, keepalive:input.keepalive,
        mode:input.mode, referrer:input.referrer, referrerPolicy:input.referrerPolicy,
      } : {};
      try {
        const response = await dispatchFetch(url, {...request, ...init, dispatcher});
        const location = response.headers.get("location");
        try {
          if (response.redirected) checkGatewayRedirect(new URL(response.url));
          if (location && response.status >= 300 && response.status < 400)
            checkGatewayRedirect(new URL(location, url));
        } catch (error) {
          await response.body?.cancel();
          throw error;
        }
        return response;
      } catch (error) {
        if (error.cause?.message && !signal?.aborted)
          throw new Error("Umeko web network: " + error.cause.message, {cause: error});
        throw error;
      }
    },
    async proxyDns(url, extensionProxy, addresses = []) {
      if (extensionProxy !== undefined || url.protocol !== "https:" || isIP(url.hostname.replace(/^\[|\]$/g, "")) ||
          addresses.some(row => !syntheticDns.check(row.address, row.family === 6 ? "ipv6" : "ipv4"))) return false;
      try {
        publicWebUrl(url.href);
        const route = await routeFor(url, AbortSignal.timeout(4000));
        return Boolean(route.proxy && route.proxyDns);
      } catch {
        return false;
      }
    },
    close: () => dispatcher.destroy(),
  };
}

export const piWebFetch = (input, init, explicitProxy) =>
  network ? network.fetch(input, init, explicitProxy) : globalThis.fetch(input, init);
export const piWebProxyDns = (url, explicitProxy, addresses) => network?.proxyDns(url, explicitProxy, addresses);

export function installPiWebNetwork(config, onUnsupported = () => {}) {
  network = createPiWebNetwork(config);
  const imports = 'import { piWebFetch as umekoFetch, piWebProxyDns as umekoProxyDns } from ' +
    JSON.stringify(import.meta.url) + ";\nconst fetch = (input, init) => umekoFetch(input, init, hasScopedProxyDecision());\n";
  const resolver = /(\baddresses = await \(options\.lookup \?\? defaultLookup\)\(\w+\);\r?\n  } catch \(\w+\) \{\r?\n)/;
  const empty = /(?=  if \(addresses.length === 0\) throw new Error)/;
  const packageEntry = /\/node_modules\/pi-web-access\/dist\/index\.js$/i;
  const piPeers = new Set(["@earendil-works/pi-coding-agent", "@earendil-works/pi-tui", "typebox"]);
  const hooks = registerHooks({
    resolve(specifier, context, nextResolve) {
      // Pi normally provides these peer modules through jiti aliases. Native
      // ESM must use the same Pi modules when loading this bundled extension.
      return nextResolve(specifier, packageEntry.test(context.parentURL || "") && piPeers.has(specifier)
        ? {...context, parentURL:import.meta.url}
        : context);
    },
    load(url, context, nextLoad) {
      const loaded = nextLoad(url, context);
      if (loaded.format !== "module" || !loaded.source || !packageEntry.test(url)) return loaded;
      const source = typeof loaded.source === "string" ? loaded.source : Buffer.from(loaded.source).toString();
      if (!source.includes("async function validateRemoteUrl(") || !source.includes("function hasScopedProxyDecision(") ||
          !resolver.test(source) || !empty.test(source)) {
        onUnsupported();
        return loaded;
      }
      // Keep hostname, domain and IP checks in the extension. Permit proxy DNS
      // when there is no local answer or the VPN returned synthetic addresses.
      const adapted = source.replace(resolver, "$1    if (!options.lookup && await umekoProxyDns(url, proxy)) return url;\n")
        .replace(empty, "  if (!options.lookup && await umekoProxyDns(url, proxy, addresses)) return url;\n");
      return {...loaded, source: imports + adapted};
    },
  });
  return async () => {
    hooks.deregister();
    await network.close();
    network = undefined;
  };
}
