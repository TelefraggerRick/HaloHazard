// SPDX-License-Identifier: GPL-2.0-only
// HaloHazard Native Windows Desktop Application (Win32 + Microsoft Edge WebView2)

#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX

#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <dwmapi.h>
#include <shellapi.h>
#include <shlobj.h>

#include "webview/webview.h"
#include "brand_svg.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

namespace fs = std::filesystem;

namespace {

constexpr int IDI_APP_ICON = 101;
constexpr UINT_PTR IDM_HALO_RACE_HOME = 0x4110;
constexpr UINT_PTR IDM_HALO_RF_MONITOR = 0x4120;
constexpr UINT_PTR IDM_HALO_SETTINGS = 0x4130;
constexpr UINT_PTR IDM_HALO_OPEN_BROWSER = 0x4140;
constexpr UINT_PTR IDM_HALO_OPEN_DATA = 0x4150;
constexpr UINT_PTR IDM_HALO_FULLSCREEN = 0x4160;

std::string narrow_utf8(const std::wstring &w) {
  if (w.empty()) return {};
  const int n = WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), nullptr, 0, nullptr, nullptr);
  std::string s(n, '\0');
  WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), s.data(), n, nullptr, nullptr);
  return s;
}

std::wstring widen_utf8(const std::string &s) {
  if (s.empty()) return {};
  const int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
  std::wstring w(n, L'\0');
  MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), w.data(), n);
  return w;
}

std::string json_escape(const std::string &s) {
  std::string out = "\"";
  for (unsigned char c : s) {
    if (c == '"') out += "\\\"";
    else if (c == '\\') out += "\\\\";
    else if (c == '\n') out += "\\n";
    else if (c == '\r') continue;
    else if (c == '\t') out += " ";
    else if (c >= 0x20) out += static_cast<char>(c);
  }
  out += "\"";
  return out;
}

fs::path exe_directory() {
  wchar_t buf[4096];
  const DWORD len = GetModuleFileNameW(nullptr, buf, 4096);
  return fs::path(std::wstring(buf, len)).parent_path();
}

fs::path default_appdata_dir() {
  PWSTR raw = nullptr;
  fs::path base;
  if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_RoamingAppData, 0, nullptr, &raw)) && raw) {
    base = fs::path(raw) / L"HaloHazard";
    CoTaskMemFree(raw);
  } else {
    base = exe_directory() / L"data";
  }
  std::error_code ec;
  fs::create_directories(base, ec);
  return base;
}

int read_configured_port(const fs::path &data_dir, int fallback_port) {
  const fs::path cfg = data_dir / L"config.json";
  std::ifstream in(cfg);
  if (!in) return fallback_port;
  std::stringstream ss;
  ss << in.rdbuf();
  const std::string text = ss.str();
  const size_t pos = text.find("\"HTTP_PORT\"");
  if (pos == std::string::npos) return fallback_port;
  const size_t colon = text.find(':', pos);
  if (colon == std::string::npos) return fallback_port;
  const int p = std::atoi(text.c_str() + colon + 1);
  return (p > 0 && p < 65536) ? p : fallback_port;
}

bool check_http_ready(int port) {
  SOCKET sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
  if (sock == INVALID_SOCKET) return false;

  u_long nonblock = 1;
  ioctlsocket(sock, FIONBIO, &nonblock);

  sockaddr_in addr{};
  addr.sin_family = AF_INET;
  addr.sin_port = htons(static_cast<u_short>(port));
  inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr);

  connect(sock, reinterpret_cast<sockaddr *>(&addr), sizeof(addr));

  fd_set wfds;
  FD_ZERO(&wfds);
  FD_SET(sock, &wfds);
  timeval tv{0, 220000}; // 220 ms timeout
  if (select(0, nullptr, &wfds, nullptr, &tv) <= 0) {
    closesocket(sock);
    return false;
  }

  nonblock = 0;
  ioctlsocket(sock, FIONBIO, &nonblock);
  DWORD rcv_to = 350;
  setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, reinterpret_cast<const char *>(&rcv_to), sizeof(rcv_to));

  const char req[] = "GET / HTTP/1.0\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n";
  send(sock, req, sizeof(req) - 1, 0);
  char resp[128]{};
  const int got = recv(sock, resp, sizeof(resp) - 1, 0);
  closesocket(sock);
  if (got <= 0) return false;
  return std::strstr(resp, "HTTP/1.") != nullptr;
}

struct FullscreenState {
  bool active = false;
  LONG style = 0;
  LONG ex_style = 0;
  WINDOWPLACEMENT wp{sizeof(WINDOWPLACEMENT)};
};

struct AppRuntime {
  int port = 5000;
  bool simulate = false;
  bool devtools = false;
  bool smoke_test_quit = false;
  fs::path data_dir;
  fs::path smoke_stamp;

  HANDLE job = nullptr;
  HANDLE child_proc = nullptr;
  std::thread reader_thread;
  std::thread probe_thread;

  std::mutex log_m;
  std::string latest_stage = "Starting HaloHazard timing server...";
  std::vector<std::string> recent_lines;

  std::atomic<bool> server_ready{false};
  std::atomic<bool> child_exited{false};
  std::atomic<DWORD> child_exit_code{0};
  std::atomic<bool> shutting_down{false};

  HWND hwnd = nullptr;
  webview::webview *wv = nullptr;
  WNDPROC orig_wndproc = nullptr;
  FullscreenState fs_state;
};

AppRuntime g_rt;

void toggle_fullscreen(HWND hwnd) {
  if (!hwnd) return;
  auto &fs = g_rt.fs_state;
  if (!fs.active) {
    fs.style = GetWindowLongW(hwnd, GWL_STYLE);
    fs.ex_style = GetWindowLongW(hwnd, GWL_EXSTYLE);
    GetWindowPlacement(hwnd, &fs.wp);
    MONITORINFO mi{sizeof(mi)};
    if (GetMonitorInfoW(MonitorFromWindow(hwnd, MONITOR_DEFAULTTOPRIMARY), &mi)) {
      SetWindowLongW(hwnd, GWL_STYLE, fs.style & ~(WS_CAPTION | WS_THICKFRAME));
      SetWindowLongW(hwnd, GWL_EXSTYLE,
                     fs.ex_style & ~(WS_EX_DLGMODALFRAME | WS_EX_WINDOWEDGE | WS_EX_CLIENTEDGE | WS_EX_STATICEDGE));
      SetWindowPos(hwnd, HWND_TOP, mi.rcMonitor.left, mi.rcMonitor.top,
                   mi.rcMonitor.right - mi.rcMonitor.left,
                   mi.rcMonitor.bottom - mi.rcMonitor.top,
                   SWP_NOOWNERZORDER | SWP_FRAMECHANGED);
      fs.active = true;
    }
  } else {
    SetWindowLongW(hwnd, GWL_STYLE, fs.style);
    SetWindowLongW(hwnd, GWL_EXSTYLE, fs.ex_style);
    SetWindowPlacement(hwnd, &fs.wp);
    SetWindowPos(hwnd, nullptr, 0, 0, 0, 0,
                 SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_FRAMECHANGED);
    fs.active = false;
  }
}

LRESULT CALLBACK SubclassWndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
  if (msg == WM_SYSCOMMAND) {
    const UINT_PTR cmd = wp & 0xFFF0;
    const std::string base = "http://127.0.0.1:" + std::to_string(g_rt.port);
    if (cmd == IDM_HALO_RACE_HOME && g_rt.wv) {
      g_rt.wv->navigate(base + "/");
      return 0;
    }
    if (cmd == IDM_HALO_RF_MONITOR && g_rt.wv) {
      g_rt.wv->navigate(base + "/halosdr/monitor");
      return 0;
    }
    if (cmd == IDM_HALO_SETTINGS && g_rt.wv) {
      g_rt.wv->navigate(base + "/settings");
      return 0;
    }
    if (cmd == IDM_HALO_OPEN_BROWSER) {
      const std::wstring url = widen_utf8(base + "/");
      ShellExecuteW(hwnd, L"open", url.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
      return 0;
    }
    if (cmd == IDM_HALO_OPEN_DATA) {
      ShellExecuteW(hwnd, L"open", g_rt.data_dir.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
      return 0;
    }
    if (cmd == IDM_HALO_FULLSCREEN) {
      toggle_fullscreen(hwnd);
      return 0;
    }
  }
  return CallWindowProcW(g_rt.orig_wndproc, hwnd, msg, wp, lp);
}

void setup_native_window_chrome(HWND hwnd) {
  // Windows 11 dark immersive titlebar
  BOOL dark = TRUE;
  DwmSetWindowAttribute(hwnd, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));

  // Window & taskbar icons from embedded Win32 resource 101
  HINSTANCE hinst = GetModuleHandleW(nullptr);
  HICON big_icon = static_cast<HICON>(
      LoadImageW(hinst, MAKEINTRESOURCEW(IDI_APP_ICON), IMAGE_ICON, 256, 256, LR_DEFAULTCOLOR));
  HICON small_icon = static_cast<HICON>(
      LoadImageW(hinst, MAKEINTRESOURCEW(IDI_APP_ICON), IMAGE_ICON, 16, 16, LR_DEFAULTCOLOR));
  if (!big_icon) {
    const fs::path ico_file = exe_directory() / L"halohazard.ico";
    if (fs::exists(ico_file)) {
      big_icon = static_cast<HICON>(LoadImageW(nullptr, ico_file.c_str(), IMAGE_ICON, 256, 256, LR_LOADFROMFILE));
      small_icon = static_cast<HICON>(LoadImageW(nullptr, ico_file.c_str(), IMAGE_ICON, 16, 16, LR_LOADFROMFILE));
    }
  }
  if (big_icon) SendMessageW(hwnd, WM_SETICON, ICON_BIG, reinterpret_cast<LPARAM>(big_icon));
  if (small_icon) SendMessageW(hwnd, WM_SETICON, ICON_SMALL, reinterpret_cast<LPARAM>(small_icon));

  // Custom Win32 System Menu entries (right-click titlebar or Alt+Space)
  HMENU sys_menu = GetSystemMenu(hwnd, FALSE);
  if (sys_menu) {
    AppendMenuW(sys_menu, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(sys_menu, MF_STRING, IDM_HALO_RF_MONITOR, L"Live RF Spectrum && Gate Monitor");
    AppendMenuW(sys_menu, MF_STRING, IDM_HALO_RACE_HOME, L"Race Control Home");
    AppendMenuW(sys_menu, MF_STRING, IDM_HALO_SETTINGS, L"HaloHazard Settings");
    AppendMenuW(sys_menu, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(sys_menu, MF_STRING, IDM_HALO_FULLSCREEN, L"Toggle Fullscreen\tF11");
    AppendMenuW(sys_menu, MF_STRING, IDM_HALO_OPEN_BROWSER, L"Open in External Browser (OBS / LAN)");
    AppendMenuW(sys_menu, MF_STRING, IDM_HALO_OPEN_DATA, L"Open AppData Folder");
  }

  g_rt.orig_wndproc = reinterpret_cast<WNDPROC>(
      SetWindowLongPtrW(hwnd, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(SubclassWndProc)));
}

bool spawn_backend_engine(std::string &err_out) {
  const fs::path base = exe_directory();

  // Locate frozen standalone engine or repo dev .venv fallback
  const fs::path frozen_candidates[] = {
      base / L"engine" / L"halohazard-engine.exe",
      base / L"halohazard-engine.exe",
  };
  fs::path exe_to_run;
  std::wstring cmdline;
  fs::path work_dir = base;

  for (const auto &cand : frozen_candidates) {
    if (fs::exists(cand)) {
      exe_to_run = cand;
      cmdline = L"\"" + cand.wstring() + L"\" --data \"" + g_rt.data_dir.wstring() + L"\"";
      work_dir = cand.parent_path();
      break;
    }
  }

  if (exe_to_run.empty()) {
    // Check development repository layout (base or parent directories)
    fs::path repo = base;
    for (int depth = 0; depth < 4; depth++) {
      const fs::path py = repo / L".venv" / L"Scripts" / L"python.exe";
      const fs::path srv = repo / L"src" / L"server" / L"server.py";
      if (fs::exists(py) && fs::exists(srv)) {
        exe_to_run = py;
        cmdline = L"\"" + py.wstring() + L"\" -u \"" + srv.wstring() + L"\" --data \"" +
                  g_rt.data_dir.wstring() + L"\"";
        work_dir = srv.parent_path();
        break;
      }
      if (!repo.has_parent_path()) break;
      repo = repo.parent_path();
    }
  }

  if (exe_to_run.empty()) {
    err_out = "Could not locate HaloHazard backend engine (engine\\halohazard-engine.exe or .venv).";
    return false;
  }

  if (g_rt.simulate) {
    _wputenv(L"HALO_SIMULATE=1");
  }
  _wputenv(L"PYTHONUNBUFFERED=1");

  // Win32 Job Object guarantees child process exits when HaloHazard.exe closes
  g_rt.job = CreateJobObjectW(nullptr, nullptr);
  if (g_rt.job) {
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION jeli{};
    jeli.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    SetInformationJobObject(g_rt.job, JobObjectExtendedLimitInformation, &jeli, sizeof(jeli));
  }

  SECURITY_ATTRIBUTES sa{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
  HANDLE rd_pipe = nullptr, wr_pipe = nullptr;
  CreatePipe(&rd_pipe, &wr_pipe, &sa, 0);
  SetHandleInformation(rd_pipe, HANDLE_FLAG_INHERIT, 0);

  STARTUPINFOW si{};
  si.cb = sizeof(si);
  si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
  si.wShowWindow = SW_HIDE;
  si.hStdOutput = wr_pipe;
  si.hStdError = wr_pipe;
  si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);

  PROCESS_INFORMATION pi{};
  std::vector<wchar_t> mutable_cmd(cmdline.begin(), cmdline.end());
  mutable_cmd.push_back(L'\0');

  const BOOL ok = CreateProcessW(
      exe_to_run.c_str(),
      mutable_cmd.data(),
      nullptr,
      nullptr,
      TRUE,
      CREATE_NO_WINDOW | CREATE_SUSPENDED,
      nullptr,
      work_dir.c_str(),
      &si,
      &pi);

  CloseHandle(wr_pipe);

  if (!ok) {
    CloseHandle(rd_pipe);
    err_out = "CreateProcessW failed launching HaloHazard backend (error " +
              std::to_string(GetLastError()) + ").";
    return false;
  }

  if (g_rt.job) {
    AssignProcessToJobObject(g_rt.job, pi.hProcess);
  }
  ResumeThread(pi.hThread);
  CloseHandle(pi.hThread);
  g_rt.child_proc = pi.hProcess;

  // Background stdout/stderr log reader
  g_rt.reader_thread = std::thread([rd_pipe] {
    std::ofstream log_file(g_rt.data_dir / L"desktop_engine.log", std::ios::trunc);
    std::string pending;
    char buf[1024];
    DWORD n = 0;
    while (ReadFile(rd_pipe, buf, sizeof(buf), &n, nullptr) && n > 0) {
      if (log_file) {
        log_file.write(buf, n);
        log_file.flush();
      }
      pending.append(buf, n);
      size_t nl = 0;
      while ((nl = pending.find('\n')) != std::string::npos) {
        std::string line = pending.substr(0, nl);
        if (!line.empty() && line.back() == '\r') line.pop_back();
        pending.erase(0, nl + 1);
        if (!line.empty()) {
          std::lock_guard<std::mutex> lk(g_rt.log_m);
          g_rt.recent_lines.push_back(line);
          if (g_rt.recent_lines.size() > 14) {
            g_rt.recent_lines.erase(g_rt.recent_lines.begin());
          }
          if (line.find("Found Wi-Fi SDR adapter") != std::string::npos ||
              line.find("Configured ") != std::string::npos ||
              line.find("Simulated") != std::string::npos ||
              line.find("Running http server") != std::string::npos ||
              line.find("Migrating") != std::string::npos ||
              line.find("Starting") != std::string::npos) {
            g_rt.latest_stage = line;
          }
        }
      }
    }
    CloseHandle(rd_pipe);

    if (g_rt.child_proc) {
      WaitForSingleObject(g_rt.child_proc, 1000);
      DWORD code = 0;
      GetExitCodeProcess(g_rt.child_proc, &code);
      g_rt.child_exit_code.store(code);
      g_rt.child_exited.store(true);
    }
  });

  // Background HTTP readiness prober
  g_rt.probe_thread = std::thread([] {
    while (!g_rt.shutting_down.load() && !g_rt.child_exited.load()) {
      if (check_http_ready(g_rt.port)) {
        g_rt.server_ready.store(true);
        if (g_rt.smoke_test_quit) {
          // Give WebView2 1.8s to navigate and paint the live UI, record stamp, then exit cleanly
          std::this_thread::sleep_for(std::chrono::milliseconds(1800));
          if (!g_rt.smoke_stamp.empty()) {
            std::ofstream out(g_rt.smoke_stamp, std::ios::trunc);
            out << "{\"ok\":true,\"port\":" << g_rt.port << "}\n";
          }
          if (g_rt.wv) {
            g_rt.wv->dispatch([] {
              if (g_rt.wv) g_rt.wv->terminate();
            });
          }
        }
        return;
      }
      std::this_thread::sleep_for(std::chrono::milliseconds(200));
    }
  });

  return true;
}

std::string build_splash_html(int port) {
  std::ostringstream h;
  h << R"HTML(<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="color-scheme" content="dark">
<title>HaloHazard</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #0d1320;
    --card: #141d2f;
    --border: #253552;
    --cyan: #00d4ff;
    --orange: #ff7b29;
    --mint: #12d69e;
    --text: #e6edf7;
    --muted: #8fa1bf;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    height: 100vh;
    background: radial-gradient(circle at 50% 22%, #172642 0%, var(--bg) 72%);
    color: var(--text);
    font-family: "Barlow", "Segoe UI", system-ui, -apple-system, sans-serif;
    display: flex;
    align-items: center;
    justify-content: center;
    user-select: none;
  }
  .splash {
    width: min(580px, 92vw);
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 32px 36px;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
    text-align: center;
  }
  .brand-lockup {
    max-width: 340px;
    margin: 0 auto 14px;
    color: #f1f5f9;
  }
  .brand-lockup svg {
    width: 100%;
    height: auto;
    display: block;
  }
  .tag {
    font-size: 0.9rem;
    color: var(--muted);
    font-weight: 600;
    margin-bottom: 18px;
  }
  .progress-track {
    width: 100%;
    height: 4px;
    background: #0a101d;
    border-radius: 999px;
    overflow: hidden;
    margin-bottom: 16px;
    position: relative;
  }
  .progress-bar {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 38%;
    border-radius: 999px;
    background: linear-gradient(90deg, var(--cyan), var(--orange));
    animation: sweep 1.35s ease-in-out infinite;
  }
  @keyframes sweep {
    0% { left: -38%; }
    100% { left: 100%; }
  }
  .stage {
    font-size: 0.92rem;
    color: var(--text);
    margin-bottom: 12px;
    min-height: 1.3em;
  }
  .log-box {
    background: #080d17;
    border: 1px solid #1d2c47;
    border-radius: 8px;
    padding: 10px 12px;
    text-align: left;
    font-family: ui-monospace, "Cascadia Code", Consolas, monospace;
    font-size: 0.76rem;
    color: var(--muted);
    height: 112px;
    overflow-y: auto;
    line-height: 1.45;
  }
  .hint {
    margin-top: 15px;
    font-size: 0.76rem;
    color: var(--muted);
  }
  .err { color: #ff6b6b; font-weight: 600; }
</style>
</head>
<body>
  <div class="splash">
    <div class="brand-lockup">)HTML"
    << kHaloHazardLogoSvg << R"HTML(</div>
    <div class="tag">Single-Card Wi-Fi SDR Analog FPV Race Timing</div>
    <div class="progress-track"><div class="progress-bar"></div></div>
    <div id="stageText" class="stage">Initializing RTL8822BU USB 3 SDR &amp; timing server...</div>
    <div id="logBox" class="log-box">Booting HaloHazard engine on localhost:)HTML"
    << port << R"HTML(...</div>
    <div class="hint">Tip: Use "RF Monitor" in the top bar (or right-click the titlebar) anytime for live spectrum &amp; gain tuning.</div>
  </div>
  <script>
    async function poll() {
      try {
        const st = await window.haloBootStatus();
        if (st.stage) {
          document.getElementById('stageText').textContent = st.stage;
        }
        if (st.logs && st.logs.length) {
          const box = document.getElementById('logBox');
          box.textContent = st.logs.join('\n');
          box.scrollTop = box.scrollHeight;
        }
        if (st.ready) {
          document.getElementById('stageText').textContent = 'Hardware ready — launching Race Control...';
          window.location.replace(st.url);
          return;
        }
        if (st.exited) {
          const el = document.getElementById('stageText');
          el.className = 'stage err';
          el.textContent = 'Timing engine exited unexpectedly (code ' + st.exit_code + '). Check log below.';
          return;
        }
      } catch (e) {}
      setTimeout(poll, 220);
    }
    poll();
  </script>
</body>
</html>)HTML";
  return h.str();
}

} // namespace

int WINAPI WinMain(HINSTANCE, HINSTANCE, LPSTR, int) {
  // Enable Per-Monitor V2 High-DPI awareness dynamically
  if (HMODULE user32 = GetModuleHandleW(L"user32.dll")) {
    using SetDpiCtxFn = BOOL(WINAPI *)(HANDLE);
    if (auto fn = reinterpret_cast<SetDpiCtxFn>(GetProcAddress(user32, "SetProcessDpiAwarenessContext"))) {
      fn(reinterpret_cast<HANDLE>(-4) /* DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 */);
    }
  }

  int argc = 0;
  LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
  g_rt.data_dir = default_appdata_dir();
  int port_override = 0;

  for (int i = 1; i < argc; i++) {
    const std::wstring a = argv[i];
    if (a == L"--simulate") {
      g_rt.simulate = true;
    } else if (a == L"--devtools") {
      g_rt.devtools = true;
    } else if (a == L"--smoke-test-quit") {
      g_rt.smoke_test_quit = true;
      if (i + 1 < argc && argv[i + 1][0] != L'-') {
        g_rt.smoke_stamp = fs::path(argv[++i]);
      }
    } else if (a == L"--data" && i + 1 < argc) {
      g_rt.data_dir = fs::path(argv[++i]);
      std::error_code ec;
      fs::create_directories(g_rt.data_dir, ec);
    } else if (a == L"--port" && i + 1 < argc) {
      port_override = _wtoi(argv[++i]);
    }
  }
  if (argv) LocalFree(argv);

  // Single-instance check (skipped during isolated smoke tests)
  HANDLE instance_mutex = nullptr;
  if (!g_rt.smoke_test_quit) {
    instance_mutex = CreateMutexW(nullptr, TRUE, L"Local\\HaloHazardDesktopAppMutex");
    if (instance_mutex && GetLastError() == ERROR_ALREADY_EXISTS) {
      if (HWND existing = FindWindowW(nullptr, L"HaloHazard")) {
        if (IsIconic(existing)) ShowWindow(existing, SW_RESTORE);
        SetForegroundWindow(existing);
      }
      CloseHandle(instance_mutex);
      return 0;
    }
  }

  WSADATA wsa{};
  WSAStartup(MAKEWORD(2, 2), &wsa);

  g_rt.port = port_override > 0 ? port_override : read_configured_port(g_rt.data_dir, 5000);
  if (port_override > 0) {
    // Persist custom port if config.json does not exist yet
    const fs::path cfg = g_rt.data_dir / L"config.json";
    if (!fs::exists(cfg)) {
      std::ofstream out(cfg);
      out << "{\n  \"GENERAL\": {\n    \"HTTP_PORT\": " << port_override << "\n  }\n}\n";
    }
  }

  std::string spawn_err;
  if (!spawn_backend_engine(spawn_err)) {
    MessageBoxW(nullptr, widen_utf8(spawn_err).c_str(), L"HaloHazard Startup Error", MB_ICONERROR | MB_OK);
    WSACleanup();
    if (instance_mutex) CloseHandle(instance_mutex);
    return 1;
  }

  int exit_rc = 0;
  try {
    webview::webview w(g_rt.devtools, nullptr);
    g_rt.wv = &w;
    w.set_title("HaloHazard");
    w.set_size(1440, 900, WEBVIEW_HINT_NONE);

    if (auto win_res = w.window(); win_res.ok()) {
      g_rt.hwnd = static_cast<HWND>(win_res.value());
      setup_native_window_chrome(g_rt.hwnd);
    }

    w.bind("haloBootStatus", [](const std::string &) -> std::string {
      std::string stage;
      std::vector<std::string> logs;
      {
        std::lock_guard<std::mutex> lk(g_rt.log_m);
        stage = g_rt.latest_stage;
        logs = g_rt.recent_lines;
      }
      std::ostringstream j;
      j << "{\"ready\":" << (g_rt.server_ready.load() ? "true" : "false")
        << ",\"exited\":" << (g_rt.child_exited.load() ? "true" : "false")
        << ",\"exit_code\":" << g_rt.child_exit_code.load()
        << ",\"url\":" << json_escape("http://127.0.0.1:" + std::to_string(g_rt.port) + "/")
        << ",\"stage\":" << json_escape(stage)
        << ",\"logs\":[";
      for (size_t i = 0; i < logs.size(); i++) {
        if (i > 0) j << ",";
        j << json_escape(logs[i]);
      }
      j << "]}";
      return j.str();
    });

    w.bind("haloToggleFullscreen", [](const std::string &) -> std::string {
      toggle_fullscreen(g_rt.hwnd);
      return g_rt.fs_state.active ? "true" : "false";
    });

    // Global F11 fullscreen shortcut across all loaded pages
    w.init(R"JS(
      window.addEventListener('keydown', function(ev) {
        if (ev.key === 'F11') {
          ev.preventDefault();
          if (window.haloToggleFullscreen) window.haloToggleFullscreen();
        }
      });
    )JS");

    w.set_html(build_splash_html(g_rt.port));
    w.run();
    g_rt.wv = nullptr;
  } catch (const std::exception &ex) {
    const std::string msg =
        std::string("HaloHazard could not initialize the Microsoft Edge WebView2 window:\n") + ex.what() +
        "\n\nMake sure Microsoft Edge WebView2 Runtime is installed.";
    MessageBoxW(nullptr, widen_utf8(msg).c_str(), L"HaloHazard", MB_ICONERROR | MB_OK);
    exit_rc = 1;
  }

  // Ordered shutdown: terminate child server via Job Object and join worker threads
  g_rt.shutting_down.store(true);
  if (g_rt.job) {
    CloseHandle(g_rt.job); // Kills child process tree immediately (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
    g_rt.job = nullptr;
  } else if (g_rt.child_proc) {
    TerminateProcess(g_rt.child_proc, 0);
  }
  if (g_rt.probe_thread.joinable()) g_rt.probe_thread.join();
  if (g_rt.reader_thread.joinable()) g_rt.reader_thread.join();
  if (g_rt.child_proc) {
    CloseHandle(g_rt.child_proc);
    g_rt.child_proc = nullptr;
  }

  WSACleanup();
  if (instance_mutex) CloseHandle(instance_mutex);
  return exit_rc;
}
