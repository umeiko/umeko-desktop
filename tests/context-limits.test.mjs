import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import {applyInputLimits, applyTurnLimit, reportedLimit} from "../runtime/context-recovery.mjs";

test("shared context refusal corpus", () => {
  for (const [errorMessage,, expected] of JSON.parse(readFileSync(new URL("./context-limit-cases.json", import.meta.url)))) {
    assert.equal(reportedLimit({errorMessage}), expected, errorMessage);
  }
});

test("input-only, total and group limits do not double charge output", () => {
  const settings = {getCompactionSettings:()=>({reserveTokens:16384,keepRecentTokens:20000}),
    applyOverrides({compaction}) { this.overrides=compaction.modelOverrides; }};
  applyInputLimits(settings, [
    {id:"both",contextWindow:65536,contextTotalLimit:131072,contextInputLimit:65536},
    {id:"input",contextWindow:65536,contextTotalLimit:0,contextInputLimit:65536},
    {id:"group",contextWindow:65536,contextTotalLimit:73728,contextInputLimit:65536},
    {id:"manual",contextWindow:32768}
  ]);
  const cap = (key,size) => size-settings.overrides["umeko/"+key].reserveTokens;
  assert.equal(cap("both",65536),65536);
  assert.equal(cap("input",65536),65536);
  assert.equal(cap("group",65536),57344);
  assert.ok(!settings.overrides["umeko/manual"]);
  const model={id:"test",provider:"umeko",contextWindow:131072,maxTokens:32768};
  const session={model,settingsManager:settings,agent:{state:{model}}};
  applyTurnLimit(session,32768);
  assert.equal(session.agent.state.model.contextWindow,32768);
  assert.equal(model.contextWindow,131072);
});
