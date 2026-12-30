import { DEFAULT_AGENTS as upstream } from "./node_modules/@gotgenes/pi-subagents/src/config/default-agents.ts";

// Apply before the registry overlays custom agents, including overrides named Explore.
export const DEFAULT_AGENTS = new Map(upstream);
const explore = upstream.get("Explore");
DEFAULT_AGENTS.set("Explore", {
  ...explore,
  toolNames: [...new Set([...explore.toolNames, "symbol_outline", "find_references"])],
});
