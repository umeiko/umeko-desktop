---
name: create-umeko-pet
description: 为 Umeko Desktop 制作可导入的桌面伴侣（桌宠）形象包，支持 1.0 帧动画桌宠（WebP/GIF/PNG）和 2.0 Live2D/2.5D 实时互动皮套 ZIP（含分层生图提示词、图集打包与验证）。
---

# 制作 Umeko 桌面伴侣（1.0 帧动画 & 2.0 Live2D/2.5D 皮套）

先确认用户想要的**角色外观、参考图与形态**：
- **1.0 桌宠（`version: 1`）**：适合已有透明循环 WebP/GIF/PNG 或想快速出图；按任务状态切换 `idle / thinking / working / waiting / done / error` 动画。
- **2.0 Live2D / 2.5D 桌宠（`version: 2` + `live`）**：推荐追求主播皮套级质感时使用。只需纯数据图集 `live/atlas.png` + `live/rig.json`（可选 `hit.png`、`faces.png`），**由 Umeko 宿主原生 Qt 6 RHI 着色器驱动**，导入即可自动获得：
  - 2.5D 转头视差、眼眶真蒙版与果冻眼高光、透发眉眼；
  - 呆毛/刘海/鬓发/后发/蝴蝶结/裙摆/四肢独立弹簧物理与拖拽悬空摆动；
  - 全屏柔和视线跟随、基于 `pet-speech` 声学包络的实时口型同步、分区点击反应；
  - 开启「为桌面伴侣注入人格」（Rust `pet-soul` 引擎）后自动联动实时情绪、泪滴、活力与负面情绪锁定。

详细字段与全部 54 个标准图层 ID 见 [references/live2d-format.md](references/live2d-format.md)。

---

## 一、2.0 Live2D / 2.5D 桌宠制作流程（强烈推荐四步法）

### 第 1 步：确定 1 张高质量基准原画（Golden Master）
- 生成或由用户提供 **1 张 1024×1024 或 1254×1254 透明背景全身 Q 版正面微 3/4 站姿原画 `reference.png`**（建议头身比约 1:1.6～1:2，默认 192px 下大眼睛与轮廓清晰可读，四周留约 10%–12% 透明边距，双脚平稳落地）。
- **先让用户确认这张静态原画**，未确认造型前不要急着拆层。

### 第 2 步：按「同画布剥离补全法」分层出图（严禁三条雷区！）

> **三条铁律（避免“拼凑感”与穿模）**
> 1. **禁止用代码/SVG 硬画五官！** 眉毛、眼白、虹膜、高光、上下睫毛、闭眼/笑眼睫毛、嘴型、腮红与微特效必须全部是与原画笔触一致的手绘透明 PNG。
> 2. **禁止在空白画布上把小零件放大孤立重画！** 每次调用生图工具都必须传入 `reference.png` 作为 Reference Image 1，严格锁定在**同一 1:1 画布坐标系与原画比例**下做「剥离与遮挡补全（Same-Canvas Peel & Inpaint）」，否则会出现粗黑死线、溜肩麻袋衣、香肠臂。
> 3. **禁止对有光影/3/4 透视的左右眼、双臂、双腿暴力水平镜像！** 保持统一光源左右独立出图。

#### 统一生图前缀（每次分层生图必带）
```text
Reference Image 1 is the exact 1:1 master character illustration.
CRITICAL REGISTRATION RULE: Keep the EXACT same 1:1 canvas framing, exact character scale, exact (x, y) placement, camera angle, lighting direction, variable hand-drawn line weight, and soft cel-shading palette as Reference Image 1.
DO NOT zoom in, DO NOT recenter, DO NOT rescale the extracted part to fill the canvas, and DO NOT thicken the outlines.
Every kept pixel must stay at its exact original (x, y) position from Reference Image 1 so all layers stack back together cleanly.
True transparent alpha background, zero drop shadow, zero outer glow, zero halo, zero text or border.
```

#### 推荐 6 批分层生图清单（均基于 `reference.png`）
1. **脸底与双耳 (`face_base`, `ear_l`, `ear_r`)**：移除所有头发、五官、腮红斜线与身体，平滑补全发际线内额头肤色；双耳可随后从脸底边缘剥出（仅切耳朵轮廓，勿带脸颊凸起）。
2. **前后分离头发 (`hair_back`, `hair_front` -> 拆分 `hair_bangs`, `hair_side_l`, `hair_side_r`, `hair_ahoge`)**：
   - `hair_back`：仅保留头后/肩后蓬松后发，补全脸后与脖后的深色发体；**务必清理发丝环内部的封闭白色镂空**，并在深色背景（`#181b22`）下验收无白边白洞！
   - `hair_front`：仅保留额前刘海、顶发高光、两侧贴脸鬓发与呆毛，脸部与身体位置完全透明镂空。
3. **衣身、下装与四肢 (`torso_blouse`, `skirt`, `sleeve_l/r`, `arm_l/r`, `leg_l/r`, `ribbon_bow`, `neck`)**：
   - 所有部件保留原画精巧比例；手臂拆为短袖与裸小臂（小臂顶端向上延伸 25px 圆帽藏入袖口内）；双腿顶部向上延伸 35px 藏入裙内；衣领后补圆润短脖颈（带柔和下巴阴影）。
   - 无裙子/无呆毛/无蝴蝶结/无袖子的角色直接省略对应图层即可，引擎自动跳过缺省层。
4. **眼睛精拆（核心灵魂！优先直接从 `reference.png` 精准提取，辅以局部补全）**：
   - 拆出左右独立 `sclera_l/r`（眼白兼 GPU 裁剪蒙版）、`iris_l/r`（完整椭圆纯色渐变虹膜，**去除白色主高光**并补全被上睫毛遮住的顶部弧线）、`highlight_l/r`（独立果冻眼高光）、`lash_upper_l/r`（主连通域完整上睫毛，剔除刘海碎点）、`lash_lower_l/r`（下眼角小点与下沿）。
   - 另生一张 2×2 透明表切出左右手绘闭合睫毛 `eye_shut_l/r` 与笑眼弯弧 `eye_happy_l/r`。
5. **手绘口型与微特效表**：
   - 3×2 透明表：柔和手绘张口笑 `mouth_open`、大笑 `mouth_wide`、小圆嘴 `mouth_oh`、猫嘴 `mouth_cat`、俏皮吐舌 `mouth_tongue`、委屈嘟嘴 `mouth_pout`（闭合微笑 `mouth_closed` 直接取自原画）。
   - 4×2 透明表：同画风手绘闪星 `fx_sparkle`、音符 `fx_music`、爱心 `fx_heart`、汗滴 `fx_sweat`、问号 `fx_question`、生气井号 `fx_anger`、星星眼叠片 `eye_star_l/r`。
6. **柔和腮红 (`blush_rosy`, `blush_marks`)**：
   - **重要防黑印规范**：生成模糊桃红光晕 `blush_rosy` 时，必须先在纯珊瑚粉 RGB（如 `(255, 134, 130)`）上**仅高斯模糊 Alpha 通道**，绝对不可在透明黑底 `(0,0,0,0)` 上直接模糊 RGBA，否则腮红边缘会出现灰黑脏印！

### 第 3 步：自动打包与 Gate 0 双底色验收
把所有对齐好的同画布透明图层 PNG（按标准图层 ID 命名）放入一个目录（如 `my-pet-layers/`），运行随 Skill 附带的脚本：

```bash
python scripts/pack_pet.py build-live my-pet-layers/ my-pet-pack/ \
  --id my-pet --name "我的伴侣" \
  --persona "开朗温柔，习惯用简短自然的一句话报喜或提醒。" \
  --zip my-pet.zip
```

脚本会自动完成：
1. 强制统一左右眼眶包围盒（`sclera` + `lash_upper` + `lash_lower` 共享同一 `rect`，确保眨眼与半睁眼像素级零错位、虹膜保持正圆不压扁）；
2. 自动打包单张 `live/atlas.png`（≤ 4096px，推荐 2048×2048）与 `live/rig.json`；
3. 自动生成 320×320 轮廓输入掩码 `live/hit.png` 与 `pet.json`（`version: 2`）；
4. 输出 `preview_light.png` 与 `preview_dark.png`（浅色 + 深色 `#181b22` 双底色静息合成图）。

**打包前必查 3 项**：
- 浅色底下与 `reference.png`（含缩放到 192px）神态、线宽、比例高度一致；
- 深色底 `#181b22` 下发丝镂空、发梢、衣服外缘零白洞、零白边；
- 腮红清透粉嫩，无灰黑脏印。

### 第 4 步：打包 1.0 桌宠或直接导入 Umeko Desktop
- 若制作 **1.0 帧动画桌宠**，将 `pet.json`（`version: 1`）与透明循环 WebP/GIF/PNG 放入同一目录后运行：
  ```bash
  python scripts/pack_pet.py pack my-pet-v1/ my-pet-v1.zip
  ```
- 给用户预览合成图与 ZIP 后，通过 `umeko_desktop` 导入并切换：
  ```json
  {"operation":"widgets.call","arguments":{"id":"desktop-pet","method":"importAppearance","arguments":{"path":"/absolute/path/my-pet.zip"}}}
  ```
  查询 `widgets.result` 确认完成后，再调用 `selectAppearance {"id":"my-pet"}`。
- 也可引导用户在「设置 → Agent → 插件管理 → 桌面伴侣 → 导入形象…」直接选择 ZIP 导入。

---

## 安全与约束提醒
- 桌面伴侣包是**纯数据包**，不要在 ZIP 中放 `.qsb` 着色器、`.qml`、`.js`、`.py` 或网页；2.0 桌宠的 GPU 着色器统一由 Umeko 宿主安全提供，导入时会自动丢弃所有未声明的非数据文件。
- `id` 使用 1–48 位小写字母、数字或短横线（以字母开头），不能与受保护内置形象（`yanami`、`komari`、`tiara`、`whale-girl`、`doubao`）或已安装形象重复。
