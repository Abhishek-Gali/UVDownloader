using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

namespace UniversalVideoDownloader.NativeStudio
{
    /// <summary>
    /// Safe P/Invoke wrapper around the native Rust core library (uvd_native_core.dll).
    /// Handles UTF-8 string marshaling and deterministic Rust CString deallocation.
    /// </summary>
    public static class NativeBridge
    {
        private const string DllName = "uvd_native_core.dll";

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_version();

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern void uvd_free_string(IntPtr ptr);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_find_repo_root(byte[] startHint);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_detect_venv(byte[] startHint);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_build_venv_env(byte[] startHint, ushort port);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern ushort uvd_find_free_port(ushort preferred);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_http_request(byte[] method, byte[] url, byte[] body, uint timeoutMs);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_parse_urls_json(byte[] raw);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_format_bytes(ulong bytes);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_format_speed(double bytesPerSec);

        [DllImport(DllName, CallingConvention = CallingConvention.Cdecl)]
        private static extern IntPtr uvd_format_eta(double seconds);

        private static byte[] ToUtf8Z(string s)
        {
            if (s == null)
            {
                s = string.Empty;
            }
            int len = Encoding.UTF8.GetByteCount(s);
            byte[] buf = new byte[len + 1];
            Encoding.UTF8.GetBytes(s, 0, s.Length, buf, 0);
            buf[len] = 0;
            return buf;
        }

        private static string ConsumeUtf8(IntPtr ptr)
        {
            if (ptr == IntPtr.Zero)
            {
                return string.Empty;
            }
            try
            {
                int len = 0;
                while (Marshal.ReadByte(ptr, len) != 0)
                {
                    len++;
                }
                if (len == 0)
                {
                    return string.Empty;
                }
                byte[] buf = new byte[len];
                Marshal.Copy(ptr, buf, 0, len);
                return Encoding.UTF8.GetString(buf);
            }
            finally
            {
                uvd_free_string(ptr);
            }
        }

        public static string GetVersion()
        {
            return ConsumeUtf8(uvd_version());
        }

        public static string FindRepoRoot(string startHint)
        {
            return ConsumeUtf8(uvd_find_repo_root(ToUtf8Z(startHint)));
        }

        public static string DetectVenvJson(string startHint)
        {
            return ConsumeUtf8(uvd_detect_venv(ToUtf8Z(startHint)));
        }

        public static string BuildVenvEnvJson(string startHint, int port)
        {
            ushort p = (port > 0 && port <= 65535) ? (ushort)port : (ushort)8001;
            return ConsumeUtf8(uvd_build_venv_env(ToUtf8Z(startHint), p));
        }

        public static int FindFreePort(int preferred)
        {
            ushort p = (preferred > 0 && preferred <= 65535) ? (ushort)preferred : (ushort)0;
            return uvd_find_free_port(p);
        }

        public static string HttpRequestJson(string method, string url, string body, int timeoutMs)
        {
            uint t = timeoutMs < 250 ? 250u : (uint)timeoutMs;
            return ConsumeUtf8(uvd_http_request(ToUtf8Z(method), ToUtf8Z(url), ToUtf8Z(body), t));
        }

        public static string ParseUrlsJson(string raw)
        {
            return ConsumeUtf8(uvd_parse_urls_json(ToUtf8Z(raw)));
        }

        public static string FormatBytes(long bytes)
        {
            ulong v = bytes < 0 ? 0UL : (ulong)bytes;
            return ConsumeUtf8(uvd_format_bytes(v));
        }

        public static string FormatSpeed(double bytesPerSec)
        {
            return ConsumeUtf8(uvd_format_speed(bytesPerSec));
        }

        public static string FormatEta(double seconds)
        {
            return ConsumeUtf8(uvd_format_eta(seconds));
        }
    }
}
