import assert from "node:assert/strict";
import { once } from "node:events";
import { mkdtemp, readFile, readdir, realpath, rm } from "node:fs/promises";
import http from "node:http";
import https from "node:https";
import net from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { briefingEnvironment, coworkTools, desktopWebRoute, downloadCoworkPage, downloadResearchPdf, probeCoworkWeb, searchCoworkWeb } from "../runtime/cowork-tools.mjs";
import { createPiWebNetwork } from "../runtime/pi-web-network.mjs";

const fixture = new URL("fixtures/cowork-tls/", import.meta.url);
const caFile = fileURLToPath(new URL("ca.pem", fixture));
const key = await readFile(new URL("server-key.pem", fixture));
const cert = await readFile(new URL("server.pem", fixture));

async function listen(t, server) {
  const sockets = new Set();
  server.on("connection", socket => {
    sockets.add(socket);
    socket.once("close", () => sockets.delete(socket));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => new Promise(resolve => {
    server.close(resolve);
    for (const socket of sockets) socket.destroy();
  }));
  return server.address().port;
}

test("briefing uses a session-scoped Skill without exposing desktop credentials or adding tools", async t => {
  const port = await listen(t, http.createServer((req, res) => res.end('{"ok":true}')));
  const options = {gateway:`http://127.0.0.1:${port}/`, token:"private", cowork:{briefingSession:"session", webScope:"web"}};
  const env = await briefingEnvironment(options, {PATH:"fixture"}, true);
  assert.equal((await briefingEnvironment(options, {}, false)).UMEKO_BRIEFING_SESSION, undefined);
  assert.equal(env.UMEKO_BRIEFING_SESSION, "session");
  assert.ok(!Object.values(env).includes("private") && !Object.values(env).includes("web"));
  const names = [];
  coworkTools({on() {}, registerTool(tool) { names.push(tool.name); }},
    ["prepare_briefing_video", "render_briefing_video"], options);
  assert.ok(!names.some(name => name.endsWith("_briefing_video")));
});

test("Pi web access shares live DNS, authentication and CA settings without changing the model client", async t => {
  const tunnels = [];
  const authorization = "Basic " + Buffer.from("TEST\\web-user:fixture-secret").toString("base64");
  const target = https.createServer({key, cert}, async (req, res) => {
    assert.equal(req.headers["proxy-authorization"], undefined);
    if (req.url === "/orders.json") {
      res.writeHead(200, {"Content-Type":"application/json; charset=gbk"});
      return res.end(JSON.stringify({city:"杭州",total:100}));
    }
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    res.end(req.method === "POST" ? Buffer.concat(chunks) : "Web fixture");
  });
  const targetPort = await listen(t, target);
  const proxy = http.createServer();
  proxy.on("connect", (req, socket) => {
    tunnels.push(req.url);
    if (req.headers["proxy-authorization"] !== authorization)
      return socket.end('HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="fixture"\r\n\r\n');
    const upstream = net.connect(targetPort, "127.0.0.1", () => {
      socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      socket.pipe(upstream).pipe(socket);
    });
    socket.on("close", () => upstream.destroy());
    upstream.on("error", () => socket.destroy());
  });
  const proxyPort = await listen(t, proxy);
  let preferences = {proxyDns:"proxy", search:"papers"};
  let trusted = caFile;
  let credentials = "TEST%5Cweb-user:fixture-secret@";
  const gateway = http.createServer(async (req, res) => {
    if (req.url === "/v1/models") return res.end("Model fixture");
    assert.equal(req.headers.authorization, "Bearer test");
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const request = JSON.parse(raw);
    assert.equal(request.scope, "test");
    res.end(JSON.stringify(request.toolPreferences ? {ok:true, toolPreferences:preferences} :
      {ok:true, mode:"custom", proxy:"http://" + credentials + "127.0.0.1:" + proxyPort, caFile:trusted}));
  });
  const port = await listen(t, gateway);
  const base = "http://127.0.0.1:" + port + "/";
  const network = createPiWebNetwork({gateway:base, scope:"test", token:"test"},
    {lookupHost:async () => ({address:"192.168.44.7", family:4})});
  t.after(() => network.close());
  const url = new URL("https://wiki.cowork.test/");
  assert.equal(await network.proxyDns(url), true);
  assert.equal(await network.proxyDns(url, undefined, [{address:"198.18.1.2", family:4}]), true);
  assert.equal(await network.proxyDns(url, undefined, [{address:"192.168.0.2", family:4}]), false);
  assert.equal(await network.proxyDns(new URL("https://localhost/")), false);
  const response = await network.fetch(url, {method:"POST", body:"Network POST fixture"});
  assert.equal(await response.text(), "Network POST fixture");
  assert.equal(tunnels.at(-1), "wiki.cowork.test:443");
  let config;
  coworkTools({on(){}, registerTool(t){config=t;}}, ["web_tools_config"], {gateway:base,scope:"test",token:"test"});
  const query = {readUrl:new URL("orders.json",url).href};
  const receipt = JSON.parse((await config.execute("read",query)).content[0].text);
  assert.deepEqual(JSON.parse(receipt.text),{city:"杭州",total:100});
  assert.equal(receipt.status,200);
  assert.equal(receipt.persisted,false);
  assert.equal(tunnels.at(-1),"wiki.cowork.test:443");
  await assert.rejects(config.execute("mixed",{...query,mode:"direct"}),/alone/);
  preferences = {...preferences, proxyDns:"local"};
  assert.equal(await network.proxyDns(url), false);
  assert.equal(await (await network.fetch(url)).text(), "Web fixture");
  assert.equal(tunnels.at(-1), "192.168.44.7:443");
  trusted = "";
  await assert.rejects(network.fetch(url), /Umeko web network/);
  trusted = caFile;
  credentials = "";
  await assert.rejects(network.fetch(url), /HTTP 407/);
  assert.equal(await (await fetch(new URL("v1/models", base))).text(), "Model fixture");
});

test("research downloads a real PDF to its own directory and keeps existing reference files", async t => {
  const bytes = Buffer.from("%PDF-1.7\n%%EOF\n");
  const server = http.createServer((req, res) => {
    res.writeHead(200, {"Content-Type": "application/pdf"});
    res.end(req.url === "/paper.pdf" ? bytes : "<!doctype html><title>Not a PDF</title>");
  });
  const port = await listen(t, server);
  const proxy = http.createServer();
  proxy.on("connect", (_, socket) => {
    const upstream = net.connect(port, "127.0.0.1", () => {
      socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      socket.pipe(upstream).pipe(socket);
    });
    socket.on("close", () => upstream.destroy());
    upstream.on("error", () => socket.destroy());
  });
  const proxyPort = await listen(t, proxy);
  const folder = await realpath(await mkdtemp(join(tmpdir(), "study-pdf-")));
  t.after(() => rm(folder, {recursive: true}));
  const resolveRoute = async () => ({proxy: `http://127.0.0.1:${proxyPort}`});
  const lookupHost = async () => [{address: "192.168.44.7", family: 4}];
  const options = {resolveRoute, lookupHost};
  const first = await downloadResearchPdf("http://papers.test/paper.pdf", "Paper / 研究", folder, options);
  assert.equal(first.path, join(folder, "Paper - 研究.pdf"));
  assert.deepEqual(await readFile(first.path), bytes);
  assert.deepEqual(await downloadResearchPdf("http://papers.test/paper.pdf", "Paper / 研究", folder, options), first);
  await assert.rejects(downloadResearchPdf("http://papers.test/fake.pdf", "Fake", folder, options), {code: "NOT_PDF"});
  assert.equal((await readdir(folder)).length, 1);
});

test("research retries system-proxy routes and prefers the last verified route", async t => {
  const bytes = Buffer.from("%PDF-1.7\n%%EOF\n");
  const target = https.createServer({key, cert}, (req, res) => {
    res.writeHead(200, {"Content-Type":"application/pdf"});
    res.end(req.url === "/paper.pdf" ? bytes : "<html>Not a PDF</html>");
  });
  const targetPort = await listen(t, target);
  const proxy = http.createServer();
  const tunnels = [];
  proxy.on("connect", (req, socket) => {
    tunnels.push(req.url);
    if (req.url.startsWith("192.168.")) return socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
    const upstream = net.connect(targetPort, "127.0.0.1", () => {
      socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      socket.pipe(upstream).pipe(socket);
    });
    socket.on("close", () => upstream.destroy());
    upstream.on("error", () => socket.destroy());
  });
  const proxyPort = await listen(t, proxy);
  const folder = await realpath(await mkdtemp(join(tmpdir(), "study-pdf-routes-")));
  t.after(() => rm(folder, {recursive:true}));
  let preferredPdfRoute = "";
  const saved = [];
  const resolveRoute = async (_url, _signal, request) => {
    if (request.pdfRouteKey) {
      preferredPdfRoute = request.pdfRoute;
      saved.push(preferredPdfRoute);
    }
    return {proxy:`http://127.0.0.1:${proxyPort}`, mode:"system", caFile, pdfRouteKey:"key", preferredPdfRoute};
  };
  const options = {resolveRoute, lookupHost:async () => [{address:"192.168.44.7", family:4}]};
  const url = `https://wiki.cowork.test:${targetPort}`;
  await downloadResearchPdf(url + "/paper.pdf", "Paper", folder, options);
  assert.deepEqual(tunnels, [`192.168.44.7:${targetPort}`, `wiki.cowork.test:${targetPort}`]);
  await downloadResearchPdf(url + "/paper.pdf", "Paper", folder, options);
  assert.deepEqual(tunnels.slice(2), [`wiki.cowork.test:${targetPort}`]);
  assert.deepEqual(saved, ["proxy-dns", "proxy-dns"]);
  await assert.rejects(downloadResearchPdf(url + "/fake.pdf", "Fake", folder, options), {code:"NOT_PDF"});
  assert.equal(saved.length, 2, "HTML should never update the cached route");
});

test("Cowork fetches intranet sites without an allowlist and verifies the TLS host through a proxy", async t => {
  const headers = [], tunnels = [], routes = [];
  const target = https.createServer({key, cert}, (req, res) => {
    headers.push(req.headers);
    if (req.url === "/start") {
      res.writeHead(302, {Location: "/page"});
      return res.end();
    }
    if (req.url === "/downgrade" || req.url === "/reserved") {
      res.writeHead(302, {Location: req.url === "/reserved" ? "https://169.254.169.254/" : "http://wiki.cowork.test/"});
      return res.end();
    }
    if (req.url.startsWith("/notice")) {
      res.writeHead(403, {"Content-Type":"text/html; charset=utf-8"});
      const link = req.url === "/notice-only" ? "https://other.cowork.test/page" : "/page";
      return res.end('<a href="' + link + '"><span>已知悉</span>，继续访问</a>');
    }
    if (req.url === "/gateway-redirect") {
      res.writeHead(302, {Location: "http://gateway.cowork.test:9421/proxycontrolwarn/httpwarning_1234.html"});
      return res.end();
    }
    res.writeHead(200, {"Content-Type":"text/plain"});
    res.end("Enterprise notes");
  });
  const targetPort = await listen(t, target);
  let proxyStatus = 200;
  let challenge = 'Basic realm="test proxy"';
  const proxyCredentials = "Basic " + Buffer.from("FIXTURE\\test-user:fixture-password").toString("base64");
  const proxy = http.createServer();
  proxy.on("connect", (req, socket) => {
    tunnels.push([req.url, req.headers["proxy-authorization"]]);
    if (proxyStatus === 504) return socket.end("HTTP/1.1 504 Gateway Timeout\r\n\r\n");
    if (proxyStatus === 407 || req.headers["proxy-authorization"] !== proxyCredentials)
      return socket.end("HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: " + challenge + "\r\n\r\n");
    const upstream = net.connect(targetPort, "127.0.0.1", () => {
      socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      socket.pipe(upstream).pipe(socket);
    });
    upstream.on("error", () => socket.destroy());
    socket.on("close", () => upstream.destroy());
  });
  const proxyPort = await listen(t, proxy);
  const origin = `https://127.0.0.1:${targetPort}`;
  const url = new URL(origin + "/start");
  const literalDns = async () => [{address: "198.18.1.2", family: 4}, {address: "192.168.44.7", family: 4}];
  await assert.rejects(downloadCoworkPage(url.href), {code: "ADDRESS_DENIED"});

  url.hostname = "wiki.cowork.test";
  const options = {
    lookupHost:literalDns, steps:[],
    resolveRoute: async requested => {
      routes.push(requested.pathname);
      return {proxy:"http://FIXTURE%5Ctest-user:fixture-password@127.0.0.1:" + proxyPort, caFile, mode:"custom"};
    },
  };
  const result = await downloadCoworkPage(url.href, options);
  assert.equal(result.body, "Enterprise notes");
  assert.equal(result.url, url.origin + "/page");
  assert.deepEqual(routes, ["/start", "/page"]);
  assert.equal(tunnels[0][0], `192.168.44.7:${targetPort}`);
  assert.equal(tunnels[0][1], proxyCredentials);
  assert.equal(headers[0].host, url.host);
  assert.equal(headers[0]["proxy-authorization"], undefined);
  assert.deepEqual(options.steps.slice(0, 4).map(step => [step.stage, step.status]),
    [["dns","ok"], ["proxy","ok"], ["tls","ok"], ["http","ok"]]);

  const mismatch = new URL(url.href);
  mismatch.hostname = "other.cowork.test";
  await assert.rejects(downloadCoworkPage(mismatch.href, options), {stage:"tls", code:"ERR_TLS_CERT_ALTNAME_INVALID"});
  await assert.rejects(downloadCoworkPage(url.href, {...options,
    resolveRoute:async requested => ({...await options.resolveRoute(requested), caFile:""})}), {stage:"tls"});
  await assert.rejects(downloadCoworkPage(url.origin + "/downgrade", options), {code:"TLS_DOWNGRADE"});
  await assert.rejects(downloadCoworkPage(url.origin + "/reserved", options), {code:"ADDRESS_DENIED"});
  const beforeGateway = tunnels.length;
  await assert.rejects(downloadCoworkPage(url.origin + "/gateway-redirect", options),
    {code:"NETWORK_NOTICE_HTTP_REDIRECT"});
  assert.equal(tunnels.length, beforeGateway + 1, "recognize the warning from Location without requesting it");

  const noticeUrl = url.origin + "/notice";
  await assert.rejects(downloadCoworkPage(noticeUrl, options), {stage:"notice", code:"NETWORK_NOTICE"});
  await assert.rejects(downloadCoworkPage(noticeUrl, {...options, purpose:"pdf"}), {code:"NETWORK_NOTICE"});
  await assert.rejects(downloadCoworkPage(noticeUrl, {...options, confirmNotice:async () => false}),
    {code:"NETWORK_NOTICE_DECLINED"});
  const prompts = [];
  const confirmNotice = async origin => { prompts.push(origin); return true; };
  const confirmed = await downloadCoworkPage(noticeUrl, {...options, confirmNotice});
  assert.equal(confirmed.body, "Enterprise notes");
  assert.deepEqual(prompts, [url.origin]);
  await assert.rejects(downloadCoworkPage(url.origin + "/notice-only", {...options, confirmNotice}),
    {code:"NETWORK_NOTICE"});
  assert.deepEqual(prompts, [url.origin]);

  const fakeDns = async () => [{address:"198.18.0.22",family:4},{address:"::ffff:0:c612:16",family:6},
    {address:"2001:2::a4",family:6}];
  const fallback = {...options, lookupHost:fakeDns, steps:[],
    resolveRoute:async requested => ({...await options.resolveRoute(requested), proxyDns:true})};
  assert.equal((await downloadCoworkPage(url.origin + "/page", fallback)).body, "Enterprise notes");
  assert.equal(tunnels.at(-1)[0], url.host);
  assert.equal(fallback.steps[0].viaProxy, true);
  await downloadCoworkPage(url.origin + "/page", {...fallback, lookupHost:literalDns});
  assert.equal(tunnels.at(-1)[0], url.host, "explicit proxy DNS also applies when system DNS returns an address");
  await assert.rejects(downloadCoworkPage(url.href, {...fallback,
    resolveRoute:async () => ({proxy:"", mode:"system", proxyDns:true})}), {code:"PROXY_DNS_ROUTE"});

  proxyStatus = 407;
  const initialTunnels = tunnels.length;
  await assert.rejects(downloadCoworkPage(url.href, options), {stage:"proxy", code:"PROXY_AUTH"});
  assert.equal(tunnels.length, initialTunnels + 1, "must not retry or silently switch to direct access");
  const noCredentials = {...options,
    resolveRoute:async () => ({proxy:"http://127.0.0.1:" + proxyPort, caFile, mode:"system"})};
  const unauthenticated = await probeCoworkWeb({...noCredentials, url:url.href});
  assert.equal(unauthenticated.code, "PROXY_AUTH");
  assert.match(unauthenticated.message, /Enter the proxy address, domain username and password/);
  assert.deepEqual(unauthenticated.steps.at(-1).authSchemes, ["basic"]);
  challenge = "Negotiate secret-from-proxy, NTLM";
  const integratedOnly = await probeCoworkWeb({...noCredentials, url:url.href});
  assert.equal(integratedOnly.code, "PROXY_AUTH_SCHEME");
  assert.deepEqual(integratedOnly.steps.at(-1).authSchemes, ["negotiate", "ntlm"]);
  assert.doesNotMatch(JSON.stringify(integratedOnly), /secret-from-proxy|fixture-password/);
  proxyStatus = 504;
  await assert.rejects(downloadCoworkPage(url.href, options), {stage:"proxy", code:"PROXY_HTTP_504"});
});

test("TLS compatibility identifies handshake failures and still verifies the peer", async t => {
  const port = await listen(t, https.createServer({key, cert, minVersion:"TLSv1.3"}, (_, res) => res.end("ok")));
  const probe = (tlsVersion, host = "wiki.cowork.test") => probeCoworkWeb({
    url:"https://" + host, lookupHost:async () => [{address:"10.1.1.1", family:4}],
    resolveRoute:async () => ({mode:"system", proxy:"http://proxy.test", caFile, tlsVersion,
      openTunnel:async () => net.connect(port, "127.0.0.1")}),
  });
  const automatic = await probe("auto");
  assert.equal(automatic.ok, true);
  assert.equal(automatic.steps.find(s => s.stage === "tls").tlsVersion, "TLSv1.3");
  const limited = await probe("1.2");
  assert.equal(limited.stage, "tls");
  assert.equal(limited.steps.at(-1).status, "error");
  assert.equal(limited.steps.some(s => s.stage === "http"), false);
  assert.equal((await probe("auto", "other.cowork.test")).code, "ERR_TLS_CERT_ALTNAME_INVALID");
});

test("redirects and DNS never widen scope or downgrade TLS", async () => {
  const lookups = [];
  const result = await probeCoworkWeb({url:"https://docs.corp.test", lookupHost: async host => {
    lookups.push(host);
    return [{address:"198.18.0.22",family:4}];
  }});
  assert.equal(result.code, "VPN_SYNTHETIC_DNS");
  assert.deepEqual(lookups, ["docs.corp.test"]);
  await assert.rejects(downloadCoworkPage("https://docs.corp.test:8443", {purpose:"search"}), {code:"SEARCH_ORIGIN"});
  await assert.rejects(downloadCoworkPage("https://www.bing.com/search", {
    purpose:"search", lookupHost:async () => [{address:"198.18.0.22",family:4}],
    resolveRoute:async () => ({proxy:"", mode:"system", proxyDns:true}),
  }), {code:"PROXY_DNS_ROUTE"});
});

test("the authenticated desktop route helper passes settings without returning secrets in probe diagnostics", async t => {
  const calls = [];
  let toolPreferences = {proxyDns:"desktop", search:"auto"};
  const port = await listen(t, http.createServer(async (req, res) => {
    let raw = "";
    for await (const chunk of req) raw += chunk;
    const payload = JSON.parse(raw);
    calls.push({path:req.url, auth:req.headers.authorization, payload});
    if (payload.toolPreferences) {
      toolPreferences = {...toolPreferences, ...payload.toolPreferences};
      res.end(JSON.stringify({ok:true, toolPreferences}));
    } else {
      res.end(JSON.stringify({ok:true, proxy:"http://user:fixture-password@127.0.0.1:1", mode:"system", caFile:""}));
    }
  }));
  const opts = {scope:"scope-fixture", gateway:`http://127.0.0.1:${port}/`, token:"test-token"};
  const target = new URL("https://docs.corp.test");
  await desktopWebRoute(opts)(target, AbortSignal.timeout(2000));
  assert.deepEqual(calls[0], {
    path:"/umeko/cowork-web-route", auth:"Bearer test-token", payload:{scope:"scope-fixture",url:target.href},
  });
  const result = await probeCoworkWeb({...opts, url:target.href, lookupHost: async () => [{address:"1.1.1.1",family:4}]});
  assert.equal(result.stage, "proxy");
  assert.equal(JSON.stringify(result).includes("fixture-password"), false);

  const register = () => {
    const tools = new Map();
    coworkTools({on() {}, registerTool(tool) {tools.set(tool.name, tool);}}, ["web_tools_config", "web_search"], opts);
    return tools;
  };
  const worker = register();
  const configure = async (tools, args) =>
    JSON.parse((await tools.get("web_tools_config").execute("config", args)).content[0].text);
  const configured = await configure(worker, {proxyDns:"proxy", search:"papers", testUrl:target.href});
  assert.deepEqual(configured.route, {mode:"system", proxy:true, proxyDns:true, customCA:false, hasProxyCredentials:true});
  assert.equal(configured.search, "auto");
  assert.equal(configured.diagnostic.ok, false);
  assert.equal((await configure(worker, {})).proxyDns, "desktop");
  assert.equal((await configure(register(), {})).proxyDns, "desktop");
  assert.equal((await configure(worker, {proxyDns:"proxy", search:"papers"})).persisted, true);
  assert.equal((await configure(register(), {})).proxyDns, "proxy");
  assert.equal(JSON.stringify(configured).includes("fixture-password"), false);
});

test("briefing requires completed parent probes, not two successful web services", async t => {
  let revision = "a";
  let offline = false;
  const port = await listen(t, http.createServer(async (req, res) => {
    for await (const _ of req) { /* drain */ }
    res.end(JSON.stringify({ok:!offline, toolPreferences:{proxyDns:"desktop", search:"auto", revision}}));
  }));
  const callbacks = new Map(), tools = new Map();
  const pi = {
    registerTool(tool) { tools.set(tool.name, tool); },
    on(name, handler) { callbacks.set(name, [...(callbacks.get(name) || []), handler]); },
  };
  coworkTools(pi, ["subagent", "get_subagent_result", "web_search", "web_fetch", "web_tools_config"],
    {scope:"fixture", token:"fixture", gateway:`http://127.0.0.1:${port}/`, briefingWebAgents:["researcher"]});
  async function emit(name, event) {
    for (const handler of callbacks.get(name) || []) {
      const result = await handler(event);
      if (result?.block) return result;
    }
  }
  const delegate = (role = "researcher") => emit("tool_call", {toolName:"subagent", input:{subagent_type:role}});
  const outcome = (toolName, value, isError = false) =>
    ({toolName, content:[{type:"text", text:JSON.stringify(value)}], isError});
  const finish = (...toolResults) => emit("turn_end", {toolResults});
  const search = outcome("web_search", {results:[{title:"Robotics news", url:"https://wiki.cowork.test/news"}]});
  const article = outcome("web_fetch", {text:"A new robot was released today."});
  await emit("agent_start");
  assert.equal((await delegate()).block, true);
  assert.equal(await delegate("reviewer"), undefined);
  assert.equal(await emit("tool_call", {toolName:"get_subagent_result"}), undefined);
  await tools.get("web_tools_config").execute("inspect", {});
  await finish(outcome("web_tools_config", {diagnostic:{ok:true}}), outcome("web_search", {results:[]}));
  assert.match((await delegate()).reason, /web_fetch/);
  await finish(article);
  assert.equal(await delegate(), undefined, "empty search with readable source");
  await emit("message_start", {message:{role:"user"}});
  await finish(article);
  assert.match((await delegate()).reason, /web_search/);
  await finish(search, outcome("web_fetch", {text:"HTTP 407"}, true));
  assert.equal(await delegate(), undefined, "fetch error allows a permitted alternative");
  await finish(outcome("web_fetch", {text:"  "}));
  assert.equal(await delegate(), undefined);
  await emit("agent_start");
  await finish(outcome("web_search", {}, true), outcome("web_fetch", {}, true));
  await finish(outcome("web_tools_config", {diagnostic:{ok:false}, persisted:false}));
  assert.equal(await delegate(), undefined, "failed diagnostics must not cause an endless retry");
  offline = true;
  await finish(outcome("web_tools_config", {}, true));
  assert.equal(await delegate(), undefined, "desktop preference lookup unavailable");
  offline = false;
  await finish(search);
  await finish(article);
  assert.equal(await delegate(), undefined);
  assert.equal(await delegate(), undefined, "parallel researchers share the completed checks");
  revision = "b";
  assert.equal((await delegate()).block, true, "a desktop edit invalidates the previous result");
  await finish(search, article);
  assert.equal(await delegate(), undefined);
  await finish(outcome("web_tools_config", {persisted:true}));
  assert.equal((await delegate()).block, true);
  await finish(search, article);
  await emit("agent_start");
  assert.equal((await delegate()).block, true, "a new edition must verify the network again");
});

test("disabled parent tools do not become impossible briefing prerequisites", async () => {
  for (const probes of [[], ["web_search"], ["web_fetch"]]) {
    const handlers = [];
    coworkTools({on:(event, fn) => handlers.push([event, fn]), registerTool() {}},
      ["subagent", ...probes], {briefingWebAgents:["researcher"]});
    async function emit(name, payload) {
      for (const [event, fn] of handlers) {
        if (event === name && (await fn(payload))?.block) return true;
      }
      return false;
    }
    const blocked = () => emit("tool_call", {toolName:"subagent", input:{subagent_type:"researcher"}});
    assert.equal(await blocked(), probes.length > 0);
    await emit("turn_end", {toolResults:probes.map(toolName => ({toolName, isError:true}))});
    assert.equal(await blocked(), false);
  }
});

test("technical searches rank the original paper and reject unrelated acronym matches", async () => {
  const query = "TIGER（生成式检索推荐经典算法）";
  const paper = "Recommender Systems with Generative Retrieval";
  const academicFixture = {download:async (raw, {purpose}) => {
    assert.equal(purpose, "papers");
    const url = new URL(raw);
    assert.equal(url.origin, "https://export.arxiv.org");
    assert.equal(url.searchParams.get("search_query"), 'ti:"generative retrieval" AND all:recommend*');
    return {body:"<feed>" +
      "<entry><title>Tiger population estimates</title><id>http://arxiv.org/abs/1001.00001</id><summary>Habitat loss</summary></entry>" +
      "<entry><title>Bridging Search and Recommendation in Generative Retrieval: Does One Task Help the Other?</title><id>http://arxiv.org/abs/2410.16823v1</id><summary>Joint search and recommendation</summary></entry>" +
      "<entry><title>" + paper + "</title><id>http://arxiv.org/abs/2305.05065v3</id><summary>A novel approach to recommendation</summary></entry>" +
      "</feed>"};
  }};
  const journals = await searchCoworkWeb({query}, academicFixture);
  assert.equal(journals.provider, "arXiv");
  assert.deepEqual(journals.results.map(({title, url}) => [title, url]),
    [[paper, "https://arxiv.org/abs/2305.05065v3"],
      ["Bridging Search and Recommendation in Generative Retrieval: Does One Task Help the Other?", "https://arxiv.org/abs/2410.16823v1"]]);
  const expanded = await searchCoworkWeb({
    query:"TIGER Recommender Systems with Generative Retrieval semantic IDs RQ-VAE",
  }, academicFixture);
  assert.deepEqual(expanded.results, journals.results);
  const web = await searchCoworkWeb({query, scope:"web"}, {download:async (raw, {purpose}) => {
    assert.equal(purpose, "search");
    assert.match(new URL(raw).searchParams.get("q"), /tiger generative retrieval recommend/);
    return {body:"<rss><channel>" +
      "<item><title>Tiger populations</title><link>https://example.org/tigers</link><description>Wild cats</description></item>" +
      "<item><title>" + paper + "</title><link>https://arxiv.org/abs/2305.05065</link><description>Recommendation with semantic IDs</description></item>" +
      "</channel></rss>"};
  }});
  assert.deepEqual(web.results.map(({title}) => title), [paper]);
});

test("an HTML challenge is not an empty search feed", async () => {
  const query = "robotics";
  for (const scope of ["web", "papers"]) {
    const download = async () => ({body:"<html><title>Verification required</title></html>"});
    await assert.rejects(searchCoworkWeb({query, scope}, {download}), {code:"SEARCH_FORMAT"});
  }
  const empty = await searchCoworkWeb({query}, {download:async () => ({body:"<rss><channel/></rss>"})});
  assert.deepEqual(empty.results, []);
});

test("commerce and semantic-ID queries use paper search and ignore single-word matches", async () => {
  const title = "Evaluating Semantic-ID Tokenizers for Product Retrieval";
  const query = "e-commerce product tokenizer semantic ID Amazon";
  const result = await searchCoworkWeb({query}, {download:async (url, {purpose}) => {
    assert.equal(purpose, "papers");
    assert.match(new URL(url).searchParams.get("search_query"), /"semantic id".*"amazon"/);
    return {body:"<feed>" +
      "<entry><title>The Letter E</title><id>http://arxiv.org/abs/1001.00001</id><summary>Letter, not a product.</summary></entry>" +
      "<entry><title>" + title + "</title><id>http://arxiv.org/abs/1001.00002</id><summary>Tests on Amazon products.</summary></entry>" +
      "</feed>"};
  }});
  assert.deepEqual(result.results.map(row => row.title), [title]);
});

test("proxy failures name the hop that failed", async t => {
  const target = "https://docs.corp.test/page";
  const lookupHost = async () => [{address:"1.1.1.1", family:4}];
  const closed = http.createServer();
  const closedPort = await listen(t, closed);
  await new Promise(resolve => closed.close(resolve));
  await assert.rejects(downloadCoworkPage(target, {lookupHost,
    resolveRoute:async () => ({proxy:`http://user:fixture-password@127.0.0.1:${closedPort}`, mode:"system"})}),
  error => error.stage === "proxy" && error.code === "ECONNREFUSED"
    && error.message === `Could not connect to the proxy at 127.0.0.1:${closedPort} (ECONNREFUSED). Check that the proxy program is running`);

  const refusing = http.createServer();
  refusing.on("connect", (_req, socket) => socket.end("HTTP/1.1 502 Bad Gateway\r\n\r\n"));
  const refusingPort = await listen(t, refusing);
  await assert.rejects(downloadCoworkPage(target, {lookupHost,
    resolveRoute:async () => ({proxy:`http://127.0.0.1:${refusingPort}`, mode:"system"})}),
  {stage:"proxy", code:"PROXY_HTTP_502", message:"The proxy could not establish a connection to the target (HTTP 502)"});

  const silent = http.createServer();
  silent.on("connect", () => {});
  const silentPort = await listen(t, silent);
  await assert.rejects(downloadCoworkPage(target, {lookupHost,
    resolveRoute:async () => ({proxy:`http://127.0.0.1:${silentPort}`, mode:"system"})}),
  {stage:"proxy", code:"ETIMEDOUT", message:`The proxy at 127.0.0.1:${silentPort} did not connect to the target within 7 seconds`});

  await assert.rejects(downloadCoworkPage(target, {lookupHost,
    resolveRoute:async () => ({proxy:"http://[not-a-host", mode:"manual"})}),
  {stage:"proxy", code:"PROXY_URL", message:"The proxy address is not a valid URL. Check the proxy in Cowork network settings"});
});
