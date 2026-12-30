//! Native Rust core for Universal Video Downloader C# WPF Studio.
//!
//! Pure-std cdylib exposing a safe UTF-8 C ABI for:
//! - Repository root and git-worktree-aware Python virtual environment discovery
//! - Virtual environment readiness & package inspection
//! - Activation environment variable construction (VIRTUAL_ENV, PATH, PYTHONUTF8, ...)
//! - Ephemeral loopback TCP port allocation
//! - Lightweight localhost HTTP/1.1 client (GET/POST/DELETE, chunked + Content-Length)
//! - URL / cURL / playlist parsing & telemetry formatters

use std::ffi::{CStr, CString};
use std::fs;
use std::io::{Read, Write};
use std::net::{Shutdown, SocketAddr, TcpListener, TcpStream, ToSocketAddrs};
use std::os::raw::c_char;
use std::path::{Path, PathBuf};
use std::time::Duration;

const ENGINE_VERSION: &str = "1.0.0";
const REQUIRED_PACKAGES: &[&str] = &[
    "fastapi",
    "uvicorn",
    "yt_dlp",
    "curl_cffi",
    "playwright",
    "bs4",
];

// ============================================================================
// C ABI Helpers
// ============================================================================

fn into_c_string(s: String) -> *mut c_char {
    // Strip interior NULs so CString::new always succeeds cleanly.
    let cleaned = if s.contains('\0') {
        s.replace('\0', "")
    } else {
        s
    };
    match CString::new(cleaned) {
        Ok(cs) => cs.into_raw(),
        Err(_) => CString::new("").unwrap().into_raw(),
    }
}

unsafe fn from_c_str(ptr: *const c_char) -> String {
    if ptr.is_null() {
        return String::new();
    }
    CStr::from_ptr(ptr).to_string_lossy().into_owned()
}

/// Minimal JSON string escaper (zero external crate dependencies).
fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => {
                out.push_str(&format!("\\u{:04x}", c as u32));
            }
            c => out.push(c),
        }
    }
    out
}

fn json_str_or_null(opt: Option<&str>) -> String {
    match opt {
        Some(v) => format!("\"{}\"", json_escape(v)),
        None => "null".to_string(),
    }
}

fn path_to_clean_string(p: &Path) -> String {
    let s = p.to_string_lossy().into_owned();
    if let Some(stripped) = s.strip_prefix(r"\\?\") {
        stripped.to_string()
    } else {
        s
    }
}

// ============================================================================
// Repo Root & Git Worktree-Aware Virtual Environment Discovery
// ============================================================================

fn is_repo_root(dir: &Path) -> bool {
    dir.join("download.py").is_file() && dir.join("workflow_engine").join("server.py").is_file()
}

pub fn find_repo_root_from(start: &Path) -> Option<PathBuf> {
    let mut cur = if start.is_file() {
        start.parent()?.to_path_buf()
    } else {
        start.to_path_buf()
    };

    for _ in 0..10 {
        if is_repo_root(&cur) {
            return Some(cur);
        }
        // Also check direct child hint in case launched from parent workspace.
        match cur.parent() {
            Some(parent) => cur = parent.to_path_buf(),
            None => break,
        }
    }
    None
}

/// If `repo_root/.git` is a gitdir pointer file (git worktree), return the main repo root.
pub fn resolve_git_main_repo_root(repo_root: &Path) -> Option<PathBuf> {
    let dot_git = repo_root.join(".git");
    if !dot_git.is_file() {
        return None;
    }
    let content = fs::read_to_string(&dot_git).ok()?;
    let gitdir_raw = content
        .lines()
        .find_map(|line| {
            let trimmed = line.trim();
            trimmed
                .strip_prefix("gitdir:")
                .map(|rest| rest.trim().to_string())
        })?;

    let mut gitdir_path = PathBuf::from(&gitdir_raw);
    if !gitdir_path.is_absolute() {
        gitdir_path = repo_root.join(gitdir_path);
    }

    // Standard layout: <main_repo>/.git/worktrees/<worktree_name>
    // Also honor commondir file if present.
    let commondir_file = gitdir_path.join("commondir");
    let common_git_dir = if commondir_file.is_file() {
        let rel = fs::read_to_string(&commondir_file).ok()?;
        let rel_trim = rel.trim();
        let candidate = if Path::new(rel_trim).is_absolute() {
            PathBuf::from(rel_trim)
        } else {
            gitdir_path.join(rel_trim)
        };
        fs::canonicalize(&candidate).unwrap_or(candidate)
    } else {
        let parent1 = gitdir_path.parent()?;
        let parent2 = parent1.parent()?;
        if parent1.file_name().and_then(|n| n.to_str()) == Some("worktrees") {
            fs::canonicalize(parent2).unwrap_or_else(|_| parent2.to_path_buf())
        } else {
            return None;
        }
    };

    if common_git_dir.file_name().and_then(|n| n.to_str()) == Some(".git") {
        return common_git_dir.parent().map(|p| p.to_path_buf());
    }
    None
}

#[derive(Debug, Clone)]
pub struct VenvDetection {
    pub found: bool,
    pub is_venv: bool,
    pub source: String,
    pub repo_root: Option<PathBuf>,
    pub main_repo_root: Option<PathBuf>,
    pub venv_dir: Option<PathBuf>,
    pub python_exe: Option<PathBuf>,
    pub scripts_dir: Option<PathBuf>,
    pub site_packages: Option<PathBuf>,
    pub python_version: Option<String>,
    pub missing_packages: Vec<String>,
    pub present_packages: Vec<String>,
}

fn venv_python_path(venv_dir: &Path) -> Option<(PathBuf, PathBuf)> {
    #[cfg(windows)]
    {
        let scripts = venv_dir.join("Scripts");
        let py = scripts.join("python.exe");
        if py.is_file() {
            return Some((py, scripts));
        }
    }
    let bin = venv_dir.join("bin");
    let py_unix = bin.join("python");
    if py_unix.is_file() {
        return Some((py_unix, bin));
    }
    let py3_unix = bin.join("python3");
    if py3_unix.is_file() {
        return Some((py3_unix, bin));
    }
    None
}

fn find_site_packages(venv_dir: &Path) -> Option<PathBuf> {
    let win_sp = venv_dir.join("Lib").join("site-packages");
    if win_sp.is_dir() {
        return Some(win_sp);
    }
    let lib_dir = venv_dir.join("lib");
    if lib_dir.is_dir() {
        if let Ok(entries) = fs::read_dir(&lib_dir) {
            for entry in entries.flatten() {
                let candidate = entry.path().join("site-packages");
                if candidate.is_dir() {
                    return Some(candidate);
                }
            }
        }
    }
    None
}

fn read_pyvenv_version(venv_dir: &Path) -> Option<String> {
    let cfg = venv_dir.join("pyvenv.cfg");
    let text = fs::read_to_string(cfg).ok()?;
    for line in text.lines() {
        let trimmed = line.trim();
        if let Some(rest) = trimmed.strip_prefix("version_info") {
            if let Some(val) = rest.split('=').nth(1) {
                let v = val.trim();
                if !v.is_empty() {
                    return Some(v.to_string());
                }
            }
        } else if let Some(rest) = trimmed.strip_prefix("version") {
            if let Some(val) = rest.split('=').nth(1) {
                let v = val.trim();
                if !v.is_empty() {
                    return Some(v.to_string());
                }
            }
        }
    }
    None
}

fn package_exists_in_site_packages(site_packages: &Path, pkg: &str) -> bool {
    if site_packages.join(pkg).is_dir() {
        return true;
    }
    if site_packages.join(format!("{}.py", pkg)).is_file() {
        return true;
    }
    // Check dist-info folders for case-insensitive or hyphenated matches (e.g. beautifulsoup4 -> bs4).
    let lower_pkg = pkg.to_lowercase();
    if let Ok(entries) = fs::read_dir(site_packages) {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_lowercase();
            if name == lower_pkg || name.starts_with(&format!("{}.", lower_pkg)) {
                return true;
            }
        }
    }
    false
}

fn inspect_packages(site_packages: Option<&Path>) -> (Vec<String>, Vec<String>) {
    let mut present = Vec::new();
    let mut missing = Vec::new();
    match site_packages {
        Some(sp) => {
            for &pkg in REQUIRED_PACKAGES {
                if package_exists_in_site_packages(sp, pkg) {
                    present.push(pkg.to_string());
                } else {
                    missing.push(pkg.to_string());
                }
            }
        }
        None => {
            for &pkg in REQUIRED_PACKAGES {
                missing.push(pkg.to_string());
            }
        }
    }
    (present, missing)
}

fn build_venv_detection(
    repo_root: Option<PathBuf>,
    main_repo_root: Option<PathBuf>,
    venv_dir: PathBuf,
    python_exe: PathBuf,
    scripts_dir: PathBuf,
    source: &str,
) -> VenvDetection {
    let sp = find_site_packages(&venv_dir);
    let (present, missing) = inspect_packages(sp.as_deref());
    let py_ver = read_pyvenv_version(&venv_dir);
    VenvDetection {
        found: true,
        is_venv: true,
        source: source.to_string(),
        repo_root,
        main_repo_root,
        venv_dir: Some(venv_dir),
        python_exe: Some(python_exe),
        scripts_dir: Some(scripts_dir),
        site_packages: sp,
        python_version: py_ver,
        missing_packages: missing,
        present_packages: present,
    }
}

fn find_system_python_on_path() -> Option<PathBuf> {
    let path_var = std::env::var_os("PATH")?;
    let mut windows_apps_fallback: Option<PathBuf> = None;

    for dir in std::env::split_paths(&path_var) {
        #[cfg(windows)]
        let candidate = dir.join("python.exe");
        #[cfg(not(windows))]
        let candidate = dir.join("python3");

        if candidate.is_file() {
            let low = candidate.to_string_lossy().to_lowercase();
            if low.contains("microsoft\\windowsapps") {
                if windows_apps_fallback.is_none() {
                    windows_apps_fallback = Some(candidate);
                }
                continue;
            }
            return Some(candidate);
        }
    }
    windows_apps_fallback
}

pub fn detect_venv_for_repo(start_hint: Option<&Path>) -> VenvDetection {
    let repo_root = start_hint
        .and_then(find_repo_root_from)
        .or_else(|| std::env::current_exe().ok().and_then(|p| find_repo_root_from(&p)))
        .or_else(|| std::env::current_dir().ok().and_then(|p| find_repo_root_from(&p)));

    let main_repo_root = repo_root.as_deref().and_then(resolve_git_main_repo_root);

    // 1. Explicit override: UVD_PYTHON
    if let Ok(explicit) = std::env::var("UVD_PYTHON") {
        let trimmed = explicit.trim();
        if !trimmed.is_empty() {
            let py = PathBuf::from(trimmed);
            if py.is_file() {
                let scripts = py.parent().map(|p| p.to_path_buf()).unwrap_or_default();
                let maybe_venv = scripts.parent().map(|p| p.to_path_buf());
                let is_v = maybe_venv
                    .as_deref()
                    .map(|v| v.join("pyvenv.cfg").is_file())
                    .unwrap_or(false);
                if is_v {
                    if let Some(vd) = maybe_venv {
                        return build_venv_detection(
                            repo_root,
                            main_repo_root,
                            vd,
                            py,
                            scripts,
                            "env:UVD_PYTHON",
                        );
                    }
                }
                return VenvDetection {
                    found: true,
                    is_venv: false,
                    source: "env:UVD_PYTHON".to_string(),
                    repo_root,
                    main_repo_root,
                    venv_dir: None,
                    python_exe: Some(py),
                    scripts_dir: Some(scripts),
                    site_packages: None,
                    python_version: None,
                    missing_packages: Vec::new(),
                    present_packages: Vec::new(),
                };
            }
        }
    }

    // 2. Active VIRTUAL_ENV in current process environment
    if let Ok(active_venv) = std::env::var("VIRTUAL_ENV") {
        let trimmed = active_venv.trim();
        if !trimmed.is_empty() {
            let vd = PathBuf::from(trimmed);
            if let Some((py, scripts)) = venv_python_path(&vd) {
                return build_venv_detection(
                    repo_root,
                    main_repo_root,
                    vd,
                    py,
                    scripts,
                    "env:VIRTUAL_ENV",
                );
            }
        }
    }

    // 3. Repo root standard venv folders
    let venv_names = [".venv", "venv", "env"];
    if let Some(ref root) = repo_root {
        for name in &venv_names {
            let vd = root.join(name);
            if let Some((py, scripts)) = venv_python_path(&vd) {
                return build_venv_detection(
                    repo_root.clone(),
                    main_repo_root.clone(),
                    vd,
                    py,
                    scripts,
                    &format!("repo:{}", name),
                );
            }
        }
    }

    // 4. Main git worktree repo root venv folders (critical when running inside a git worktree!)
    if let Some(ref main_root) = main_repo_root {
        for name in &venv_names {
            let vd = main_root.join(name);
            if let Some((py, scripts)) = venv_python_path(&vd) {
                return build_venv_detection(
                    repo_root.clone(),
                    main_repo_root.clone(),
                    vd,
                    py,
                    scripts,
                    &format!("git-main-repo:{}", name),
                );
            }
        }
    }

    // 5. System Python fallback on PATH
    if let Some(sys_py) = find_system_python_on_path() {
        let scripts = sys_py.parent().map(|p| p.to_path_buf());
        return VenvDetection {
            found: true,
            is_venv: false,
            source: "system:PATH".to_string(),
            repo_root,
            main_repo_root,
            venv_dir: None,
            python_exe: Some(sys_py),
            scripts_dir: scripts,
            site_packages: None,
            python_version: None,
            missing_packages: REQUIRED_PACKAGES.iter().map(|s| s.to_string()).collect(),
            present_packages: Vec::new(),
        };
    }

    VenvDetection {
        found: false,
        is_venv: false,
        source: "none".to_string(),
        repo_root,
        main_repo_root,
        venv_dir: None,
        python_exe: None,
        scripts_dir: None,
        site_packages: None,
        python_version: None,
        missing_packages: REQUIRED_PACKAGES.iter().map(|s| s.to_string()).collect(),
        present_packages: Vec::new(),
    }
}

fn detection_to_json(d: &VenvDetection) -> String {
    let present_json: Vec<String> = d
        .present_packages
        .iter()
        .map(|p| format!("\"{}\"", json_escape(p)))
        .collect();
    let missing_json: Vec<String> = d
        .missing_packages
        .iter()
        .map(|p| format!("\"{}\"", json_escape(p)))
        .collect();

    let repo_s = d.repo_root.as_deref().map(path_to_clean_string);
    let main_s = d.main_repo_root.as_deref().map(path_to_clean_string);
    let venv_s = d.venv_dir.as_deref().map(path_to_clean_string);
    let py_s = d.python_exe.as_deref().map(path_to_clean_string);
    let scripts_s = d.scripts_dir.as_deref().map(path_to_clean_string);
    let sp_s = d.site_packages.as_deref().map(path_to_clean_string);

    let ready = d.found && d.is_venv && d.missing_packages.is_empty();

    format!(
        "{{\"found\":{},\"is_venv\":{},\"ready\":{},\"source\":\"{}\",\"repo_root\":{},\"main_repo_root\":{},\"venv_dir\":{},\"python_exe\":{},\"scripts_dir\":{},\"site_packages\":{},\"python_version\":{},\"present_packages\":[{}],\"missing_packages\":[{}]}}",
        d.found,
        d.is_venv,
        ready,
        json_escape(&d.source),
        json_str_or_null(repo_s.as_deref()),
        json_str_or_null(main_s.as_deref()),
        json_str_or_null(venv_s.as_deref()),
        json_str_or_null(py_s.as_deref()),
        json_str_or_null(scripts_s.as_deref()),
        json_str_or_null(sp_s.as_deref()),
        json_str_or_null(d.python_version.as_deref()),
        present_json.join(","),
        missing_json.join(","),
    )
}

// ============================================================================
// Pure-std Loopback HTTP/1.1 Client
// ============================================================================

#[derive(Debug)]
struct ParsedUrl {
    host: String,
    port: u16,
    path_and_query: String,
}

fn parse_http_url(url: &str) -> Result<ParsedUrl, String> {
    let rest = if let Some(r) = url.strip_prefix("http://") {
        r
    } else if url.starts_with("https://") {
        return Err("Only loopback http:// endpoints are supported by uvd_http_request".to_string());
    } else {
        url
    };

    let (authority, path_part) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, "/"),
    };

    let (host, port) = if let Some(colon) = authority.rfind(':') {
        let h = &authority[..colon];
        let p_str = &authority[colon + 1..];
        let p = p_str
            .parse::<u16>()
            .map_err(|_| format!("Invalid port in URL: {}", p_str))?;
        (h.to_string(), p)
    } else {
        (authority.to_string(), 80u16)
    };

    if host.is_empty() {
        return Err("Empty host in URL".to_string());
    }

    Ok(ParsedUrl {
        host,
        port,
        path_and_query: if path_part.is_empty() {
            "/".to_string()
        } else {
            path_part.to_string()
        },
    })
}

fn decode_chunked(data: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut pos = 0usize;

    while pos < data.len() {
        let line_end = match data[pos..].windows(2).position(|w| w == b"\r\n") {
            Some(off) => pos + off,
            None => break,
        };
        let size_line = String::from_utf8_lossy(&data[pos..line_end]);
        let size_hex = size_line.split(';').next().unwrap_or("").trim();
        let chunk_size = match usize::from_str_radix(size_hex, 16) {
            Ok(n) => n,
            Err(_) => break,
        };
        pos = line_end + 2;
        if chunk_size == 0 {
            break;
        }
        let end = pos.saturating_add(chunk_size).min(data.len());
        out.extend_from_slice(&data[pos..end]);
        pos = end;
        if pos + 2 <= data.len() && &data[pos..pos + 2] == b"\r\n" {
            pos += 2;
        }
    }
    out
}

pub fn http_request_sync(
    method: &str,
    url: &str,
    body: Option<&str>,
    timeout_ms: u64,
) -> (bool, u16, String, String) {
    let parsed = match parse_http_url(url) {
        Ok(p) => p,
        Err(e) => return (false, 0, String::new(), e),
    };

    let addr_str = format!("{}:{}", parsed.host, parsed.port);
    let sock_addr: SocketAddr = match addr_str.to_socket_addrs() {
        Ok(mut iter) => match iter.next() {
            Some(a) => a,
            None => return (false, 0, String::new(), format!("Could not resolve {}", addr_str)),
        },
        Err(e) => return (false, 0, String::new(), format!("Resolve error: {}", e)),
    };

    let connect_timeout = Duration::from_millis(timeout_ms.min(5000).max(250));
    let io_timeout = Duration::from_millis(timeout_ms.max(500));

    let mut stream = match TcpStream::connect_timeout(&sock_addr, connect_timeout) {
        Ok(s) => s,
        Err(e) => return (false, 0, String::new(), format!("Connect failed: {}", e)),
    };
    let _ = stream.set_read_timeout(Some(io_timeout));
    let _ = stream.set_write_timeout(Some(io_timeout));
    let _ = stream.set_nodelay(true);

    let body_bytes = body.unwrap_or("").as_bytes();
    let method_upper = method.trim().to_uppercase();
    let mut req = format!(
        "{} {} HTTP/1.1\r\nHost: {}:{}\r\nConnection: close\r\nAccept: application/json, */*\r\nUser-Agent: UVD-Native-Studio/{}\r\n",
        method_upper, parsed.path_and_query, parsed.host, parsed.port, ENGINE_VERSION
    );
    if !body_bytes.is_empty() || method_upper == "POST" || method_upper == "PUT" {
        req.push_str("Content-Type: application/json; charset=utf-8\r\n");
        req.push_str(&format!("Content-Length: {}\r\n", body_bytes.len()));
    }
    req.push_str("\r\n");

    if let Err(e) = stream.write_all(req.as_bytes()) {
        return (false, 0, String::new(), format!("Write header failed: {}", e));
    }
    if !body_bytes.is_empty() {
        if let Err(e) = stream.write_all(body_bytes) {
            return (false, 0, String::new(), format!("Write body failed: {}", e));
        }
    }
    let _ = stream.flush();

    let mut raw = Vec::new();
    if let Err(e) = stream.read_to_end(&mut raw) {
        if raw.is_empty() {
            return (false, 0, String::new(), format!("Read failed: {}", e));
        }
    }
    let _ = stream.shutdown(Shutdown::Both);

    let header_end = match raw.windows(4).position(|w| w == b"\r\n\r\n") {
        Some(idx) => idx,
        None => {
            return (
                false,
                0,
                String::new(),
                "Malformed HTTP response (missing header terminator)".to_string(),
            )
        }
    };

    let header_text = String::from_utf8_lossy(&raw[..header_end]);
    let raw_body = &raw[header_end + 4..];

    let mut lines = header_text.lines();
    let status_line = lines.next().unwrap_or("");
    let status_code = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse::<u16>().ok())
        .unwrap_or(0);

    let mut is_chunked = false;
    let mut content_len: Option<usize> = None;
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            let key = k.trim().to_ascii_lowercase();
            let val = v.trim().to_ascii_lowercase();
            if key == "transfer-encoding" && val.contains("chunked") {
                is_chunked = true;
            } else if key == "content-length" {
                content_len = val.parse::<usize>().ok();
            }
        }
    }

    let decoded_body = if is_chunked {
        decode_chunked(raw_body)
    } else if let Some(len) = content_len {
        let take = len.min(raw_body.len());
        raw_body[..take].to_vec()
    } else {
        raw_body.to_vec()
    };

    let body_str = String::from_utf8_lossy(&decoded_body).into_owned();
    (true, status_code, body_str, String::new())
}

// ============================================================================
// URL / cURL Parsing & Formatting Helpers
// ============================================================================

pub fn parse_urls_summary(raw: &str) -> (bool, Vec<String>, Vec<String>) {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return (false, Vec::new(), Vec::new());
    }
    let lower = trimmed.to_ascii_lowercase();
    let is_curl = lower.starts_with("curl ") || lower.starts_with("curl.exe ");

    let mut urls: Vec<String> = Vec::new();
    let mut domains: Vec<String> = Vec::new();

    for token in trimmed.split(|c: char| {
        c.is_whitespace() || c == ',' || c == '"' || c == '\'' || c == '\\' || c == ';'
    }) {
        let t = token.trim();
        let tl = t.to_ascii_lowercase();
        if tl.starts_with("http://") || tl.starts_with("https://") {
            let clean = t.trim_end_matches(|c: char| c == ')' || c == ']' || c == ',');
            if !urls.iter().any(|u| u == clean) {
                urls.push(clean.to_string());
            }
            if let Ok(parsed) = parse_http_url(clean) {
                let d = parsed.host.to_ascii_lowercase();
                if !domains.contains(&d) {
                    domains.push(d);
                }
            } else if let Some(rest) = clean
                .strip_prefix("https://")
                .or_else(|| clean.strip_prefix("http://"))
            {
                let host = rest
                    .split('/')
                    .next()
                    .unwrap_or("")
                    .split(':')
                    .next()
                    .unwrap_or("")
                    .to_ascii_lowercase();
                if !host.is_empty() && !domains.contains(&host) {
                    domains.push(host);
                }
            }
            if is_curl {
                break;
            }
        }
    }

    (is_curl, urls, domains)
}

pub fn format_bytes(bytes: u64) -> String {
    const KB: f64 = 1024.0;
    const MB: f64 = 1024.0 * 1024.0;
    const GB: f64 = 1024.0 * 1024.0 * 1024.0;
    const TB: f64 = 1024.0 * 1024.0 * 1024.0 * 1024.0;
    let b = bytes as f64;
    if bytes < 1024 {
        format!("{} B", bytes)
    } else if b < MB {
        format!("{:.1} KB", b / KB)
    } else if b < GB {
        format!("{:.1} MB", b / MB)
    } else if b < TB {
        format!("{:.2} GB", b / GB)
    } else {
        format!("{:.2} TB", b / TB)
    }
}

pub fn format_speed(bytes_per_sec: f64) -> String {
    if !bytes_per_sec.is_finite() || bytes_per_sec <= 0.0 {
        return "0 B/s".to_string();
    }
    let formatted = format_bytes(bytes_per_sec as u64);
    format!("{}/s", formatted)
}

pub fn format_eta(seconds: f64) -> String {
    if !seconds.is_finite() || seconds < 0.0 {
        return "--:--".to_string();
    }
    let total = seconds.round() as u64;
    let h = total / 3600;
    let m = (total % 3600) / 60;
    let s = total % 60;
    if h > 0 {
        format!("{}:{:02}:{:02}", h, m, s)
    } else {
        format!("{:02}:{:02}", m, s)
    }
}

// ============================================================================
// Exported C ABI Functions
// ============================================================================

#[no_mangle]
pub extern "C" fn uvd_version() -> *mut c_char {
    into_c_string(ENGINE_VERSION.to_string())
}

#[no_mangle]
pub extern "C" fn uvd_free_string(ptr: *mut c_char) {
    if ptr.is_null() {
        return;
    }
    unsafe {
        drop(CString::from_raw(ptr));
    }
}

#[no_mangle]
pub extern "C" fn uvd_find_repo_root(start_hint: *const c_char) -> *mut c_char {
    let hint = unsafe { from_c_str(start_hint) };
    let found = if !hint.trim().is_empty() {
        find_repo_root_from(Path::new(hint.trim()))
    } else {
        None
    }
    .or_else(|| std::env::current_exe().ok().and_then(|p| find_repo_root_from(&p)))
    .or_else(|| std::env::current_dir().ok().and_then(|p| find_repo_root_from(&p)));

    match found {
        Some(p) => into_c_string(path_to_clean_string(&p)),
        None => into_c_string(String::new()),
    }
}

#[no_mangle]
pub extern "C" fn uvd_detect_venv(start_hint: *const c_char) -> *mut c_char {
    let hint = unsafe { from_c_str(start_hint) };
    let hint_path = if hint.trim().is_empty() {
        None
    } else {
        Some(Path::new(hint.trim()))
    };
    let detection = detect_venv_for_repo(hint_path);
    into_c_string(detection_to_json(&detection))
}

#[no_mangle]
pub extern "C" fn uvd_build_venv_env(start_hint: *const c_char, port: u16) -> *mut c_char {
    let hint = unsafe { from_c_str(start_hint) };
    let hint_path = if hint.trim().is_empty() {
        None
    } else {
        Some(Path::new(hint.trim()))
    };
    let d = detect_venv_for_repo(hint_path);

    let existing_path = std::env::var("PATH").unwrap_or_default();
    let sep = if cfg!(windows) { ";" } else { ":" };
    let new_path = match d.scripts_dir.as_deref() {
        Some(scripts) => {
            let s = path_to_clean_string(scripts);
            if existing_path.is_empty() {
                s
            } else {
                format!("{}{}{}", s, sep, existing_path)
            }
        }
        None => existing_path,
    };

    let venv_val = d.venv_dir.as_deref().map(path_to_clean_string);
    let json = format!(
        "{{\"VIRTUAL_ENV\":{},\"PATH\":\"{}\",\"PYTHONUTF8\":\"1\",\"PYTHONUNBUFFERED\":\"1\",\"PYTHONIOENCODING\":\"utf-8\",\"WORKFLOW_HOST\":\"127.0.0.1\",\"WORKFLOW_PORT\":\"{}\"}}",
        json_str_or_null(venv_val.as_deref()),
        json_escape(&new_path),
        port,
    );
    into_c_string(json)
}

#[no_mangle]
pub extern "C" fn uvd_find_free_port(preferred: u16) -> u16 {
    if preferred > 0 {
        if let Ok(listener) = TcpListener::bind(("127.0.0.1", preferred)) {
            if let Ok(addr) = listener.local_addr() {
                return addr.port();
            }
        }
    }
    if let Ok(listener) = TcpListener::bind(("127.0.0.1", 0)) {
        if let Ok(addr) = listener.local_addr() {
            return addr.port();
        }
    }
    8001
}

#[no_mangle]
pub extern "C" fn uvd_http_request(
    method: *const c_char,
    url: *const c_char,
    body: *const c_char,
    timeout_ms: u32,
) -> *mut c_char {
    let m = unsafe { from_c_str(method) };
    let u = unsafe { from_c_str(url) };
    let b = unsafe { from_c_str(body) };
    let body_opt = if b.is_empty() { None } else { Some(b.as_str()) };
    let (ok, status, resp_body, err) =
        http_request_sync(&m, &u, body_opt, timeout_ms.max(250) as u64);

    let json = format!(
        "{{\"ok\":{},\"status\":{},\"body\":\"{}\",\"error\":\"{}\"}}",
        ok,
        status,
        json_escape(&resp_body),
        json_escape(&err),
    );
    into_c_string(json)
}

#[no_mangle]
pub extern "C" fn uvd_parse_urls_json(raw: *const c_char) -> *mut c_char {
    let input = unsafe { from_c_str(raw) };
    let (is_curl, urls, domains) = parse_urls_summary(&input);
    let urls_json: Vec<String> = urls
        .iter()
        .map(|u| format!("\"{}\"", json_escape(u)))
        .collect();
    let domains_json: Vec<String> = domains
        .iter()
        .map(|d| format!("\"{}\"", json_escape(d)))
        .collect();
    let json = format!(
        "{{\"is_curl\":{},\"count\":{},\"urls\":[{}],\"domains\":[{}]}}",
        is_curl,
        urls.len(),
        urls_json.join(","),
        domains_json.join(","),
    );
    into_c_string(json)
}

#[no_mangle]
pub extern "C" fn uvd_format_bytes(bytes: u64) -> *mut c_char {
    into_c_string(format_bytes(bytes))
}

#[no_mangle]
pub extern "C" fn uvd_format_speed(bytes_per_sec: f64) -> *mut c_char {
    into_c_string(format_speed(bytes_per_sec))
}

#[no_mangle]
pub extern "C" fn uvd_format_eta(seconds: f64) -> *mut c_char {
    into_c_string(format_eta(seconds))
}

// ============================================================================
// Unit Tests
// ============================================================================

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::BufRead;

    #[test]
    fn test_formatters() {
        assert_eq!(format_bytes(0), "0 B");
        assert_eq!(format_bytes(512), "512 B");
        assert_eq!(format_bytes(1536), "1.5 KB");
        assert_eq!(format_bytes(5 * 1024 * 1024), "5.0 MB");
        assert_eq!(format_bytes(3 * 1024 * 1024 * 1024), "3.00 GB");
        assert_eq!(format_speed(0.0), "0 B/s");
        assert_eq!(format_speed(2.0 * 1024.0 * 1024.0), "2.0 MB/s");
        assert_eq!(format_eta(-1.0), "--:--");
        assert_eq!(format_eta(65.0), "01:05");
        assert_eq!(format_eta(3665.0), "1:01:05");
    }

    #[test]
    fn test_parse_urls_and_curl() {
        let (is_curl, urls, domains) = parse_urls_summary(
            "https://www.youtube.com/watch?v=abc\nhttps://aniwatchtv.ro/anime/bleach/, https://www.youtube.com/watch?v=abc",
        );
        assert!(!is_curl);
        assert_eq!(urls.len(), 2);
        assert!(domains.contains(&"www.youtube.com".to_string()));
        assert!(domains.contains(&"aniwatchtv.ro".to_string()));

        let (is_curl2, urls2, domains2) =
            parse_urls_summary("curl 'https://cdn.example.com/master.m3u8' -H 'Referer: https://aniwatchtv.ro/'");
        assert!(is_curl2);
        assert_eq!(urls2, vec!["https://cdn.example.com/master.m3u8".to_string()]);
        assert_eq!(domains2, vec!["cdn.example.com".to_string()]);
    }

    #[test]
    fn test_chunked_decoding() {
        let raw = b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n";
        assert_eq!(decode_chunked(raw), b"hello world");
    }

    #[test]
    fn test_find_free_port() {
        let p = uvd_find_free_port(0);
        assert!(p > 0);
    }

    #[test]
    fn test_loopback_http_roundtrip() {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback");
        let port = listener.local_addr().unwrap().port();
        let handle = std::thread::spawn(move || {
            let (mut sock, _) = listener.accept().expect("accept");
            let mut reader = std::io::BufReader::new(sock.try_clone().unwrap());
            let mut line = String::new();
            let _ = reader.read_line(&mut line);
            loop {
                let mut hdr = String::new();
                if reader.read_line(&mut hdr).unwrap_or(0) == 0 || hdr == "\r\n" {
                    break;
                }
            }
            let payload = "{\"status\":\"online\"}";
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                payload.len(),
                payload
            );
            let _ = sock.write_all(resp.as_bytes());
        });

        let url = format!("http://127.0.0.1:{}/api/health", port);
        let (ok, status, body, err) = http_request_sync("GET", &url, None, 3000);
        handle.join().unwrap();
        assert!(ok, "err={}", err);
        assert_eq!(status, 200);
        assert_eq!(body, "{\"status\":\"online\"}");
    }

    #[test]
    fn test_detect_repo_and_venv_in_this_workspace() {
        let cwd = std::env::current_dir().unwrap();
        let det = detect_venv_for_repo(Some(&cwd));
        assert!(det.repo_root.is_some(), "Should locate repo root from {:?}", cwd);
    }
}
