use ignore::WalkBuilder;
use serde_json::{json, Value};
use std::{
    collections::HashMap,
    env, fs,
    io::{self, Read},
    path::Path,
};
use tree_sitter::{Node, Parser};

fn grammar(ext: &str) -> Option<tree_sitter::Language> {
    Some(match ext {
        "py" => tree_sitter_python::LANGUAGE.into(),
        "go" => tree_sitter_go::LANGUAGE.into(),
        "ts" => tree_sitter_typescript::LANGUAGE_TYPESCRIPT.into(),
        "tsx" => tree_sitter_typescript::LANGUAGE_TSX.into(),
        "js" | "jsx" | "mjs" | "cjs" => tree_sitter_javascript::LANGUAGE.into(),
        "rs" => tree_sitter_rust::LANGUAGE.into(),
        "c" => tree_sitter_c::LANGUAGE.into(),
        "h" | "cc" | "cpp" | "hpp" => tree_sitter_cpp::LANGUAGE.into(),
        _ => return None,
    })
}

fn field<'a>(node: Node<'a>, key: &str) -> Option<Node<'a>> {
    node.child_by_field_name(key)
}
fn identifier(node: Node) -> bool {
    node.kind().ends_with("identifier") && node.named_child_count() == 0
}

fn qualifier<'a>(mut node: Node<'a>) -> Option<Node<'a>> {
    while !identifier(node) {
        node = field(node, "declarator")
            .or_else(|| field(node, "name"))
            .or_else(|| node.named_child(0))?;
    }
    Some(node)
}

fn declaration<'a>(n: Node<'a>, scope: &str) -> Option<(&'static str, Node<'a>)> {
    let mut name = field(n, "name");
    let kind = match n.kind() {
        "class_definition"
        | "class_declaration"
        | "class_specifier"
        | "abstract_class_declaration" => "class",
        "struct_item" | "struct_specifier" => "struct",
        "interface_declaration" => "interface",
        "trait_item" => "trait",
        "enum_item" | "enum_declaration" | "enum_specifier" => "enum",
        "type_spec" => match field(n, "type")?.kind() {
            "struct_type" => "struct",
            "interface_type" => "interface",
            _ => "type",
        },
        "type_alias_declaration" | "type_item" | "type_definition" | "type_alias" => "type",
        "impl_item" => {
            name = field(n, "type");
            "impl"
        }
        "method_declaration" | "method_definition" | "method_signature" | "method_elem" => "method",
        "function_definition"
        | "function_declaration"
        | "function_signature"
        | "function_item"
        | "function_signature_item"
        | "generator_function_declaration" => {
            if matches!(scope, "class" | "struct" | "trait" | "impl" | "interface")
                || field(n, "declarator").is_some_and(|d| {
                    d.named_child(0)
                        .is_some_and(|c| c.kind() == "qualified_identifier")
                })
            {
                "method"
            } else {
                "function"
            }
        }
        "const_item" | "static_item" | "const_spec" => "constant",
        "field_definition"
        | "public_field_definition"
        | "property_signature"
        | "field_declaration"
        | "enumerator"
        | "enum_variant" => {
            if field(n, "declarator").is_some_and(|d| d.kind() == "function_declarator") {
                "method"
            } else {
                "field"
            }
        }
        "declaration" => {
            let decl = field(n, "declarator")?;
            if decl.kind() == "function_declarator" {
                "function"
            } else if n.child(0)?.kind() == "type_qualifier" {
                "constant"
            } else {
                "variable"
            }
        }
        "assignment" => {
            name = field(n, "left");
            if scope == "class" {
                "field"
            } else if scope.is_empty() {
                "constant"
            } else {
                "variable"
            }
        }
        "variable_declarator" | "var_spec" => {
            if matches!(
                field(n, "value").map(|x| x.kind()),
                Some("arrow_function" | "function_expression")
            ) {
                "function"
            } else if n.parent()?.child(0)?.kind() == "const" {
                "constant"
            } else {
                "variable"
            }
        }
        "export_specifier" => {
            name = field(n, "alias").or(name);
            "export"
        }
        _ => return None,
    };
    let raw = name
        .or_else(|| field(n, "property"))
        .or_else(|| field(n, "declarator"))?;
    if matches!(
        raw.kind(),
        "attribute" | "member_expression" | "subscript" | "subscript_expression"
    ) {
        return None;
    }
    Some((kind, qualifier(raw)?))
}

fn owner(n: Node) -> Option<Node> {
    if let Some(params) = field(n, "receiver") {
        return qualifier(field(params.named_child(0)?, "type")?);
    }
    let decl = field(field(n, "declarator")?, "declarator")?;
    field(decl, "scope")
}

fn usage(mut n: Node) -> &'static str {
    let mut kind = "reference";
    while let Some(p) = n.parent() {
        match p.kind() {
            "import_statement"
            | "import_from_statement"
            | "import_spec"
            | "use_declaration"
            | "extern_crate_declaration" => return "import",
            "call" | "call_expression" | "new_expression"
                if field(p, "function").or_else(|| field(p, "constructor")) == Some(n) =>
            {
                return "call"
            }
            "attribute"
            | "selector_expression"
            | "field_expression"
            | "member_expression"
            | "qualified_identifier"
            | "scoped_identifier" => {
                if p.named_child(0) == Some(n) {
                    break;
                }
                kind = "field"
            }
            "generic_function" | "type_arguments" | "generic_type" | "dotted_name"
            | "aliased_import" | "import_clause" | "named_imports" | "import_specifier"
            | "use_list" | "scoped_use_list" => {}
            "keyed_element" | "field_initializer" | "pair" if p.named_child(0) == Some(n) => {
                return "field"
            }
            _ => break,
        };

        n = p;
    }
    kind
}

const DEFAULT_MAX_BYTES: u64 = 32_768;
const MAX_SERIALIZED_SOURCES_BYTES: usize = 4 * 1024 * 1024;

fn source_fits(remaining: &mut usize, entry: &Value, first: bool) -> bool {
    let bytes = entry.to_string().len() + usize::from(!first);
    let Some(left) = remaining.checked_sub(bytes) else {
        return false;
    };
    *remaining = left;
    true
}

fn envelope_bytes(offset: usize, limit: usize) -> usize {
    // Reserve the largest possible continuation envelope for this request.
    json!({"backend":"tree-sitter","results":[],"truncated":true,
           "nextOffset":offset.saturating_add(limit)})
    .to_string()
    .len()
}

struct Page {
    remaining: usize,
    clipped: bool,
    results: Vec<Value>,
    skip: usize,
    limit: usize,
    more: bool,
    partial: bool,
}
impl Page {
    fn finish(self, offset: usize) -> Value {
        let mut result = json!({"backend":"tree-sitter","results":self.results,"truncated":self.more||self.partial||self.clipped});
        if self.more {
            result["nextOffset"] = json!(offset + self.results.len())
        }
        result
    }
    fn add(&mut self, mut row: Value) {
        if self.more {
            return;
        }
        if self.skip > 0 {
            self.skip -= 1
        } else if self.results.len() < self.limit {
            let mut size = row.to_string().len() + usize::from(!self.results.is_empty());
            if size > self.remaining && !self.results.is_empty() {
                self.more = true;
                return;
            }
            // Prefer a complete identifier to redundant single-line, global scope metadata.
            if size > self.remaining && row["scope"] == "" && row["endLine"] == row["line"] {
                let mut compact = row.clone();
                let fields = compact.as_object_mut().unwrap();
                fields.remove("scope");
                fields.remove("endLine");
                let compact_size = compact.to_string().len();
                if compact_size <= self.remaining {
                    row = compact;
                    size = compact_size;
                }
            }
            // Only shorten a record when it cannot fit even on an empty page.
            while size > self.remaining {
                let key = ["scope", "name", "path"]
                    .into_iter()
                    .max_by_key(|k| row[*k].as_str().map_or(0, str::len))
                    .unwrap();
                let value = row[key].as_str().unwrap();
                let mut end = value.len() / 2;
                while !value.is_char_boundary(end) {
                    end -= 1;
                }
                row[key] = json!(format!("{}…", &value[..end]));
                row["clipped"] = json!(true);
                self.clipped = true;
                size = row.to_string().len();
            }
            self.remaining -= size;
            self.results.push(row)
        } else {
            self.more = true
        }
    }
    fn scan(&mut self, parser: &mut Parser, path: &str, text: &str, query: Option<&str>) {
        let Some(tree) = parser.parse(text, None) else {
            self.partial = true;
            return;
        };
        let mut cursor = tree.walk();
        let mut scopes: Vec<(usize, &str, &str)> = vec![];
        let mut definitions = HashMap::new();
        let mut previous_column = (0, 1);
        loop {
            let n = cursor.node();
            while scopes.last().is_some_and(|s| s.0 <= n.start_byte()) {
                scopes.pop();
            }
            let context = |scopes: &[(usize, &str, &str)]| {
                scopes
                    .iter()
                    .rev()
                    .take(12)
                    .rev()
                    .map(|s| s.2)
                    .collect::<Vec<_>>()
                    .join(".")
            };
            let scope = scopes.last().map_or("", |s| s.1);
            if let Some((kind, id)) = declaration(n, scope) {
                let name = &text[id.byte_range()];
                if kind != "impl" {
                    definitions.insert(id.id(), kind);
                }
                if let Some(receiver) = owner(n) {
                    scopes.push((n.end_byte(), "receiver", &text[receiver.byte_range()]));
                }
                if query.is_none() && (scope.is_empty() || !matches!(kind, "variable" | "constant"))
                {
                    let range = n
                        .parent()
                        .filter(|p| matches!(p.kind(), "export_statement" | "decorated_definition"))
                        .unwrap_or(n);
                    self.add(json!({"path":path,"name":name,"kind":kind,"line":range.start_position().row+1,"endLine":range.end_position().row+1,"scope":context(&scopes)}));
                    if self.more {
                        return;
                    }
                }
                if matches!(
                    n.kind(),
                    "field_declaration" | "const_spec" | "var_spec" | "declaration"
                ) {
                    let mut children = n.walk();
                    for extra in n
                        .children_by_field_name(
                            if field(n, "name").is_some() {
                                "name"
                            } else {
                                "declarator"
                            },
                            &mut children,
                        )
                        .skip(1)
                        .filter_map(qualifier)
                    {
                        definitions.insert(extra.id(), kind);
                        if query.is_none() && (scope.is_empty() || kind == "field") {
                            self.add(json!({"path":path,"name":&text[extra.byte_range()],"kind":kind,"line":n.start_position().row+1,"endLine":n.end_position().row+1,"scope":context(&scopes)}));
                            if self.more {
                                return;
                            }
                        }
                    }
                }
                if matches!(
                    kind,
                    "class"
                        | "struct"
                        | "trait"
                        | "interface"
                        | "impl"
                        | "function"
                        | "method"
                        | "enum"
                        | "type"
                ) {
                    scopes.push((n.end_byte(), kind, name));
                }
            } else if identifier(n) && query == Some(&text[n.byte_range()]) {
                let pos = n.start_position();
                let prefix = &text[previous_column.0..n.start_byte()];
                let column = match prefix.rsplit_once('\n') {
                    Some((_, last)) => last.chars().count() + 1,
                    None => previous_column.1 + prefix.chars().count(),
                };
                previous_column = (n.start_byte(), column);
                let kind = if definitions.contains_key(&n.id()) {
                    "definition"
                } else {
                    usage(n)
                };
                let mut enclosing = context(&scopes);
                if kind == "definition"
                    && scopes.last().is_some_and(|s| s.2 == &text[n.byte_range()])
                {
                    enclosing = enclosing.rsplit_once('.').map_or("", |p| p.0).to_string();
                }
                self.add(json!({"path":path,"line":pos.row+1,"column":column,"kind":kind,"scope":enclosing}));
            }
            if self.more {
                return;
            }
            if cursor.goto_first_child() {
                continue;
            }
            while !cursor.goto_next_sibling() {
                if !cursor.goto_parent() {
                    return;
                }
            }
        }
    }
}

fn read_source(path: &Path) -> Option<String> {
    let bytes = fs::read(path).ok()?;
    if bytes.contains(&0) {
        return None;
    }
    match String::from_utf8(bytes) {
        Ok(text) => Some(text),
        Err(error) => {
            // As in runtime/read-text.mjs, GB18030 covers GBK/CP936. Never
            // replace malformed bytes or reinterpret an explicit UTF-8 BOM.
            let bytes = error.as_bytes();
            if bytes.starts_with(b"\xef\xbb\xbf") {
                return None;
            }
            encoding_rs::GB18030
                .decode_without_bom_handling_and_without_replacement(bytes)
                .map(|text| text.into_owned())
        }
    }
}

fn run(input: Value) -> Result<Value, Box<dyn std::error::Error>> {
    let root = env::current_dir()?.canonicalize()?;
    let target = root
        .join(input["path"].as_str().unwrap_or("."))
        .canonicalize()?;
    if !target.starts_with(&root) {
        return Err("Outside workspace".into());
    }
    let query = input["symbol"].as_str();
    if query.is_some_and(|q| q.trim().is_empty()) {
        return Err("Expected symbol".into());
    }
    let offset = input["offset"].as_u64().unwrap_or(0) as usize;
    let limit = input["limit"].as_u64().unwrap_or(80).clamp(1, 200) as usize;
    let mut page = Page {
        results: vec![],
        remaining: input["maxBytes"]
            .as_u64()
            .unwrap_or(DEFAULT_MAX_BYTES)
            .clamp(512, 65_536) as usize
            - envelope_bytes(offset, limit),
        clipped: false,
        skip: offset,
        limit,
        more: false,
        partial: false,
    };
    let mut parser = Parser::new();
    let mut sources = Vec::new();
    let mut source_budget = MAX_SERIALIZED_SOURCES_BYTES - 2; // Outer array brackets.
    let mut collect_sources = input["useLsp"] == true;
    let mut bytes = 0;
    let mut files = 0;
    let walker = WalkBuilder::new(&root)
        .hidden(false)
        .require_git(false)
        .parents(false)
        .git_global(false)
        .sort_by_file_path(Path::cmp)
        .filter_entry({
            let selected = target.clone();
            move |entry| {
                entry.depth() == 0
                    || ((selected.starts_with(entry.path()) || entry.path().starts_with(&selected))
                        && !matches!(
                            entry.file_name().to_str(),
                            Some(
                                ".git"
                                    | "node_modules"
                                    | "target"
                                    | "dist"
                                    | "build"
                                    | "__pycache__"
                                    | ".venv"
                            )
                        ))
            }
        })
        .build();
    for entry in walker {
        let Ok(entry) = entry else {
            page.partial = true;
            continue;
        };
        if !entry.path().starts_with(&target) || !entry.file_type().is_some_and(|t| t.is_file()) {
            continue;
        }
        let path = entry.path();
        let Some(ext) = path.extension().and_then(|s| s.to_str()) else {
            continue;
        };
        let Some(lang) = grammar(ext) else { continue };
        if !path.canonicalize().is_ok_and(|p| p.starts_with(&root)) {
            page.partial = true;
            continue;
        }
        if !entry.metadata().is_ok_and(|meta| meta.len() <= 1024 * 1024) {
            page.partial = true;
            continue;
        }
        let Some(text) = read_source(path) else {
            page.partial = true;
            continue;
        };
        files += 1;
        bytes += text.len();
        if files > 10000 || bytes > 64 * 1024 * 1024 {
            page.partial = true;
            break;
        }
        let relative = path
            .strip_prefix(&root)?
            .to_string_lossy()
            .replace('\\', "/");
        if collect_sources && (bytes > MAX_SERIALIZED_SOURCES_BYTES || files > 512) {
            collect_sources = false;
            sources.clear();
        }
        if collect_sources {
            let entry = json!([relative, text]);
            if source_fits(&mut source_budget, &entry, sources.is_empty()) {
                sources.push(entry);
            } else {
                collect_sources = false;
                sources.clear();
            }
        }
        if page.more {
            if collect_sources {
                continue;
            }
            break;
        }
        if query.is_some_and(|q| !text.contains(q)) {
            continue;
        }
        parser.set_language(&lang)?;
        page.scan(&mut parser, &relative, &text, query);
        if page.more && !collect_sources {
            break;
        }
    }
    let complete_sources = !page.partial && !sources.is_empty();
    let mut result = page.finish(offset);
    if complete_sources {
        result["sources"] = json!(sources)
    }
    Ok(result)
}
fn main() -> Result<(), Box<dyn std::error::Error>> {
    #[cfg(windows)]
    if env::args().nth(1).as_deref() == Some("--server") {
        return server();
    }
    let input = serde_json::from_reader(io::stdin().take(16384))?;
    println!("{}", run(input)?);
    Ok(())
}

// Attach this supervisor before spawning so even early server descendants
// are closed when the bridge cancels a request.
#[cfg(windows)]
fn server() -> Result<(), Box<dyn std::error::Error>> {
    use std::{mem, os::windows::process::CommandExt, process::Command, ptr};
    use windows_sys::Win32::System::{
        JobObjects::*,
        Threading::{GetCurrentProcess, CREATE_NO_WINDOW},
    };
    unsafe {
        let job = CreateJobObjectW(ptr::null(), ptr::null());
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = mem::zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if job.is_null()
            || SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                (&info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast::<std::ffi::c_void>(),
                mem::size_of_val(&info) as u32,
            ) == 0
            || AssignProcessToJobObject(job, GetCurrentProcess()) == 0
        {
            return Err(io::Error::last_os_error().into());
        }
    }
    let mut args = env::args_os().skip(2);
    Command::new(args.next().ok_or("Missing executable")?)
        .args(args)
        .creation_flags(CREATE_NO_WINDOW)
        .status()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn source_budget_counts_json_escapes_and_separators() {
        let entry = json!(["a.py", "\x1b"]);
        let mut remaining = json!([entry, entry]).to_string().len() - 2;
        assert!(source_fits(&mut remaining, &entry, true));
        assert!(source_fits(&mut remaining, &entry, false));
        assert_eq!(remaining, 0);
        assert!(!source_fits(&mut remaining, &entry, false));
    }

    #[test]
    fn byte_pages_recover_every_record() {
        let records: Vec<_> = (0..39)
            .map(|i| {
                json!({
                    "path": format!("{}/{}.py", "目录".repeat(17), i),
                    "name": "symbol".repeat(20), "line":i+1
                })
            })
            .collect();
        let mut recovered = vec![];
        let mut offset = 0;
        loop {
            let mut page = Page {
                remaining: 1024 - envelope_bytes(offset, 200),
                clipped: false,
                results: vec![],
                skip: offset,
                limit: 200,
                more: false,
                partial: false,
            };
            for row in &records {
                page.add(row.clone());
            }
            let result = page.finish(offset);
            assert!(result.to_string().len() <= 1024);
            let rows = result["results"].as_array().unwrap();
            assert!(!rows.is_empty() && rows.len() < records.len());
            recovered.extend_from_slice(rows);
            if result["truncated"] == false {
                break;
            }
            offset = result["nextOffset"].as_u64().unwrap() as usize;
            assert_eq!(offset, recovered.len());
        }
        assert_eq!(recovered, records);
    }
    #[test]
    fn unicode_columns_and_receivers() {
        let mut parser = Parser::new();
        parser.set_language(&grammar("go").unwrap()).unwrap();
        let mut page = Page {
            results: vec![],
            remaining: DEFAULT_MAX_BYTES as usize - envelope_bytes(0, 10),
            clipped: false,
            skip: 0,
            limit: 10,
            partial: false,
            more: false,
        };
        page.scan(&mut parser,"api.go","package api\ntype Box struct { X, Y int }\nfunc (b *Box) Read(){ π := b.Y; println(π) }",Some("Y"));
        assert_eq!(page.results[0]["kind"], "definition");
        assert_eq!(page.results[1]["scope"], "Box.Read");
        assert_eq!(page.results[1]["column"], 30);
    }
}
