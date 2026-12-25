# 自定义主题与界面皮肤商店

如果还想替换动画形象，请访问 [动画形象文档](characters.md)。

内置主题为「纯白」（默认，蓝白配色）、「草绿」、「深色」、「海盐蓝」和「柠檬黄」。选择「柠檬黄」时，默认聊天背景会使用主题附带的原图。用户设置的聊天背景优先显示。

## 界面皮肤商店与多仓库来源

在 **设置 → 外观 → 主题** 点击 **界面皮肤商店**，可浏览内置精选的官方界面皮肤，按全部 / 浅色 / 深色 / 已安装筛选并搜索，一键安装、切换应用、更新、导出或卸载。

点击商店右上角的 **皮肤仓库**，可添加、启用/停用、刷新或移除自定义 / 内网 Git 皮肤仓库（支持 `https://`、`ssh://`、`git@host:owner/repo.git`）或 HTTPS 静态源。界面皮肤仓库独立于桌宠/角色皮肤仓库，客户端仅读取纯数据 JSON 配色、安全样式 Token 与光栅图片，绝不执行任何仓库脚本。

## 本地导入与一键导出

在 **设置 → 外观 → 导入主题** 选择 UTF-8 JSON 或主题 ZIP。导入后系统自动应用配色，选择含背景图的 ZIP 时同时应用随包附带的聊天背景。每张自定义主题卡片提供一键 **导出**（可导出为 `.umeko-theme.json` 或含预览图/背景图的 `.zip` 皮肤包）与删除按钮。导入相同 `id` 会更新原主题，删除当前主题会回到它的基础主题。主题随本机设置保存，重新启动后仍可使用。

点击旁边的 **制作提示词** 可复制完整规范、配色字段、示例和使用步骤，交给你自己的 AI 生成文件。也可以修改[可直接导入的月夜紫示例](../examples/themes/moon-violet.umeko-theme.json)。[完整制作提示词](../app/theme-prompt.txt)随客户端内置。

配色文件建议命名为 `主题名.umeko-theme.json`，大小最多 64 KiB。系统最多保存 32 个自定义主题。

| 字段 | 含义 |
| --- | --- |
| `format` / `version` | 固定为 `"umeko-theme"` / 整数 `1` 或 `2`（完全向后兼容旧版 `version: 1`） |
| `id` | 1–48 位小写字母、数字、短横线；首位为字母或数字 |
| `name` | 显示名称，1–48 个字符 |
| `base` | `white`（纯白）、`light`（草绿）、`dark`（深色）、`yanami`（海盐蓝）或 `lemon-yellow`（柠檬黄）；继承对应配色和默认背景 |
| `colors` | 覆盖所需颜色，使用不透明的 `#RRGGBB` |
| `author` / `skinVersion` / `description` / `tags` / `preview` | 可选纯数据元信息与 ZIP 根目录预览图文件名 |
| `tokens` | 可选安全界面参数：`radiusScale`（0.5–1.6）、`cardRadius`（4–24）、`controlRadius`（4–20）、`sidebarOpacity`（0.75–1.0）、`surfaceStyle`（`solid`/`soft`/`tinted`）、`density`（`compact`/`standard`/`comfortable`）、`fontFamily` |
| `variants` | 可选 `light` / `dark` 双态子配色对象 |

颜色字段：`bg`（页面）、`sidebar`（侧栏）、`surface`（卡片和浮层）、`userBubble`（用户气泡）、`hover`（悬停）、`line`（边框）、`ink`（正文）、`muted`（辅助文字及图标）、`accent`（强调）、`accentBg`（柔和强调背景）、`selectionBg` / `selectionText`（选区）、`button` / `buttonText`（主要按钮与文字图标）、`danger`（危险操作）。未指定的颜色沿用 `base`。

自定义配色沿用客户端布局与安全范围。以 `yanami` 为基础会保留内置八奈见背景和互动效果。以 `lemon-yellow` 为基础可搭配主题背景。按钮文字、图标和正文等与相应背景的对比度建议至少为 4.5:1。

## 预览图、背景图与 ZIP

ZIP 根目录放一个配色 JSON，可选附带预览图（通过 `preview` 字段声明或命名为 `preview.png`）与聊天背景图（PNG、JPG 或 WebP，背景图须小于 64 MiB 且像素数不超过 6400 万，预览图不超过 4 MiB 且 2048×2048 以内）。含背景图时可附 `wallpaper.json` 配置显示方式、透明度和位置，也可附一份 README。禁止任何脚本、QML、JS、Python 或可执行文件。单独导入 JSON 或不含背景图的 ZIP 时保留已设定的背景。

导入后的背景图保存为当前自定义聊天背景。可在「聊天背景 → 配置背景」调整，点「恢复默认」并应用后会回到所选主题的底图。也可让 Agent 通过 `umeko_desktop` 的 `help` 读取 `themes` 指引，完成图片生成、背景设置、商店查询、导出或 ZIP 导入。[操作示例](../runtime/umeko-docs/themes.md)
