use anyhow::{Context, Result, bail};
use reqwest::{
    Client, StatusCode, Url,
    header::{ACCEPT_ENCODING, CONTENT_ENCODING, CONTENT_RANGE, RANGE},
};
#[cfg(test)]
use std::thread;
use std::{
    error::Error,
    fs::{self, OpenOptions},
    io::{self, Write},
    path::Path,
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

pub struct Route {
    pub id: &'static str,
    pub label: &'static str,
    pub client: reqwest::Result<Client>,
}

pub fn fetch(
    routes: &[Route],
    urls: &[Url],
    path: &Path,
    total: u64,
    progress: impl Fn(&str, u64, u64, &str),
) -> Result<Option<&'static str>> {
    if partial_bytes(path, total)? == total {
        return Ok(None);
    }
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let mut failures = Vec::new();
    let candidates = urls
        .iter()
        .flat_map(|url| routes.iter().map(move |route| (url, route)));
    for (index, (url, route)) in candidates.enumerate() {
        let alternate = index + 1 < routes.len() * urls.len();
        let failure = match &route.client {
            Ok(client) => {
                match runtime.block_on(fetch_on_route(
                    client,
                    url,
                    path,
                    total,
                    alternate,
                    |state, bytes, rate| {
                        let state = if state == "connecting" && index > 0 {
                            "switching-route"
                        } else {
                            state
                        };
                        progress(state, bytes, rate, route.id)
                    },
                ))? {
                    None => return Ok(Some(route.id)),
                    Some(reason) => reason,
                }
            }
            Err(_) => "网络或代理配置无效".into(),
        };
        failures.push(format!("{}：{failure}", route.label));
    }
    let reason = failures.join("；");
    if partial_bytes(path, total)? > 0 {
        bail!("网络连接中断，进度已保存，点击继续下载（{reason}）");
    }
    bail!("无法下载资产，请稍后重试（{reason}）");
}

// Keep the same future alive across short wakeups. Dropping a timed-out
// blocking Read would lose a usable stream on slow links.
async fn interruptible<F: std::future::Future>(future: F) -> Result<F::Output> {
    let mut pending = std::pin::pin!(future);
    loop {
        crate::data_qa::checkpoint()?;
        if let Ok(value) = tokio::time::timeout(Duration::from_secs(1), &mut pending).await {
            return Ok(value);
        }
    }
}

async fn fetch_on_route(
    client: &Client,
    url: &Url,
    path: &Path,
    total: u64,
    alternate: bool,
    progress: impl Fn(&str, u64, u64),
) -> Result<Option<String>> {
    let mut resume = true;
    let mut failure = "网络连接中断".into();
    for attempt in 0..6 {
        let cached = partial_bytes(path, total)?;
        if cached == total {
            return Ok(None);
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
            interruptible(tokio::time::sleep(Duration::from_secs(1 << (attempt - 1)))).await?;
        }
        let mut request = client.get(url.clone()).header(ACCEPT_ENCODING, "identity");
        if offset > 0 {
            request = request.header(RANGE, format!("bytes={offset}-"));
        }
        let mut response = match interruptible(request.send()).await? {
            Ok(response) => response,
            Err(error) if error.is_redirect() => bail!("下载重定向地址不受信任或次数过多"),
            // reqwest does not expose CONNECT's status. Its tunnel error records
            // 407 in the cause chain, which must remain terminal like the updater.
            Err(error)
                if std::iter::successors(error.source(), |&source| source.source()).any(
                    |source| source.to_string() == "tunnel error: proxy authorization required",
                ) =>
            {
                bail!("代理需要认证（HTTP 407），请检查代理设置");
            }
            Err(error) if error.is_connect() || error.is_timeout() || error.is_request() => {
                failure = if error.is_timeout() {
                    "连接超时"
                } else if error.is_connect() {
                    "连接或 TLS 证书验证失败"
                } else {
                    "网络请求失败"
                }
                .into();
                if alternate {
                    break;
                }
                continue;
            }
            Err(_) => bail!("无法发起资产下载请求"),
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
                failure = "续传范围无效".into();
                continue;
            }
        } else if status == StatusCode::RANGE_NOT_SATISFIABLE && offset > 0 {
            resume = false;
            failure = format!("HTTP {}", status.as_u16());
            continue;
        } else if alternate
            && (status.is_server_error()
                || matches!(status, StatusCode::FORBIDDEN | StatusCode::NOT_FOUND))
        {
            failure = format!("HTTP {status}");
            break;
        } else if status.is_server_error()
            || matches!(
                status,
                StatusCode::REQUEST_TIMEOUT | StatusCode::TOO_MANY_REQUESTS
            )
        {
            failure = format!("HTTP {}", status.as_u16());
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
        loop {
            let buffer = match interruptible(response.chunk()).await {
                Err(cancelled) => {
                    file.sync_data()?;
                    return Err(cancelled);
                }
                Ok(Ok(Some(chunk))) => chunk,
                Ok(Ok(None)) => {
                    failure = "EOF".into();
                    break;
                }
                Ok(Err(e)) => {
                    failure = if e.is_timeout() {
                        "read timeout".into()
                    } else {
                        format!("{:#}", anyhow::Error::new(e.without_url()))
                    };
                    break;
                }
            };
            let size = buffer.len();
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
            return Ok(None);
        }
        file.sync_data()?;
    }
    Ok(Some(failure))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        io::{BufRead, BufReader},
        net::TcpListener,
        thread::JoinHandle,
    };

    fn direct() -> Route {
        Route {
            id: "direct",
            label: "直连",
            client: Client::builder().no_proxy().build(),
        }
    }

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
            &[direct()],
            std::slice::from_ref(&url),
            &path,
            10,
            |state, bytes, _, _| {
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
            &[direct()],
            std::slice::from_ref(&url),
            &path,
            10,
            |_, _, _, _| {},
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
        let routes = [direct()];
        assert!(
            fetch(
                &routes,
                std::slice::from_ref(&url),
                &path,
                10,
                |_, _, _, _| {}
            )
            .is_err()
        );
        assert!(requests.join().unwrap()?[2].contains("range: bytes=4-"));
        assert_eq!(fs::read(&path)?, b"1234");
        let (new_url, resumed) = server(&[
            "HTTP/1.1 206 Partial Content\r\nContent-Length: 6\r\nContent-Range: bytes 4-9/10\r\nConnection: close\r\n\r\n567890",
        ])?;
        fetch(
            &routes,
            std::slice::from_ref(&new_url),
            &path,
            10,
            |_, _, _, _| {},
        )?;
        assert!(resumed.join().unwrap()?[0].contains("range: bytes=4-"));
        assert_eq!(fs::read(path)?, b"1234567890");
        Ok(())
    }

    #[test]
    fn switches_from_failing_proxy_to_direct_and_continues_from_saved_offset() -> Result<()> {
        let (proxy, proxy_requests) = server(&[
            "HTTP/1.1 200 OK\r\nContent-Length: 10\r\nConnection: close\r\n\r\n1234",
            "HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        ])?;
        let (url, direct_requests) = server(&[
            "HTTP/1.1 206 Partial Content\r\nContent-Length: 6\r\nContent-Range: bytes 4-9/10\r\nConnection: close\r\n\r\n567890",
        ])?;
        let routes = [
            Route {
                id: "system-proxy",
                label: "系统代理",
                client: Client::builder()
                    .no_proxy()
                    .proxy(reqwest::Proxy::all(proxy.as_str())?)
                    .build(),
            },
            direct(),
        ];
        let folder = tempfile::tempdir()?;
        let path = folder.path().join("asset.part");
        let stages = std::cell::RefCell::new(Vec::new());
        assert_eq!(
            fetch(
                &routes,
                std::slice::from_ref(&url),
                &path,
                10,
                |state, bytes, _, route| {
                    stages
                        .borrow_mut()
                        .push((state.to_string(), bytes, route.to_string()));
                }
            )?,
            Some("direct")
        );
        assert!(proxy_requests.join().unwrap()?[1].contains("range: bytes=4-"));
        assert!(direct_requests.join().unwrap()?[0].contains("range: bytes=4-"));
        assert!(
            stages
                .borrow()
                .contains(&("switching-route".into(), 4, "direct".into()))
        );
        assert_eq!(fs::read(path)?, b"1234567890");
        Ok(())
    }

    #[test]
    fn authentication_failure_in_a_connect_tunnel_does_not_switch_routes() -> Result<()> {
        let (proxy, proxy_requests) = server(&[
            "HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        ])?;
        let url = Url::parse("https://asset.example.invalid/model")?;
        let routes = [
            Route {
                id: "system-proxy",
                label: "系统代理",
                client: Client::builder()
                    .no_proxy()
                    .proxy(reqwest::Proxy::https(proxy.as_str())?)
                    .build(),
            },
            direct(),
        ];
        let folder = tempfile::tempdir()?;
        let path = folder.path().join("asset.part");
        let stages = std::cell::RefCell::new(Vec::new());
        let error = fetch(
            &routes,
            std::slice::from_ref(&url),
            &path,
            10,
            |_, _, _, route| {
                stages.borrow_mut().push(route.to_string());
            },
        )
        .unwrap_err();
        assert!(error.to_string().contains("HTTP 407"));
        assert_eq!(stages.into_inner(), ["system-proxy"]);
        assert!(
            proxy_requests.join().unwrap()?[0].starts_with("connect asset.example.invalid:443")
        );
        Ok(())
    }

    #[test]
    fn mirrors_resume_and_validate_content() -> Result<()> {
        for status in [502, 404, 403, 0] {
            let dir = tempfile::tempdir()?;
            let path = dir.path().join("asset.part");
            std::fs::write(&path, b"1234")?;
            let listener = TcpListener::bind("127.0.0.1:0")?;
            let primary = Url::parse(&format!("http://{}/asset", listener.local_addr()?))?;
            let first = thread::spawn(move || -> Result<()> {
                let (mut socket, _) = listener.accept()?;
                let mut line = String::new();
                BufReader::new(&socket).read_line(&mut line)?;
                if status == 0 {
                    thread::sleep(Duration::from_millis(800));
                } else {
                    write!(
                        socket,
                        "HTTP/1.1 {status} Fail\r\nContent-Length: 0\r\n\r\n"
                    )?;
                }
                Ok(())
            });
            let (mirror, requests) = server(&[
                "HTTP/1.1 206 Partial Content\r\nContent-Length: 6\r\nContent-Range: bytes 4-9/10\r\nConnection: close\r\n\r\n567890",
            ])?;
            let route = Route {
                client: Client::builder()
                    .no_proxy()
                    .timeout(Duration::from_millis(400))
                    .build(),
                ..direct()
            };
            fetch(&[route], &[primary, mirror], &path, 10, |_, _, _, _| {})?;
            first.join().unwrap()?;
            assert!(requests.join().unwrap()?[0].contains("range: bytes=4-"));
            let info = crate::copy_hashed(std::fs::File::open(path)?, std::io::sink(), 10)?;
            assert_eq!(
                info.sha256,
                "c775e7b757ede630cd0aa1113bd102661ab38829ca52a6422ab782862f268646"
            );
        }
        Ok(())
    }
}
