using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows;

namespace UniversalVideoDownloader.NativeStudio
{
    public static class Program
    {
        [DllImport("user32.dll")]
        private static extern bool SetProcessDPIAware();

        [STAThread]
        public static void Main(string[] args)
        {
            try
            {
                SetProcessDPIAware();
            }
            catch
            {
            }

            // Ensure Windows resolves native DLLs cleanly from the executable directory.
            try
            {
                string exeDir = AppDomain.CurrentDomain.BaseDirectory;
                string curPath = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
                if (curPath.IndexOf(exeDir, StringComparison.OrdinalIgnoreCase) < 0)
                {
                    Environment.SetEnvironmentVariable("PATH", exeDir + ";" + curPath);
                }
            }
            catch
            {
            }

            AppDomain.CurrentDomain.UnhandledException += delegate(object sender, UnhandledExceptionEventArgs e)
            {
                LogCrash(e.ExceptionObject as Exception);
            };

            Application app = new Application();
            app.ShutdownMode = ShutdownMode.OnMainWindowClose;
            app.DispatcherUnhandledException += delegate(object sender, System.Windows.Threading.DispatcherUnhandledExceptionEventArgs e)
            {
                LogCrash(e.Exception);
                e.Handled = true;
            };

            MainWindow win = new MainWindow();
            app.Run(win);
        }

        private static void LogCrash(Exception ex)
        {
            if (ex == null) return;
            try
            {
                string logPath = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "native_studio_error.log");
                File.AppendAllText(logPath, string.Format("[{0:O}] {1}{2}{2}", DateTime.Now, ex, Environment.NewLine));
            }
            catch
            {
            }
        }
    }
}
