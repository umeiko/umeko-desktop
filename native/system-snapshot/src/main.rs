mod processes;
mod storage;

use serde::{Deserialize, Serialize};
use std::{
    io::{self, BufReader, BufWriter, Write},
    path::PathBuf,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Input {
    main_pid: u32,
    data_directory: PathBuf,
    agent_directory: PathBuf,
    umeko_version: String,
    pi_version: String,
    processes: Vec<processes::KnownProcess>,
}

fn unix_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

fn write_section(output: &mut impl Write, section: impl Serialize) -> io::Result<()> {
    serde_json::to_writer(&mut *output, &section)?;
    output.write_all(b"\n")?;
    output.flush()
}

fn run() -> io::Result<()> {
    let input: Input = serde_json::from_reader(BufReader::new(io::stdin().lock()))?;
    let mut output = BufWriter::new(io::stdout().lock());
    let snapshot = processes::collect(&input, Duration::from_secs(1)).map_err(io::Error::other)?;
    write_section(&mut output, snapshot)?;
    let storage = storage::collect(&input.data_directory, &input.agent_directory);
    write_section(&mut output, serde_json::json!({ "storage": storage }))
}

fn main() -> std::process::ExitCode {
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("--version")) {
        println!("umeko-system-snapshot {}", env!("CARGO_PKG_VERSION"));
        return std::process::ExitCode::SUCCESS;
    }
    if run().is_err() {
        eprintln!("无法读取采集请求或写入采集结果");
        return std::process::ExitCode::FAILURE;
    }
    std::process::ExitCode::SUCCESS
}
