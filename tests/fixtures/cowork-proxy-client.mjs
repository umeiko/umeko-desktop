import assert from "node:assert/strict";
import dns from "node:dns/promises";
import {readFileSync} from "node:fs";
import {syncBuiltinESMExports} from "node:module";
import {configureCoworkSubagents, coworkSubagentResources} from "../../runtime/cowork-subagents.mjs";
import {coworkTools} from "../../runtime/cowork-tools.mjs";
import {createPiWebNetwork} from "../../runtime/pi-web-network.mjs";

// Keep DNS and all HTTP traffic inside the fixture.
dns.lookup = async () => [{address:"10.1.2.3", family:4}];
syncBuiltinESMExports();
const options = JSON.parse(readFileSync(0, "utf8"));
const tools = new Map(), hooks = new Map();
const pi = {on(name, callback) { hooks.set(name, callback); }, registerTool(tool) { tools.set(tool.name, tool); }};
const child = {id:"researcher", tools:["web_fetch", "web_search"], skillPaths:[]};
configureCoworkSubagents([child], undefined, options);
coworkSubagentResources(child).extensionFactories[0].factory(pi);
coworkTools(pi, ["web_tools_config"], {...options, scope:options.coding, keepOtherTools:true});
const coding = createPiWebNetwork({...options, scope:options.coding});
const testUrl = "https://wiki.cowork.test/news";
const ctx = {hasUI:true, ui:{confirm:async (_, detail) => {
  assert.doesNotMatch(detail, /fake|TEST|password/);
  return true;
}}};
async function run(name, args, context = ctx) {
  const response = await tools.get(name).execute("call", args, undefined, undefined, context);
  assert.doesNotMatch(JSON.stringify(response), /fake|TEST|password@|tunnelKey|test-token/);
  return JSON.parse(response.content[0].text);
}
const configure = args => run("web_tools_config", args);
const fetchNews = () => run("web_fetch", {url:testUrl});
async function checkNews() {
  assert.equal((await fetchNews()).text, "Authorized news");
  assert.equal(await (await coding.fetch(testUrl)).text(), "Authorized news");
  await assert.rejects(coding.fetch("https://wiki.cowork.test/notice", {redirect:"manual"}), {stage:"notice"});
  if (options.search) {
    const feed = await run("web_search", {query:"robotics industry"});
    assert.equal(feed.results[0].title, "Robotics industry news");
  }
}
await assert.rejects(fetchNews(), /HTTP 407/);
await assert.rejects(run("web_search", {query:"robotics industry"}), /HTTP 407/);
const denied = await configure({testUrl});
assert.deepEqual(denied.diagnostic.steps.at(-1).authSchemes, ["ntlm", "basic"]);
assert.equal(denied.persisted, false);
const proxy = "TEST\\agent:fake%40password@" + new URL(options.endpoint).host;
await assert.rejects(run("web_tools_config", {proxy, testUrl}, {hasUI:false}), /approval/);
const notice = await configure({proxy, testUrl:"https://wiki.cowork.test/notice"});
assert.equal(notice.persisted, false);
assert.equal(notice.diagnostic.stage, "notice");
assert.equal(notice.diagnostic.steps.find(s => s.stage === "proxy").httpStatus, 200);
assert.equal((await configure({})).mode, "system");
if (process.platform === "win32") {
  const login = await configure({proxyAuth:"ntlm", testUrl});
  assert.equal(login.persisted, true);
  assert.equal(login.route.hasProxyCredentials, false);
  assert.equal(login.mode, "system");
  await checkNews();
}
const call = {type:"toolCall", id:"call", name:"web_tools_config", arguments:{proxy, testUrl}};
const {message} = hooks.get("message_end")({message:{role:"assistant", content:[call]}});
assert.doesNotMatch(JSON.stringify(message), /TEST|fake/);
assert.equal((await configure(message.content[0].arguments)).persisted, true);
await checkNews();
const failed = await configure({password:"bad", testUrl});
assert.equal(failed.persisted, false);
assert.equal((await fetchNews()).text, "Authorized news");
if (process.platform === "win32") {
  const integrated = await configure({proxyAuth:"ntlm", testUrl});
  assert.equal(integrated.diagnostic.ok, true, JSON.stringify(integrated));
  assert.equal(integrated.persisted, true);
  await checkNews();
}
await coding.close();
