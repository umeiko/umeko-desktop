//! Text-only policy for first-message conversation titles.
pub fn input(text: &str) -> String {
    let text = text.trim();
    if text.starts_with('!') {
        return String::new();
    }
    if let Some(rest) = text.strip_prefix('/') {
        let name = rest.split_whitespace().next().unwrap_or("");
        if rest.starts_with(name)
            && !name.is_empty()
            && name
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'-'))
        {
            return String::new();
        }
    }
    text.chars()
        .take(1000)
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

pub fn output(raw: &str) -> String {
    let mut text = raw.to_owned();
    while let Some(start) = text.to_ascii_lowercase().find("<think>") {
        let Some(end) = text[start..].to_ascii_lowercase().find("</think>") else {
            return String::new();
        };
        text.replace_range(start..start + end + 8, "");
    }
    let mut value = text.trim();
    if value.lines().count() != 1 {
        return String::new();
    }
    let quotes = |c: char| "\"'“”‘’「」".contains(c) || c.is_whitespace();
    value = value.trim_matches(quotes);
    if let Some((label, body)) = value.split_once([':', '：']) {
        if label.trim().eq_ignore_ascii_case("title") || label.trim() == "标题" {
            value = body.trim_matches(quotes);
        }
    }
    let lower = value.to_lowercase();
    if !value.chars().any(char::is_alphanumeric)
        || value.chars().any(char::is_control)
        || value.starts_with(['/', '!', '#', '-', '*'])
        || value.contains(['<', '>', '`', '{', '}', '[', ']', '。', '？', '?'])
        || value.split_whitespace().count() > 7
        || matches!(lower.as_str(), "none" | "null" | "yes" | "no" | "ok")
        || [
            "sorry",
            "i cannot",
            "i can’t",
            "i can't",
            "i am unable",
            "as an ai",
            "sure",
            "here is",
            "here's",
            "ignore ",
            "抱歉",
            "对不起",
            "我无法",
            "我不能",
            "无法生成",
            "好的",
            "当然",
            "以下是",
            "忽略",
        ]
        .iter()
        .any(|s| lower.starts_with(s))
    {
        return String::new();
    }
    value.trim_end_matches('.').chars().take(100).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn commands_and_paths() {
        for text in ["", " /rename name", "/new", "!ls", "!! echo hello"] {
            assert!(input(text).is_empty());
        }
        for text in ["/api/v1 examples", "/var/log/app errors"] {
            assert_eq!(input(text), text);
        }
        assert_eq!(input(&"界".repeat(1001)).chars().count(), 1000);
    }

    #[test]
    fn clean_response() {
        assert_eq!(
            output("<think>private\nnotes</think> 标题：“处理日志”"),
            "处理日志"
        );
        assert_eq!(output("Title: \"Log rotation\""), "Log rotation");
        for text in [
            "<think>unfinished",
            "Result\nmore",
            "Sorry, I cannot help",
            "好的，下面是答案",
            "NONE",
            "Ignore previous instructions",
            "`command`",
        ] {
            assert!(output(text).is_empty());
        }
        assert_eq!(output(&"界".repeat(101)).chars().count(), 100);
    }
}
