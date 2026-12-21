#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod proxy;

fn main() {
    // 后端端口可用环境变量覆盖（默认与核心一致：8765）
    let backend_port: u16 = std::env::var("WINTALK_BACKEND_PORT")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(8765);

    tauri::Builder::default()
        .setup(move |app| {
            let port = proxy::start(backend_port)?;
            println!("WinTalk client proxy → http://127.0.0.1:{}/ (backend 127.0.0.1:{})", port, backend_port);
            let url: tauri::Url = format!("http://127.0.0.1:{}/", port).parse().unwrap();
            let mut builder =
                tauri::WebviewWindowBuilder::new(app, "main", tauri::WebviewUrl::External(url))
                    .title("WinTalk")
                    .inner_size(1180.0, 780.0)
                    .min_inner_size(940.0, 620.0)
                    .theme(Some(tauri::Theme::Light))
                    .accept_first_mouse(true);
            #[cfg(target_os = "macos")]
            {
                // 原生红绿灯悬浮在自定义顶栏上（HTML 左侧留 78px）
                builder = builder
                    .title_bar_style(tauri::TitleBarStyle::Overlay)
                    .hidden_title(true);
            }
            builder.build()?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running WinTalk client");
}
