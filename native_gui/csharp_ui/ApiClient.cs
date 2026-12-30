using System;
using System.Collections.Generic;
using System.Threading.Tasks;

namespace UniversalVideoDownloader.NativeStudio
{
    /// <summary>
    /// Typed async client over the local workflow_engine.server REST API.
    /// Every HTTP call executes through the native Rust loopback client (uvd_native_core.dll).
    /// </summary>
    public sealed class ApiClient
    {
        private readonly string _baseUrl;

        public ApiClient(string baseUrl)
        {
            _baseUrl = (baseUrl ?? "http://127.0.0.1:8001").TrimEnd('/');
        }

        public string BaseUrl
        {
            get { return _baseUrl; }
        }

        private Task<RustHttpResponse> SendAsync(string method, string pathAndQuery, object bodyObj, int timeoutMs)
        {
            string url = _baseUrl + pathAndQuery;
            string payload = bodyObj != null ? JsonHelper.Serialize(bodyObj) : string.Empty;
            return Task.Run(delegate
            {
                string raw = NativeBridge.HttpRequestJson(method, url, payload, timeoutMs);
                return RustHttpResponse.FromJson(raw);
            });
        }

        public Task<RustHttpResponse> GetHealthAsync()
        {
            return SendAsync("GET", "/api/health", null, 3000);
        }

        public async Task<StatsInfo> GetStatsAsync(string outputDir)
        {
            string q = string.IsNullOrWhiteSpace(outputDir) ? "" : "?output_dir=" + Uri.EscapeDataString(outputDir);
            RustHttpResponse r = await SendAsync("GET", "/api/stats" + q, null, 8000);
            if (!r.IsSuccessStatus)
            {
                return null;
            }
            Dictionary<string, object> d = r.ParseBodyDict();
            Dictionary<string, object> disk = JsonHelper.Dict(d, "disk");
            StatsInfo s = new StatsInfo();
            s.TotalFiles = JsonHelper.Int(d, "total_files", 0);
            s.TotalSizeBytes = JsonHelper.Long(d, "total_size_bytes", 0);
            s.TotalSizeFormatted = JsonHelper.Str(d, "total_size_formatted", NativeBridge.FormatBytes(s.TotalSizeBytes));
            s.IncompleteFiles = JsonHelper.Int(d, "incomplete_files", 0);
            s.ActiveTasks = JsonHelper.Int(d, "active_tasks", 0);
            if (disk != null)
            {
                s.DiskFreeFormatted = JsonHelper.Str(disk, "free_formatted", "--");
                s.DiskTotalFormatted = JsonHelper.Str(disk, "total_formatted", "--");
                s.DiskUsedPercent = JsonHelper.Double(disk, "used_percent", 0);
            }
            return s;
        }

        public async Task<List<BrowserItem>> GetBrowsersAsync()
        {
            List<BrowserItem> list = new List<BrowserItem>();
            RustHttpResponse r = await SendAsync("GET", "/api/browsers", null, 8000);
            if (!r.IsSuccessStatus)
            {
                return list;
            }
            Dictionary<string, object> d = r.ParseBodyDict();
            foreach (Dictionary<string, object> row in JsonHelper.DictList(d, "browsers"))
            {
                BrowserItem b = new BrowserItem();
                b.Id = JsonHelper.Str(row, "id");
                b.Name = JsonHelper.Str(row, "name", b.Id);
                list.Add(b);
            }
            return list;
        }

        public async Task<List<SiteAdapterInfo>> GetSitesAsync()
        {
            List<SiteAdapterInfo> list = new List<SiteAdapterInfo>();
            RustHttpResponse r = await SendAsync("GET", "/api/workflow/sites", null, 10000);
            if (!r.IsSuccessStatus)
            {
                return list;
            }
            Dictionary<string, object> d = r.ParseBodyDict();
            foreach (Dictionary<string, object> row in JsonHelper.DictList(d, "sites"))
            {
                SiteAdapterInfo s = new SiteAdapterInfo();
                s.SiteId = JsonHelper.Str(row, "site_id");
                s.DisplayName = JsonHelper.Str(row, "display_name", s.SiteId);
                s.BaseUrl = JsonHelper.Str(row, "base_url");
                s.Domains = JsonHelper.StrList(row, "domains");
                list.Add(s);
            }
            return list;
        }

        public async Task<WorkflowHealthSnapshot> GetWorkflowHealthAsync()
        {
            WorkflowHealthSnapshot snap = new WorkflowHealthSnapshot();
            RustHttpResponse r = await SendAsync("GET", "/api/workflow/health", null, 25000);
            if (!r.IsSuccessStatus)
            {
                return snap;
            }
            Dictionary<string, object> d = r.ParseBodyDict();
            snap.Online = JsonHelper.Str(d, "status") == "online";
            snap.RedirectionActive = JsonHelper.Bool(d, "redirection_active", false);
            snap.WatcherRunning = JsonHelper.Bool(d, "watcher_running", false);
            foreach (Dictionary<string, object> row in JsonHelper.DictList(d, "sites"))
            {
                SiteHealthInfo h = new SiteHealthInfo();
                h.SiteId = JsonHelper.Str(row, "site_id");
                h.BaseUrl = JsonHelper.Str(row, "base_url");
                h.Reachable = JsonHelper.Bool(row, "reachable", false);
                h.StatusCode = JsonHelper.Int(row, "status_code", 0);
                h.CaptchaProvider = JsonHelper.Str(row, "captcha_provider", "none");
                h.CacheHeader = JsonHelper.Str(row, "cache_header");
                h.Details = JsonHelper.Str(row, "details");
                snap.Sites.Add(h);
            }
            return snap;
        }

        public async Task<List<TaskItem>> GetTasksAsync()
        {
            List<TaskItem> list = new List<TaskItem>();
            RustHttpResponse r = await SendAsync("GET", "/api/tasks", null, 6000);
            if (!r.IsSuccessStatus)
            {
                return list;
            }
            Dictionary<string, object> d = r.ParseBodyDict();
            foreach (Dictionary<string, object> row in JsonHelper.DictList(d, "tasks"))
            {
                TaskItem t = new TaskItem();
                t.Id = JsonHelper.Str(row, "id");
                t.Status = JsonHelper.Str(row, "status", "queued");
                t.Format = JsonHelper.Str(row, "format", "mp4");
                t.AudioPref = JsonHelper.Str(row, "audio_pref", "sub");
                t.OutputDir = JsonHelper.Str(row, "output_dir");
                t.CreatedAt = JsonHelper.Str(row, "created_at");
                t.Error = JsonHelper.Str(row, "error");
                t.Urls = JsonHelper.StrList(row, "urls");
                t.TotalUrls = t.Urls.Count;
                t.CompletedCount = JsonHelper.Int(row, "completed_count", 0);

                Dictionary<string, object> summary = JsonHelper.Dict(row, "summary");
                if (summary != null)
                {
                    t.SuccessfulCount = JsonHelper.Int(summary, "successful", 0);
                    t.FailedCount = JsonHelper.Int(summary, "failed", 0);
                }

                Dictionary<string, object> prog = JsonHelper.Dict(row, "progress");
                if (prog != null)
                {
                    t.ProgressTitle = JsonHelper.Str(prog, "title");
                    if (prog.ContainsKey("percent") && prog["percent"] != null)
                    {
                        t.HasPercent = true;
                        t.Percent = JsonHelper.Double(prog, "percent", 0);
                    }
                    t.SpeedBps = JsonHelper.Double(prog, "speed", 0);
                    t.AggregateSpeedBps = JsonHelper.Double(prog, "aggregate_speed", 0);
                    t.AggregateMbps = JsonHelper.Double(prog, "aggregate_mbps", 0);
                    t.ActiveWorkers = JsonHelper.Int(prog, "active_workers", 0);
                    if (prog.ContainsKey("eta") && prog["eta"] != null)
                    {
                        t.EtaSeconds = JsonHelper.Double(prog, "eta", -1);
                    }
                    t.FragmentIndex = JsonHelper.Int(prog, "fragment_index", 0);
                    t.FragmentCount = JsonHelper.Int(prog, "fragment_count", 0);
                }
                list.Add(t);
            }
            return list;
        }

        public Task<RustHttpResponse> CancelTaskAsync(string taskId)
        {
            return SendAsync("POST", "/api/tasks/" + Uri.EscapeDataString(taskId) + "/cancel", new Dictionary<string, object>(), 8000);
        }

        public async Task<List<string>> GetLogsAsync(int limit)
        {
            RustHttpResponse r = await SendAsync("GET", "/api/logs?limit=" + limit, null, 6000);
            if (!r.IsSuccessStatus)
            {
                return new List<string>();
            }
            return JsonHelper.StrList(r.ParseBodyDict(), "logs");
        }

        public async Task<List<DownloadFileItem>> GetDownloadsAsync(string search, string filterType, string outputDir)
        {
            List<DownloadFileItem> list = new List<DownloadFileItem>();
            List<string> parts = new List<string>();
            if (!string.IsNullOrWhiteSpace(search))
            {
                parts.Add("search=" + Uri.EscapeDataString(search.Trim()));
            }
            if (!string.IsNullOrWhiteSpace(filterType) && filterType != "all")
            {
                parts.Add("filter_type=" + Uri.EscapeDataString(filterType));
            }
            if (!string.IsNullOrWhiteSpace(outputDir))
            {
                parts.Add("output_dir=" + Uri.EscapeDataString(outputDir.Trim()));
            }
            string q = parts.Count > 0 ? "?" + string.Join("&", parts.ToArray()) : "";
            RustHttpResponse r = await SendAsync("GET", "/api/downloads" + q, null, 12000);
            if (!r.IsSuccessStatus)
            {
                return list;
            }
            foreach (Dictionary<string, object> row in JsonHelper.DictList(r.ParseBodyDict(), "downloads"))
            {
                DownloadFileItem item = new DownloadFileItem();
                item.Name = JsonHelper.Str(row, "name");
                item.RelativePath = JsonHelper.Str(row, "relative_path");
                item.Type = JsonHelper.Str(row, "type", "video");
                item.Extension = JsonHelper.Str(row, "extension");
                item.SizeBytes = JsonHelper.Long(row, "size_bytes", 0);
                item.SizeFormatted = JsonHelper.Str(row, "size_formatted", NativeBridge.FormatBytes(item.SizeBytes));
                item.ModifiedAt = JsonHelper.Str(row, "modified_at");
                list.Add(item);
            }
            return list;
        }

        public Task<RustHttpResponse> DeleteDownloadAsync(string relativePath, string outputDir)
        {
            string encoded = Uri.EscapeDataString(relativePath.Replace("\\", "/")).Replace("%2F", "/");
            string q = string.IsNullOrWhiteSpace(outputDir) ? "" : "?output_dir=" + Uri.EscapeDataString(outputDir.Trim());
            return SendAsync("DELETE", "/api/downloads/" + encoded + q, null, 10000);
        }

        public Task<RustHttpResponse> CleanupAsync(string outputDir)
        {
            string q = string.IsNullOrWhiteSpace(outputDir) ? "" : "?output_dir=" + Uri.EscapeDataString(outputDir.Trim());
            return SendAsync("POST", "/api/cleanup" + q, new Dictionary<string, object>(), 15000);
        }

        public Task<RustHttpResponse> StartDownloadAsync(Dictionary<string, object> payload)
        {
            return SendAsync("POST", "/api/download", payload, 60000);
        }

        public Task<RustHttpResponse> FetchMetadataAsync(Dictionary<string, object> payload)
        {
            return SendAsync("POST", "/api/metadata", payload, 45000);
        }

        public Task<RustHttpResponse> InspectFormatsAsync(Dictionary<string, object> payload)
        {
            return SendAsync("POST", "/api/inspect-formats", payload, 60000);
        }

        public Task<RustHttpResponse> ProbeSeriesAsync(string url)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["url"] = url;
            return SendAsync("POST", "/api/probe-series", body, 60000);
        }

        public async Task<Tuple<List<SeriesSearchItem>, string>> SearchWorkflowAsync(string query, string siteId)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["query"] = query;
            body["site_id"] = string.IsNullOrWhiteSpace(siteId) ? null : siteId;
            body["limit"] = 30;
            RustHttpResponse r = await SendAsync("POST", "/api/workflow/search", body, 45000);
            List<SeriesSearchItem> list = new List<SeriesSearchItem>();
            if (!r.IsSuccessStatus)
            {
                return Tuple.Create(list, r.ExtractErrorMessage());
            }
            foreach (Dictionary<string, object> row in JsonHelper.DictList(r.ParseBodyDict(), "results"))
            {
                SeriesSearchItem item = new SeriesSearchItem();
                item.Title = JsonHelper.Str(row, "title", JsonHelper.Str(row, "name", JsonHelper.Str(row, "url")));
                item.Url = JsonHelper.Str(row, "url");
                item.PosterUrl = JsonHelper.Str(row, "poster_url");
                item.MediaType = JsonHelper.Str(row, "media_type", JsonHelper.Str(row, "type", JsonHelper.Str(row, "jname")));
                item.SubCount = JsonHelper.Int(row, "sub_count", 0);
                item.DubCount = JsonHelper.Int(row, "dub_count", 0);
                list.Add(item);
            }
            return Tuple.Create(list, string.Empty);
        }

        public async Task<Tuple<SeriesAnalysisResult, string>> AnalyzeWorkflowAsync(string target, string siteId)
        {
            Dictionary<string, object> body = new Dictionary<string, object>();
            body["target"] = target;
            body["site_id"] = string.IsNullOrWhiteSpace(siteId) ? null : siteId;
            RustHttpResponse r = await SendAsync("POST", "/api/workflow/analyze", body, 90000);
            if (!r.IsSuccessStatus)
            {
                return Tuple.Create<SeriesAnalysisResult, string>(null, r.ExtractErrorMessage());
            }
            Dictionary<string, object> d = r.ParseBodyDict();
            SeriesAnalysisResult res = new SeriesAnalysisResult();
            res.SiteId = JsonHelper.Str(d, "site_id");
            res.Url = JsonHelper.Str(d, "url");
            res.AnimeId = JsonHelper.Str(d, "anime_id");
            res.Title = JsonHelper.Str(d, "title", "Unknown Series");
            res.Status = JsonHelper.Str(d, "status", "unknown");
            res.IsCompleted = JsonHelper.Bool(d, "is_completed", false);
            res.IsOngoing = JsonHelper.Bool(d, "is_ongoing", false);
            res.TotalEpisodes = JsonHelper.Int(d, "total_episodes", 0);
            res.SubCount = d.ContainsKey("sub_count") && d["sub_count"] != null ? JsonHelper.Int(d, "sub_count", -1) : -1;
            res.DubCount = d.ContainsKey("dub_count") && d["dub_count"] != null ? JsonHelper.Int(d, "dub_count", -1) : -1;
            res.PosterUrl = JsonHelper.Str(d, "poster_url");
            res.PromptMessage = JsonHelper.Str(d, "prompt_message");
            res.Genres = JsonHelper.StrList(d, "genres");
            res.SeasonCount = JsonHelper.DictList(d, "seasons").Count;
            foreach (Dictionary<string, object> arc in JsonHelper.DictList(d, "related_arcs"))
            {
                RelatedArcRecord a = new RelatedArcRecord();
                a.Title = JsonHelper.Str(arc, "title", JsonHelper.Str(arc, "url"));
                a.Url = JsonHelper.Str(arc, "url");
                if (!string.IsNullOrEmpty(a.Url))
                {
                    res.RelatedArcs.Add(a);
                }
            }
            foreach (Dictionary<string, object> ep in JsonHelper.DictList(d, "episodes"))
            {
                EpisodeRecord e = new EpisodeRecord();
                e.Number = JsonHelper.Int(ep, "number", 0);
                e.Title = JsonHelper.Str(ep, "title", string.Format("Episode {0}", e.Number));
                e.Url = JsonHelper.Str(ep, "url");
                e.EpisodeId = JsonHelper.Str(ep, "episode_id");
                e.SeasonNumber = JsonHelper.Int(ep, "season_number", 1);
                e.SeasonTitle = JsonHelper.Str(ep, "season_title");
                res.Episodes.Add(e);
            }
            return Tuple.Create(res, string.Empty);
        }

        public Task<RustHttpResponse> DownloadSeriesAsync(Dictionary<string, object> payload)
        {
            return SendAsync("POST", "/api/workflow/download-series", payload, 90000);
        }

        public async Task<List<SubscriptionItem>> GetSubscriptionsAsync()
        {
            List<SubscriptionItem> list = new List<SubscriptionItem>();
            RustHttpResponse r = await SendAsync("GET", "/api/workflow/subscriptions", null, 8000);
            if (!r.IsSuccessStatus)
            {
                return list;
            }
            foreach (Dictionary<string, object> row in JsonHelper.DictList(r.ParseBodyDict(), "subscriptions"))
            {
                SubscriptionItem s = new SubscriptionItem();
                s.SubId = JsonHelper.Str(row, "sub_id", JsonHelper.Str(row, "id"));
                s.SiteId = JsonHelper.Str(row, "site_id");
                s.AnimeId = JsonHelper.Str(row, "anime_id");
                s.Title = JsonHelper.Str(row, "title", s.AnimeId);
                s.SeriesUrl = JsonHelper.Str(row, "series_url");
                s.Status = JsonHelper.Str(row, "status", "ongoing");
                s.AudioPref = JsonHelper.Str(row, "audio_pref", "sub");
                s.OutputDir = JsonHelper.Str(row, "output_dir");
                s.Enabled = JsonHelper.Bool(row, "enabled", true);
                s.AutoDownload = JsonHelper.Bool(row, "auto_download", true);
                s.KnownCount = JsonHelper.StrList(row, "known_episodes").Count;
                s.CheckIntervalMinutes = JsonHelper.Int(row, "check_interval_minutes", 30);
                s.LastCheckedAt = JsonHelper.Str(row, "last_checked_at");
                list.Add(s);
            }
            return list;
        }

        public Task<RustHttpResponse> ToggleSubscriptionAsync(string subId)
        {
            return SendAsync("POST", "/api/workflow/subscriptions/" + Uri.EscapeDataString(subId) + "/toggle", new Dictionary<string, object>(), 10000);
        }

        public Task<RustHttpResponse> DeleteSubscriptionAsync(string subId)
        {
            return SendAsync("DELETE", "/api/workflow/subscriptions/" + Uri.EscapeDataString(subId), null, 10000);
        }

        public Task<RustHttpResponse> CheckSubscriptionsNowAsync()
        {
            return SendAsync("POST", "/api/workflow/subscriptions/check-now", new Dictionary<string, object>(), 60000);
        }

        public async Task<Tuple<List<ScheduleItem>, string>> GetScheduleAsync(string siteId, string dateStr)
        {
            List<string> qs = new List<string>();
            int tzOffsetMinutes = (int)Math.Round(-(DateTimeOffset.Now.Offset.TotalMinutes));
            qs.Add("tz_offset=" + tzOffsetMinutes);
            if (!string.IsNullOrWhiteSpace(siteId))
            {
                qs.Add("site_id=" + Uri.EscapeDataString(siteId));
            }
            if (!string.IsNullOrWhiteSpace(dateStr))
            {
                qs.Add("date=" + Uri.EscapeDataString(dateStr));
            }
            RustHttpResponse r = await SendAsync("GET", "/api/workflow/schedule?" + string.Join("&", qs.ToArray()), null, 30000);
            List<ScheduleItem> list = new List<ScheduleItem>();
            if (!r.IsSuccessStatus)
            {
                return Tuple.Create(list, r.ExtractErrorMessage());
            }
            foreach (Dictionary<string, object> row in JsonHelper.DictList(r.ParseBodyDict(), "items"))
            {
                ScheduleItem item = new ScheduleItem();
                item.Title = JsonHelper.Str(row, "title", JsonHelper.Str(row, "name", "Series"));
                item.Time = JsonHelper.Str(row, "time");
                item.Episode = JsonHelper.Str(row, "episode");
                item.Url = JsonHelper.Str(row, "url");
                list.Add(item);
            }
            return Tuple.Create(list, string.Empty);
        }
    }
}
