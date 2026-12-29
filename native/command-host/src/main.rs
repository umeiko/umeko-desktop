use serde::Deserialize;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    io::{self, BufRead, Read, Write},
    net::{Ipv4Addr, Shutdown, TcpListener, TcpStream},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc::{self, Receiver, SyncSender, TrySendError},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};

mod hooks;
mod logs;
#[cfg(unix)]
#[path = "unix.rs"]
mod platform;
#[cfg(windows)]
#[path = "windows.rs"]
mod platform;

const MAX_LINE: u64 = 2 * 1024 * 1024;
const INPUT_LIMIT: usize = 8;
const CLOSED_INPUT: &str = "Standard input is closed for this command.";
const TICK: Duration = Duration::from_millis(10);

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Launch {
    args: Vec<String>,
    cwd: PathBuf,
    env: BTreeMap<String, String>,
    stdout_path: PathBuf,
    stderr_path: PathBuf,
    log_id: Option<String>,
    #[serde(default)]
    stdin_open: bool,
}

#[derive(Deserialize)]
#[serde(
    tag = "type",
    rename_all = "snake_case",
    rename_all_fields = "camelCase"
)]
enum Request {
    Launch {
        cmd_id: u64,
        #[serde(flatten)]
        request: Launch,
    },
    Stop {
        cmd_id: u64,
    },
    Write {
        cmd_id: u64,
        write_id: u64,
        input: String,
    },
    Shutdown,
}

struct ExitStatus {
    exit_code: Option<i64>,
    signal: Option<&'static str>,
}

struct Cleanup {
    cleanup: &'static str,
    remaining: Option<Vec<u32>>,
}

impl Cleanup {
    fn done() -> Self {
        Self {
            cleanup: "done",
            remaining: Some(Vec::new()),
        }
    }

    fn failed() -> Self {
        Self {
            cleanup: "failed",
            remaining: None,
        }
    }
}

struct Input {
    write_id: u64,
    text: String,
}

struct Command {
    stop: Arc<AtomicBool>,
    input: Option<SyncSender<Input>>,
}

type Commands = Arc<Mutex<HashMap<u64, Command>>>;
type Replies = Arc<Mutex<Box<dyn Write + Send>>>;
type ChildInput = Box<dyn Write + Send>;

fn emit(replies: &Replies, reply: &Value) -> io::Result<()> {
    let mut output = replies.lock().unwrap();
    serde_json::to_writer(&mut *output, reply)?;
    output.write_all(b"\n")?;
    output.flush()
}

fn acknowledge(replies: &Replies, cmd_id: u64, write_id: u64, error: Option<&str>) {
    let mut reply = json!({"type": "write_ack", "cmdId": cmd_id, "writeId": write_id});
    if let Some(error) = error {
        reply["error"] = json!(error);
    }
    let _ = emit(replies, &reply);
}

fn forward_input(
    mut stream: ChildInput,
    input: Receiver<Input>,
    stop: Arc<AtomicBool>,
    replies: Replies,
    cmd_id: u64,
) {
    for Input { write_id, text } in input {
        let closed = stop.load(Ordering::Acquire) || stream.write_all(text.as_bytes()).is_err();
        acknowledge(&replies, cmd_id, write_id, closed.then_some(CLOSED_INPUT));
        if closed {
            break;
        }
    }
}

fn process_error(error: &io::Error) -> Value {
    match error.raw_os_error() {
        Some(code) => json!(code),
        None => json!("Invalid command host arguments"),
    }
}

fn supervise(
    request: Launch,
    cmd_id: u64,
    stop: Arc<AtomicBool>,
    incoming: Receiver<Input>,
    replies: &Replies,
    managed: bool,
) -> (ExitStatus, Cleanup, Option<Value>) {
    let failed_status = ExitStatus {
        exit_code: Some(1),
        signal: None,
    };
    if stop.load(Ordering::Acquire) {
        return (failed_status, Cleanup::done(), None);
    }
    let (mut process, stdin) = match platform::Process::spawn(&request) {
        Ok(process) => process,
        Err(error) => return (failed_status, Cleanup::done(), Some(process_error(&error))),
    };
    let mut ready =
        json!({"type": "ready", "cmdId": cmd_id, "pid": process.pid(), "ppid": std::process::id()});
    if managed {
        ready["stdoutPath"] = json!(request.stdout_path);
        ready["stderrPath"] = json!(request.stderr_path);
    }
    let ready = emit(replies, &ready);
    if ready.is_err() {
        stop.store(true, Ordering::Release);
    }
    if let Some(stdin) = stdin {
        let replies = Arc::clone(replies);
        let stop = Arc::clone(&stop);
        thread::spawn(move || forward_input(stdin, incoming, stop, replies, cmd_id));
    }
    let (status, error) = loop {
        if stop.load(Ordering::Acquire) {
            break (failed_status, None);
        }
        match process.poll() {
            Ok(Some(status)) => break (status, None),
            Ok(None) => thread::sleep(TICK),
            Err(error) => break (failed_status, Some(process_error(&error))),
        }
    };
    stop.store(true, Ordering::Release);
    let cleanup = process.cleanup();
    (status, cleanup, error)
}

fn launch(
    commands: &Commands,
    replies: &Replies,
    cmd_id: u64,
    mut request: Launch,
    closing: &AtomicBool,
    store: Option<&Arc<logs::Store>>,
) -> io::Result<()> {
    let mut active = commands.lock().unwrap();
    if closing.load(Ordering::Acquire) {
        return Err(io::ErrorKind::Interrupted.into());
    }
    if active.contains_key(&cmd_id) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "Duplicate command ID",
        ));
    }
    let (input, incoming) = mpsc::sync_channel(INPUT_LIMIT);
    let stop = Arc::new(AtomicBool::new(false));
    active.insert(
        cmd_id,
        Command {
            stop: Arc::clone(&stop),
            input: request.stdin_open.then_some(input),
        },
    );
    let commands = Arc::clone(commands);
    let replies = Arc::clone(replies);
    let store = store.cloned();
    thread::spawn(move || {
        let output = store
            .as_ref()
            .zip(request.log_id.as_deref())
            .and_then(|(store, id)| store.allocate(id));
        if let Some(output) = &output {
            request.stdout_path = output.stdout();
            request.stderr_path = output.stderr();
        }
        let (status, cleanup, error) =
            supervise(request, cmd_id, stop, incoming, &replies, output.is_some());
        if cleanup.cleanup == "done" {
            if let Some(output) = output {
                let _ = output.finish();
            }
        }
        let mut reply = json!({
            "type": "exit", "cmdId": cmd_id, "exitCode": status.exit_code,
            "cleanup": cleanup.cleanup, "remaining": cleanup.remaining,
        });
        if let Some(signal) = status.signal {
            reply["signal"] = json!(signal);
        }
        if let Some(error) = error {
            reply["error"] = error;
        }
        commands.lock().unwrap().remove(&cmd_id);
        let _ = emit(&replies, &reply);
    });
    Ok(())
}

fn control(
    stream: impl BufRead,
    commands: &Commands,
    replies: &Replies,
    closing: &AtomicBool,
    store: Option<&Arc<logs::Store>>,
) -> io::Result<()> {
    let mut stream = stream;
    let mut line = Vec::new();
    loop {
        line.clear();
        if (&mut stream)
            .take(MAX_LINE + 1)
            .read_until(b'\n', &mut line)?
            == 0
        {
            return Ok(());
        }
        if line.len() as u64 > MAX_LINE || line.last() != Some(&b'\n') {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                "Invalid command host control line",
            ));
        }
        match serde_json::from_slice(&line)? {
            Request::Launch { cmd_id, request } => {
                launch(commands, replies, cmd_id, request, closing, store)?
            }
            Request::Shutdown => return Ok(()),
            Request::Stop { cmd_id } => {
                if let Some(command) = commands.lock().unwrap().get(&cmd_id) {
                    command.stop.store(true, Ordering::Release);
                }
            }
            Request::Write {
                cmd_id,
                write_id,
                input,
            } => {
                let active = commands.lock().unwrap();
                let sender = active
                    .get(&cmd_id)
                    .filter(|command| !command.stop.load(Ordering::Acquire))
                    .and_then(|command| command.input.as_ref());
                let error = sender.map_or(Some(CLOSED_INPUT), |sender| {
                    match sender.try_send(Input {
                        write_id,
                        text: input,
                    }) {
                        Ok(()) => None,
                        Err(TrySendError::Full(_)) => Some("Command input queue is full"),
                        Err(TrySendError::Disconnected(_)) => Some(CLOSED_INPUT),
                    }
                });
                drop(active);
                if let Some(error) = error {
                    acknowledge(replies, cmd_id, write_id, Some(error));
                }
            }
        }
    }
}

fn stop_commands(commands: &Commands) {
    for command in commands.lock().unwrap().values() {
        command.stop.store(true, Ordering::Release);
    }
}

fn wait_commands(commands: &Commands, deadline: Instant) {
    while !commands.lock().unwrap().is_empty() && Instant::now() < deadline {
        thread::sleep(TICK);
    }
}

fn run_connection(
    input: impl BufRead,
    commands: &Commands,
    output: impl Write + Send + 'static,
    closing: &AtomicBool,
    store: Option<&Arc<logs::Store>>,
) -> io::Result<()> {
    let replies: Replies = Arc::new(Mutex::new(Box::new(output)));
    emit(
        &replies,
        &json!({"type": "host_ready", "pid": std::process::id()}),
    )?;
    let result = control(input, commands, &replies, closing, store);
    stop_commands(commands);
    wait_commands(commands, Instant::now() + Duration::from_millis(650));
    if result.is_err() {
        let _ = emit(
            &replies,
            &json!({"type": "error", "error": "Invalid command host control connection"}),
        );
    }
    result
}

fn authenticate<'a>(
    stream: &'a TcpStream,
    token: &str,
) -> io::Result<io::BufReader<&'a TcpStream>> {
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    let mut input = io::BufReader::new(stream);
    let mut first = Vec::new();
    (&mut input).take(256).read_until(b'\n', &mut first)?;
    let auth = serde_json::from_slice::<Value>(&first)?;
    let supplied = auth["auth"].as_str().unwrap_or("");
    if supplied.len() != token.len()
        || supplied
            .bytes()
            .zip(token.bytes())
            .fold(0, |acc, (a, b)| acc | (a ^ b))
            != 0
    {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    stream.set_read_timeout(None)?;
    Ok(input)
}

fn serve(endpoint: &Path, token: String, store: Option<Arc<logs::Store>>) -> io::Result<()> {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
    let staging = endpoint.with_extension("tmp");
    std::fs::write(&staging, listener.local_addr()?.port().to_string())?;
    std::fs::rename(staging, endpoint)?;
    // Only the desktop owns this stream. EOF also handles an unexpected
    // desktop exit without granting control of another Pi connection.
    let shutting_down = Arc::new(AtomicBool::new(false));
    let connections = Arc::new(Mutex::new(HashMap::<u64, (TcpStream, Commands)>::new()));
    {
        let shutting_down = Arc::clone(&shutting_down);
        let connections = Arc::clone(&connections);
        let token = Arc::new(token);
        thread::spawn(move || {
            for (id, stream) in listener.incoming().enumerate() {
                let Ok(stream) = stream else { break };
                if shutting_down.load(Ordering::Acquire) {
                    break;
                }
                let connections = Arc::clone(&connections);
                let token = Arc::clone(&token);
                let shutting_down = Arc::clone(&shutting_down);
                let store = store.clone();
                thread::spawn(move || {
                    let Ok(input) = authenticate(&stream, &token) else {
                        return;
                    };
                    let Ok(output) = stream.try_clone() else {
                        return;
                    };
                    let Ok(control_socket) = stream.try_clone() else {
                        return;
                    };
                    let commands = Commands::default();
                    {
                        let mut active = connections.lock().unwrap();
                        if shutting_down.load(Ordering::Acquire) {
                            return;
                        }
                        active.insert(id as u64, (control_socket, Arc::clone(&commands)));
                    }
                    let _ =
                        run_connection(input, &commands, output, &shutting_down, store.as_ref());
                    connections.lock().unwrap().remove(&(id as u64));
                });
            }
        });
    }
    let mut unused = io::sink();
    let result = io::copy(&mut io::stdin().lock(), &mut unused);
    shutting_down.store(true, Ordering::Release);
    let active: Vec<_> = connections
        .lock()
        .unwrap()
        .values()
        .map(|(socket, commands)| {
            let _ = socket.shutdown(Shutdown::Both);
            stop_commands(commands);
            Arc::clone(commands)
        })
        .collect();
    let deadline = Instant::now() + Duration::from_millis(650);
    for commands in active {
        wait_commands(&commands, deadline);
    }
    let _ = std::fs::remove_file(endpoint);
    result.map(|_| ())
}

fn main() -> io::Result<()> {
    let mut arguments = std::env::args_os().skip(1).peekable();
    #[cfg(unix)]
    if arguments.next_if(|value| value == "--hook-guard").is_some() {
        return platform::guard_hook_group();
    }
    if let Some(mode) = arguments.next_if(|value| value == "--hooks" || value == "--hooks-live") {
        if arguments.next().is_some() {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let response = hooks::run(mode == "--hooks-live");
        serde_json::to_writer(io::stdout(), &response)?;
        return Ok(());
    }
    let endpoint = if arguments.next_if(|value| value == "--serve").is_some() {
        Some(arguments.next().ok_or(io::ErrorKind::InvalidInput)?)
    } else {
        None
    };
    let profile = match arguments.next() {
        Some(value) if value == "--log-profile" => {
            Some(arguments.next().ok_or(io::ErrorKind::InvalidInput)?)
        }
        Some(_) => return Err(io::ErrorKind::InvalidInput.into()),
        None => None,
    };
    if arguments.next().is_some() {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let store = profile
        .as_deref()
        .and_then(|value| logs::Store::start(Path::new(value)));
    if let Some(endpoint) = endpoint {
        let token = std::env::var("UMEKO_COMMAND_HOST_AUTH")
            .ok()
            .filter(|value| value.len() == 64)
            .ok_or(io::ErrorKind::PermissionDenied)?;
        return serve(Path::new(&endpoint), token, store);
    }
    run_connection(
        io::stdin().lock(),
        &Commands::default(),
        io::stdout(),
        &AtomicBool::new(false),
        store.as_ref(),
    )
}
