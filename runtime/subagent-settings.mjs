// Reuse the community settings loader and honor explicit user concurrency policy.
// The desktop's default has no four-agent admission cap.
export * from "./node_modules/@gotgenes/pi-subagents/src/settings.ts";
import { SettingsManager as CommunitySettingsManager } from "./node_modules/@gotgenes/pi-subagents/src/settings.ts";
const finishedChildRetentionMinutes = 1;

export class SettingsManager extends CommunitySettingsManager {
  // Desktop has separate Stop actions for the main turn and each child.
  // Session shutdown still disposes the entire native subagent manager.
  get abortAllOnInterrupt() { return false; }

  load() {
    // 子会话结束后按时释放，消息记录从会话文件按需加载。
    this.consumedSessionRetentionMinutes = finishedChildRetentionMinutes;
    this.unconsumedSessionRetentionMinutes = finishedChildRetentionMinutes;
    const values = super.load();
    if (!Object.hasOwn(values, "maxConcurrent")) this.maxConcurrent = Number.MAX_SAFE_INTEGER;
    return values;
  }
}
