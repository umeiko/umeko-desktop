use crate::{ChildInput, Cleanup, ExitStatus, Launch, TICK};
use std::{
    ffi::{c_void, OsStr},
    fs::File,
    io,
    mem::{size_of, zeroed},
    os::windows::{
        ffi::OsStrExt,
        io::{AsRawHandle, FromRawHandle, OwnedHandle},
    },
    ptr::{null, null_mut},
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::{
    Foundation::{
        DuplicateHandle, DUPLICATE_SAME_ACCESS, ERROR_MORE_DATA, HANDLE, WAIT_OBJECT_0,
        WAIT_TIMEOUT,
    },
    System::{
        JobObjects::{
            CreateJobObjectW, JobObjectBasicProcessIdList, JobObjectExtendedLimitInformation,
            QueryInformationJobObject, SetInformationJobObject, TerminateJobObject,
            JOBOBJECT_BASIC_PROCESS_ID_LIST, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        },
        Threading::{
            CreateProcessW, DeleteProcThreadAttributeList, GetCurrentProcess, GetExitCodeProcess,
            InitializeProcThreadAttributeList, UpdateProcThreadAttribute, WaitForSingleObject,
            CREATE_NO_WINDOW, CREATE_UNICODE_ENVIRONMENT, EXTENDED_STARTUPINFO_PRESENT,
            LPPROC_THREAD_ATTRIBUTE_LIST, PROCESS_INFORMATION, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
            PROC_THREAD_ATTRIBUTE_JOB_LIST, STARTF_USESTDHANDLES, STARTUPINFOEXW,
        },
    },
};

fn check(ok: i32) -> io::Result<()> {
    if ok != 0 {
        Ok(())
    } else {
        Err(io::Error::last_os_error())
    }
}

fn wide(value: &OsStr) -> io::Result<Vec<u16>> {
    let mut encoded: Vec<_> = value.encode_wide().collect();
    if encoded.contains(&0) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "NUL in command host arguments",
        ));
    }
    encoded.push(0);
    Ok(encoded)
}

fn quote_arg(value: &str, line: &mut String) {
    line.push('"');
    let mut slashes = 0;
    for character in value.chars() {
        if character == '\\' {
            slashes += 1;
            continue;
        }
        let escaped = if character == '"' {
            slashes * 2 + 1
        } else {
            slashes
        };
        line.extend(std::iter::repeat_n('\\', escaped));
        line.push(character);
        slashes = 0;
    }
    line.extend(std::iter::repeat_n('\\', slashes * 2));
    line.push('"');
}

fn command_line(args: &[String]) -> io::Result<Vec<u16>> {
    let mut line = String::new();
    for argument in args {
        if !line.is_empty() {
            line.push(' ');
        }
        quote_arg(argument, &mut line);
    }
    wide(OsStr::new(&line))
}

fn environment(request: &Launch) -> io::Result<Vec<u16>> {
    // Node has already applied case-insensitive overrides for Windows. Preserve
    // drive variables such as =C: and sort by the case-folded variable name.
    let mut vars: Vec<_> = request.env.iter().collect();
    vars.sort_by_cached_key(|(name, _)| name.to_uppercase());
    let mut block = Vec::new();
    for (name, value) in vars {
        block.extend(wide(OsStr::new(&format!("{name}={value}")))?);
    }
    if block.is_empty() {
        block.push(0);
    }
    block.push(0);
    Ok(block)
}

fn inheritable(handle: &impl AsRawHandle) -> io::Result<OwnedHandle> {
    unsafe {
        let current = GetCurrentProcess();
        let mut copy = null_mut();
        check(DuplicateHandle(
            current,
            handle.as_raw_handle(),
            current,
            &mut copy,
            0,
            1,
            DUPLICATE_SAME_ACCESS,
        ))?;
        Ok(OwnedHandle::from_raw_handle(copy))
    }
}

struct Attributes(Vec<usize>);

impl Attributes {
    fn new() -> io::Result<Self> {
        let mut size = 0;
        unsafe { InitializeProcThreadAttributeList(null_mut(), 2, 0, &mut size) };
        let mut buffer = vec![0_usize; size.div_ceil(size_of::<usize>())];
        check(unsafe {
            InitializeProcThreadAttributeList(buffer.as_mut_ptr().cast(), 2, 0, &mut size)
        })?;
        Ok(Self(buffer))
    }

    fn pointer(&mut self) -> LPPROC_THREAD_ATTRIBUTE_LIST {
        self.0.as_mut_ptr().cast()
    }

    fn set(&mut self, kind: u32, handles: &[HANDLE]) -> io::Result<()> {
        check(unsafe {
            UpdateProcThreadAttribute(
                self.pointer(),
                0,
                kind as usize,
                handles.as_ptr().cast(),
                std::mem::size_of_val(handles),
                null_mut(),
                null(),
            )
        })
    }
}

impl Drop for Attributes {
    fn drop(&mut self) {
        unsafe { DeleteProcThreadAttributeList(self.pointer()) };
    }
}

pub struct Process {
    job: OwnedHandle,
    process: OwnedHandle,
    pid: u32,
}

impl Process {
    pub fn spawn(request: &Launch) -> io::Result<(Self, Option<ChildInput>)> {
        let file = request
            .args
            .first()
            .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "Missing executable"))?;
        let file = wide(OsStr::new(file))?;
        let cwd = wide(request.cwd.as_os_str())?;
        let mut line = command_line(&request.args)?;
        let env = environment(request)?;
        let stdout = inheritable(&File::create(&request.stdout_path)?)?;
        let stderr = inheritable(&File::create(&request.stderr_path)?)?;
        let (stdin, input) = if request.stdin_open {
            let (reader, writer) = io::pipe()?;
            (inheritable(&reader)?, Some(Box::new(writer) as ChildInput))
        } else {
            (inheritable(&File::open("NUL")?)?, None)
        };
        let job = unsafe {
            let handle = CreateJobObjectW(null(), null());
            if handle.is_null() {
                return Err(io::Error::last_os_error());
            }
            OwnedHandle::from_raw_handle(handle)
        };
        let mut limits = unsafe { zeroed::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() };
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        check(unsafe {
            SetInformationJobObject(
                job.as_raw_handle(),
                JobObjectExtendedLimitInformation,
                (&limits as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )
        })?;

        let handles = [
            stdin.as_raw_handle(),
            stdout.as_raw_handle(),
            stderr.as_raw_handle(),
        ];
        let jobs = [job.as_raw_handle()];
        let mut attributes = Attributes::new()?;
        attributes.set(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &handles)?;
        // Assign the job at creation so the child cannot spawn outside it.
        attributes.set(PROC_THREAD_ATTRIBUTE_JOB_LIST, &jobs)?;
        let mut startup = unsafe { zeroed::<STARTUPINFOEXW>() };
        startup.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
        startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        [
            startup.StartupInfo.hStdInput,
            startup.StartupInfo.hStdOutput,
            startup.StartupInfo.hStdError,
        ] = handles;
        startup.lpAttributeList = attributes.pointer();
        let mut info = unsafe { zeroed::<PROCESS_INFORMATION>() };
        check(unsafe {
            CreateProcessW(
                file.as_ptr(),
                line.as_mut_ptr(),
                null(),
                null(),
                1,
                CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT,
                env.as_ptr().cast(),
                cwd.as_ptr(),
                &startup.StartupInfo,
                &mut info,
            )
        })?;
        let process = unsafe { OwnedHandle::from_raw_handle(info.hProcess) };
        drop(unsafe { OwnedHandle::from_raw_handle(info.hThread) });
        Ok((
            Self {
                job,
                process,
                pid: info.dwProcessId,
            },
            input,
        ))
    }

    pub fn pid(&self) -> u32 {
        self.pid
    }

    pub fn poll(&mut self) -> io::Result<Option<ExitStatus>> {
        match unsafe { WaitForSingleObject(self.process.as_raw_handle(), 0) } {
            WAIT_OBJECT_0 => {
                let mut code = 0;
                check(unsafe { GetExitCodeProcess(self.process.as_raw_handle(), &mut code) })?;
                Ok(Some(ExitStatus {
                    exit_code: Some(i64::from(code)),
                    signal: None,
                }))
            }
            WAIT_TIMEOUT => Ok(None),
            _ => Err(io::Error::last_os_error()),
        }
    }

    fn members(&self) -> io::Result<Vec<u32>> {
        let mut capacity: usize = 16;
        loop {
            let header_size = std::mem::offset_of!(JOBOBJECT_BASIC_PROCESS_ID_LIST, ProcessIdList);
            let bytes = header_size + capacity * size_of::<usize>();
            let mut buffer = vec![0_usize; bytes.div_ceil(size_of::<usize>())];
            if unsafe {
                QueryInformationJobObject(
                    self.job.as_raw_handle(),
                    JobObjectBasicProcessIdList,
                    buffer.as_mut_ptr().cast::<c_void>(),
                    bytes as u32,
                    null_mut(),
                )
            } != 0
            {
                let list = buffer.as_ptr().cast::<JOBOBJECT_BASIC_PROCESS_ID_LIST>();
                let count = unsafe { (*list).NumberOfProcessIdsInList as usize };
                if count > capacity {
                    return Err(io::ErrorKind::InvalidData.into());
                }
                let pids = unsafe {
                    std::slice::from_raw_parts(
                        std::ptr::addr_of!((*list).ProcessIdList).cast::<usize>(),
                        count,
                    )
                };
                return Ok(pids.iter().map(|&pid| pid as u32).collect());
            }
            let error = io::Error::last_os_error();
            if error.raw_os_error() != Some(ERROR_MORE_DATA as i32) {
                return Err(error);
            }
            capacity *= 2;
        }
    }

    pub fn cleanup(&mut self) -> Cleanup {
        let Ok(remaining) = self.members() else {
            return Cleanup::failed();
        };
        if remaining.is_empty() {
            return Cleanup::done();
        }
        let stopped = unsafe { TerminateJobObject(self.job.as_raw_handle(), 1) } != 0;
        let deadline = Instant::now() + Duration::from_millis(500);
        loop {
            match self.members() {
                Ok(pids) if pids.is_empty() => return Cleanup::done(),
                Ok(pids) if !stopped => {
                    return Cleanup {
                        cleanup: "failed",
                        remaining: Some(pids),
                    }
                }
                Ok(pids) if Instant::now() >= deadline => {
                    return Cleanup {
                        cleanup: "timed_out",
                        remaining: Some(pids),
                    }
                }
                Ok(_) => thread::sleep(TICK),
                Err(_) => return Cleanup::failed(),
            }
        }
    }
}
