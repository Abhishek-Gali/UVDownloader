using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;

namespace UniversalVideoDownloader.NativeStudio
{
    /// <summary>
    /// Supervises the headless Python workflow_engine.server backend.
    /// Uses the Rust native core to auto-discover &amp; auto-enable the Python virtual environment
    /// (including across git worktrees), binds a free loopback port, attaches a Windows Job Object
    /// so the entire Python process tree terminates cleanly with the GUI, and streams stdout/stderr.
    /// </summary>
    public sealed class BackendSupervisor : IDisposable
    {
        private readonly object _lock = new object();
        private readonly List<string> _bootLogs = new List<string>();
        private Process _process;
        private IntPtr _jobHandle = IntPtr.Zero;
        private bool _disposed;

        public VenvInfo CurrentVenv { get; private set; }
        public int Port { get; private set; }
        public string BaseUrl { get; private set; }
        public bool IsRunning
        {
            get
            {
                lock (_lock)
                {
                    return _process != null && !_process.HasExited;
                }
            }
        }
        public string RustVersion { get; private set; }
        public string DefaultDownloadsDir
        {
            get
            {
                if (CurrentVenv != null && !string.IsNullOrEmpty(CurrentVenv.RepoRoot))
                {
                    return Path.Combine(CurrentVenv.RepoRoot, "downloads");
                }
                return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "downloads");
            }
        }

        public event Action<string> OnLogLine;
        public event Action<string> OnStatusChanged;

        public BackendSupervisor()
        {
            try
            {
                RustVersion = NativeBridge.GetVersion();
            }
            catch
            {
                RustVersion = "error";
            }
            _jobHandle = CreateKillOnCloseJobObject();
        }

        private void EmitStatus(string msg)
        {
            Action<string> h = OnStatusChanged;
            if (h != null)
            {
                h(msg);
            }
        }

        private void EmitLog(string line)
        {
            if (string.IsNullOrWhiteSpace(line))
            {
                return;
            }
            string stamped = string.Format("[{0:HH:mm:ss}] {1}", DateTime.Now, line.TrimEnd());
            lock (_lock)
            {
                _bootLogs.Add(stamped);
                if (_bootLogs.Count > 500)
                {
                    _bootLogs.RemoveAt(0);
                }
            }
            Action<string> h = OnLogLine;
            if (h != null)
            {
                h(stamped);
            }
        }

        public List<string> GetRecentLogs()
        {
            lock (_lock)
            {
                return new List<string>(_bootLogs);
            }
        }

        public VenvInfo DetectEnvironment()
        {
            string hint = AppDomain.CurrentDomain.BaseDirectory;
            string json = NativeBridge.DetectVenvJson(hint);
            VenvInfo info = VenvInfo.FromJson(json);
            if (!info.Found || string.IsNullOrEmpty(info.RepoRoot))
            {
                string cwdJson = NativeBridge.DetectVenvJson(Environment.CurrentDirectory);
                VenvInfo cwdInfo = VenvInfo.FromJson(cwdJson);
                if (cwdInfo.Found && (string.IsNullOrEmpty(info.RepoRoot) || !info.IsVenv))
                {
                    info = cwdInfo;
                }
            }
            CurrentVenv = info;
            return info;
        }

        public async Task<Tuple<bool, string>> StartAsync(CancellationToken ct)
        {
            Stop();

            EmitStatus("Scanning repository & virtual environment via Rust core...");
            VenvInfo info = await Task.Run(delegate { return DetectEnvironment(); });

            if (string.IsNullOrEmpty(info.RepoRoot))
            {
                string err = "Could not locate Universal Video Downloader repository root (download.py & workflow_engine/server.py).";
                EmitLog("[ERROR] " + err);
                return Tuple.Create(false, err);
            }

            if (!info.Found || string.IsNullOrEmpty(info.PythonExe))
            {
                string err = "No Python interpreter or virtual environment found. Use 'Create & Bootstrap .venv' to set one up automatically.";
                EmitLog("[ERROR] " + err);
                return Tuple.Create(false, err);
            }

            EmitLog(string.Format("[Rust Core v{0}] Repo root: {1}", RustVersion, info.RepoRoot));
            if (!string.IsNullOrEmpty(info.MainRepoRoot))
            {
                EmitLog(string.Format("[Rust Core] Git worktree main repo: {0}", info.MainRepoRoot));
            }
            if (info.IsVenv)
            {
                EmitLog(string.Format("[Venv Auto-Enabled] {0} (source: {1}, Python {2})",
                    info.VenvDir, info.Source, string.IsNullOrEmpty(info.PythonVersion) ? "detected" : info.PythonVersion));
            }
            else
            {
                EmitLog(string.Format("[WARN] Using system Python fallback: {0} ({1})", info.PythonExe, info.Source));
            }

            if (info.MissingPackages.Count > 0)
            {
                EmitLog("[WARN] Missing packages detected in venv: " + string.Join(", ", info.MissingPackages.ToArray()));
            }

            int port = NativeBridge.FindFreePort(8001);
            Port = port;
            BaseUrl = string.Format("http://127.0.0.1:{0}", port);

            string envJson = NativeBridge.BuildVenvEnvJson(info.RepoRoot, port);
            Dictionary<string, object> envDict = JsonHelper.ParseDict(envJson);

            EmitStatus(string.Format("Starting headless Python engine on 127.0.0.1:{0}...", port));
            EmitLog(string.Format("[Engine] Launching: \"{0}\" -m workflow_engine.server --host 127.0.0.1 --port {1} --no-browser", info.PythonExe, port));

            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = info.PythonExe;
            psi.Arguments = string.Format("-m workflow_engine.server --host 127.0.0.1 --port {0} --no-browser", port);
            psi.WorkingDirectory = info.RepoRoot;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            psi.StandardOutputEncoding = Encoding.UTF8;
            psi.StandardErrorEncoding = Encoding.UTF8;

            // Remove conflicting PYTHONHOME so the activated venv owns sys.prefix cleanly.
            if (psi.EnvironmentVariables.ContainsKey("PYTHONHOME"))
            {
                psi.EnvironmentVariables.Remove("PYTHONHOME");
            }
            foreach (KeyValuePair<string, object> kv in envDict)
            {
                if (kv.Value != null)
                {
                    psi.EnvironmentVariables[kv.Key] = Convert.ToString(kv.Value);
                }
            }

            Process proc = new Process();
            proc.StartInfo = psi;
            proc.EnableRaisingEvents = true;
            proc.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e)
            {
                if (e.Data != null)
                {
                    EmitLog(e.Data);
                }
            };
            proc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
            {
                if (e.Data != null)
                {
                    EmitLog(e.Data);
                }
            };

            try
            {
                if (!proc.Start())
                {
                    return Tuple.Create(false, "Failed to start Python backend process.");
                }
                AssignToJobObject(proc);
                proc.BeginOutputReadLine();
                proc.BeginErrorReadLine();
            }
            catch (Exception ex)
            {
                return Tuple.Create(false, "Failed to launch Python backend: " + ex.Message);
            }

            lock (_lock)
            {
                _process = proc;
            }

            // Poll /api/health via Rust native loopback HTTP client until ready.
            ApiClient client = new ApiClient(BaseUrl);
            Stopwatch sw = Stopwatch.StartNew();
            int timeoutSeconds = 35;

            while (sw.Elapsed.TotalSeconds < timeoutSeconds)
            {
                if (ct.IsCancellationRequested)
                {
                    Stop();
                    return Tuple.Create(false, "Startup cancelled.");
                }
                if (proc.HasExited)
                {
                    string exitErr = string.Format("Python backend exited unexpectedly (code {0}). Check Console logs for details.", proc.ExitCode);
                    EmitLog("[ERROR] " + exitErr);
                    return Tuple.Create(false, exitErr);
                }

                RustHttpResponse resp = await client.GetHealthAsync();
                if (resp.IsSuccessStatus)
                {
                    EmitLog(string.Format("[Engine Ready] Listening on {0} (no browser opened)", BaseUrl));
                    EmitStatus("Connected");
                    return Tuple.Create(true, BaseUrl);
                }
                await Task.Delay(250);
            }

            Stop();
            return Tuple.Create(false, "Timed out waiting for Python engine /api/health response.");
        }

        public async Task<Tuple<bool, string>> BootstrapVenvAsync(CancellationToken ct)
        {
            VenvInfo info = DetectEnvironment();
            if (string.IsNullOrEmpty(info.RepoRoot))
            {
                return Tuple.Create(false, "Repository root not found.");
            }
            string basePython = info.PythonExe;
            if (string.IsNullOrEmpty(basePython))
            {
                basePython = "python";
            }

            string targetVenv = !string.IsNullOrEmpty(info.VenvDir) && info.IsVenv
                ? info.VenvDir
                : Path.Combine(info.RepoRoot, ".venv");
            string targetPy = Path.Combine(targetVenv, "Scripts", "python.exe");
            string reqFile = Path.Combine(info.RepoRoot, "requirements.txt");

            if (!File.Exists(targetPy))
            {
                EmitStatus("Creating Python virtual environment...");
                EmitLog("[Bootstrap] Running: " + basePython + " -m venv \"" + targetVenv + "\"");
                int code = await RunSubprocessAsync(basePython, "-m venv \"" + targetVenv + "\"", info.RepoRoot, ct);
                if (code != 0 || !File.Exists(targetPy))
                {
                    return Tuple.Create(false, "Failed to create virtual environment (exit code " + code + ").");
                }
            }

            if (File.Exists(reqFile))
            {
                EmitStatus("Installing requirements.txt into virtual environment...");
                EmitLog("[Bootstrap] Installing dependencies from requirements.txt...");
                int pipCode = await RunSubprocessAsync(targetPy, "-m pip install --upgrade pip -r \"" + reqFile + "\"", info.RepoRoot, ct);
                if (pipCode != 0)
                {
                    return Tuple.Create(false, "pip install exited with code " + pipCode + ".");
                }
            }

            EmitLog("[Bootstrap] Virtual environment ready at " + targetVenv);
            DetectEnvironment();
            return Tuple.Create(true, targetVenv);
        }

        private Task<int> RunSubprocessAsync(string exe, string args, string cwd, CancellationToken ct)
        {
            return Task.Run(delegate
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = exe;
                psi.Arguments = args;
                psi.WorkingDirectory = cwd;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = Encoding.UTF8;
                psi.StandardErrorEncoding = Encoding.UTF8;

                using (Process p = new Process())
                {
                    p.StartInfo = psi;
                    p.OutputDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) EmitLog(e.Data); };
                    p.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) EmitLog(e.Data); };
                    p.Start();
                    AssignToJobObject(p);
                    p.BeginOutputReadLine();
                    p.BeginErrorReadLine();
                    while (!p.WaitForExit(200))
                    {
                        if (ct.IsCancellationRequested)
                        {
                            try { p.Kill(); } catch { }
                            return -1;
                        }
                    }
                    return p.ExitCode;
                }
            });
        }

        public void Stop()
        {
            Process proc;
            lock (_lock)
            {
                proc = _process;
                _process = null;
            }
            if (proc != null)
            {
                try
                {
                    if (!proc.HasExited)
                    {
                        // Kill full process tree via taskkill /T /F so child ffmpeg/playwright procs don't linger.
                        try
                        {
                            ProcessStartInfo tk = new ProcessStartInfo("taskkill", string.Format("/PID {0} /T /F", proc.Id));
                            tk.CreateNoWindow = true;
                            tk.UseShellExecute = false;
                            Process killProc = Process.Start(tk);
                            if (killProc != null)
                            {
                                killProc.WaitForExit(3000);
                            }
                        }
                        catch
                        {
                        }
                        if (!proc.HasExited)
                        {
                            proc.Kill();
                            proc.WaitForExit(2000);
                        }
                    }
                }
                catch
                {
                }
                finally
                {
                    proc.Dispose();
                }
            }
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }
            _disposed = true;
            Stop();
            if (_jobHandle != IntPtr.Zero)
            {
                CloseHandle(_jobHandle);
                _jobHandle = IntPtr.Zero;
            }
        }

        // ====================================================================
        // Win32 Job Object (KILL_ON_JOB_CLOSE) for zero orphan Python processes
        // ====================================================================

        private const int JobObjectExtendedLimitInformation = 9;
        private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;

        [StructLayout(LayoutKind.Sequential)]
        private struct IO_COUNTERS
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);

        [DllImport("kernel32.dll")]
        private static extern bool SetInformationJobObject(IntPtr hJob, int infoType, ref JOBOBJECT_EXTENDED_LIMIT_INFORMATION lpJobObjectInfo, uint cbJobObjectInfoLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

        [DllImport("kernel32.dll")]
        private static extern bool CloseHandle(IntPtr hObject);

        private static IntPtr CreateKillOnCloseJobObject()
        {
            try
            {
                IntPtr job = CreateJobObject(IntPtr.Zero, null);
                if (job == IntPtr.Zero)
                {
                    return IntPtr.Zero;
                }
                JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                int length = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
                if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, ref info, (uint)length))
                {
                    CloseHandle(job);
                    return IntPtr.Zero;
                }
                return job;
            }
            catch
            {
                return IntPtr.Zero;
            }
        }

        private void AssignToJobObject(Process proc)
        {
            if (_jobHandle == IntPtr.Zero || proc == null)
            {
                return;
            }
            try
            {
                AssignProcessToJobObject(_jobHandle, proc.Handle);
            }
            catch
            {
            }
        }
    }
}
