use crate::{ChildInput, Cleanup, ExitStatus, Launch, TICK};
use std::{
    fs::File,
    io,
    os::unix::process::{CommandExt, ExitStatusExt},
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, Instant},
};

// A bridge can kill a one-shot host without giving it a chance to run
// cleanup. Keep a group leader whose stdin is owned only by that host.
pub fn guard_hook_group() -> io::Result<()> {
    use std::io::Read;
    let pid = std::process::id() as libc::pid_t;
    if unsafe { libc::getpgrp() } != pid {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let _ = io::stdin().read_exact(&mut [0]);
    unsafe { libc::kill(-pid, libc::SIGKILL) };
    Ok(())
}

struct GroupLeader(Child);

impl Drop for GroupLeader {
    fn drop(&mut self) {
        drop(self.0.stdin.take());
        let _ = self.0.wait();
    }
}

pub struct Process(Child, Option<GroupLeader>);

impl Process {
    pub fn spawn(request: &Launch) -> io::Result<(Self, Option<ChildInput>)> {
        Self::spawn_in_group(request, None)
    }

    pub fn spawn_hook(request: &Launch) -> io::Result<(Self, Option<ChildInput>)> {
        let leader = Command::new(std::env::current_exe()?)
            .arg("--hook-guard")
            .process_group(0)
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()?;
        Self::spawn_in_group(request, Some(GroupLeader(leader)))
    }

    fn spawn_in_group(
        request: &Launch,
        leader: Option<GroupLeader>,
    ) -> io::Result<(Self, Option<ChildInput>)> {
        let (file, args) = request
            .args
            .split_first()
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "Missing executable"))?;
        let mut child = Command::new(file)
            .args(args)
            .current_dir(&request.cwd)
            .env_clear()
            .envs(&request.env)
            .stdin(if request.stdin_open {
                Stdio::piped()
            } else {
                Stdio::null()
            })
            .stdout(File::create(&request.stdout_path)?)
            .stderr(File::create(&request.stderr_path)?)
            .process_group(leader.as_ref().map_or(0, |group| group.0.id() as i32))
            .spawn()?;
        let input = child
            .stdin
            .take()
            .map(|stdin| Box::new(stdin) as ChildInput);
        Ok((Self(child, leader), input))
    }

    pub fn pid(&self) -> u32 {
        self.0.id()
    }

    pub fn poll(&mut self) -> io::Result<Option<ExitStatus>> {
        Ok(self.0.try_wait()?.map(|status| ExitStatus {
            exit_code: status.code().map(i64::from),
            signal: match status.signal() {
                Some(libc::SIGKILL) => Some("SIGKILL"),
                Some(libc::SIGTERM) => Some("SIGTERM"),
                Some(libc::SIGINT) => Some("SIGINT"),
                _ => None,
            },
        }))
    }

    pub fn cleanup(&mut self) -> Cleanup {
        // The shell can leave descendants in its group after a normal exit.
        // Send the signal to the group before waiting on the leader.
        let group = self.1.as_ref().map_or(self.pid(), |leader| leader.0.id());
        if unsafe { libc::kill(-(group as libc::pid_t), libc::SIGKILL) } != 0
            && io::Error::last_os_error().raw_os_error() != Some(libc::ESRCH)
        {
            return Cleanup::failed();
        }
        let deadline = Instant::now() + Duration::from_millis(500);
        loop {
            match self.0.try_wait() {
                Ok(Some(_)) => return Cleanup::done(),
                Ok(None) if Instant::now() < deadline => thread::sleep(TICK),
                Ok(None) => {
                    return Cleanup {
                        cleanup: "timed_out",
                        remaining: Some(vec![self.pid()]),
                    }
                }
                Err(_) => return Cleanup::failed(),
            }
        }
    }
}
