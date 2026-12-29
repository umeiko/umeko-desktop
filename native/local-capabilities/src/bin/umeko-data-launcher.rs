//! One stdio connection owns one Windows job. The job handle is never inherited.
#[cfg(not(windows))]
fn main() {
    std::process::exit(1);
}

#[cfg(windows)]
fn main() -> anyhow::Result<()> {
    use std::{
        env,
        io::{self, BufRead, Write},
        os::windows::{
            ffi::OsStrExt,
            io::{AsRawHandle, FromRawHandle, OwnedHandle},
        },
        path::{Path, PathBuf},
        ptr::null,
    };
    use windows_sys::Win32::{
        Foundation::*,
        System::{JobObjects::*, Threading::*},
    };
    fn check(ok: i32) -> io::Result<()> {
        if ok == 0 {
            Err(io::Error::last_os_error())
        } else {
            Ok(())
        }
    }
    let exe = PathBuf::from(
        env::args_os()
            .nth(1)
            .ok_or_else(|| io::Error::from(io::ErrorKind::InvalidInput))?,
    );
    let home = PathBuf::from(env::var_os("RUBIK_HOME").unwrap());
    let exports = PathBuf::from(env::var_os("RUBIK_EXPORT_DIR").unwrap());
    anyhow::ensure!(exe.is_absolute() && home.is_absolute() && exports.is_absolute());
    // The daemon can stage exports in its home until publication.
    if env::var("UMEKO_STAGE_EXPORT").as_deref() != Ok("1") {
        let _ = std::fs::create_dir_all(&exports);
    }
    std::fs::create_dir_all(&home)?;
    let _lease = if env::var("RUBIK_SHARED_MODE").as_deref() == Ok("1") {
        let id = env::var("UMEKO_DATA_SESSION_ID")?;
        anyhow::ensure!(
            (12..=32).contains(&id.len())
                && id
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        );
        None
    } else {
        // Pi may start a replacement while the previous transport is retiring.
        // Serialize this one home, never unrelated conversations.
        let lease = std::fs::OpenOptions::new()
            .create(true)
            .truncate(false)
            .write(true)
            .open(home.join("launcher.lock"))?;
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(4);
        loop {
            match lease.try_lock() {
                Ok(()) => break,
                Err(std::fs::TryLockError::WouldBlock) if std::time::Instant::now() < deadline => {
                    std::thread::sleep(std::time::Duration::from_millis(50))
                }
                Err(e) => return Err(e.into()),
            }
        }
        Some(lease)
    };
    let wide = |s: &Path| {
        s.as_os_str()
            .encode_wide()
            .chain(Some(0))
            .collect::<Vec<_>>()
    };
    // Merge before creating any threads. Windows resolves environment names
    // case-insensitively. The bridge already merged distinct source spellings.
    let mut bypass = Vec::new();
    for key in ["NO_PROXY", "no_proxy"] {
        if let Ok(value) = env::var(key) {
            for host in value.split(',').map(str::trim).filter(|s| !s.is_empty()) {
                if !bypass.iter().any(|s: &String| s.eq_ignore_ascii_case(host)) {
                    bypass.push(host.to_owned());
                }
            }
        }
    }
    for host in ["127.0.0.1", "localhost", "::1"] {
        if !bypass.iter().any(|s| s.eq_ignore_ascii_case(host)) {
            bypass.push(host.into());
        }
    }
    // SAFETY: Windows only, before spawning the child or the input thread.
    unsafe {
        env::set_var("NO_PROXY", bypass.join(","));
        for name in [
            "OPENBLAS_NUM_THREADS",
            "OMP_NUM_THREADS",
            "MKL_NUM_THREADS",
            "NUMEXPR_NUM_THREADS",
        ] {
            env::set_var(name, "1");
        }
    }
    let mut cmd = wide(Path::new(&format!("\"{}\"", exe.display())));
    let (child_in, mut input) = io::pipe()?;
    let (output, child_out) = io::pipe()?;
    let stderr = io::stderr();
    let (job, process) = unsafe {
        let handle = CreateJobObjectW(null(), null());
        anyhow::ensure!(!handle.is_null(), "{}", io::Error::last_os_error());
        let job = OwnedHandle::from_raw_handle(handle);
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        check(SetInformationJobObject(
            handle,
            JobObjectExtendedLimitInformation,
            (&limits as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast::<std::ffi::c_void>(),
            size_of_val(&limits) as u32,
        ))?;
        let err = stderr.as_raw_handle();
        let mut flags = 0;
        let valid_err = !err.is_null()
            && err != INVALID_HANDLE_VALUE
            && GetHandleInformation(err, &mut flags) != 0;
        let si = STARTUPINFOW {
            cb: size_of::<STARTUPINFOW>() as u32,
            dwFlags: STARTF_USESTDHANDLES,
            hStdInput: child_in.as_raw_handle(),
            hStdOutput: child_out.as_raw_handle(),
            hStdError: if valid_err { err } else { std::ptr::null_mut() },
            ..Default::default()
        };
        for h in [si.hStdInput, si.hStdOutput, si.hStdError] {
            if h.is_null() {
                continue;
            }
            check(SetHandleInformation(
                h,
                HANDLE_FLAG_INHERIT,
                HANDLE_FLAG_INHERIT,
            ))?;
        }
        let mut pi = PROCESS_INFORMATION::default();
        check(CreateProcessW(
            wide(&exe).as_ptr(),
            cmd.as_mut_ptr(),
            null(),
            null(),
            1,
            CREATE_SUSPENDED | CREATE_NO_WINDOW,
            null(),
            wide(exe.parent().unwrap()).as_ptr(),
            &si,
            &mut pi,
        ))?;
        let process = OwnedHandle::from_raw_handle(pi.hProcess);
        let _thread = OwnedHandle::from_raw_handle(pi.hThread);
        if let Err(err) = check(AssignProcessToJobObject(handle, pi.hProcess)) {
            TerminateProcess(pi.hProcess, 1);
            return Err(err.into());
        }
        anyhow::ensure!(ResumeThread(pi.hThread) != u32::MAX);
        (job, process)
    };
    drop((child_in, child_out));
    // No inherited writer keeps the engine alive after Pi closes its input.
    let private = home
        .parent()
        .ok_or_else(|| anyhow::anyhow!("invalid home"))?
        .canonicalize()?;
    std::thread::spawn(move || {
        let mut stdin = io::stdin().lock();
        let mut line = Vec::new();
        while stdin.read_until(b'\n', &mut line).unwrap_or(0) > 0 {
            if let Some(refused) = refused_import(&line, &private) {
                let mut out = io::stdout().lock();
                if writeln!(out, "{refused}")
                    .and_then(|_| out.flush())
                    .is_err()
                {
                    break;
                }
            } else if input.write_all(&line).is_err() {
                break;
            }
            line.clear();
        }
        drop(input);
        drop(job);
    });

    let mut reader = io::BufReader::new(output);
    let mut line = Vec::new();
    while reader.read_until(b'\n', &mut line)? != 0 {
        let mut stdout = io::stdout().lock();
        forward(&line, &mut stdout, &home, &exports)?;
        stdout.flush()?;
        line.clear();
    }
    drop(process);
    Ok(())
}

#[cfg(any(windows, test))]
fn refused_import(line: &[u8], private: &std::path::Path) -> Option<serde_json::Value> {
    let msg = serde_json::from_slice::<serde_json::Value>(line).ok()?;
    if msg["method"] != "tools/call" || msg["params"]["name"] != "add_data_file" {
        return None;
    }
    let target = msg["params"]["arguments"]["path"]
        .as_str()
        .map(std::path::Path::new)
        .filter(|p| p.is_absolute())
        .and_then(|p| p.canonicalize().ok());
    if let Some(path) = target
        && !path
            .ancestors()
            .any(|p| p.as_os_str().eq_ignore_ascii_case(private.as_os_str()))
        && path.is_file()
    {
        return None;
    }
    Some(serde_json::json!({"jsonrpc":"2.0","id":msg["id"],
        "error":{"code":-32602,"message":"data_qa_invalid_import_path"}}))
}

#[cfg(any(windows, test))]
fn forward(
    line: &[u8],
    output: &mut impl std::io::Write,
    home: &std::path::Path,
    exports: &std::path::Path,
) -> anyhow::Result<()> {
    if let Ok(mut msg) = serde_json::from_slice::<serde_json::Value>(line)
        && let Some(result) = msg.get_mut("result")
    {
        if publish(result, home, exports).is_err() {
            msg = serde_json::json!({"jsonrpc":"2.0","id":msg["id"],
                "error":{"code":-32603,"message":"data_qa_export_failed"}});
        }
        writeln!(output, "{}", msg)?;
    } else {
        output.write_all(line)?;
    }
    Ok(())
}

#[cfg(any(windows, test))]
fn publish(
    value: &mut serde_json::Value,
    home: &std::path::Path,
    exports: &std::path::Path,
) -> anyhow::Result<()> {
    publish_once(value, home, exports, &mut std::collections::HashSet::new())
}

#[cfg(any(windows, test))]
fn publish_once(
    value: &mut serde_json::Value,
    home: &std::path::Path,
    exports: &std::path::Path,
    copied: &mut std::collections::HashSet<std::path::PathBuf>,
) -> anyhow::Result<()> {
    use serde_json::Value;
    match value {
        Value::Object(fields) => {
            if let Some(Value::String(path)) = fields.get_mut("csv") {
                let src = std::path::Path::new(path);
                if !path.is_empty() {
                    anyhow::ensure!(
                        src.extension()
                            .is_some_and(|ext| ext.eq_ignore_ascii_case("csv"))
                    );
                    let src = src.canonicalize()?;
                    let root = home.canonicalize()?;
                    let same_path = |a: &std::path::Path, b: &std::path::Path| {
                        a.as_os_str()
                            .to_string_lossy()
                            .eq_ignore_ascii_case(&b.as_os_str().to_string_lossy())
                    };
                    let mut publish_path = true;
                    if std::env::var("RUBIK_SHARED_MODE").as_deref() == Ok("1") {
                        let id = std::env::var("UMEKO_DATA_SESSION_ID")?;
                        anyhow::ensure!(
                            src.extension()
                                .is_some_and(|ext| ext.eq_ignore_ascii_case("csv"))
                        );
                        if exports
                            .canonicalize()
                            .is_ok_and(|dest| src.parent().is_some_and(|parent| same_path(&dest, parent)))
                        {
                            // The file is already published. Continue walking sibling fields.
                            publish_path = false;
                        }
                        if publish_path {
                            anyhow::ensure!(src.parent().is_some_and(|parent| {
                                same_path(parent, &root.join("exports").join(id))
                            }));
                        }
                    }
                    if publish_path && !src
                        .ancestors()
                        .any(|dir| dir.as_os_str().eq_ignore_ascii_case(root.as_os_str()))
                    {
                        anyhow::ensure!(src.parent().is_some_and(|dir| {
                            exports.canonicalize().is_ok_and(|dest| {
                                same_path(dir, &dest)
                            })
                        }));
                        // Already in the caller's export directory. Continue walking siblings.
                        publish_path = false;
                    }
                    if publish_path {
                        let dest = exports.join(src.file_name().unwrap());
                        if copied.insert(src.clone()) {
                            std::fs::create_dir_all(exports)?;
                            let mut tmp = tempfile::NamedTempFile::new_in(exports)?;
                            std::io::copy(&mut std::fs::File::open(&src)?, &mut tmp)?;
                            tmp.persist(&dest)?;
                        }
                        *path = dest.to_string_lossy().into_owned();
                    }
                }
            }
            if let Some(Value::String(text)) = fields.get_mut("text")
                && let Ok(mut data) = serde_json::from_str::<Value>(text)
                && data.get("csv").is_some()
            {
                publish_once(&mut data, home, exports, copied)?;
                *text = data.to_string();
            }
            for val in fields.values_mut() {
                publish_once(val, home, exports, copied)?;
            }
        }
        Value::Array(items) => {
            for item in items {
                publish_once(item, home, exports, copied)?;
            }
        }
        _ => {}
    }
    Ok(())
}

#[test]
fn publishes_complete_csv_without_exposing_the_home() -> anyhow::Result<()> {
    let dir = tempfile::tempdir()?;
    let exports = tempfile::tempdir()?;
    let file = dir.path().join("result.csv");
    let rows = "key,count\nA,14\nB,17\n";
    std::fs::write(&file, rows)?;
    let data = serde_json::json!({"csv":file});
    let mut result =
        serde_json::json!({"structuredContent":data,"content":[{"text":data.to_string()}]});
    publish(&mut result, dir.path(), exports.path())?;
    let path = exports.path().join("result.csv");
    assert_eq!(result["structuredContent"]["csv"], path.to_str().unwrap());
    assert_eq!(std::fs::read_to_string(path)?, rows);
    let text: serde_json::Value =
        serde_json::from_str(result["content"][0]["text"].as_str().unwrap())?;
    assert_eq!(text, result["structuredContent"]);
    Ok(())
}

#[test]
fn forwards_non_json_without_altering_line_endings() -> anyhow::Result<()> {
    let dir = tempfile::tempdir()?;
    let input = b"diagnostic example.csv\r\n";
    let mut output = Vec::new();
    forward(input, &mut output, dir.path(), dir.path())?;
    assert_eq!(output, input);
    Ok(())
}

#[test]
fn exports_recreated_after_removal() -> anyhow::Result<()> {
    let root = tempfile::tempdir()?;
    let exports = root.path().join("out");
    let src = root.path().join("data.csv");
    std::fs::write(&src, "a\n1")?;
    let mut msg = serde_json::json!({"csv":src});
    publish(&mut msg, root.path(), &exports)?;
    assert_eq!(std::fs::read(exports.join("data.csv"))?, b"a\n1");
    Ok(())
}

#[test]
fn refuses_other_conversations_and_allows_workspace_import() -> anyhow::Result<()> {
    let dir = tempfile::tempdir()?;
    let private = dir.path().join("data-private");
    std::fs::create_dir_all(private.join("other"))?;
    for (path, blocked) in [
        (private.join("other/input.csv"), true),
        (dir.path().join("public.csv"), false),
    ] {
        std::fs::write(&path, "field\nrow")?;
        let call = serde_json::json!({"id":11,"method":"tools/call","params":{"name":"add_data_file","arguments":{"path":path}}});
        assert_eq!(
            refused_import(call.to_string().as_bytes(), &private.canonicalize()?).is_some(),
            blocked
        );
    }
    Ok(())
}

#[test]
fn publishes_daemon_fallback_and_fails_closed() -> anyhow::Result<()> {
    let dir = tempfile::tempdir()?;
    let out = tempfile::tempdir()?;
    let src = dir.path().join("exports/run.csv");
    std::fs::create_dir_all(src.parent().unwrap())?;
    std::fs::write(&src, "n\n1")?;
    let mut data = serde_json::json!({"csv":src});
    publish(&mut data, dir.path(), out.path())?;
    assert_eq!(data["csv"], out.path().join("run.csv").to_str().unwrap());
    let mut missing = serde_json::json!({"csv":dir.path().join("exports/missing.csv")});
    assert!(publish(&mut missing, dir.path(), out.path()).is_err());
    Ok(())
}
