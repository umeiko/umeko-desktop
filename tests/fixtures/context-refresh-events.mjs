import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";

const pi = join(dirname(process.argv[1]), "node_modules/@earendil-works/pi-coding-agent/dist/index.js");
const { AgentSession } = await import(pathToFileURL(pi).href);
const subscribe = AgentSession.prototype.subscribe;
const getContextUsage = AgentSession.prototype.getContextUsage;
const listeners = new Set();
let refreshes;

AgentSession.prototype.subscribe = function (listener) {
  const unsubscribe = subscribe.call(this, listener);
  listeners.add(listener);
  return () => { listeners.delete(listener); unsubscribe(); };
};
AgentSession.prototype.getContextUsage = function (...args) {
  if (refreshes !== undefined) refreshes++;
  return getContextUsage.apply(this, args);
};

process.on("message", async event => {
  refreshes = 0;
  try {
    if (!listeners.size) throw new Error("No session subscribers");
    for (const listener of listeners) await listener(event);
    process.send({ refreshes });
  } catch (error) { process.send({ error: error.message }); }
  finally { refreshes = undefined; }
});
