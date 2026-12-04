use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    fs::File,
    io::{BufReader, Read},
    path::{Path, PathBuf},
    time::Duration,
};
use sysinfo::{Pid, ProcessRefreshKind, ProcessesToUpdate, System};

use crate::{Input, unix_ms};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
enum Role {
    Umeko,
    Pi,
    GlobalAgent,
    CommandHost,
    TerminalHost,
    WidgetHost,
    ScheduledTaskHost,
    McpServer,
    BackgroundCommand,
    CommandProcess,
    OtherChildProcess,
}

#[derive(Debug, Default, Clone, Copy, Serialize, Deserialize)]
struct StatusCounts {
    running: u32,
    queued: u32,
    completed: u32,
    error: u32,
    stopped: u32,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Session {
    session_id: Option<String>,
    session_kind: String,
    busy: bool,
    subagents_by_status: StatusCounts,
    subagents_loaded_by_status: Option<StatusCounts>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct KnownProcess {
    pid: u32,
    role: Role,
    #[serde(default)]
    mcp_configs: Vec<PathBuf>,
    #[serde(flatten)]
    session: Option<Session>,
}

#[derive(Default, Serialize)]
#[serde(rename_all = "camelCase")]
struct InstanceCounts {
    pi_processes: u32,
    global_agents: u32,
    command_hosts: u32,
    terminal_hosts: u32,
    widget_hosts: u32,
    scheduled_task_hosts: u32,
    mcp_servers: u32,
    background_commands: u32,
    command_processes: u32,
    other_child_processes: u32,
}

impl InstanceCounts {
    fn add(&mut self, role: Role) {
        match role {
            Role::Umeko => {}
            Role::Pi => self.pi_processes += 1,
            Role::GlobalAgent => self.global_agents += 1,
            Role::CommandHost => self.command_hosts += 1,
            Role::TerminalHost => self.terminal_hosts += 1,
            Role::WidgetHost => self.widget_hosts += 1,
            Role::ScheduledTaskHost => self.scheduled_task_hosts += 1,
            Role::McpServer => self.mcp_servers += 1,
            Role::BackgroundCommand => self.background_commands += 1,
            Role::CommandProcess => self.command_processes += 1,
            Role::OtherChildProcess => self.other_child_processes += 1,
        }
    }
}

struct TreeProcess {
    parent: Option<u32>,
    executable_name: String,
    start_time: u64,
}

fn basename(value: &str) -> String {
    value
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or_default()
        .to_owned()
}

fn command_key(value: &str) -> String {
    let name = basename(value);
    if cfg!(windows) {
        let name = name.to_ascii_lowercase();
        return name.strip_suffix(".exe").unwrap_or(&name).to_owned();
    }
    name
}

fn mcp_commands(path: &Path) -> Option<HashSet<String>> {
    let input = BufReader::new(File::open(path).ok()?).take(2 * 1024 * 1024);
    let config: serde_json::Value = serde_json::from_reader(input).ok()?;
    Some(
        config
            .get("mcpServers")?
            .as_object()?
            .values()
            .filter_map(|server| server.get("command")?.as_str())
            .map(command_key)
            .filter(|name| !name.is_empty())
            .collect(),
    )
}

fn classify(
    tree: &BTreeMap<u32, TreeProcess>,
    main: u32,
    collector: u32,
    known: &HashMap<u32, &KnownProcess>,
    mcp: &HashMap<u32, HashSet<String>>,
) -> BTreeMap<u32, Role> {
    if !tree.contains_key(&main) {
        return BTreeMap::new();
    }
    let mut children = HashMap::<u32, Vec<u32>>::new();
    for (&pid, process) in tree {
        if let Some(parent) = process.parent
            && tree
                .get(&parent)
                .is_some_and(|p| p.start_time <= process.start_time)
        {
            children.entry(parent).or_default().push(pid);
        }
    }
    let mut roles = BTreeMap::from([(main, Role::Umeko)]);
    let mut pending = vec![(main, None, false)];
    while let Some((parent, pi, in_command)) = pending.pop() {
        for &pid in children.get(&parent).into_iter().flatten() {
            if pid == collector || roles.contains_key(&pid) {
                continue;
            }
            let configured_mcp = pi
                .and_then(|owner| mcp.get(&owner))
                .is_some_and(|names| names.contains(&command_key(&tree[&pid].executable_name)));
            let role = if in_command {
                Role::CommandProcess
            } else if roles[&parent] == Role::CommandHost {
                Role::BackgroundCommand
            } else if let Some(known) = known.get(&pid) {
                known.role
            } else if configured_mcp {
                Role::McpServer
            } else {
                Role::OtherChildProcess
            };
            roles.insert(pid, role);
            let pi = if matches!(role, Role::Pi | Role::GlobalAgent) {
                Some(pid)
            } else {
                pi
            };
            pending.push((
                pid,
                pi,
                matches!(role, Role::BackgroundCommand | Role::CommandProcess),
            ));
        }
    }
    roles
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct ProcessSample<'a> {
    pid: u32,
    executable_name: String,
    role: Role,
    #[serde(flatten, skip_serializing_if = "Option::is_none")]
    session: Option<&'a Session>,
    #[serde(flatten, skip_serializing_if = "Option::is_none")]
    loaded: Option<Loaded>,
    working_set_bytes: u64,
    private_bytes: Option<u64>,
    cpu_percent_of_machine: f32,
    cpu_time_ms: u64,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Loaded {
    subagents_loaded_in_memory: Option<u64>,
    subagents_memory_query_unavailable: bool,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Memory {
    sampled_at_unix_ms: u64,
    machine_total_bytes: u64,
    machine_available_bytes: u64,
    machine_used_percent: f64,
    umeko_working_set_bytes: u64,
    umeko_private_bytes: Option<u64>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct CpuWindow {
    window_start_unix_ms: u64,
    window_end_unix_ms: u64,
    logical_cores: usize,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct Snapshot<'a> {
    umeko_version: &'a str,
    pi_version: &'a str,
    umeko_uptime_ms: Option<u64>,
    os_uptime_ms: Option<u64>,
    os_version: Option<String>,
    instances: InstanceCounts,
    processes: Vec<ProcessSample<'a>>,
    memory: Memory,
    cpu: CpuWindow,
}

pub(crate) fn collect(
    input: &Input,
    sample_time: Duration,
) -> Result<Snapshot<'_>, sysinfo::Error> {
    let mut system = System::new()?;
    system.refresh_cpu_list(sysinfo::CpuRefreshKind::nothing());
    let logical_cores = system.cpus().len().max(1);
    let refresh = ProcessRefreshKind::nothing().with_cpu().with_memory();
    #[cfg(not(windows))]
    let refresh = refresh.with_exe(sysinfo::UpdateKind::OnlyIfNotSet);
    let start = unix_ms();
    system.refresh_processes_specifics(ProcessesToUpdate::All, true, refresh);
    std::thread::sleep(sample_time);
    let end = unix_ms();
    system.refresh_processes_specifics(ProcessesToUpdate::All, true, refresh);
    system.refresh_memory();
    let sampled_at = unix_ms();
    let tree = system
        .processes()
        .iter()
        .map(|(pid, process)| {
            (
                pid.as_u32(),
                TreeProcess {
                    parent: process.parent().map(Pid::as_u32),
                    executable_name: process
                        .exe()
                        .and_then(Path::file_name)
                        .map(|name| basename(&name.to_string_lossy()))
                        .unwrap_or_else(|| basename(&process.name().to_string_lossy())),
                    start_time: process.start_time(),
                },
            )
        })
        .collect();
    let known: HashMap<_, _> = input.processes.iter().map(|row| (row.pid, row)).collect();
    let mut commands_by_config = HashMap::new();
    let mcp = known
        .iter()
        .filter(|(_, row)| !row.mcp_configs.is_empty())
        .map(|(&pid, row)| {
            let commands = row
                .mcp_configs
                .iter()
                .flat_map(|path| {
                    commands_by_config
                        .entry(path)
                        .or_insert_with(|| mcp_commands(path).unwrap_or_default())
                        .clone()
                })
                .collect();
            (pid, commands)
        })
        .collect();
    let roles = classify(&tree, input.main_pid, std::process::id(), &known, &mcp);
    let mut instances = InstanceCounts::default();
    let processes: Vec<_> = roles
        .into_iter()
        .map(|(pid, role)| {
            instances.add(role);
            let process = &system.processes()[&Pid::from_u32(pid)];
            let session = known.get(&pid).and_then(|known| known.session.as_ref());
            let loaded = session.map(|session| Loaded {
                subagents_loaded_in_memory: session.subagents_loaded_by_status.map(|counts| {
                    u64::from(counts.completed)
                        + u64::from(counts.error)
                        + u64::from(counts.stopped)
                }),
                subagents_memory_query_unavailable: session.subagents_loaded_by_status.is_none(),
            });
            ProcessSample {
                pid,
                executable_name: tree[&pid].executable_name.clone(),
                role,
                session,
                loaded,
                working_set_bytes: process.memory(),
                private_bytes: cfg!(windows).then(|| process.virtual_memory()),
                cpu_percent_of_machine: (process.cpu_usage() / logical_cores as f32)
                    .clamp(0.0, 100.0),
                cpu_time_ms: process.accumulated_cpu_time(),
            }
        })
        .collect();
    let total = system.total_memory();
    let available = system.available_memory();
    let memory = Memory {
        sampled_at_unix_ms: sampled_at,
        machine_total_bytes: total,
        machine_available_bytes: available,
        machine_used_percent: total.saturating_sub(available) as f64 * 100.0 / total.max(1) as f64,
        umeko_working_set_bytes: processes.iter().map(|p| p.working_set_bytes).sum(),
        umeko_private_bytes: cfg!(windows)
            .then(|| processes.iter().filter_map(|p| p.private_bytes).sum()),
    };
    Ok(Snapshot {
        umeko_version: &input.umeko_version,
        pi_version: &input.pi_version,
        umeko_uptime_ms: system
            .process(Pid::from_u32(input.main_pid))
            .map(|p| sampled_at.saturating_sub(p.start_time() * 1000)),
        os_uptime_ms: System::uptime().ok().map(|seconds| seconds * 1000),
        os_version: System::long_os_version().ok(),
        instances,
        processes,
        memory,
        cpu: CpuWindow {
            window_start_unix_ms: start,
            window_end_unix_ms: end,
            logical_cores,
        },
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn classifies_the_umeko_tree_and_counts_command_roots() {
        let tree = [
            (1, None, "umeko"),
            (2, Some(1), "node"),
            (3, Some(1), "node"),
            (4, Some(2), "mcp"),
            (5, Some(2), "git"),
            (6, Some(1), "host"),
            (7, Some(6), "shell"),
            (8, Some(7), "ping"),
            (9, Some(1), "collector"),
            (10, Some(9), "ignored"),
            (11, None, "unrelated"),
            (12, Some(2), "shell"),
            (13, Some(12), "ping"),
        ]
        .into_iter()
        .map(|(pid, parent, name)| {
            (
                pid,
                TreeProcess {
                    parent,
                    executable_name: name.into(),
                    start_time: 1,
                },
            )
        })
        .collect();
        let processes = [
            (2, Role::Pi),
            (3, Role::GlobalAgent),
            (6, Role::CommandHost),
            (12, Role::BackgroundCommand),
        ]
        .map(|(pid, role)| KnownProcess {
            pid,
            role,
            mcp_configs: vec![],
            session: None,
        });
        let known = processes.iter().map(|row| (row.pid, row)).collect();
        let roles = classify(
            &tree,
            1,
            9,
            &known,
            &HashMap::from([(2, HashSet::from(["mcp".into()]))]),
        );
        assert_eq!(
            roles,
            BTreeMap::from([
                (1, Role::Umeko),
                (2, Role::Pi),
                (3, Role::GlobalAgent),
                (4, Role::McpServer),
                (5, Role::OtherChildProcess),
                (6, Role::CommandHost),
                (7, Role::BackgroundCommand),
                (8, Role::CommandProcess),
                (12, Role::BackgroundCommand),
                (13, Role::CommandProcess),
            ])
        );
    }

    #[test]
    fn json_shape_only_exposes_snapshot_fields() {
        let pid = std::process::id();
        let input: Input = serde_json::from_value(serde_json::json!({
            "mainPid":pid,"dataDirectory":".","agentDirectory":".","umekoVersion":"0.0.0","piVersion":"1.0",
            "processes":[{"pid":pid,"role":"pi","sessionId":"sample","sessionKind":"chat","busy":true,
                "subagentsByStatus":{"running":1,"queued":0,"completed":3,"error":1,"stopped":0},
                "subagentsLoadedByStatus":{"running":1,"queued":0,"completed":1,"error":0,"stopped":0},
                "title":"private","commandLine":"private"}]
        })).unwrap();
        let snapshot =
            serde_json::to_value(collect(&input, Duration::from_millis(1)).unwrap()).unwrap();
        let keys = |value: &serde_json::Value| {
            value
                .as_object()
                .unwrap()
                .keys()
                .cloned()
                .collect::<Vec<_>>()
        };
        assert_eq!(
            keys(&snapshot),
            [
                "cpu",
                "instances",
                "memory",
                "osUptimeMs",
                "osVersion",
                "piVersion",
                "processes",
                "umekoUptimeMs",
                "umekoVersion"
            ]
        );
        let row = snapshot["processes"]
            .as_array()
            .unwrap()
            .iter()
            .find(|row| row["pid"].as_u64() == Some(u64::from(pid)))
            .expect("the snapshot must contain the test process");
        assert_eq!(
            keys(row),
            [
                "busy",
                "cpuPercentOfMachine",
                "cpuTimeMs",
                "executableName",
                "pid",
                "privateBytes",
                "role",
                "sessionId",
                "sessionKind",
                "subagentsByStatus",
                "subagentsLoadedByStatus",
                "subagentsLoadedInMemory",
                "subagentsMemoryQueryUnavailable",
                "workingSetBytes"
            ]
        );
        assert_eq!(row["subagentsLoadedInMemory"], 1);
        assert!(!snapshot.to_string().contains("\"private\""));
    }
}
