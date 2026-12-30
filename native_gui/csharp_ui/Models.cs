using System;
using System.Collections;
using System.Collections.Generic;
using System.Web.Script.Serialization;

namespace UniversalVideoDownloader.NativeStudio
{
    public static class JsonHelper
    {
        public static JavaScriptSerializer CreateSerializer()
        {
            JavaScriptSerializer ser = new JavaScriptSerializer();
            ser.MaxJsonLength = 32 * 1024 * 1024;
            return ser;
        }

        public static Dictionary<string, object> ParseDict(string json)
        {
            if (string.IsNullOrWhiteSpace(json))
            {
                return new Dictionary<string, object>();
            }
            try
            {
                object obj = CreateSerializer().DeserializeObject(json);
                Dictionary<string, object> dict = obj as Dictionary<string, object>;
                return dict != null ? dict : new Dictionary<string, object>();
            }
            catch
            {
                return new Dictionary<string, object>();
            }
        }

        public static string Serialize(object obj)
        {
            return CreateSerializer().Serialize(obj);
        }

        public static string Str(Dictionary<string, object> d, string key, string fallback)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null)
            {
                return fallback;
            }
            return Convert.ToString(d[key]);
        }

        public static string Str(Dictionary<string, object> d, string key)
        {
            return Str(d, key, string.Empty);
        }

        public static bool Bool(Dictionary<string, object> d, string key, bool fallback)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null)
            {
                return fallback;
            }
            try
            {
                return Convert.ToBoolean(d[key]);
            }
            catch
            {
                return fallback;
            }
        }

        public static int Int(Dictionary<string, object> d, string key, int fallback)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null)
            {
                return fallback;
            }
            try
            {
                return Convert.ToInt32(d[key]);
            }
            catch
            {
                return fallback;
            }
        }

        public static long Long(Dictionary<string, object> d, string key, long fallback)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null)
            {
                return fallback;
            }
            try
            {
                return Convert.ToInt64(d[key]);
            }
            catch
            {
                return fallback;
            }
        }

        public static double Double(Dictionary<string, object> d, string key, double fallback)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null)
            {
                return fallback;
            }
            try
            {
                return Convert.ToDouble(d[key]);
            }
            catch
            {
                return fallback;
            }
        }

        public static Dictionary<string, object> Dict(Dictionary<string, object> d, string key)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null)
            {
                return null;
            }
            return d[key] as Dictionary<string, object>;
        }

        public static List<Dictionary<string, object>> DictList(Dictionary<string, object> d, string key)
        {
            List<Dictionary<string, object>> list = new List<Dictionary<string, object>>();
            if (d == null || !d.ContainsKey(key) || d[key] == null)
            {
                return list;
            }
            IEnumerable items = d[key] as IEnumerable;
            if (items == null || d[key] is string)
            {
                return list;
            }
            foreach (object item in items)
            {
                Dictionary<string, object> row = item as Dictionary<string, object>;
                if (row != null)
                {
                    list.Add(row);
                }
            }
            return list;
        }

        public static List<string> StrList(Dictionary<string, object> d, string key)
        {
            List<string> list = new List<string>();
            if (d == null || !d.ContainsKey(key) || d[key] == null)
            {
                return list;
            }
            IEnumerable items = d[key] as IEnumerable;
            if (items == null || d[key] is string)
            {
                return list;
            }
            foreach (object item in items)
            {
                if (item != null)
                {
                    list.Add(Convert.ToString(item));
                }
            }
            return list;
        }
    }

    public sealed class VenvInfo
    {
        public bool Found;
        public bool IsVenv;
        public bool Ready;
        public string Source = string.Empty;
        public string RepoRoot = string.Empty;
        public string MainRepoRoot = string.Empty;
        public string VenvDir = string.Empty;
        public string PythonExe = string.Empty;
        public string ScriptsDir = string.Empty;
        public string SitePackages = string.Empty;
        public string PythonVersion = string.Empty;
        public List<string> PresentPackages = new List<string>();
        public List<string> MissingPackages = new List<string>();

        public static VenvInfo FromJson(string json)
        {
            Dictionary<string, object> d = JsonHelper.ParseDict(json);
            VenvInfo info = new VenvInfo();
            info.Found = JsonHelper.Bool(d, "found", false);
            info.IsVenv = JsonHelper.Bool(d, "is_venv", false);
            info.Ready = JsonHelper.Bool(d, "ready", false);
            info.Source = JsonHelper.Str(d, "source");
            info.RepoRoot = JsonHelper.Str(d, "repo_root");
            info.MainRepoRoot = JsonHelper.Str(d, "main_repo_root");
            info.VenvDir = JsonHelper.Str(d, "venv_dir");
            info.PythonExe = JsonHelper.Str(d, "python_exe");
            info.ScriptsDir = JsonHelper.Str(d, "scripts_dir");
            info.SitePackages = JsonHelper.Str(d, "site_packages");
            info.PythonVersion = JsonHelper.Str(d, "python_version");
            info.PresentPackages = JsonHelper.StrList(d, "present_packages");
            info.MissingPackages = JsonHelper.StrList(d, "missing_packages");
            return info;
        }
    }

    public sealed class UrlParseSummary
    {
        public bool IsCurl;
        public int Count;
        public List<string> Urls = new List<string>();
        public List<string> Domains = new List<string>();

        public static UrlParseSummary FromJson(string json)
        {
            Dictionary<string, object> d = JsonHelper.ParseDict(json);
            UrlParseSummary s = new UrlParseSummary();
            s.IsCurl = JsonHelper.Bool(d, "is_curl", false);
            s.Count = JsonHelper.Int(d, "count", 0);
            s.Urls = JsonHelper.StrList(d, "urls");
            s.Domains = JsonHelper.StrList(d, "domains");
            return s;
        }
    }

    public sealed class RustHttpResponse
    {
        public bool Ok;
        public int Status;
        public string Body = string.Empty;
        public string Error = string.Empty;

        public bool IsSuccessStatus
        {
            get { return Ok && Status >= 200 && Status < 300; }
        }

        public static RustHttpResponse FromJson(string json)
        {
            Dictionary<string, object> d = JsonHelper.ParseDict(json);
            RustHttpResponse r = new RustHttpResponse();
            r.Ok = JsonHelper.Bool(d, "ok", false);
            r.Status = JsonHelper.Int(d, "status", 0);
            r.Body = JsonHelper.Str(d, "body");
            r.Error = JsonHelper.Str(d, "error");
            return r;
        }

        public Dictionary<string, object> ParseBodyDict()
        {
            return JsonHelper.ParseDict(Body);
        }

        public string ExtractErrorMessage()
        {
            if (!string.IsNullOrEmpty(Error))
            {
                return Error;
            }
            Dictionary<string, object> d = ParseBodyDict();
            string detail = JsonHelper.Str(d, "detail");
            if (!string.IsNullOrEmpty(detail))
            {
                return detail;
            }
            string msg = JsonHelper.Str(d, "error");
            if (!string.IsNullOrEmpty(msg))
            {
                return msg;
            }
            return string.Format("HTTP {0}", Status);
        }
    }

    public sealed class StatsInfo
    {
        public int TotalFiles;
        public long TotalSizeBytes;
        public string TotalSizeFormatted = "0 B";
        public int IncompleteFiles;
        public int ActiveTasks;
        public string DiskFreeFormatted = "--";
        public string DiskTotalFormatted = "--";
        public double DiskUsedPercent;
    }

    public sealed class TaskItem
    {
        public string Id = string.Empty;
        public string Status = "queued";
        public string Format = "mp4";
        public string AudioPref = "sub";
        public string OutputDir = string.Empty;
        public string CreatedAt = string.Empty;
        public string Error = string.Empty;
        public int TotalUrls;
        public int CompletedCount;
        public int SuccessfulCount;
        public int FailedCount;
        public double Percent;
        public bool HasPercent;
        public string ProgressTitle = string.Empty;
        public double SpeedBps;
        public double AggregateSpeedBps;
        public double AggregateMbps;
        public int ActiveWorkers;
        public double EtaSeconds = -1;
        public int FragmentIndex;
        public int FragmentCount;
        public List<string> Urls = new List<string>();
    }

    public sealed class DownloadFileItem
    {
        public string Name = string.Empty;
        public string RelativePath = string.Empty;
        public string Type = "video";
        public string Extension = string.Empty;
        public long SizeBytes;
        public string SizeFormatted = "0 B";
        public string ModifiedAt = string.Empty;
    }

    public sealed class SiteAdapterInfo
    {
        public string SiteId = string.Empty;
        public string DisplayName = string.Empty;
        public string BaseUrl = string.Empty;
        public List<string> Domains = new List<string>();
    }

    public sealed class SiteHealthInfo
    {
        public string SiteId = string.Empty;
        public string BaseUrl = string.Empty;
        public bool Reachable;
        public int StatusCode;
        public string CaptchaProvider = "none";
        public string CacheHeader = string.Empty;
        public string Details = string.Empty;
    }

    public sealed class SeriesSearchItem
    {
        public string Title = string.Empty;
        public string Url = string.Empty;
        public string PosterUrl = string.Empty;
        public string MediaType = string.Empty;
        public int SubCount;
        public int DubCount;
    }

    public sealed class EpisodeRecord
    {
        public int Number;
        public string Title = string.Empty;
        public string Url = string.Empty;
        public string EpisodeId = string.Empty;
        public int SeasonNumber = 1;
        public string SeasonTitle = string.Empty;
    }

    public sealed class RelatedArcRecord
    {
        public string Title = string.Empty;
        public string Url = string.Empty;
    }

    public sealed class SeriesAnalysisResult
    {
        public string SiteId = string.Empty;
        public string Url = string.Empty;
        public string AnimeId = string.Empty;
        public string Title = string.Empty;
        public string Status = "unknown";
        public bool IsCompleted;
        public bool IsOngoing;
        public int TotalEpisodes;
        public int SubCount = -1;
        public int DubCount = -1;
        public string PosterUrl = string.Empty;
        public string PromptMessage = string.Empty;
        public List<string> Genres = new List<string>();
        public List<RelatedArcRecord> RelatedArcs = new List<RelatedArcRecord>();
        public List<EpisodeRecord> Episodes = new List<EpisodeRecord>();
        public int SeasonCount;
    }

    public sealed class SubscriptionItem
    {
        public string SubId = string.Empty;
        public string SiteId = string.Empty;
        public string AnimeId = string.Empty;
        public string Title = string.Empty;
        public string SeriesUrl = string.Empty;
        public string Status = "ongoing";
        public string AudioPref = "sub";
        public string OutputDir = string.Empty;
        public bool Enabled;
        public bool AutoDownload;
        public int KnownCount;
        public int CheckIntervalMinutes = 30;
        public string LastCheckedAt = string.Empty;
    }

    public sealed class ScheduleItem
    {
        public string Title = string.Empty;
        public string Time = string.Empty;
        public string Episode = string.Empty;
        public string Url = string.Empty;
    }

    public sealed class BrowserItem
    {
        public string Id = string.Empty;
        public string Name = string.Empty;
    }

    public sealed class FormatEntry
    {
        public string Label = string.Empty;
        public int Height;
        public string Ext = string.Empty;
        public string Raw = string.Empty;
    }

    public sealed class WorkflowHealthSnapshot
    {
        public bool Online;
        public bool RedirectionActive;
        public bool WatcherRunning;
        public List<SiteHealthInfo> Sites = new List<SiteHealthInfo>();
    }
}
