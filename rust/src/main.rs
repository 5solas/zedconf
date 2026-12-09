//! clangd-gen (Rust implementation): sets up clangd for a C project without
//! writing anything into the project folder.
//!
//! Behaviour and output bytes match ../python/clangd_gen.py; tests/run_tests.py
//! runs both and compares the files they write. AGENTS.md lists the shared rules.
//!
//! Speed (std only, no crates):
//! * the folder walk runs on all CPU cores (shared work queue + condvar);
//! * the TASKING dry run (`amk -a -n`) starts before the walk, on its own thread,
//!   and cancels the walk when it already produced the compile commands;
//! * large build logs are parsed in parallel chunks, merged in line order;
//! * option files (`-f file`) are read once and shared between threads;
//! * a `--log` run skips the walk because it does not need it;
//! * JSON is written by hand into one pre-sized buffer, and files are only
//!   rewritten when their bytes change.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::env;
use std::fs;
use std::io::{self, ErrorKind};
use std::path::Path;
use std::process::{self, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;

const HEADER: &[u8] = include_bytes!("../../shared/tasking_clangd.h");
const SCONS_HOOK: &[u8] = include_bytes!("../../shared/scons_site_init.py");
const SKIP_DIRS: [&str; 4] = ["build", "out", "dist", "node_modules"];
const TOOL_NAMES: [&str; 4] = ["cctc", "cctc.exe", "ctc", "ctc.exe"];
const BEGIN: &str = "# >>> clangd-gen ";
const END: &str = "# <<< clangd-gen ";
const WINDOWS: bool = cfg!(windows);

// ------------------------------------------------------------------ ascii --
fn is_word(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_'
}

fn is_space(c: char) -> bool {
    matches!(c, ' ' | '\t' | '\n' | '\r' | '\x0b' | '\x0c')
}

/// Split on LF, drop one trailing CR (same as Python `lines_of`).
fn lines_of(text: &str) -> Vec<&str> {
    let mut out: Vec<&str> = text.split('\n').collect();
    if out.last() == Some(&"") {
        out.pop();
    }
    out.into_iter().map(|l| l.strip_suffix('\r').unwrap_or(l)).collect()
}

fn read_lossy(path: &str) -> io::Result<String> {
    Ok(String::from_utf8_lossy(&fs::read(path)?).into_owned())
}

// ------------------------------------------------------------------ paths --
/// Absolute, lexically normalized, forward slashes. No symlink resolution.
fn norm(path: &str, base: Option<&str>) -> String {
    let mut p = path.replace('\\', "/");
    let second_is_colon = |s: &str| s.chars().nth(1) == Some(':');
    let absolute = p.starts_with('/') || second_is_colon(&p);
    if !absolute {
        if let Some(b) = base {
            p = format!("{}/{}", b.trim_end_matches('/'), p);
        }
    }
    let mut head = String::new();
    if second_is_colon(&p) {
        let cut = p.char_indices().nth(2).map(|(i, _)| i).unwrap_or(p.len());
        head = p[..cut].to_string();
        p = p[cut..].to_string();
    }
    let mut parts: Vec<&str> = Vec::new();
    for part in p.split('/') {
        match part {
            "" | "." => {}
            ".." => {
                parts.pop();
            }
            _ => parts.push(part),
        }
    }
    format!("{}/{}", head, parts.join("/"))
}

fn cwd() -> String {
    norm(&env::current_dir().map(|p| p.to_string_lossy().into_owned()).unwrap_or_default(), None)
}

fn env_nonempty(name: &str) -> Option<String> {
    env::var(name).ok().filter(|v| !v.is_empty())
}

fn home() -> String {
    env_nonempty("HOME").unwrap_or_else(|| "/".into())
}

fn data_home() -> String {
    if let Some(v) = env_nonempty("CLANGD_GEN_HOME") {
        return norm(&v, Some(&cwd()));
    }
    if WINDOWS {
        return norm(&env::var("LOCALAPPDATA").unwrap_or_default(), None) + "/Zed/clangd-gen";
    }
    let base = env_nonempty("XDG_DATA_HOME").unwrap_or_else(|| home() + "/.local/share");
    norm(&base, None) + "/zed/clangd-gen"
}

fn clangd_config_path() -> String {
    if let Some(v) = env_nonempty("CLANGD_GEN_CONFIG") {
        return norm(&v, Some(&cwd()));
    }
    if WINDOWS {
        return norm(&env::var("LOCALAPPDATA").unwrap_or_default(), None) + "/clangd/config.yaml";
    }
    if cfg!(target_os = "macos") {
        return norm(&(home() + "/Library/Preferences"), None) + "/clangd/config.yaml";
    }
    let base = env_nonempty("XDG_CONFIG_HOME").unwrap_or_else(|| home() + "/.config");
    norm(&base, None) + "/clangd/config.yaml"
}

fn fnv1a64(text: &str) -> u64 {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for b in text.bytes() {
        h = (h ^ b as u64).wrapping_mul(0x100_0000_01b3);
    }
    h
}

fn project_id(root: &str) -> String {
    let key = if WINDOWS { root.to_ascii_lowercase() } else { root.to_string() };
    let trimmed = root.trim_end_matches('/');
    let last = trimmed.rsplit('/').next().unwrap_or("");
    let name: String = if last.is_empty() { "root".into() } else { last.into() };
    let name: String = name
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || "._-".contains(c) { c } else { '_' })
        .collect();
    format!("{}-{:016x}", name, fnv1a64(&key))
}

fn basename(p: &str) -> String {
    let p = p.replace('\\', "/");
    p.rsplit('/').next().unwrap_or("").to_string()
}

fn dirname(p: &str) -> String {
    let p = p.replace('\\', "/");
    match p.rfind('/') {
        Some(i) => p[..i].to_string(),
        None => String::new(),
    }
}

fn is_dir(p: &str) -> bool {
    Path::new(p).is_dir()
}

fn is_file(p: &str) -> bool {
    Path::new(p).is_file()
}

/// Full path of a program on PATH (Windows: tries PATHEXT, so `scons` finds scons.bat).
fn which_path(name: &str) -> Option<String> {
    let path = env::var_os("PATH")?;
    let exts: Vec<String> = if WINDOWS {
        env::var("PATHEXT")
            .unwrap_or_else(|_| ".EXE;.BAT;.CMD".into())
            .split(';')
            .map(|e| e.to_string())
            .chain(std::iter::once(String::new()))
            .collect()
    } else {
        vec![String::new()]
    };
    env::split_paths(&path)
        .flat_map(|dir| exts.iter().map(move |e| dir.join(format!("{name}{e}"))))
        .find(|p| p.is_file())
        .map(|p| p.to_string_lossy().into_owned())
}

fn which(name: &str) -> bool {
    which_path(name).is_some()
}

// ------------------------------------------------------------- tokenizing --
/// Whitespace split; ' and " group and are removed; backslash is literal.
/// None when a quote is not closed (the line is then ignored).
fn split_args(text: &str) -> Option<Vec<String>> {
    let mut out = Vec::new();
    let mut cur = String::new();
    let mut quote: Option<char> = None;
    let mut has = false;
    for c in text.chars() {
        if let Some(q) = quote {
            if c == q {
                quote = None;
            } else {
                cur.push(c);
            }
        } else if c == '"' || c == '\'' {
            quote = Some(c);
            has = true;
        } else if is_space(c) {
            if has {
                out.push(std::mem::take(&mut cur));
                has = false;
            }
        } else {
            cur.push(c);
            has = true;
        }
    }
    if quote.is_some() {
        return None;
    }
    if has {
        out.push(cur);
    }
    Some(out)
}

/// `word` occurs in lower-case `text` with no [a-z0-9_] right before or after it.
fn has_word(text: &str, word: &str) -> bool {
    let bytes = text.as_bytes();
    let mut start = 0;
    while let Some(off) = text[start..].find(word) {
        let i = start + off;
        let before = if i > 0 { bytes[i - 1] as char } else { ' ' };
        let j = i + word.len();
        let after = if j < bytes.len() { bytes[j] as char } else { ' ' };
        if !is_word(before) && !is_word(after) {
            return true;
        }
        start = i + 1;
        while !text.is_char_boundary(start) {
            start += 1;
        }
    }
    false
}

fn mentions_tasking(text: &str) -> bool {
    let low = text.to_ascii_lowercase();
    has_word(&low, "cctc") || has_word(&low, "ctc")
}

// -------------------------------------------------------- TASKING options --
/// Option files (`-f file`) are read once per run and shared between threads.
#[derive(Default)]
struct OptionFiles(Mutex<HashMap<String, Option<Arc<Vec<String>>>>>);

impl OptionFiles {
    fn tokens(&self, path: &str) -> Option<Arc<Vec<String>>> {
        if let Some(hit) = self.0.lock().unwrap().get(path) {
            return hit.clone();
        }
        let value = read_lossy(path).ok().map(|t| Arc::new(split_args(&t).unwrap_or_default()));
        self.0.lock().unwrap().insert(path.to_string(), value.clone());
        value
    }
}

struct Translated {
    flags: Vec<String>,
    sources: Vec<String>,
    iso: bool,
}

/// cctc/ctc options -> clang flags.
fn translate(args: &[String], cwd: &str, seen: &[String], files: &OptionFiles) -> Translated {
    let mut t = Translated { flags: Vec::new(), sources: Vec::new(), iso: false };
    let mut i = 0;
    while i < args.len() {
        let a = args[i].as_str();
        // value of an option given as `-Xvalue`, `-X value` or `--long=value`
        let mut value = |short: &str, long: &str| -> String {
            if let Some(v) = a.strip_prefix(long) {
                return v.to_string();
            }
            if a == short && i + 1 < args.len() {
                i += 1;
                return args[i].clone();
            }
            a.get(short.len()..).unwrap_or("").to_string()
        };
        if a.starts_with("--include-directory=") || a.starts_with("-I") {
            for p in value("-I", "--include-directory=").split(',') {
                if !p.is_empty() {
                    t.flags.push(format!("-I{}", norm(p, Some(cwd))));
                }
            }
        } else if a.starts_with("--define=") || a.starts_with("-D") {
            let v = value("-D", "--define=");
            if !v.is_empty() {
                t.flags.push(format!("-D{v}"));
            }
        } else if a.starts_with("--undefine=") || a.starts_with("-U") {
            let v = value("-U", "--undefine=");
            if !v.is_empty() {
                t.flags.push(format!("-U{v}"));
            }
        } else if a.starts_with("--include-file=") || a.starts_with("-H") {
            for p in value("-H", "--include-file=").split(',') {
                if !p.is_empty() {
                    t.flags.push("-include".into());
                    t.flags.push(norm(p, Some(cwd)));
                }
            }
        } else if a.starts_with("--cpu=") || (a.starts_with("-C") && a.chars().count() > 2) {
            let cpu = value("-C", "--cpu=").to_ascii_lowercase();
            if !t.flags.iter().any(|f| f.starts_with("-D__CPU__")) {
                t.flags.push(format!("-D__CPU__={cpu}"));
            }
            t.flags.push(format!("-D__CPU_{}__", cpu.to_ascii_uppercase()));
        } else if let Some(core) = a.strip_prefix("--core=") {
            t.flags.push(format!("-D__CORE_{}__", core.to_ascii_uppercase().replace('.', "")));
        } else if matches!(a, "--iso=90" | "--iso=99" | "--iso=11" | "-c90" | "-c99" | "-c11") {
            t.flags.push(format!("-std=c{}", &a[a.len() - 2..]));
            t.iso = true;
        } else if a == "-u" || a == "--uchar" {
            t.flags.push("-funsigned-char".into());
        } else if a.starts_with("--option-file=") || a.starts_with("-f") {
            let f = norm(&value("-f", "--option-file="), Some(cwd));
            if !seen.contains(&f) {
                if let Some(tokens) = files.tokens(&f) {
                    let mut seen2 = seen.to_vec();
                    seen2.push(f);
                    let more = translate(&tokens, cwd, &seen2, files);
                    t.flags.extend(more.flags);
                    t.sources.extend(more.sources);
                    t.iso |= more.iso;
                }
            }
        } else if a == "-o" {
            i += 1;
        } else if !a.starts_with('-') && a.to_ascii_lowercase().ends_with(".c") {
            t.sources.push(norm(a, Some(cwd)));
        }
        i += 1;
    }
    t
}

/// One compile command before output. `flags` is shared (Arc) by every file of a
/// build line, and by every file of a folder scan, so big projects stay small in memory.
struct Entry {
    dir: String,
    flags: Arc<Vec<String>>,
    src: String, // the source argument as written in the command
}

/// file -> entry; BTreeMap keeps them sorted by file for output.
type Entries = BTreeMap<String, Entry>;

/// One parsed compile line: tool dir, flags, source files.
type LineResult = (String, Arc<Vec<String>>, Vec<String>);

fn parse_line(line: &str, cwd: &str, std: &str, files: &OptionFiles) -> Option<LineResult> {
    if !line.to_ascii_lowercase().contains("ctc") {
        return None;
    }
    let tokens = split_args(line.trim_start_matches(['+', ' ', '\t']))?;
    for (k, tok) in tokens.iter().enumerate() {
        if TOOL_NAMES.contains(&basename(tok).to_ascii_lowercase().as_str()) {
            let mut t = translate(&tokens[k + 1..], cwd, &[], files);
            if !t.iso {
                t.flags.insert(0, format!("-std={std}"));
            }
            return Some((dirname(tok), Arc::new(t.flags), t.sources));
        }
    }
    None
}

/// Parse build output; later lines win. Big inputs are split over all cores.
fn entries_from_text(text: &str, cwd: &str, std: &str) -> (Entries, Vec<String>) {
    let files = OptionFiles::default();
    let lines = lines_of(text);
    let threads = cpu_count();
    let results: Vec<Option<LineResult>> = if lines.len() < 2000 || threads == 1 {
        lines.iter().map(|l| parse_line(l, cwd, std, &files)).collect()
    } else {
        let chunk = lines.len().div_ceil(threads);
        thread::scope(|s| {
            let handles: Vec<_> = lines
                .chunks(chunk)
                .map(|part| {
                    let files = &files;
                    s.spawn(move || part.iter().map(|l| parse_line(l, cwd, std, files)).collect::<Vec<_>>())
                })
                .collect();
            handles.into_iter().flat_map(|h| h.join().unwrap()).collect()
        })
    };
    let mut entries = Entries::new();
    let mut tool_dirs = Vec::new();
    for (tool_dir, flags, sources) in results.into_iter().flatten() {
        tool_dirs.push(tool_dir);
        for src in sources {
            entries.insert(src.clone(), Entry { dir: cwd.to_string(), flags: flags.clone(), src });
        }
    }
    (entries, tool_dirs)
}

const SCONSTRUCT_NAMES: [&str; 6] =
    ["SConstruct", "Sconstruct", "sconstruct", "SConstruct.py", "Sconstruct.py", "sconstruct.py"];

fn has_sconstruct(root: &str) -> bool {
    SCONSTRUCT_NAMES.iter().any(|n| is_file(&format!("{root}/{n}")))
}

/// `scons -n -Q --site-dir=<hook>`: SCons prints every compile command without
/// running it and without writing .sconsign (see shared/scons_site_init.py).
/// Returns (output text or None, note).
fn run_scons(root: &str, home: &str, scons_cmd: &str, scons_args: Option<&str>) -> (Option<String>, String) {
    let cmd = split_args(scons_cmd).unwrap_or_default();
    let Some(first) = cmd.first() else {
        return (None, "SCons command is empty".into());
    };
    let exe = if first.contains('/') || first.contains('\\') { Some(first.clone()) } else { which_path(first) };
    let Some(exe) = exe else {
        return (None, format!("{first} not found on PATH (use --scons or CLANGD_GEN_SCONS)"));
    };
    let site = format!("{home}/scons-site");
    let hook = format!("{site}/site_init.py");
    write_if_changed(&hook, SCONS_HOOK).unwrap_or_else(|e| fail(&format!("{hook}: {e}")));
    let mut c = Command::new(&exe);
    c.args(&cmd[1..]).args(["-n", "-Q", &format!("--site-dir={site}")]);
    c.args(split_args(scons_args.unwrap_or("")).unwrap_or_default());
    // Signature database in a temporary folder outside the project (removed below).
    let tmp = env::temp_dir().join(format!(
        "clangd-gen-scons-{}-{}",
        process::id(),
        std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0)
    ));
    let _ = fs::create_dir_all(&tmp);
    c.env("PYTHONDONTWRITEBYTECODE", "1");
    c.env("CLANGD_GEN_SCONSIGN", format!("{}/sconsign", tmp.to_string_lossy().replace('\\', "/")));
    let out = c.current_dir(root).stdin(Stdio::null()).output();
    let _ = fs::remove_dir_all(&tmp);
    match out {
        Ok(o) => (
            Some(format!("{}\n{}", String::from_utf8_lossy(&o.stdout), String::from_utf8_lossy(&o.stderr))),
            format!(
                "SCons dry run printed no cctc/ctc command (exit {})",
                o.status.code().map(|c| c.to_string()).unwrap_or_else(|| "None".into())
            ),
        ),
        Err(_) => (None, format!("cannot run {first}")),
    }
}

fn run_dry_make(makefile: &str) -> (String, String) {
    let cwd = dirname(makefile);
    let name = basename(makefile);
    let cmd: Vec<&str> = if which("amk") {
        vec!["amk", "-a", "-n", "-f", &name]
    } else if which("make") {
        vec!["make", "-B", "-n", "-f", &name]
    } else {
        return (String::new(), cwd);
    };
    let out = Command::new(cmd[0]).args(&cmd[1..]).current_dir(&cwd).stdin(Stdio::null()).output();
    let text = match out {
        Ok(o) => format!("{}\n{}", String::from_utf8_lossy(&o.stdout), String::from_utf8_lossy(&o.stderr)),
        Err(_) => String::new(),
    };
    (text, cwd)
}

fn sorted_names(dir: &str) -> Vec<String> {
    let mut v: Vec<String> = fs::read_dir(dir)
        .map(|rd| rd.flatten().map(|e| e.file_name().to_string_lossy().into_owned()).collect())
        .unwrap_or_default();
    v.sort();
    v
}

fn find_ctc_dir(opt_ctc: Option<&str>, tool_dirs: &[String]) -> Option<String> {
    if let Some(c) = opt_ctc {
        return Some(norm(c, Some(&cwd())));
    }
    for d in tool_dirs.iter().filter(|d| !d.is_empty()) {
        let ctc = dirname(&norm(d, Some(&cwd())));
        if is_dir(&format!("{ctc}/include")) {
            return Some(ctc);
        }
    }
    if let Some(v) = env_nonempty("TASKING_CTC") {
        return Some(norm(&v, Some(&cwd())));
    }
    if WINDOWS {
        let mut found = Vec::new();
        for pf in sorted_names("C:/") {
            if pf.starts_with("Program Files") && is_dir(&format!("C:/{pf}/TASKING")) {
                for v in sorted_names(&format!("C:/{pf}/TASKING")) {
                    if is_dir(&format!("C:/{pf}/TASKING/{v}/ctc/include")) {
                        found.push(format!("C:/{pf}/TASKING/{v}/ctc"));
                    }
                }
            }
        }
        return found.pop();
    }
    None
}

// --------------------------------------------------------------- the walk --
fn cpu_count() -> usize {
    thread::available_parallelism().map(|n| n.get()).unwrap_or(4).min(32)
}

fn keep_dir(name: &str) -> bool {
    !name.starts_with('.') && !SKIP_DIRS.contains(&name)
}

#[derive(Default)]
struct WalkOut {
    c_files: Vec<String>,
    h_dirs: HashSet<String>,
    makefiles: Vec<(usize, String)>,
    lsl: bool,
}

struct Queue {
    jobs: Vec<(String, usize)>,
    pending: usize, // directories queued or being read
}

/// Parallel folder walk. `cancel` stops it early (the result is then partial).
fn walk(root: &str, cancel: &AtomicBool) -> WalkOut {
    let state = Mutex::new(Queue { jobs: vec![(String::new(), 0)], pending: 1 });
    let wake = Condvar::new();
    let parts: Vec<WalkOut> = thread::scope(|s| {
        let handles: Vec<_> = (0..cpu_count())
            .map(|_| {
                let (state, wake) = (&state, &wake);
                s.spawn(move || {
                    let mut out = WalkOut::default();
                    loop {
                        let job = {
                            let mut q = state.lock().unwrap();
                            loop {
                                if let Some(j) = q.jobs.pop() {
                                    break Some(j);
                                }
                                if q.pending == 0 {
                                    break None;
                                }
                                q = wake.wait(q).unwrap();
                            }
                        };
                        let Some((rel, depth)) = job else { break };
                        let children = if cancel.load(Ordering::Relaxed) {
                            Vec::new()
                        } else {
                            read_one_dir(root, &rel, depth, &mut out)
                        };
                        let mut q = state.lock().unwrap();
                        q.pending += children.len();
                        q.pending -= 1;
                        q.jobs.extend(children);
                        drop(q);
                        wake.notify_all();
                    }
                    out
                })
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    });
    let mut all = WalkOut::default();
    for p in parts {
        all.c_files.extend(p.c_files);
        all.h_dirs.extend(p.h_dirs);
        all.makefiles.extend(p.makefiles);
        all.lsl |= p.lsl;
    }
    all.c_files.sort();
    all.makefiles.sort();
    all
}

fn read_one_dir(root: &str, rel: &str, depth: usize, out: &mut WalkOut) -> Vec<(String, usize)> {
    let full = if rel.is_empty() { root.to_string() } else { format!("{root}/{rel}") };
    let mut children = Vec::new();
    let Ok(rd) = fs::read_dir(&full) else { return children };
    for e in rd.flatten() {
        let Ok(ft) = e.file_type() else { continue }; // no extra stat on Windows/Linux
        let name = e.file_name().to_string_lossy().into_owned();
        let r = if rel.is_empty() { name.clone() } else { format!("{rel}/{name}") };
        if ft.is_dir() {
            if keep_dir(&name) {
                children.push((r, depth + 1));
            }
        } else if ft.is_file() {
            if name.ends_with(".c") {
                out.c_files.push(r);
            } else if name.ends_with(".h") {
                out.h_dirs.insert(rel.to_string());
            } else if name.eq_ignore_ascii_case("makefile") {
                if read_lossy(&format!("{root}/{r}")).map(|t| mentions_tasking(&t)).unwrap_or(false) {
                    out.makefiles.push((depth, format!("{root}/{r}")));
                }
            } else if name.to_ascii_lowercase().ends_with(".lsl") && depth <= 1 {
                out.lsl = true;
            }
        }
    }
    children
}

/// The shallowest TASKING makefile (depth 0 or 1), found without the full walk,
/// so its dry run can start right away.
fn probe_makefile(root: &str) -> Option<String> {
    let mut found: Vec<(usize, String)> = Vec::new();
    let check = |dir: &str, depth: usize, found: &mut Vec<(usize, String)>| {
        let Ok(rd) = fs::read_dir(dir) else { return };
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            if e.file_type().map(|t| t.is_file()).unwrap_or(false) && name.eq_ignore_ascii_case("makefile") {
                let p = format!("{dir}/{name}");
                if read_lossy(&p).map(|t| mentions_tasking(&t)).unwrap_or(false) {
                    found.push((depth, p));
                }
            }
        }
    };
    check(root, 0, &mut found);
    if found.is_empty() {
        for e in fs::read_dir(root).ok()?.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            if e.file_type().map(|t| t.is_dir()).unwrap_or(false) && keep_dir(&name) {
                check(&format!("{root}/{name}"), 1, &mut found);
            }
        }
    }
    found.sort();
    found.into_iter().next().map(|(_, p)| p)
}

fn scan_entries(root: &str, w: &WalkOut, std: &str) -> Entries {
    let mut inc: HashSet<String> = HashSet::new();
    for d in &w.h_dirs {
        let mut d = d.as_str();
        while !d.is_empty() {
            inc.insert(d.to_string());
            d = d.rfind('/').map(|i| &d[..i]).unwrap_or("");
        }
    }
    let mut inc: Vec<String> = inc.into_iter().collect();
    inc.sort();
    let mut flags = vec![format!("-std={std}"), "-I.".to_string()];
    flags.extend(inc.iter().map(|d| format!("-I{d}")));
    let flags = Arc::new(flags);
    w.c_files
        .iter()
        .map(|c| {
            (format!("{root}/{c}"), Entry { dir: root.to_string(), flags: flags.clone(), src: c.clone() })
        })
        .collect()
}

fn from_cmake(root: &str, proj_dir: &str) -> Option<Vec<u8>> {
    if !is_file(&format!("{root}/CMakeLists.txt")) || !which("cmake") {
        return None;
    }
    let build = format!("{proj_dir}/cmake-build");
    let gen = if which("ninja") {
        "Ninja"
    } else if WINDOWS {
        "MinGW Makefiles"
    } else {
        "Unix Makefiles"
    };
    let mut cmd = Command::new("cmake");
    cmd.args(["-S", root, "-B", &build, "-G", gen, "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]);
    if WINDOWS && env::var_os("CC").is_none() && which("gcc") {
        cmd.arg("-DCMAKE_C_COMPILER=gcc");
    }
    let out = cmd.stdin(Stdio::null()).output().ok()?;
    let cdb = format!("{build}/compile_commands.json");
    if !out.status.success() || !is_file(&cdb) {
        eprint!("{}{}", String::from_utf8_lossy(&out.stdout), String::from_utf8_lossy(&out.stderr));
        return None;
    }
    fs::read(cdb).ok()
}

// ----------------------------------------------------------------- output --
fn json_str(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}

const RSP_MIN_FLAGS: usize = 4;

/// Windows and Linux clang read backslashes and quotes in response files differently.
fn rsp_safe(flag: &str) -> bool {
    !flag.contains('"') && !flag.contains('\\')
}

/// A flag list used by 2+ entries, with RSP_MIN_FLAGS+ flags that are all rsp_safe,
/// goes to one shared response file. Returns (Arc address of a flag list -> "@file"
/// argument, response file name -> text).
fn response_files(entries: &Entries, proj_dir: &str) -> (HashMap<usize, String>, BTreeMap<String, String>) {
    // 1. uses per list object (cheap: pointer key). Files of one build line or of a
    //    folder scan share one Arc.
    let mut per_arc: HashMap<usize, (usize, &Arc<Vec<String>>)> = HashMap::new();
    for e in entries.values() {
        per_arc.entry(Arc::as_ptr(&e.flags) as usize).or_insert((0, &e.flags)).0 += 1;
    }
    // 2. uses per content: equal lists from different build lines count together.
    let mut per_content: HashMap<&Vec<String>, (usize, Vec<usize>)> = HashMap::new();
    for (ptr, (n, flags)) in &per_arc {
        let slot = per_content.entry(flags.as_ref()).or_default();
        slot.0 += n;
        slot.1.push(*ptr);
    }
    let mut at_arg = HashMap::new();
    let mut files = BTreeMap::new();
    for (flags, (n, ptrs)) in per_content {
        if n < 2 || flags.len() < RSP_MIN_FLAGS || !flags.iter().all(|f| rsp_safe(f)) {
            continue;
        }
        let name = format!("flags-{:016x}.rsp", fnv1a64(&flags.join("\n")));
        let at = format!("@{proj_dir}/{name}");
        files.insert(name, flags.iter().map(|f| format!("\"{f}\"\n")).collect::<String>());
        for p in ptrs {
            at_arg.insert(p, at.clone());
        }
    }
    (at_arg, files)
}

fn write_response_files(proj_dir: &str, files: &BTreeMap<String, String>) {
    for (name, text) in files {
        let path = format!("{proj_dir}/{name}");
        write_if_changed(&path, text.as_bytes()).unwrap_or_else(|e| fail(&format!("{path}: {e}")));
    }
    for name in sorted_names(proj_dir) {
        if name.starts_with("flags-") && name.ends_with(".rsp") && !files.contains_key(&name) {
            let _ = fs::remove_file(format!("{proj_dir}/{name}"));
        }
    }
}

fn entry_json(file: &str, e: &Entry, at_arg: &HashMap<usize, String>, out: &mut String) {
    out.push_str("  {\n    \"directory\": ");
    json_str(&e.dir, out);
    out.push_str(",\n    \"file\": ");
    json_str(file, out);
    out.push_str(",\n    \"arguments\": [\n      \"clang\",\n      \"-xc\"");
    let push = |a: &str, out: &mut String| {
        out.push_str(",\n      ");
        json_str(a, out);
    };
    match at_arg.get(&(Arc::as_ptr(&e.flags) as usize)) {
        Some(at) => push(at, out),
        None => e.flags.iter().for_each(|f| push(f, out)),
    }
    push("-c", out);
    push(&e.src, out);
    out.push_str("\n    ]\n  }");
}

/// compile_commands.json text. Large databases are rendered in parallel chunks.
fn cdb_json(entries: &Entries, at_arg: &HashMap<usize, String>) -> String {
    if entries.is_empty() {
        return "[]\n".into();
    }
    let list: Vec<(&String, &Entry)> = entries.iter().collect();
    let render = |part: &[(&String, &Entry)]| -> String {
        let mut out = String::with_capacity(part.len() * 256);
        for (n, (file, e)) in part.iter().enumerate() {
            if n > 0 {
                out.push_str(",\n");
            }
            entry_json(file, e, at_arg, &mut out);
        }
        out
    };
    let threads = cpu_count();
    let body = if list.len() < 4000 || threads == 1 {
        render(&list)
    } else {
        let chunk = list.len().div_ceil(threads);
        let parts: Vec<String> = thread::scope(|s| {
            let handles: Vec<_> = list.chunks(chunk).map(|p| s.spawn(move || render(p))).collect();
            handles.into_iter().map(|h| h.join().unwrap()).collect()
        });
        parts.join(",\n")
    };
    format!("[\n{body}\n]\n")
}

fn write_if_changed(path: &str, data: &[u8]) -> io::Result<bool> {
    if fs::read(path).map(|old| old == data).unwrap_or(false) {
        return Ok(false);
    }
    if let Some(parent) = Path::new(path).parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(path, data)?;
    Ok(true)
}

fn yaml_str(s: &str) -> String {
    format!("'{}'", s.replace('\'', "''"))
}

fn regex_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for c in s.chars() {
        if "\\.^$|?*+()[]{}".contains(c) {
            out.push('\\');
        }
        out.push(c);
    }
    out
}

fn make_block(pid: &str, root: &str, proj_dir: &str, add: &[String]) -> String {
    let mut lines = vec![
        format!("{BEGIN}{pid} {root}"),
        "---".into(),
        "If:".into(),
        format!("  PathMatch: {}", yaml_str(&format!("{}/.*", regex_escape(root.trim_end_matches('/'))))),
        "CompileFlags:".into(),
        format!("  CompilationDatabase: {}", yaml_str(proj_dir)),
    ];
    if !add.is_empty() {
        lines.push("  Add:".into());
        lines.extend(add.iter().map(|a| format!("    - {}", yaml_str(a))));
    }
    lines.push(format!("{END}{pid}"));
    lines.join("\n") + "\n"
}

/// (user text, [(id, block)]). Managed blocks always sit at the end of the file.
fn split_config(text: &str) -> (String, Vec<(String, String)>) {
    let mut user = String::new();
    let mut blocks = Vec::new();
    let mut cur: Option<(String, String)> = None;
    for line in text.split_inclusive('\n') {
        match cur.as_mut() {
            None if line.starts_with(BEGIN) => {
                let id = line[BEGIN.len()..].split(' ').next().unwrap_or("").trim().to_string();
                cur = Some((id, line.to_string()));
            }
            Some((id, body)) => {
                body.push_str(line);
                if line.starts_with(&format!("{END}{id}")) {
                    blocks.push(cur.take().unwrap());
                }
            }
            None => user.push_str(line),
        }
    }
    if let Some(b) = cur {
        blocks.push(b);
    }
    (user, blocks)
}

fn join_config(user: &str, blocks: &[(String, String)]) -> String {
    let user = user.trim_end_matches('\n');
    let mut parts: Vec<String> = Vec::new();
    if !user.is_empty() {
        parts.push(format!("{user}\n"));
    }
    for (_, b) in blocks {
        parts.push(if b.ends_with('\n') { b.clone() } else { format!("{b}\n") });
    }
    parts.join("\n")
}

fn read_config(path: &str) -> String {
    match fs::read(path) {
        Ok(bytes) => String::from_utf8(bytes).unwrap_or_else(|_| fail(&format!("{path} is not UTF-8; not touching it"))),
        Err(e) if e.kind() == ErrorKind::NotFound => String::new(),
        Err(e) => fail(&format!("cannot read {path}: {e}")),
    }
}

fn update_config(cfg: &str, pid: &str, block: Option<String>) -> bool {
    let (user, blocks) = split_config(&read_config(cfg));
    let mut blocks: Vec<(String, String)> = blocks.into_iter().filter(|(i, _)| i != pid).collect();
    if let Some(b) = block {
        blocks.push((pid.to_string(), b));
    }
    write_if_changed(cfg, join_config(&user, &blocks).as_bytes()).unwrap_or_else(|e| fail(&format!("{cfg}: {e}")))
}

fn fail(msg: &str) -> ! {
    eprintln!("clangd-gen: {msg}");
    process::exit(1)
}

// ------------------------------------------------------------------- main --
#[derive(Default)]
struct Opts {
    root: Option<String>,
    log: Option<String>,
    ctc: Option<String>,
    std: Option<String>,
    scons: Option<String>,
    scons_args: Option<String>,
    remove: bool,
    list: bool,
}

const USAGE: &str = "usage: clangd-gen [ROOT] [--log BUILD_LOG] [--ctc TASKING_CTC_DIR] [--std STD]\n                  [--scons SCONS_COMMAND] [--scons-args ARGS]\n       clangd-gen [ROOT] --remove\n       clangd-gen --list
       clangd-gen --version";

fn parse_args() -> Opts {
    let mut o = Opts::default();
    let mut args = env::args().skip(1);
    while let Some(a) = args.next() {
        let mut take = |name: &str| -> Option<String> {
            if a == name {
                Some(args.next().unwrap_or_else(|| fail(&format!("{name} needs a value"))))
            } else {
                a.strip_prefix(&format!("{name}=")).map(|v| v.to_string())
            }
        };
        if let Some(v) = take("--log") {
            o.log = Some(v);
        } else if let Some(v) = take("--ctc") {
            o.ctc = Some(v);
        } else if let Some(v) = take("--std") {
            o.std = Some(v);
        } else if let Some(v) = take("--scons-args") {
            o.scons_args = Some(v);
        } else if let Some(v) = take("--scons") {
            o.scons = Some(v);
        } else if a == "--remove" {
            o.remove = true;
        } else if a == "--list" {
            o.list = true;
        } else if a == "--version" {
            println!("clangd-gen {}", env!("CARGO_PKG_VERSION"));
            process::exit(0);
        } else if a == "-h" || a == "--help" {
            println!("{USAGE}");
            process::exit(0);
        } else if a.starts_with("--") || o.root.is_some() {
            eprintln!("{USAGE}");
            fail(&format!("unexpected argument: {a}"));
        } else {
            o.root = Some(a);
        }
    }
    o
}

fn main() {
    let opt = parse_args();
    let cfg = clangd_config_path();
    if opt.list {
        let (_, blocks) = split_config(&read_config(&cfg));
        for (_, b) in blocks {
            println!("{}", b.lines().next().unwrap_or("").get(BEGIN.len()..).unwrap_or(""));
        }
        return;
    }

    let cwd = cwd();
    let root = norm(opt.root.as_deref().unwrap_or(&cwd), Some(&cwd));
    if !is_dir(&root) {
        fail(&format!("not a folder: {root}"));
    }
    let home = data_home();
    let pid = project_id(&root);
    let proj_dir = format!("{home}/projects/{pid}");

    if opt.remove {
        let changed = update_config(&cfg, &pid, None);
        let _ = fs::remove_dir_all(&proj_dir);
        println!("clangd-gen: removed {root}\n  config : {cfg} ({})", if changed { "updated" } else { "unchanged" });
        return;
    }

    let mut entries = Entries::new();
    let mut tool_dirs = Vec::new();
    let mut source: Option<String> = None;
    let mut raw_cdb: Option<Vec<u8>> = None;
    let mut notes: Vec<String> = Vec::new();
    let tasking;
    let std;

    if let Some(log_arg) = &opt.log {
        // A build log says everything: no walk needed.
        tasking = true;
        std = opt.std.clone().unwrap_or_else(|| "c11".into());
        let mut log = norm(log_arg, Some(&cwd));
        if !is_file(&log) {
            log = norm(log_arg, Some(&root));
        }
        let text = read_lossy(&log).unwrap_or_else(|e| fail(&format!("{log}: {e}")));
        (entries, tool_dirs) = entries_from_text(&text, &root, &std);
        source = Some(format!("build log {log}"));
    } else {
        // Start the slow external step (SCons or make dry run) on its own thread
        // while the folder walk runs; a successful dry run cancels the walk.
        let cancel = AtomicBool::new(false);
        let sconstruct = has_sconstruct(&root);
        let spec_mk = if sconstruct { None } else { probe_makefile(&root) };
        let spec_std = opt.std.clone().unwrap_or_else(|| "c11".into());
        let scons_cmd = opt.scons.clone().or_else(|| env_nonempty("CLANGD_GEN_SCONS")).unwrap_or_else(|| "scons".into());
        type SpecOut = ((Entries, Vec<String>), Option<String>);
        let (w, spec): (WalkOut, Option<SpecOut>) = thread::scope(|s| {
            let (cancel, spec_std, root, home) = (&cancel, &spec_std, &root, &home);
            let (scons_cmd, scons_args) = (&scons_cmd, opt.scons_args.as_deref());
            let found = |r: &(Entries, Vec<String>)| {
                if !r.0.is_empty() {
                    cancel.store(true, Ordering::Relaxed); // the walk is no longer needed
                }
            };
            let spec = if sconstruct {
                Some(s.spawn(move || {
                    let (text, note) = run_scons(root, home, scons_cmd, scons_args);
                    let r = text.map(|t| entries_from_text(&t, root, spec_std)).unwrap_or_default();
                    found(&r);
                    (r, Some(note))
                }))
            } else {
                spec_mk.as_ref().map(|mk| {
                    s.spawn(move || {
                        let (text, mk_dir) = run_dry_make(mk);
                        let r = entries_from_text(&text, &mk_dir, spec_std);
                        found(&r);
                        (r, None)
                    })
                })
            };
            let w = walk(root, cancel);
            (w, spec.map(|h| h.join().unwrap()))
        });
        let (mut spec_result, spec_note) = spec.unwrap_or_default();
        let spec_found = !spec_result.0.is_empty();
        tasking = spec_found
            || !w.makefiles.is_empty()
            || w.lsl
            || (is_file(&format!("{root}/.cproject"))
                && read_lossy(&format!("{root}/.cproject")).map(|t| t.to_ascii_lowercase().contains("tasking")).unwrap_or(false));
        std = opt.std.clone().unwrap_or_else(|| if tasking { "c11".into() } else { "c17".into() });
        if sconstruct {
            if spec_found {
                (entries, tool_dirs) = std::mem::take(&mut spec_result);
                source = Some("scons dry run".into());
            } else {
                notes.extend(spec_note);
            }
        }
        if source.is_none() && tasking {
            if !sconstruct && spec_found {
                (entries, tool_dirs) = std::mem::take(&mut spec_result);
                source = Some(format!("dry run of {}", spec_mk.as_ref().unwrap()));
            } else {
                for (_, mk) in &w.makefiles {
                    if Some(mk) == spec_mk.as_ref() {
                        continue; // already tried, gave nothing
                    }
                    let (text, mk_dir) = run_dry_make(mk);
                    (entries, tool_dirs) = entries_from_text(&text, &mk_dir, &std);
                    if !entries.is_empty() {
                        source = Some(format!("dry run of {mk}"));
                        break;
                    }
                }
            }
        } else if source.is_none() {
            if let Some(raw) = from_cmake(&root, &proj_dir) {
                raw_cdb = Some(raw);
                source = Some("cmake".into());
            }
        }
        if source.is_none() {
            entries = scan_entries(&root, &w, &std);
            source = Some("folder scan".into());
        }
    }

    let db_bytes = match &raw_cdb {
        Some(raw) => {
            write_response_files(&proj_dir, &BTreeMap::new());
            raw.clone()
        }
        None => {
            let (at_arg, rsp) = response_files(&entries, &proj_dir);
            write_response_files(&proj_dir, &rsp);
            cdb_json(&entries, &at_arg).into_bytes()
        }
    };
    let db_path = format!("{proj_dir}/compile_commands.json");
    let db_changed = write_if_changed(&db_path, &db_bytes).unwrap_or_else(|e| fail(&format!("{db_path}: {e}")));
    let _ = write_if_changed(&format!("{proj_dir}/root.txt"), format!("{root}\n").as_bytes());

    let mut add: Vec<String> = Vec::new();
    let mut ctc = None;
    if tasking {
        let header = format!("{home}/tasking_clangd.h");
        write_if_changed(&header, HEADER).unwrap_or_else(|e| fail(&format!("{header}: {e}")));
        add = ["--target=i686-unknown-none-elf", "-ffreestanding", "-fgnuc-version=0", "-ffixed-point", "-include"]
            .iter()
            .map(|s| s.to_string())
            .collect();
        add.push(header);
        add.push("-Wno-unknown-pragmas".into());
        ctc = find_ctc_dir(opt.ctc.as_deref(), &tool_dirs);
        if let Some(c) = &ctc {
            add.push("-idirafter".into());
            add.push(format!("{c}/include"));
        }
    }
    let cfg_changed = update_config(&cfg, &pid, Some(make_block(&pid, &root, &proj_dir, &add)));

    let n = match &raw_cdb {
        Some(raw) => raw.windows(6).filter(|w| w == b"\"file\"").count(),
        None => entries.len(),
    };
    let tasking_text = match (&ctc, tasking) {
        (Some(c), _) => format!("yes, ctc {c}"),
        (None, true) => "yes, ctc not found (use --ctc)".into(),
        (None, false) => "no".into(),
    };
    println!(
        "clangd-gen: {root}\n  source : {}\n  entries: {n}\n  tasking: {tasking_text}\n  db     : {db_path} ({})\n  config : {cfg} ({})",
        source.unwrap(),
        if db_changed { "written" } else { "unchanged" },
        if cfg_changed { "updated" } else { "unchanged" },
    );
    for note in &notes {
        println!("  note   : {note}");
    }
    if Path::new(&format!("{root}/.clangd")).exists() || Path::new(&format!("{root}/compile_commands.json")).exists() {
        println!("  note   : the project has its own .clangd or compile_commands.json; a project .clangd takes priority over the user config");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn norm_paths() {
        assert_eq!(norm("../inc", Some("C:/p/Debug")), "C:/p/inc");
        assert_eq!(norm(r"C:\a\.\b\..\c", None), "C:/a/c");
        assert_eq!(norm("/x/y/../z", None), "/x/z");
    }

    #[test]
    fn tokenizer() {
        assert_eq!(
            split_args(r#"a "b c" -I"x y" 'q' d\e"#).unwrap(),
            vec!["a", "b c", "-Ix y", "q", r"d\e"]
        );
        assert!(split_args("bad \"x").is_none());
    }

    #[test]
    fn words() {
        assert!(has_word("$(ctc) x", "ctc"));
        assert!(!has_word("tactc", "ctc"));
        assert!(has_word("cctc.exe", "cctc"));
    }

    #[test]
    fn cctc_options() {
        let files = OptionFiles::default();
        let args: Vec<String> = ["-Ctc37x", "--core=tc1.6.2", "-I", "../inc", "-DX=1", "-c99", "-u", "-o", "x.o", "../a.c"]
            .iter()
            .map(|s| s.to_string())
            .collect();
        let t = translate(&args, "C:/p/Debug", &[], &files);
        assert_eq!(
            t.flags,
            vec!["-D__CPU__=tc37x", "-D__CPU_TC37X__", "-D__CORE_TC162__", "-IC:/p/inc", "-DX=1", "-std=c99", "-funsigned-char"]
        );
        assert_eq!(t.sources, vec!["C:/p/a.c"]);
        assert!(t.iso);
    }

    #[test]
    fn config_blocks_roundtrip() {
        let user = "CompileFlags:\n  Add: [--target=x86_64-w64-mingw32]\n";
        let b1 = make_block("a-1", "C:/p", "C:/d/a-1", &[]);
        let text = join_config(user, &[("a-1".into(), b1.clone())]);
        let (u, blocks) = split_config(&text);
        assert_eq!(u.trim_end(), user.trim_end());
        assert_eq!(blocks, vec![("a-1".to_string(), b1)]);
    }
}
