# 主题与界面皮肤商店

用 `themes.list` 查询当前已安装桌面主题，用 `themes.catalog` 查询「界面皮肤商店」目录，用 `themes.repos` 查询已配置的界面皮肤仓库。内置 ID 包括 `white`（纯白）、`light`（草绿）、`dark`（深色）、`yanami`（海盐蓝）和 `lemon-yellow`（柠檬黄）。`themes.prompt` 返回完整制作指引。界面皮肤采用纯数据 JSON（以及可选预览图和聊天背景图 ZIP），不包含也不会执行任何 QML/JS/Python 脚本。

如果还想替换动画形象，请访问 [动画形象文档](characters.md)。

文件示例：

```json
{
  "format":"umeko-theme","version":1,
  "id":"moonlight","name":"月色","base":"dark",
  "author":"Umeko Studio","skinVersion":"1.0.0",
  "description":"深邃夜色界面皮肤",
  "tags":["深色","柔和"],
  "colors":{
    "bg":"#171A24","sidebar":"#1C2030","surface":"#252A3B",
    "ink":"#EDF0FF","muted":"#A6B0CF","accent":"#9CAFFF",
    "accentBg":"#343E64","button":"#718BDD","buttonText":"#FFFFFF"
  },
  "tokens":{
    "radiusScale":1.05,"surfaceStyle":"soft","density":"standard","sidebarOpacity":0.98
  }
}
```

`id` 仅含小写字母、数字、短横线，1–48 位，`name` 为 1–48 个字符。`base` 取一个内置 ID，继承其颜色和默认背景。`version` 支持整数 `1` 或 `2`（完全向后兼容旧版 15 色 `version: 1` 文件）。颜色都为 `#RRGGBB`。可覆盖 `bg`、`sidebar`、`surface`、`userBubble`、`hover`、`line`、`ink`、`muted`、`accent`、`accentBg`、`selectionBg`、`selectionText`、`button`、`buttonText`、`danger`。

可选扩展纯数据字段：

- 元数据：`englishName`、`author`、`skinVersion`、`description`、`tags`（最多 12 项）、`preview`（ZIP 根目录内的 PNG/JPG/WebP 预览图文件名，禁止路径或外链）。
- 安全界面 Token（`tokens`）：`radiusScale`（0.5–1.6）、`cardRadius`（4–24）、`controlRadius`（4–20）、`sidebarOpacity`（0.75–1.0）、`surfaceStyle`（`solid` / `soft` / `tinted`）、`density`（`compact` / `standard` / `comfortable`）、`fontFamily`（可选安全字体名）。
- 双态配色（`variants`）：可选 `light` 与 `dark` 子配色对象，供同一皮肤在浅色与深色之间切换。

写入本地 `.json` 文件，最多 64 KiB，然后：

```json
{"operation":"themes.import","arguments":{"path":"C:/work/moonlight.json"}}
```

导入会验证、保存并直接应用，主题选项实时出现。重复导入同一 id 更新主题，最多保存 32 个。自定义主题在选择/删除/导出操作中的 ID 是 `custom:moonlight`。

`themes.select` 传 `id` 立即切换；`themes.remove` 传自定义 `id` 移除；`themes.export` 可将自定义主题导出为可分享的 `.umeko-theme.json` 或 `.zip` 皮肤包（附带关联的预览图和背景图）：

```json
{"operation":"themes.export","arguments":{"id":"custom:moonlight","path":"C:/work/moonlight.zip"}}
```

## 界面皮肤商店与多仓库来源

在 **设置 → 外观 → 界面皮肤商店** 可浏览内置精选官方界面皮肤，并可接入符合 `umeko-theme-catalog` 规范的自定义或内网 Git / HTTPS 皮肤仓库（独立于角色/桌宠皮肤仓库）。也可用桌面操作查询和安装：

```json
{"operation":"themes.catalog","arguments":{"repoId":"official"}}
{"operation":"themes.installFromCatalog","arguments":{"repoId":"official","id":"paper-ink"}}
```

应用后在实际界面中检查文字、按钮、选中区域与背景的对比度，主题卡片缩略图只是预览。

## 设置聊天背景

先用 `wallpaper.get` 查询当前主题、背景设置及不透明度上限。返回的 `wallpaper.source` 是自定义图片的本地 URL，空字符串表示沿用主题默认背景。柠檬黄自带底图，自定义图片会优先显示。

可以使用用户提供的本机图片，或调用 `image_gen` 生成底图并取得本机产物路径。图片支持 PNG、JPG、WebP，文件小于 64 MiB 且尺寸不超过 6400 万像素。

```json
{"operation":"wallpaper.set","arguments":{"path":"C:/work/background.png","config":{"mode":"fill","opacity":32}}}
```

只改显示方式时可省略 `path`，在 `config` 中传需要修改的字段。`mode` 可选 `fill`（填充）或 `fit`（适应），`opacity` 为 0–35（百分比）或 `null`（自动），`zoom` 为 50–200（百分比），`offsetX` 和 `offsetY` 为 −1 至 1，`angle` 为 −180° 至 180°。

用 `wallpaper.reset` 恢复主题默认背景和显示参数。导入图片时，`wallpaper.set` 返回 `accepted` 和 `jobId`。用 `jobs.get` 的 `id` 查询，等状态变成 `done` 后，再用 `wallpaper.get` 核对生效结果。失败时查看任务错误。

## 用 ZIP 同时导入配色、预览图和背景

把一个主题 JSON（推荐 `*.umeko-theme.json`）放在 ZIP 根目录，可附带一张预览图（通过 `preview` 字段声明或命名为 `preview.png`）和/或一张聊天背景图。含背景图时可附 `wallpaper.json` 用上面的 `config` 格式固定不透明度和位置，也可附一份 README.txt 或 README.md。禁止任何脚本、QML、JS、Python、可执行文件或子目录。所有纯数据校验通过后才一起应用。

```json
{"operation":"themes.import","arguments":{"path":"C:/work/moonlight.zip"}}
```

ZIP 导入会返回任务 ID，处理完毕后用 `themes.list` 和 `wallpaper.get` 核对。也可在「设置 → 外观 → 导入主题」直接选择 ZIP。含背景图的 ZIP 会同时更新当前聊天背景；仅含配色或预览图的 ZIP 会保留当前聊天背景。
