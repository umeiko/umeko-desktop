# `umeko-pet-soul` (`native/pet-soul`)

面向 `umeko_desktop` 的纯 Rust 人格灵魂、情绪惯性、记忆巩固与内部事件门控核心库（`cdylib` + `rlib`）。

## 设计原则
- **零垃圾交互**：不含喂食、饥饿值、电子宠物养成数值，不含任何前端动画耦合。
- **Hook 范围严格收敛**：仅接入 **Umeko 内部会话/窗口事件** + **墙钟时间**（无 OS 键鼠钩子、无窗口抓取、无截屏）。
- **Zero-Label Context**：UI 展示的关系阶段与数值（`mood` / `energy` / `bond` / `stage_label`）与 LLM 提示词彻底隔离，模型只看到纯主观感受与客观事实。
- **厌恶态与情绪惯性硬锁**：`disgust` 触发时自动清空 `quick_replies`、重扣 `mood`/`bond` 并进入 `disgust_turns` 硬锁；误会未真正澄清前，代码层强制 `dMood <= 0`、`dBond <= 0`。
- **本地透明存储**：`SOUL.md`、`USER.md`、`memory.json`（含双字符 Bigram 去重与过期清理）、`thoughts.json`、`diary.json`、`episodes.json`、`state.json`，原子写盘。

## 构建与测试

```powershell
cd native/pet-soul
cargo test
cargo build --release
```

产物位于 `native/pet-soul/target/release/umeko_pet_soul.dll`（macOS: `libumeko_pet_soul.dylib`，Linux: `libumeko_pet_soul.so`）。复制到 `build/pet-soul/` 即可被 Python 包装层自动发现。

## 接入 Umeko（最小示例）

参考 [pet_soul.py](bindings/pet_soul.py)：

```python
from pet_soul import PetSoul

soul = PetSoul(data_dir=workspace_dir / "soul")

# 1. 在 app/controller_runtime.py 的 _finish_turn() 中上报 Umeko 任务事件
hook = soul.on_task_finished(
    session_id=record.key,
    title=record.title,
    elapsed_sec=int(elapsed),
    status="failed" if status == "error" else status,
    summary=last_text[:240],
)
if hook["triggered"]:
    # hook["gate"]["tier"] 为 "whisper_l1" 或 "speak"
    # 把 hook["prompt"]["system_prompt"] + hook["prompt"]["user_prompt"] 交给 Pi Global Agent
    raw_llm = call_pet_llm(hook["prompt"])
    outcome = soul.commit_reply(raw_llm, meta={"proactive": True, "trigger_label": hook["candidate"]["kind"]})

# 2. 定时心跳（如每 30s 触发一次，零 LLM 开销）
tick = soul.on_time_tick(umeko_active_recently=is_active, user_typing=is_typing, dnd=dnd_enabled)

# 3. 用户直接聊天（零标签系统提示词 + 厌恶硬锁 + 记忆自动提取）
prep = soul.prepare_chat(user_text)
raw_llm = call_pet_llm(system=prep["system_prompt"], user=user_text)
outcome = soul.commit_reply(raw_llm, meta={"proactive": False, "user_summary": user_text[:80]})
# outcome["reply"] => { inner_thought, action, emotion, bubbles, quick_replies, needs_retry }

# 4. 空闲期记忆巩固（Sleep-Time Consolidation）
sleep_prompt = soul.prepare_sleep(recent_transcript)
sleep_out = soul.commit_sleep(call_light_llm(sleep_prompt))
```
