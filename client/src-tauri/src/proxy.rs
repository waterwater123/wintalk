//! 本地同源桥：静态伺服客户端 UI，其余请求原样字节转发给 Python 核心（127.0.0.1:8765）。
//! 让 webview 与 API 同源——fetch/SSE 不需要 CORS，后端零改动。
//! 只用 std，无第三方 crate；SSE 是长连接，直接双向管道到对端关闭为止。

use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::thread;
use std::process::{Command, Child};
use std::sync::{Mutex, OnceLock};

static BACKEND: OnceLock<Mutex<Option<Child>>> = OnceLock::new();
fn backend_slot() -> &'static Mutex<Option<Child>> { BACKEND.get_or_init(|| Mutex::new(None)) }

const UI_HTML: &str = include_str!("../../ui/index.html");

/// 绑定 127.0.0.1 随机端口，返回端口号。每个连接一个线程。
pub fn start(backend_port: u16) -> io::Result<u16> {
    let listener = TcpListener::bind(("127.0.0.1", 0))?;
    let port = listener.local_addr()?.port();
    thread::spawn(move || {
        for stream in listener.incoming() {
            if let Ok(s) = stream {
                thread::spawn(move || {
                    let _ = handle(s, backend_port);
                });
            }
        }
    });
    Ok(port)
}

fn handle(client: TcpStream, backend_port: u16) -> io::Result<()> {
    client.set_nodelay(true).ok();
    let mut reader = BufReader::new(client.try_clone()?);

    let mut line = String::new();
    if reader.read_line(&mut line)? == 0 {
        return Ok(());
    }
    let path = line.split_whitespace().nth(1).unwrap_or("/").to_string();

    let mut headers: Vec<String> = Vec::new();
    let mut content_length = 0usize;
    loop {
        let mut h = String::new();
        if reader.read_line(&mut h)? == 0 {
            break;
        }
        if h == "\r\n" || h == "\n" {
            break;
        }
        let lower = h.to_ascii_lowercase();
        if lower.starts_with("content-length:") {
            content_length = h
                .split(':')
                .nth(1)
                .and_then(|v| v.trim().parse().ok())
                .unwrap_or(0);
        }
        // _hop-by-hop_ 头不转发；Connection 由我们统一改成 close
        if lower.starts_with("connection:")
            || lower.starts_with("host:")
            || lower.starts_with("proxy-")
            || lower.starts_with("keep-alive:")
        {
            continue;
        }
        headers.push(h);
    }

    if path == "/" || path == "/index.html" {
        return serve_ui(client);
    }
    if path == "/favicon.ico" {
        let mut out = client;
        write!(out, "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")?;
        return out.flush();
    }

    if path.starts_with("/__client/backend") {
        let action = path.split("action=").nth(1).unwrap_or("status").split('&').next().unwrap_or("status").to_string();
        let msg = client_backend(&action);
        let mut out = client;
        write!(out, "HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", msg.len(), msg)?;
        return out.flush();
    }

    let mut backend = match TcpStream::connect(("127.0.0.1", backend_port)) {
        Ok(s) => s,
        Err(e) => {
            let msg = format!(
                "{{\"ok\":false,\"error\":\"backend_unavailable\",\"detail\":\"{}\"}}",
                e
            );
            let mut out = client;
            write!(
                out,
                "HTTP/1.1 502 Bad Gateway\r\nContent-Type: application/json; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                msg.len(),
                msg
            )?;
            return out.flush();
        }
    };
    backend.set_nodelay(true).ok();

    let mut req = String::new();
    req.push_str(&line);
    for h in &headers {
        req.push_str(h);
    }
    req.push_str(&format!("Host: 127.0.0.1:{}\r\n", backend_port));
    req.push_str("Connection: close\r\n\r\n");
    backend.write_all(req.as_bytes())?;
    if content_length > 0 {
        let mut body = vec![0u8; content_length];
        reader.read_exact(&mut body)?;
        backend.write_all(&body)?;
    }
    backend.flush()?;

    // 响应原样回流；SSE 会一直流到后端关闭或客户端断开（写失败→两端一起 drop）
    let mut out = client;
    io::copy(&mut backend, &mut out)?;
    out.flush()
}

fn backend_up(port: u16) -> bool {
    TcpStream::connect(("127.0.0.1", port)).is_ok()
}
fn backend_cmd() -> String {
    if let Ok(c) = std::env::var("WINTALK_BACKEND_CMD") { if !c.is_empty() { return c; } }
    // 兜底：从 exe 位置推导仓库（dev: <repo>/client/src-tauri/target/debug/wintalk-client）
    let mut repo = std::env::current_exe().ok();
    for _ in 0..5 { repo = repo.and_then(|p| p.parent().map(|x| x.to_path_buf())); }
    let repo = repo.map(|p| p.to_string_lossy().to_string()).unwrap_or_else(|| ".".into());
    let proto = format!("{}/prototype", repo);
    let py = format!("{}/.venv/bin/python", proto);
    let py = if std::path::Path::new(&py).exists() { py } else { "python3".into() };
    format!("cd {} && {} -m wintalk.webcapture --port 9443 --http-port 8765 --models ./models --keys keys.env", proto, py)
}
fn spawn_backend() -> Result<(), String> {
    let cmd = backend_cmd();
    let child = Command::new("sh").arg("-c").arg(&cmd)
        .stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null())
        .spawn().map_err(|e| e.to_string())?;
    *backend_slot().lock().unwrap() = Some(child);
    Ok(())
}
fn client_backend(action: &str) -> String {
    let up = backend_up(8765);
    match action {
        "status" => format!("{{\"ok\":true,\"running\":{},\"cmd\":\"{}\"}}", up, backend_cmd().replace('"', "'")),
        "start" => {
            if up { return "{\"ok\":true,\"running\":true,\"msg\":\"已在运行\"}".into(); }
            match spawn_backend() { Ok(_) => "{\"ok\":true,\"msg\":\"启动中…\"}".into(), Err(e) => format!("{{\"ok\":false,\"error\":\"{}\"}}", e) }
        }
        "restart" => {
            // 杀掉托管子进程 + 占用 8765 的 wintalk 进程，再重启
            if let Some(mut c) = backend_slot().lock().unwrap().take() { let _ = c.kill(); }
            let _ = Command::new("sh").arg("-c").arg("pkill -f 'wintalk.webcapture'; pkill -f 'wintalk.cli --source'").status();
            std::thread::sleep(std::time::Duration::from_millis(1200));
            match spawn_backend() { Ok(_) => "{\"ok\":true,\"msg\":\"重启中…\"}".into(), Err(e) => format!("{{\"ok\":false,\"error\":\"{}\"}}", e) }
        }
        _ => "{\"ok\":false,\"error\":\"unknown_action\"}".into(),
    }
}

fn serve_ui(mut out: TcpStream) -> io::Result<()> {
    let body = UI_HTML.as_bytes();
    write!(
        out,
        "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        body.len()
    )?;
    out.write_all(body)?;
    out.flush()
}
