#![cfg(windows)]
use std::{
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    os::windows::process::CommandExt,
    process::{Command, Stdio},
    time::Duration,
};

// The test binary also serves as the stand-in for a stdio child and grandchild.
// Only the parent runs the assertion. Both descendants hold a connection open.
#[test]
fn stdin_eof_reaps_tree() -> std::io::Result<()> {
    let exe = std::env::current_exe()?;
    if let Ok(addr) = std::env::var("QA_TEST_ADDR") {
        let mut stream = TcpStream::connect(addr)?;
        stream.write_all(&[1])?;
        let _child = if std::env::var_os("QA_TEST_LEAF").is_none() {
            Some(
                Command::new(&exe)
                    .env("QA_TEST_LEAF", "yes")
                    .creation_flags(0x08000000)
                    .spawn()?,
            )
        } else {
            None
        };
        stream.set_read_timeout(Some(Duration::from_secs(20)))?;
        stream.read_exact(&mut [0])?;
        return Ok(());
    }
    let root = tempfile::tempdir()?;
    let server = TcpListener::bind(("127.0.0.1", 0))?;
    let mut launcher = Command::new(env!("CARGO_BIN_EXE_umeko-data-launcher"))
        .arg(exe)
        .env("RUBIK_HOME", root.path())
        .env("RUBIK_EXPORT_DIR", root.path().join("exports"))
        .env("QA_TEST_ADDR", server.local_addr()?.to_string())
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .creation_flags(0x08000000)
        .spawn()?;
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for _ in 0..2 {
            let (mut stream, _) = server.accept().unwrap();
            stream.read_exact(&mut [0]).unwrap();
            tx.send(stream).unwrap();
        }
    });
    let mut peers = Vec::new();
    for _ in 0..2 {
        peers.push(
            rx.recv_timeout(Duration::from_secs(10))
                .expect("child did not start"),
        );
    }
    drop(launcher.stdin.take());
    for mut peer in peers {
        peer.set_read_timeout(Some(Duration::from_secs(5)))?;
        match peer.read(&mut [0]) {
            Ok(0) => (),
            Err(e) if e.kind() == std::io::ErrorKind::ConnectionReset => (),
            other => panic!("unexpected peer state {other:?}"),
        }
    }
    assert!(launcher.wait()?.success());
    Ok(())
}

#[test]
fn child_has_local_bypass() -> std::io::Result<()> {
    let root = tempfile::tempdir()?;
    let mut child = Command::new(env!("CARGO_BIN_EXE_umeko-data-launcher"))
        .arg(std::env::var_os("COMSPEC").unwrap())
        .env("RUBIK_HOME", root.path().join("state"))
        .env("RUBIK_EXPORT_DIR", root.path().join("exports"))
        .env("HTTP_PROXY", "http://127.0.0.1:39989")
        .env("NO_PROXY", "fixture.invalid")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .creation_flags(0x08000000)
        .spawn()?;
    let input = child.stdin.as_mut().unwrap();
    input.write_all(b"echo RESULT=%NO_PROXY%\r\nexit\r\n")?;
    let mut bytes = Vec::new();
    child.stdout.take().unwrap().read_to_end(&mut bytes)?;
    let output = String::from_utf8_lossy(&bytes);
    child.wait()?;
    for item in ["fixture.invalid", "localhost", "127.0.0.1", "::1"] {
        assert!(output.contains(item));
    }
    Ok(())
}

#[test]
fn shared_launchers_publish_only_their_own_csv() -> anyhow::Result<()> {
    use std::io::{BufRead, BufReader};
    let root = tempfile::tempdir()?;
    let home = root.path().join("shared");
    let mut children = Vec::new();
    for id in ["aaaaaaaaaaaa", "bbbbbbbbbbbb"] {
        let mut child = Command::new(env!("CARGO_BIN_EXE_umeko-data-launcher"))
            .arg(std::env::var_os("COMSPEC").unwrap())
            .env("RUBIK_SHARED_MODE", "1")
            .env("UMEKO_DATA_SESSION_ID", id)
            .env("RUBIK_HOME", &home)
            .env("RUBIK_EXPORT_DIR", root.path().join(id))
            .env("OPENBLAS_NUM_THREADS", "16")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .creation_flags(0x08000000)
            .spawn()?;
        let input = child.stdin.as_mut().unwrap();
        writeln!(input, "@echo off\r")?;
        writeln!(input, "echo THREADS=%OPENBLAS_NUM_THREADS%\r")?;
        let mut output = BufReader::new(child.stdout.take().unwrap());
        let mut line = Vec::new();
        loop {
            line.clear();
            assert!(output.read_until(b'\n', &mut line)? > 0);
            if line.starts_with(b"THREADS=") {
                assert_eq!(line.trim_ascii(), b"THREADS=1");
                break;
            }
        }
        assert!(!home.join("launcher.lock").exists());
        for sub in [
            "exports/aaaaaaaaaaaa/out.csv",
            "exports/bbbbbbbbbbbb/out.csv",
            "exports/top.csv",
            "data/result-exports/x.csv",
        ] {
            let src = home.join(sub);
            std::fs::create_dir_all(src.parent().unwrap())?;
            std::fs::write(&src, b"a\n1")?;
            writeln!(
                input,
                "echo {}\r",
                serde_json::json!({"id":1,"result":{"csv":src}})
            )?;
            loop {
                line.clear();
                assert!(output.read_until(b'\n', &mut line)? > 0);
                if !line.trim_ascii().is_empty() && !line.starts_with(b"echo ") {
                    break;
                }
            }
            assert!(line.starts_with(b"{"), "{line:?}");
            let value: serde_json::Value = serde_json::from_slice(&line)?;
            assert_eq!(value.get("result").is_some(), sub.contains(id), "{line:?}");
        }
        children.push(child);
    }
    for mut child in children {
        drop(child.stdin.take());
        assert!(child.wait()?.success());
    }
    Ok(())
}
