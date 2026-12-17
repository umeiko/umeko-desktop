# Umeko 桌面伴侣包格式规范（1.0 帧动画 & 2.0 Live2D/2.5D）

## 1. 两种版本总览（完全向后兼容）

| 特性 | 1.0 桌宠 (`version: 1`) | 2.0 Live2D/2.5D 桌宠 (`version: 2`) |
| --- | --- | --- |
| 驱动方式 | 多状态透明循环 WebP / GIF / 静态 PNG | 宿主原生 Qt 6 RHI 2.5D 网格变形 + 眼眶蒙版 + 二阶弹簧物理 |
| `states` 字段 | 必填（至少含 `idle`） | 可选（可省略，或仅放一张静态回退图 / `rareIdle` 彩蛋） |
| `live` 字段 | 可选（不填即为纯 1.0） | 必填（`rig`、`atlas` 必填，`hit`、`faces` 可选） |
| `pet-soul` 人格联动 | 支持对话与状态切换 | 完整支持 2.5D 实时表情同步、泪滴/躲泪、活力缩放、声学口型与全屏视线 |
| 安全模型 | 纯图像数据包 | 纯数据图集 + JSON，**绝不加载包内 `.qsb`/脚本/QML**，统一使用宿主内置着色器 |

---

## 2. `pet.json` 2.0 清单示例

```json
{
  "format": "umeko-pet",
  "version": 2,
  "id": "my-live-pet",
  "name": "我的 2.0 伴侣",
  "persona": "开朗温柔，喜欢用简短的一句话提醒进度。",
  "live": {
    "rig": "live/rig.json",
    "atlas": "live/atlas.png",
    "hit": "live/hit.png",
    "faces": "live/faces.png"
  },
  "dialogue": {
    "tap": ["嗯？叫我吗？"],
    "hover": ["我在这里看着呢。"],
    "drag": ["换个位置继续陪你。"]
  }
}
```

- `live.hit` 若省略，Umeko 在导入时会自动从 `atlas.png` + `rig.json` 的静息轮廓合成 `320×320` 透明掩码 `hit.png`。
- `live.faces` 为可选 `5×4` 表情缩略图（≤ 2048px）。
- `states` 可省略；若提供，须包含 `idle`，其余可选 `thinking / working / waiting / done / error`。
- 可选 `rareIdle: {"image": "...", "line": "..."}`（每轮待机固定 0.5% 概率触发）。

---

## 3. `rig.json`（`umeko-live25d` v1）格式规范

```json
{
  "format": "umeko-live25d",
  "version": 1,
  "canvas": [1254, 1254],
  "atlas": [2048, 2048],
  "contentTop": 0.072,
  "useAtlasOpenMouth": true,
  "pivots": {
    "head": [596, 735],
    "ground": [600, 1155],
    "held": [600, 680],
    "mouth": [588, 695],
    "tearL": [483, 657],
    "tearR": [693, 648]
  },
  "layers": [
    {
      "id": "face_base",
      "group": "face",
      "z": 50,
      "pivot": [594, 580],
      "depth": 0.0,
      "mode": 2,
      "anchorY": 0.5,
      "mesh": [16, 16],
      "atlasRect": [6, 6, 560, 540],
      "uv": [0.00293, 0.00293, 0.27344, 0.26367],
      "rect": [340, 200, 560, 540]
    }
  ]
}
```

### 字段限制（导入强校验）
- `rig.json` ≤ 256 KiB；`atlas.png` 为单帧静态 PNG/WebP，≤ 32 MiB，宽高 `1–4096` 且必须与 `rig.json` 的 `atlas` 一致。
- `canvas` 宽高须为 `256–2048` 整数（推荐正方形 `1024×1024` 或 `1254×1254`）。
- `layers` 1–96 项；每项 `mesh` 为 `[mx, my]`（`1–32` 整数）；`mode` 为 `0–5` 整数：
  - `0`：刚体/基础位姿
  - `1`：发丝物理摆动（`anchorY≈0.08` 固定发根；呆毛 `anchorY≈0.96` 固定底根）
  - `2`：脸廓 2.5D 球面转头变形
  - `3`：统一眼眶连续眨眼与笑眼拱起（`sclera_*`、`lash_upper_*`、`lash_lower_*` 必须共享同一 `rect`！）
  - `4`：眉毛/闭合嘴唇弧线弯折
  - `5`：衣物飘摆与四肢柔和微弯
- 若提供 `iris_l` 必须同时提供 `sclera_l`（`iris_r` 同理）。
- `useAtlasOpenMouth`：自定义角色若提供自己的 `mouth_open` 手绘图层，建议设为 `true`（未设时非八奈见角色只要包含 `mouth_open` 也会优先使用图集开口图）。
- ZIP 总计 ≤ 96 文件、解压后 ≤ 128 MiB、总像素 ≤ 2.2 亿；路径必须为干净包内相对路径，禁止 `..`、反斜杠、链接和加密压缩。

---

## 4. 标准图层 ID 清单（缺省可选图层会自动跳过）

### 核心推荐层（实现完整 2.5D 主播皮套体验）
| 图层 ID | 说明 | 推荐 `mode` / `anchorY` / `mesh` |
| --- | --- | --- |
| `hair_back` | 头后/肩后蓬松后发（需填补脸后体积，清理内部白洞） | `1 / 0.12 / [16,16]` |
| `leg_l`, `leg_r` | 左右独立腿脚（顶端延伸藏于裙/衣后） | `5 / 0.08 / [8,12]` |
| `arm_l`, `arm_r` | 左右独立小臂与手（顶端延伸藏于袖口内） | `5 / 0.10 / [8,10]` |
| `torso_blouse` | 上衣躯干 | `5 / 0.50 / [10,10]` |
| `neck` | 短圆润脖颈（藏于下巴与衣领后） | `0 / 0.50 / [4,4]` |
| `face_base` | 纯净无五官脸底（向上补全额头肤色） | `2 / 0.50 / [16,16]` |
| `sclera_l`, `sclera_r` | 左右眼白（兼 GPU 裁剪蒙版，与睫毛统一 `rect`） | `3 / 0.50 / [12,12]` |
| `iris_l`, `iris_r` | 左右纯色渐变虹膜（不含白色主高光） | `0 / 0.50 / [12,12]` |
| `highlight_l`, `highlight_r` | 独立果冻眼高光 | `0 / 0.50 / [8,8]` |
| `lash_upper_l`, `lash_upper_r` | 上睫毛（与 `sclera` 统一 `rect`） | `3 / 0.50 / [12,10]` |
| `lash_lower_l`, `lash_lower_r` | 下睫毛/眼角小点（与 `sclera` 统一 `rect`） | `3 / 0.50 / [10,8]` |
| `eye_shut_l`, `eye_shut_r` | 手绘闭眼睫毛 | `0 / 0.50 / [8,6]` |
| `eye_happy_l`, `eye_happy_r` | 手绘笑眼弧线 `^ ^` | `0 / 0.50 / [8,6]` |
| `brow_l`, `brow_r` | 左右眉毛（引擎自动叠加刘海下层 + 54% 透发上层） | `4 / 0.50 / [8,4]` |
| `mouth_closed`, `mouth_open`, `mouth_wide`, `mouth_oh` | 基础闭合与声学口型嘴部 | `closed: 4`, 其余 `0` |
| `hair_side_l`, `hair_side_r`, `hair_bangs` | 左右贴脸鬓发与额前刘海 | `1 / 0.08 / [12,16]` |

### 可选增强层（角色没有该特征时直接省略即可）
- **服饰与发型**：`skirt`（百褶裙/下摆）、`sleeve_l` / `sleeve_r`（短袖）、`ribbon_bow`（胸前蝴蝶结/领结）、`ear_l` / `ear_r`（独立双耳 2.5D 视差）、`hair_ahoge`（呆毛，`anchorY=0.96`）、`bangs_shadow`（刘海投影）。
- **表情加分项**：`blush_rosy`（纯粉 Alpha 模糊红晕）、`blush_marks`（腮红斜线）、`mouth_cat`（猫嘴）、`mouth_tongue`（吐舌）、`mouth_pout`（嘟嘴）、`eye_star_l/r`（星星眼叠片）。
- **手绘漫画微特效**：`fx_sparkle`、`fx_music`、`fx_heart`、`fx_sweat`、`fx_question`、`fx_anger`。
