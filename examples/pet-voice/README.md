# 桌面伴侣语音插件

把同目录的 `manifest.json` 和 `voice.py` 直接放在 ZIP 根目录。可在仓库根目录执行以下命令。

```sh
python -m zipfile -c soft-notes.zip examples/pet-voice/manifest.json examples/pet-voice/voice.py
```

在桌面伴侣设置打开「说话时有声音」，选择「导入 ZIP」，确认信任后会自动选用。移除时恢复「叽叽喳喳」。

- `apiVersion` 为 1。`id` 需以小写英文字母开头，仅使用小写字母、数字和连字符，最多 48 位。保留 `bibibobo` 和 `umeko`。`name` 用作显示名，最多 40 字。
- 插件入口为 `gen_voice(content, *args)`，按一次伴侣回复调用一次。`content` 是回复文本，`args[0]` 为含 `engine`、`voice`、`pitch` 和 `intervalMs` 的字典。菜单和鼠标交互不调用插件。
- 返回完整 WAV 的 `bytes`，PCM 16 位、单声道或双声道、8–96 kHz、最长 120 秒且不超过 16 MiB。ZIP 限 1 MiB，单文件限 512 KiB。每次运行限 30 秒。示例只使用标准库，安装时不会下载依赖。
- 插件在单独进程中以当前用户权限执行，有权读取文件和访问网络。仅导入已经审查、信任的代码。
