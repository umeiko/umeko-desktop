// Desktop-only, per-conversation visibility. Native Pi exclusion removes tools
// from declarations, discovery and nested execution, including after /reload.
export function blockedToolNames(value) {
  return Array.isArray(value) ? [...new Set(value.filter(name => typeof name === "string" && name.length > 0 && name.length <= 256 && !/[*?\x00-\x20]/.test(name)))].slice(0, 4096) : [];
}

// Administrative inventory intentionally includes excluded definitions; it is
// returned only to the desktop, never to the model or a discovery tool.
export function toolInventory(session, nativeDefinitions, blocked) {
  const denied = new Set(blockedToolNames(blocked));
  const definitions = new Map(Object.values(nativeDefinitions).map(definition => [definition.name,
    { ...definition, sourceInfo: {path: "builtin:" + definition.name} }]));
  for (const {definition, sourceInfo} of session.extensionRunner.getAllRegisteredTools())
    definitions.set(definition.name, {...definition, sourceInfo});
  for (const tool of session.getAllTools()) definitions.set(tool.name, tool);
  const active = new Set(session.getActiveToolNames());
  return [...definitions.values()].map(tool => ({name:tool.name, description:tool.description,
    parameters:tool.parameters, exposure:tool.exposure || "direct", active:active.has(tool.name),
    visible:!denied.has(tool.name) && tool.exposure !== "hidden",
    source:tool.sourceInfo?.path || tool.sourceInfo?.kind || "Pi"}));
}

const directToolSearchTerms = new Map([
  ["audio_recognition", "voice speech audio recognition transcription transcribe ASR STT speech to text dictation 语音转写 语音识别 音频识别 语音转文字 听写"],
  ["voice_gen", "voice speech audio generation synthesis text to speech TTS narration read aloud 语音生成 语音合成 文字转语音 配音 朗读"],
  ["analyze_image", "image picture photo vision analysis visual understanding OCR 图像理解 图片分析 识图 看图 识字"],
  ["analyze_video", "video clip footage visual analysis video understanding 视频理解 视频分析 看视频 画面理解"],
  ["analyze_audio", "audio music voice tone sound analysis audio understanding 音频理解 音频分析 听音频 声音理解"],
  ["fast_decision", "decision router classify score noul choice fast judgment triage 快速决策 决策模型 分类 评分 路由 判断"],
  ["image_gen", "image picture photo generation text to image draw illustration 生图 图像生成 图片生成 文生图 画图"],
  ["video_gen", "video clip animation generation text to video 视频生成 生成视频 文生视频 动画"],
  ["scheduled_task", "time timer schedule scheduled task delay later countdown reminder remind alarm wake wakeup notification recurring recurrence repeat periodic interval daily weekly monthly weekday calendar deadline snooze follow-up check back run later in seconds minutes tomorrow clock  时间 定时 定时器 定时任务 计时 计时器 倒计时 闹钟 提醒 唤醒 通知 稍后 过一会儿 秒 分钟 几点 今日 明早 明天 到点 延时 延迟 周期 循环 重复 定期 每隔 每天 每日 每周 每月 星期 周一 周二 周三 周四 周五 周六 周日 几号 工作日 日历 下次 回来检查 跟进"],
]);

export function withDirectToolSearch(nativeExtension) {
  return pi => {
    const searchable = () => {
      const active = new Set(pi.getActiveTools());
      return new Set(pi.getAllTools().filter(tool => tool.exposure === "direct" &&
        active.has(tool.name) && directToolSearchTerms.has(tool.name)).map(tool => tool.name));
    };
    // Present searchable direct tools as candidates only inside the native ranker.
    // Their real exposure and active state stay unchanged.
    nativeExtension({
      getActiveTools() {
        const direct = searchable();
        return pi.getActiveTools().filter(name => !direct.has(name));
      },
      getAllTools() {
        const direct = searchable();
        return pi.getAllTools().map(tool => direct.has(tool.name)
          ? {...tool, exposure: "deferred", description: tool.description + "\n" + directToolSearchTerms.get(tool.name)}
          : tool);
      },
      setActiveTools(names) {
        const active = pi.getActiveTools();
        const additions = names.filter(name => !active.includes(name));
        if (additions.length) pi.setActiveTools([...active, ...additions]);
      },
      registerTool(definition) {
        pi.registerTool({
          ...definition,
          description: definition.description + "\nAlso finds already available Umeko media and scheduling tools by name or capability.",
          promptSnippet: "Find tools by name or capability and load deferred matches",
          async execute(...args) {
            const active = searchable();
            const result = await definition.execute(...args);
            const matches = result.details.loaded;
            const available = matches.filter(name => active.has(name));
            if (!available.length) return result;
            const tools = new Map(pi.getAllTools().map(tool => [tool.name, tool]));
            const entries = matches.map(name => {
              const description = tools.get(name)?.description.trim().split(/\r?\n/)[0] ?? "";
              return `- ${name} (${active.has(name) ? "already available" : "loaded for the next call"}): ${description}`;
            });
            return {
              content: [{type: "text", text: ["Matching tools:", ...entries].join("\n")}],
              details: {loaded: matches.filter(name => !active.has(name)), available},
            };
          },
        });
      },
    });
  };
}
