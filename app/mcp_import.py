"""Localize MCP import results and prepare a preview safe for the Widget host."""
import re
from urllib.parse import urlsplit, urlunsplit

from .umeko_control import redacted


REFERENCE = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
HIDDEN = "••••"
TEXT = {
    "syntax": ("第 {line} 行第 {column} 列 JSON 格式有误：{details}", "Invalid JSON at line {line}, column {column}: {details}"),
    "name-required": ("这是一个服务器的配置，请给它起个名字（只能用字母、数字、- 和 _）",
                      "This is the configuration of one server. Give it a name (letters, digits, - and _ only)"),
    "name": ("服务器名「{name}」不合法：只能用字母、数字、- 和 _",
             'Server name "{name}" is not valid: use letters, digits, - and _ only'),
    "transport": ("服务器「{name}」需要 command（本地程序）或 url（远程地址）其中之一",
                  'Server "{name}" needs either command (a local program) or url (a remote address)'),
    "sse": ("服务器「{name}」使用旧的 SSE 传输，Pi 不支持。请换成它的 Streamable HTTP 地址，通常是把 /sse 改成 /mcp",
            'Server "{name}" uses the old SSE transport, which Pi does not support. Use its Streamable HTTP address instead, usually by changing /sse to /mcp'),
    "command-args": ("服务器「{name}」的 command 应只写程序名，参数放到 args 数组",
                     'For server "{name}", command should contain only the program name. Put the arguments in the args array'),
    "duplicate-global": ("全局配置里已有名为「{name}」的服务器。替换会覆盖原配置",
                         'A server named "{name}" already exists in the global configuration. Replacing it overwrites that entry'),
    "duplicate-project": ("当前项目配置里已有名为「{name}」的服务器。替换会覆盖原配置",
                          'A server named "{name}" already exists in the project configuration. Replacing it overwrites that entry'),
    "namespace": ("「{name}」与已有的「{existing}」在 Pi 里是同一个名字，请换一个",
                  '"{name}" and the existing "{existing}" are the same name in Pi. Choose another name'),
    "recovery": ("恢复模式下不加载 MCP 配置，请先关闭恢复模式",
                 "MCP configuration is not loaded in recovery mode. Turn off recovery mode first"),
    "timeout": ("「{name}」30 秒内没有响应。首次运行 npx/uvx 需要下载，可以点「重试」或「仍然添加」",
                '"{name}" did not respond within 30 seconds. The first npx/uvx run downloads the package. Choose Retry or Add anyway'),
    "stdio-failed": ("「{name}」启动失败：{details}", '"{name}" failed to start: {details}'),
    "failed": ("失败：{details}", "Failed: {details}"),
    "needs-auth": ("「{name}」需要登录，添加后在设置页的 MCP 服务器列表中登录",
                   '"{name}" requires sign-in. After adding it, sign in from the MCP server list in Settings'),
    "missing-env": ("配置引用了环境变量 ${{{variable}}}，但 Umeko 的环境中没有它。请先设置该环境变量后重启 Umeko",
                    "The configuration uses the environment variable ${{{variable}}}, which is not set for Umeko. Set it, then restart Umeko"),
    "vscode-input": ("配置中的 ${{input:…}} 是 VS Code 专用写法，请改成 ${{NAME}} 环境变量引用",
                     "${{input:…}} only works in VS Code. Replace it with an environment variable reference such as ${{NAME}}"),
    "shadow": ("项目中的配置会替换全局的同名配置", "The project configuration replaces the global server with the same name"),
    "literal-secret": ("建议改为 ${{NAME}} 引用环境变量", "Consider an environment variable reference such as ${{NAME}} instead"),
    "project-secret": ("项目文件可能被提交到 git", "Project files may be committed to git"),
    "deferred": ("当前任务结束后加载", "Loads when the current task ends"),
    "connecting": ("连接中", "Connecting"),
}


def issue_text(issue, english=False):
    code = issue.get("code")
    return TEXT.get(code, ("TODO-TEXT", "TODO-TEXT"))[bool(english)].format(**issue)


def _redacted_value(value):
    if isinstance(value, str) and REFERENCE.search(value):
        remainder = REFERENCE.sub("", value).strip()
        if not remainder or remainder.casefold() == "bearer":
            return value
        return HIDDEN + " " + " ".join(REFERENCE.findall(value))
    return HIDDEN


def _redacted_url(value):
    try:
        parts = urlsplit(value)
        if parts.scheme in ("http", "https"):
            host = parts.netloc.rsplit("@", 1)[-1]
            return urlunsplit((parts.scheme, host, parts.path, HIDDEN if parts.query else "",
                               HIDDEN if parts.fragment else ""))
    except ValueError:
        return HIDDEN
    return value


def redacted_mcp_config(config):
    result = redacted(config)
    if not isinstance(config, dict):
        return result
    for key in ("headers", "env"):
        if isinstance(config.get(key), dict):
            result[key] = {name: _redacted_value(value) for name, value in config[key].items()}
    for key in ("url", "cwd", "command"):
        if isinstance(result.get(key), str):
            result[key] = _redacted_url(result[key])
    if isinstance(result.get("args"), list):
        args = result["args"]
        for i, arg in enumerate(args):
            if not isinstance(arg, str):
                continue
            args[i] = _redacted_url(arg)
            if re.search(r"(?i)(?:^--|^/)[\w-]*(?:key|token|secret|password|authorization)(?:=|:|$)", arg):
                if "=" in arg or ":" in arg:
                    args[i] = re.split(r"[=:]", arg, maxsplit=1)[0] + "=" + HIDDEN
                elif i + 1 < len(args):
                    args[i + 1] = _redacted_value(args[i + 1])
    if isinstance(config.get("oauth"), dict) and "clientSecret" in config["oauth"]:
        result["oauth"]["clientSecret"] = _redacted_value(config["oauth"]["clientSecret"])
    return result


def public_mcp_check(checked, local, english):
    configs = {entry["name"]: redacted_mcp_config(entry["config"]) for entry in checked["entries"]}
    conflicts = [
        {"name": row["name"], "before": redacted_mcp_config(row["before"]),
         "message": issue_text({"code": "duplicate-project" if local else "duplicate-global", "name": row["name"]}, english)}
        for row in checked["conflicts"]
    ]
    probes = []
    for probe in checked.get("probes", []):
        state = probe["state"]
        code = "stdio-failed" if state == "failed" and probe["stdio"] else state
        detail = probe["detail"] or "TODO-TEXT"
        message = issue_text({"code": code, "name": probe["name"], "details": detail}, english)
        probes.append({"name": probe["name"], "state": state, "count": probe["count"], "message": message})
    return {"path": checked["path"], "configs": configs, "conflicts": conflicts, "probes": probes,
            "issues": list(dict.fromkeys(issue_text(issue, english) for issue in checked["issues"]))}
