//! 本地同源桥：静态伺服客户端 UI，其余请求原样字节转发给 Python 核心（127.0.0.1:8765）。
//! 让 webview 与 API 同源——fetch/SSE 不需要 CORS，后端零改动。
//! 只用 std，无第三方 crate；SSE 是长连接，直接双向管道到对端关闭为止。

use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::thread;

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
