use anyhow::{Context, Result, bail};
use reqwest::{
    StatusCode, Url,
    blocking::Client,
    header::{ACCEPT_ENCODING, CONTENT_ENCODING, CONTENT_RANGE, RANGE},
};
use std::{
    fs::{self, OpenOptions},
    io::{self, Read, Write},
    path::Path,
    thread,
    time::{Duration, Instant},
};

pub fn partial_bytes(path: &Path, total: u64) -> Result<u64> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if !crate::is_redirected(&metadata) && metadata.is_file() => {
            Ok(metadata.len().min(total))
        }
        Ok(_) => bail!("下载缓存文件无效"),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(0),
        Err(error) => Err(error.into()),
    }
}

pub fn fetch(
    client: &Client,
    url: &Url,
    path: &Path,
    total: u64,
    progress: impl Fn(&str, u64, u64),
) -> Result<()> {
    let mut resume = true;
    for attempt in 0..3 {
        let cached = partial_bytes(path, total)?;
        if cached == total {
            return Ok(());
        }
        let mut offset = if resume { cached } else { 0 };
        progress(
            if attempt == 0 {
                "connecting"
            } else {
                "retrying"
            },
            offset,
            0,
        );
        if attempt > 0 {
            thread::sleep(Duration::from_millis(350 * attempt));
        }
        let mut request = client.get(url.clone()).header(ACCEPT_ENCODING, "identity");
        if offset > 0 {
            request = request.header(RANGE, format!("bytes={offset}-"));
        }
        let mut response = match request.send() {
            Ok(response) => response,
            Err(error)
                if error.is_connect()
                    || error.is_timeout()
                    || error.is_request() && !error.is_redirect() =>
            {
                continue;
            }
            Err(error) => return Err(error.without_url().into()),
        };
        let status = response.status();
        if status == StatusCode::OK {
            // Some hosts ignore Range and return the full file.
            offset = 0;
        } else if status == StatusCode::PARTIAL_CONTENT && offset > 0 {
            let expected = format!("bytes {offset}-{}/{total}", total - 1);
            if response
                .headers()
                .get(CONTENT_RANGE)
                .and_then(|v| v.to_str().ok())
                != Some(expected.as_str())
            {
                resume = false;
                continue;
            }
        } else if status == StatusCode::RANGE_NOT_SATISFIABLE && offset > 0 {
            resume = false;
            continue;
        } else if status.is_server_error()
            || matches!(
                status,
                StatusCode::REQUEST_TIMEOUT | StatusCode::TOO_MANY_REQUESTS
            )
        {
            continue;
        } else {
            bail!("HTTP {status}");
        }
        if response
            .headers()
            .get(CONTENT_ENCODING)
            .is_some_and(|value| value != "identity")
        {
            bail!("下载服务器返回了不支持的编码");
        }
        if response
            .content_length()
            .is_some_and(|length| length != total - offset)
        {
            bail!("服务器返回的续传长度无效");
        }

        let mut file = OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(offset == 0)
            .append(offset > 0)
            .open(path)
            .context("无法保存资产下载文件")?;
        resume = true;
        let mut received = offset;
        let mut last_bytes = offset;
        let mut last_update = Instant::now();
        progress("downloading", received, 0);
        let mut buffer = vec![0; 128 * 1024];
        loop {
            let size = match response.read(&mut buffer) {
                Ok(size) if size > 0 => size,
                _ => break,
            };
            if received + size as u64 > total {
                drop(file);
                fs::remove_file(path)?;
                bail!("资产下载大小超过预期");
            }
            file.write_all(&buffer[..size])
                .context("无法保存资产下载文件")?;
            received += size as u64;
            let elapsed = last_update.elapsed();
            if elapsed.as_millis() >= 250 || received == total {
                let rate =
                    ((received - last_bytes) as f64 / elapsed.as_secs_f64().max(0.001)) as u64;
                progress("downloading", received, rate);
                last_update = Instant::now();
                last_bytes = received;
            }
        }
        if received == total {
            file.sync_all().context("无法保存资产下载文件")?;
            return Ok(());
        }
    }
    if partial_bytes(path, total)? > 0 {
        bail!("网络连接中断，进度已保存，点击继续下载");
    }
    bail!("无法下载资产，请稍后重试")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        io::{BufRead, BufReader},
        net::TcpListener,
        thread::JoinHandle,
    };

    fn server(responses: &[&'static str]) -> Result<(Url, JoinHandle<Result<Vec<String>>>)> {
        let listener = TcpListener::bind("127.0.0.1:0")?;
        let url = Url::parse(&format!("http://{}/asset", listener.local_addr()?))?;
        let responses = responses.to_vec();
        let requests = thread::spawn(move || {
            let mut requests = Vec::new();
            for response in responses {
                let (mut socket, _) = listener.accept()?;
                socket.set_read_timeout(Some(Duration::from_secs(2)))?;
                let mut reader = BufReader::new(&socket);
                let mut request = String::new();
                loop {
                    let mut line = String::new();
                    if reader.read_line(&mut line)? == 0 || line == "\r\n" {
                        break;
                    }
                    request.push_str(&line);
                }
                requests.push(request.to_ascii_lowercase());
                socket.write_all(response.as_bytes())?;
            }
            Ok(requests)
        });
        Ok((url, requests))
    }

    #[test]
    fn resumes_after_a_truncated_response() -> Result<()> {
        let (url, requests) = server(&[
            "HTTP/1.1 200 OK\r\nContent-Length: 10\r\nConnection: close\r\n\r\n1234",
            "HTTP/1.1 206 Partial Content\r\nContent-Length: 6\r\nContent-Range: bytes 4-9/10\r\nConnection: close\r\n\r\n567890",
        ])?;
        let directory = tempfile::tempdir()?;
        let path = directory.path().join("asset.part");
        let stages = std::cell::RefCell::new(Vec::new());
        fetch(
            &Client::builder().no_proxy().build()?,
            &url,
            &path,
            10,
            |state, bytes, _| {
                stages.borrow_mut().push((state.to_string(), bytes));
            },
        )?;
        let requests = requests.join().unwrap()?;
        assert!(!requests[0].contains("range:"));
        assert!(requests[1].contains("range: bytes=4-"));
        assert_eq!(fs::read(path)?, b"1234567890");
        assert!(stages.borrow().contains(&("retrying".into(), 4)));
        Ok(())
    }

    #[test]
    fn uses_saved_bytes_and_restarts_when_the_server_returns_the_full_file() -> Result<()> {
        let (url, requests) = server(&[
            "HTTP/1.1 200 OK\r\nContent-Length: 10\r\nConnection: close\r\n\r\n1234567890",
        ])?;
        let directory = tempfile::tempdir()?;
        let path = directory.path().join("asset.part");
        fs::write(&path, b"1234")?;
        fetch(
            &Client::builder().no_proxy().build()?,
            &url,
            &path,
            10,
            |_, _, _| {},
        )?;
        assert!(requests.join().unwrap()?[0].contains("range: bytes=4-"));
        assert_eq!(fs::read(path)?, b"1234567890");
        Ok(())
    }

    #[test]
    fn retains_partial_data_after_retries_and_resumes_in_the_next_operation() -> Result<()> {
        let failure =
            "HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
        let (url, requests) = server(&[
            "HTTP/1.1 200 OK\r\nContent-Length: 10\r\nConnection: close\r\n\r\n1234",
            failure,
            failure,
        ])?;
        let directory = tempfile::tempdir()?;
        let path = directory.path().join("asset.part");
        let client = Client::builder().no_proxy().build()?;
        assert!(fetch(&client, &url, &path, 10, |_, _, _| {}).is_err());
        assert!(requests.join().unwrap()?[2].contains("range: bytes=4-"));
        assert_eq!(fs::read(&path)?, b"1234");
        let (new_url, resumed) = server(&[
            "HTTP/1.1 206 Partial Content\r\nContent-Length: 6\r\nContent-Range: bytes 4-9/10\r\nConnection: close\r\n\r\n567890",
        ])?;
        fetch(&client, &new_url, &path, 10, |_, _, _| {})?;
        assert!(resumed.join().unwrap()?[0].contains("range: bytes=4-"));
        assert_eq!(fs::read(path)?, b"1234567890");
        Ok(())
    }
}
