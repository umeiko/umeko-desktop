# 主题、角色与外观 {#themes-characters}

## 先把文字调舒服 {#make-text-comfortable}

在 **设置 → 外观 → 语言与字号** 里，用「界面字体」选 TTF、OTF、TTC 或 OTC 文件。拖动字号滑块时先看示例里的中英文和数字，松手后应用到整个界面。若文字挤在一起，在 **快捷键设置 → 字号与视图** 查找重置字号的按键。

**设置 → 外观** 可切换简体中文和 English，调整 30%–200% 的文字大小。松手后自动保存。聊天内容、项目名和自定义供应商数据保持原文。

[![语言与字号设置](/images/appearance-zh.png)](/images/appearance-zh.png)

## 配色和角色分别选择 {#choose-colors-and-characters-separately}

主题负责颜色，主角色负责欢迎图、头像、回复互动、加载与接文件等美术。两者分别设置，切换主题时角色保持不变。

「海盐蓝」是一种配色，可以搭配任意主角色。在 **外观 → 形象与皮肤 → 主角色形象** 中选择内置形象或导入 ZIP 人设包。内置完整主角色包括八奈见、小鞠、温水佳树、马剃天爱星和鲸鱼娘，它们固定保留，随时可以切换回来。

「柠檬黄」使用黄色配色与叶绿高亮，并附带聊天背景。已设置自定义背景时会优先显示自定义图片。在 **外观 → 聊天背景 → 配置背景** 点击「恢复默认」再应用，即可显示主题底图。

「主角色形象」中可单独配置子智能体槽位。全局智能体在创建或设置时选择形象。温水和彦是子智能体候选。在同一页选择「桌面伴侣形象」更换桌宠，声线和人格在[桌宠与陪伴](./widgets#desktop-pet)中调整。

[![主题卡片、图标风格和聊天背景](/images/themes-zh.png)](/images/themes-zh.png)

*从「界面皮肤商店」挑选主题，再试试「单线」或「柔彩」图标。教程使用的[纯白主题](/examples/pure-white.umeko-theme.json)也可以下载导入。*

[![主角色选择和人设包导入](/images/characters-zh.png)](/images/characters-zh.png)

*内置角色可直接切换，底部可导入 ZIP 或导出人物制作 Skill。*

## 制作和导入主题 {#create-and-import-themes}

从外观设置复制「制作提示词」，或直接对 Agent 说：

> 生成一个纯白、低饱和绿色强调的主题，保证文字清晰，并应用它。保留当前角色。

导入 JSON 会立即应用配色，相同 ID 更新已有主题。也可以导入包含配色 JSON 和背景图的 ZIP，配色与聊天背景一起生效。让 Agent 查询或更换聊天背景时，可以请它读取 `umeko_desktop` 的 `themes` 指引。

## 制作人设包 {#create-character-packs}

角色窗口可导出人物制作 Skill。把它交给 Agent，准备透明图片、清单与可选台词后打包为 ZIP。导入时整包复制到用户目录，之后可以删除原始制作文件夹。

角色包由 JSON 和图片组成，所有资源都放在包内。详细格式与大小上限见[角色资源规范](https://github.com/umeiko/umeko-desktop/blob/main/docs/characters.md)。
