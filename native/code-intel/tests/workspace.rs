use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    path::PathBuf,
    process::{Command, Stdio},
};

struct Repo(PathBuf);
impl Repo {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("code-intel-{}-{name}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn write(&self, path: &str, source: &str) {
        let file = self.0.join(path);
        fs::create_dir_all(file.parent().unwrap()).unwrap();
        fs::write(file, source).unwrap();
    }
    fn run(&self, args: Value) -> Value {
        let mut child = Command::new(env!("CARGO_BIN_EXE_umeko-code-intel"))
            .current_dir(&self.0)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(args.to_string().as_bytes())
            .unwrap();
        let output = child.wait_with_output().unwrap();
        assert!(output.status.success());
        serde_json::from_slice(&output.stdout).unwrap()
    }
    fn refs(&self, name: &str) -> Vec<Value> {
        self.run(json!({"symbol":name}))["results"]
            .as_array()
            .unwrap()
            .clone()
    }
    fn git(&self, args: &[&str]) -> Vec<u8> {
        let out = Command::new("git")
            .current_dir(&self.0)
            .args(args)
            .output()
            .unwrap();
        assert!(out.status.success(), "{:?}", out);
        out.stdout
    }
}
impl Drop for Repo {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn gbk_references_and_unreadable_sources() {
    let repo = Repo::new("中文 项目");
    repo.write(
        "py/billing.py",
        "class Invoice:\n    def compute_tax(self, amount):\n        return amount * 0.2\n",
    );
    let source = "from billing import Invoice\r\n\r\n# compute_tax 旧版仓库库存\r\n税额 = Invoice().compute_tax(100)\r\n";
    let (gbk, _, errors) = encoding_rs::GBK.encode(source);
    assert!(!errors && std::str::from_utf8(&gbk).is_err());
    let file = repo.0.join("py/app.py");
    fs::write(&file, gbk).unwrap();
    let query = json!({"symbol":"compute_tax","useLsp":true});
    let page = repo.run(query.clone());
    assert_eq!(page["truncated"], false);
    assert_eq!(page["sources"][0], json!(["py/app.py", source]));
    assert_eq!(page["results"][0]["kind"], "call");
    assert_eq!(page["results"][0]["line"], 4);
    assert_eq!(page["results"][1]["kind"], "definition");
    assert_eq!(repo.refs("税额")[0]["line"], 4);

    for bad in [b"# \xff".as_slice(), b"\xef\xbb\xbf# \xd6\xd0", b"# \0"] {
        fs::write(&file, bad).unwrap();
        let partial = repo.run(query.clone());
        assert_eq!(partial["truncated"], true);
        assert!(partial.get("sources").is_none());
        assert_eq!(partial["results"], json!([page["results"][1]]));
    }
}

#[test]
fn c_declarators_resume_at_first_overflow() {
    let repo = Repo::new("declarators");
    let long = "x".repeat(380);
    repo.write("a.c", &format!("int a, b, {long}, c, d;\n"));
    let mut names = Vec::new();
    let mut offset = 0;
    loop {
        let page = repo.run(json!({"maxBytes":512,"offset":offset}));
        assert!(page.to_string().len() <= 512);
        let rows = page["results"].as_array().unwrap();
        assert!(!rows.is_empty());
        names.extend(
            rows.iter()
                .map(|row| row["name"].as_str().unwrap().to_owned()),
        );
        assert!(names.len() <= 5);
        let Some(next) = page.get("nextOffset") else {
            break;
        };
        offset += rows.len();
        assert_eq!(next, offset);
    }
    assert_eq!(names, ["a", "b", &long, "c", "d"]);
}

#[test]
fn escaped_sources_preserve_ast_references() {
    let repo = Repo::new("escaped");
    for i in 0..3 {
        repo.write(&format!("{i}.py"), &"\x1b".repeat(850_000));
    }
    repo.write("lib.py", "def sample(): pass\nsample()\n");
    let page = repo.run(json!({"symbol":"sample","useLsp":true}));
    assert!(page.get("sources").is_none());
    assert_eq!(page["backend"], "tree-sitter");
    assert_eq!(page["truncated"], false);
    assert_eq!(
        page["results"],
        json!([
            {"path":"lib.py","line":1,"column":5,"kind":"definition","scope":""},
            {"path":"lib.py","line":2,"column":1,"kind":"call","scope":""}
        ])
    );
}

#[test]
fn go_rename_delete_and_clean_status() {
    let repo = Repo::new("go");
    repo.git(&["init", "-q"]);
    repo.write(".gitignore", "ignored.go\n");
    repo.write(
        "model.go",
        "package demo\ntype Record struct { Name string }\n",
    );
    repo.write(
        "model_test.go",
        "package demo\nfunc check(r Record) { println(r.Name, \"Name\") } // Name\n",
    );
    repo.write(
        "use.go",
        "package demo\nfunc load() Record { return Record{Name:\"A\"} }\n",
    );
    repo.git(&["add", "."]);
    repo.git(&[
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-qm",
        "Initial",
    ]);
    let hits = repo.refs("Name");
    assert_eq!(hits.len(), 3, "{hits:?}");
    assert_eq!(hits[0]["kind"], "definition");
    assert_eq!(
        hits[1],
        json!({"path":"model_test.go","kind":"field","scope":"check","line":2,"column":34})
    );
    assert!(repo.git(&["status", "--porcelain", "--ignored"]).is_empty());
    repo.write(
        "model.go",
        "package demo\ntype Record struct { Code string }\n",
    );
    assert_eq!(repo.refs("Name").len(), 2);
    assert_eq!(repo.refs("Code").len(), 1);
    fs::remove_file(repo.0.join("model.go")).unwrap();
    assert!(repo.refs("Code").is_empty());
    repo.write("ignored.go", "package demo\nvar Name string");
    repo.write("build/b.go", "package demo\nvar Name string");
    repo.write("data.go", "\0Name");
    repo.write("big.go", &"Name ".repeat(220000));
    assert_eq!(repo.refs("Name").len(), 2);
}

#[test]
fn python_scopes_and_imports() {
    let repo = Repo::new("py");
    repo.write(
        "api.py",
        "class Box:\n    def show(self):\n        return 'show'\n\ndef make(): return Box()\n",
    );
    repo.write("use.py", "from api import make\nmake().show() # show\n");
    let outline = repo.run(json!({"path":"api.py"}));
    assert_eq!(
        outline["results"][1],
        json!({"path":"api.py","line":2,"endLine":3,"scope":"Box","kind":"method","name":"show"})
    );
    assert_eq!(repo.refs("Box").len(), 2);
    assert_eq!(repo.refs("make")[1]["kind"], "import");
    let hits = repo.refs("show");
    assert_eq!(hits.len(), 2);
    assert_eq!(hits[1]["kind"], "call");
}

#[test]
fn typescript_and_javascript() {
    let repo = Repo::new("ts");
    repo.write(
        "api.ts",
        "export interface Box { size: number }\nexport function count(b:Box){return b.size}",
    );
    for ext in ["js", "tsx", "jsx", "mjs", "cjs"] {
        repo.write(
            &format!("use.{ext}"),
            "import {count} from './api'; count(box); box.size;",
        );
    }
    assert_eq!(repo.refs("count").len(), 11);
    assert_eq!(repo.refs("size").len(), 7);
    assert_eq!(repo.refs("Box").len(), 2);
    let page = repo.run(json!({"symbol":"count","limit":2}));
    assert_eq!(page["nextOffset"], 2);
    assert_eq!(
        repo.run(json!({"symbol":"count","offset":2}))["results"][0]["kind"],
        "call"
    );
}

#[test]
fn rust_cpp_and_c() {
    let repo = Repo::new("native");
    repo.write("lib.rs","pub trait Draw { fn draw(&self); }\npub struct Canvas { pub width: u32 }\nimpl Draw for Canvas { fn draw(&self) {} }");
    repo.write("main.rs", "fn main(){ let c=Canvas{width:2}; c.draw(); }");
    repo.write(
        "api.hpp",
        "class View { public: void render(); int height; };",
    );
    repo.write("use.cpp", "void run(View v) { v.render(); }");
    repo.write("api.h", "int add(int n);");
    repo.write("api.c", "int add(int n){ return n+1; }");
    assert_eq!(repo.refs("Canvas").len(), 3);
    assert_eq!(repo.refs("Draw").len(), 2);
    assert_eq!(repo.refs("draw")[2]["kind"], "call");
    assert_eq!(repo.refs("View").len(), 2);
    assert_eq!(repo.refs("render")[0]["kind"], "definition");
    assert_eq!(repo.refs("render")[1]["kind"], "call");
    assert_eq!(repo.refs("add").len(), 2);
}
