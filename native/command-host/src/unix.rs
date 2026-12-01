use crate::{ChildInput, Cleanup, ExitStatus, Launch, TICK};
use std::{
    fs::File,
    io,
    os::unix::process::{CommandExt, ExitStatusExt},
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, Instant},
};

pub struct Process(Child);

impl Process {
    pub fn spawn(request: &Launch) -> io::Result<(Self, Option<ChildInput>)> {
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
            .process_group(0)
            .spawn()?;
        let input = child
            .stdin
            .take()
            .map(|stdin| Box::new(stdin) as ChildInput);
        Ok((Self(child), input))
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
        if unsafe { libc::kill(-(self.pid() as libc::pid_t), libc::SIGKILL) } != 0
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
