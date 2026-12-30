using System;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Shapes;

namespace UniversalVideoDownloader.NativeStudio
{
    /// <summary>
    /// Modular WPF view builders for all 7 studio pages plus the Ongoing Series modal.
    /// Kept cleanly separated from window lifecycle and API orchestration.
    /// </summary>
    public sealed class QuickDownloadView
    {
        public readonly ScrollViewer Root;
        public readonly TextBox UrlBox;
        public readonly WrapPanel UrlBadgesPanel;
        public readonly ComboBox FormatCombo;
        public readonly ComboBox QualityCombo;
        public readonly ComboBox AudioPrefCombo;
        public readonly ComboBox BrowserModeCombo;
        public readonly ComboBox SeriesScopeCombo;
        public readonly ComboBox CookiesBrowserCombo;
        public readonly TextBox WorkersInput;
        public readonly TextBox RangeStartInput;
        public readonly TextBox RangeEndInput;
        public readonly Grid RangeRow;
        public readonly TextBox OutputDirInput;
        public readonly TextBox SubfolderInput;
        public readonly TextBox CookieFileInput;
        public readonly TextBox RefererInput;
        public readonly CheckBox EmbedSubsCheck;
        public readonly CheckBox ForceRedownloadCheck;
        public readonly Button BrowseDirBtn;
        public readonly Button BrowseCookieBtn;
        public readonly Button PasteBtn;
        public readonly Button ClearBtn;
        public readonly Button MetadataBtn;
        public readonly Button FormatsBtn;
        public readonly Button ProbeBtn;
        public readonly Button QueueBtn;
        public readonly Border InspectorCard;
        public readonly TextBlock InspectorTitle;
        public readonly TextBlock InspectorMeta;
        public readonly StackPanel InspectorChips;

        public readonly TextBlock StatFiles;
        public readonly TextBlock StatSize;
        public readonly TextBlock StatDiskFree;
        public readonly TextBlock StatTasks;

        public QuickDownloadView(ResourceDictionary rd)
        {
            StackPanel page = new StackPanel();
            page.Margin = new Thickness(28, 22, 28, 28);

            // Header
            Grid hdr = new Grid();
            hdr.Margin = new Thickness(0, 0, 0, 18);
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            StackPanel titleCol = new StackPanel();
            TextBlock h1 = new TextBlock { Text = "Quick Download", FontFamily = Theme.FontDisplay, FontSize = 24, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink };
            TextBlock sub = new TextBlock { Text = "Paste any video URL, playlist, multi-link batch, or browser cURL command. Rust parses links live.", FontFamily = Theme.FontBody, FontSize = 13, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0) };
            titleCol.Children.Add(h1);
            titleCol.Children.Add(sub);
            Grid.SetColumn(titleCol, 0);
            hdr.Children.Add(titleCol);
            page.Children.Add(hdr);

            // Telemetry ribbon
            UniformGrid4 stats = new UniformGrid4(12);
            stats.Margin = new Thickness(0, 0, 0, 18);
            StatFiles = new TextBlock { Text = "0", FontFamily = Theme.FontDisplay, FontSize = 22, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink };
            StatSize = new TextBlock { Text = "0 B", FontFamily = Theme.FontDisplay, FontSize = 22, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink };
            StatDiskFree = new TextBlock { Text = "--", FontFamily = Theme.FontDisplay, FontSize = 22, FontWeight = FontWeights.SemiBold, Foreground = Theme.Accent };
            StatTasks = new TextBlock { Text = "0", FontFamily = Theme.FontDisplay, FontSize = 22, FontWeight = FontWeights.SemiBold, Foreground = Theme.Cool };
            stats.Add(MakeStatTile("LIBRARY FILES", StatFiles, "completed media"));
            stats.Add(MakeStatTile("TOTAL SIZE", StatSize, "in active folder"));
            stats.Add(MakeStatTile("DISK AVAILABLE", StatDiskFree, "free space"));
            stats.Add(MakeStatTile("ACTIVE TASKS", StatTasks, "queued / running"));
            page.Children.Add(stats.Panel);

            // Main URL Input Card
            StackPanel urlBody = new StackPanel();
            Grid urlHeader = new Grid();
            urlHeader.Margin = new Thickness(0, 0, 0, 8);
            urlHeader.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            urlHeader.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            TextBlock urlLbl = Theme.MakeSectionLabel("TARGET URL(S) / PLAYLIST / CURL COMMAND");
            urlLbl.VerticalAlignment = VerticalAlignment.Center;
            urlLbl.Margin = new Thickness(0);
            urlHeader.Children.Add(urlLbl);

            StackPanel quickBtns = new StackPanel { Orientation = Orientation.Horizontal };
            PasteBtn = Theme.MakeStyledButton("Paste", "BtnOutline", rd);
            PasteBtn.Padding = new Thickness(10, 4, 10, 4);
            PasteBtn.Margin = new Thickness(0, 0, 6, 0);
            ClearBtn = Theme.MakeStyledButton("Clear", "BtnGhost", rd);
            ClearBtn.Padding = new Thickness(10, 4, 10, 4);
            quickBtns.Children.Add(PasteBtn);
            quickBtns.Children.Add(ClearBtn);
            Grid.SetColumn(quickBtns, 1);
            urlHeader.Children.Add(quickBtns);
            urlBody.Children.Add(urlHeader);

            UrlBox = Theme.MakeInput("", rd);
            UrlBox.AcceptsReturn = true;
            UrlBox.TextWrapping = TextWrapping.Wrap;
            UrlBox.VerticalContentAlignment = VerticalAlignment.Top;
            UrlBox.VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
            UrlBox.Height = 96;
            UrlBox.FontFamily = Theme.FontMono;
            UrlBox.FontSize = 12.5;
            UrlBox.Padding = new Thickness(12, 10, 12, 10);
            UrlBox.Tag = "Paste one or more URLs (newline/comma separated), playlists, or a DevTools cURL command...";
            urlBody.Children.Add(UrlBox);

            UrlBadgesPanel = new WrapPanel { Margin = new Thickness(0, 10, 0, 0), MinHeight = 22 };
            UrlBadgesPanel.Children.Add(Theme.MakeChip("Ready for URL or cURL", Theme.BgElevated, Theme.Muted, Theme.Rule));
            urlBody.Children.Add(UrlBadgesPanel);

            // Actions row inside URL card
            Grid actRow = new Grid { Margin = new Thickness(0, 14, 0, 0) };
            actRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            actRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            StackPanel inspectBtns = new StackPanel { Orientation = Orientation.Horizontal };
            MetadataBtn = Theme.MakeIconTextButton(Theme.IconSpark, "Fetch Metadata", "BtnOutline", rd, Theme.Ink2);
            MetadataBtn.Margin = new Thickness(0, 0, 8, 0);
            FormatsBtn = Theme.MakeIconTextButton(Theme.IconActivity, "Inspect Qualities", "BtnOutline", rd, Theme.Ink2);
            FormatsBtn.Margin = new Thickness(0, 0, 8, 0);
            ProbeBtn = Theme.MakeIconTextButton(Theme.IconSeries, "Probe Series", "BtnOutline", rd, Theme.Ink2);
            inspectBtns.Children.Add(MetadataBtn);
            inspectBtns.Children.Add(FormatsBtn);
            inspectBtns.Children.Add(ProbeBtn);
            actRow.Children.Add(inspectBtns);

            QueueBtn = Theme.MakeIconTextButton(Theme.IconQueue, "Queue Download", "BtnPrimary", rd, Theme.AccentInk);
            QueueBtn.MinWidth = 170;
            Grid.SetColumn(QueueBtn, 1);
            actRow.Children.Add(QueueBtn);
            urlBody.Children.Add(actRow);

            Border urlCard = Theme.MakeCard(urlBody, new Thickness(20));
            urlCard.Margin = new Thickness(0, 0, 0, 16);
            page.Children.Add(urlCard);

            // Inspector result card (hidden until used)
            StackPanel inspStack = new StackPanel();
            InspectorTitle = new TextBlock { Text = "", FontFamily = Theme.FontDisplay, FontSize = 15, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink };
            InspectorMeta = new TextBlock { Text = "", FontFamily = Theme.FontBody, FontSize = 12.5, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 8), TextWrapping = TextWrapping.Wrap };
            InspectorChips = new StackPanel { Orientation = Orientation.Horizontal };
            inspStack.Children.Add(InspectorTitle);
            inspStack.Children.Add(InspectorMeta);
            inspStack.Children.Add(InspectorChips);
            InspectorCard = Theme.MakeCard(inspStack, new Thickness(16));
            InspectorCard.BorderBrush = Theme.Accent;
            InspectorCard.Margin = new Thickness(0, 0, 0, 16);
            InspectorCard.Visibility = Visibility.Collapsed;
            page.Children.Add(InspectorCard);

            // Download Settings Card
            StackPanel cfgBody = new StackPanel();
            cfgBody.Children.Add(Theme.MakeSectionLabel("DOWNLOAD & EXTRACTION SETTINGS"));

            Grid row1 = MakeColumns(4, 14);
            row1.Margin = new Thickness(0, 4, 0, 14);
            FormatCombo = Theme.MakeCombo(new[] { "MP4 Video", "MP3 Audio Only" }, new[] { "mp4", "mp3" }, 0);
            QualityCombo = Theme.MakeCombo(new[] { "Best Available", "2160p (4K)", "1440p (2K)", "1080p Full HD", "720p HD", "480p SD" }, new[] { "", "2160", "1440", "1080", "720", "480" }, 3);
            AudioPrefCombo = Theme.MakeCombo(new[] { "SUB (Japanese)", "DUB (English)" }, new[] { "sub", "dub" }, 0);
            BrowserModeCombo = Theme.MakeCombo(new[] { "Auto (HTTP -> Headless)", "HTTP Only (Fastest)", "Headless Sniffer", "Visible Sniffer" }, new[] { "auto", "http_only", "headless", "visible" }, 0);
            Place(row1, Theme.MakeLabeledField("FORMAT", FormatCombo), 0);
            Place(row1, Theme.MakeLabeledField("MAX QUALITY", QualityCombo), 1);
            Place(row1, Theme.MakeLabeledField("ANIME AUDIO", AudioPrefCombo), 2);
            Place(row1, Theme.MakeLabeledField("EXTRACTION MODE", BrowserModeCombo), 3);
            cfgBody.Children.Add(row1);

            Grid row2 = MakeColumns(4, 14);
            row2.Margin = new Thickness(0, 0, 0, 14);
            SeriesScopeCombo = Theme.MakeCombo(new[] { "Single URL", "Current Season", "All Seasons", "Episode Range" }, new[] { "single", "season", "all_seasons", "range" }, 0);
            WorkersInput = Theme.MakeInput("4", rd);
            CookiesBrowserCombo = Theme.MakeCombo(new[] { "None", "Chrome", "Edge", "Firefox", "Brave" }, new[] { "", "chrome", "edge", "firefox", "brave" }, 0);
            RefererInput = Theme.MakeInput("", rd);
            RefererInput.Tag = "https://...";
            Place(row2, Theme.MakeLabeledField("SERIES SCOPE", SeriesScopeCombo), 0);
            Place(row2, Theme.MakeLabeledField("WORKERS (1-10)", WorkersInput), 1);
            Place(row2, Theme.MakeLabeledField("COOKIES BROWSER", CookiesBrowserCombo), 2);
            Place(row2, Theme.MakeLabeledField("CUSTOM REFERER", RefererInput), 3);
            cfgBody.Children.Add(row2);

            // Conditional episode range row
            RangeRow = MakeColumns(4, 14);
            RangeRow.Margin = new Thickness(0, 0, 0, 14);
            RangeRow.Visibility = Visibility.Collapsed;
            RangeStartInput = Theme.MakeInput("1", rd);
            RangeEndInput = Theme.MakeInput("12", rd);
            Place(RangeRow, Theme.MakeLabeledField("RANGE START EP", RangeStartInput), 0);
            Place(RangeRow, Theme.MakeLabeledField("RANGE END EP", RangeEndInput), 1);
            cfgBody.Children.Add(RangeRow);

            // Output directory & cookie file row
            Grid row3 = new Grid { Margin = new Thickness(0, 0, 0, 14) };
            row3.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(2, GridUnitType.Star) });
            row3.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(14) });
            row3.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row3.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(14) });
            row3.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.4, GridUnitType.Star) });

            Grid dirRow = new Grid();
            dirRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            dirRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            OutputDirInput = Theme.MakeInput("", rd);
            OutputDirInput.Tag = "Default downloads/ directory";
            BrowseDirBtn = Theme.MakeStyledButton("Browse", "BtnOutline", rd);
            BrowseDirBtn.Margin = new Thickness(8, 0, 0, 0);
            dirRow.Children.Add(OutputDirInput);
            Grid.SetColumn(BrowseDirBtn, 1);
            dirRow.Children.Add(BrowseDirBtn);
            UIElement fDir = Theme.MakeLabeledField("OUTPUT DIRECTORY", dirRow);
            Grid.SetColumn(fDir, 0);
            row3.Children.Add(fDir);

            SubfolderInput = Theme.MakeInput("", rd);
            SubfolderInput.Tag = "e.g. Season 1";
            UIElement fSub = Theme.MakeLabeledField("SUBFOLDER (OPTIONAL)", SubfolderInput);
            Grid.SetColumn(fSub, 2);
            row3.Children.Add(fSub);

            Grid ckRow = new Grid();
            ckRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            ckRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            CookieFileInput = Theme.MakeInput("", rd);
            CookieFileInput.Tag = "cookies.txt path...";
            BrowseCookieBtn = Theme.MakeStyledButton("File", "BtnOutline", rd);
            BrowseCookieBtn.Margin = new Thickness(8, 0, 0, 0);
            ckRow.Children.Add(CookieFileInput);
            Grid.SetColumn(BrowseCookieBtn, 1);
            ckRow.Children.Add(BrowseCookieBtn);
            UIElement fCk = Theme.MakeLabeledField("COOKIES.TXT (OPTIONAL)", ckRow);
            Grid.SetColumn(fCk, 4);
            row3.Children.Add(fCk);
            cfgBody.Children.Add(row3);

            StackPanel checksRow = new StackPanel { Orientation = Orientation.Horizontal };
            EmbedSubsCheck = new CheckBox { Content = "Embed English soft subtitles", IsChecked = true, Margin = new Thickness(0, 0, 22, 0) };
            ForceRedownloadCheck = new CheckBox { Content = "Force re-download existing files", IsChecked = false };
            checksRow.Children.Add(EmbedSubsCheck);
            checksRow.Children.Add(ForceRedownloadCheck);
            cfgBody.Children.Add(checksRow);

            page.Children.Add(Theme.MakeCard(cfgBody, new Thickness(20)));

            Root = new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        }

        private static Border MakeStatTile(string label, TextBlock valueTb, string hint)
        {
            StackPanel sp = new StackPanel();
            sp.Children.Add(Theme.MakeSectionLabel(label));
            sp.Children.Add(valueTb);
            sp.Children.Add(new TextBlock { Text = hint, FontFamily = Theme.FontBody, FontSize = 11.5, Foreground = Theme.Faint, Margin = new Thickness(0, 4, 0, 0) });
            return Theme.MakeCard(sp, new Thickness(16, 13, 16, 13));
        }

        public static Grid MakeColumns(int count, double gap)
        {
            Grid g = new Grid();
            for (int i = 0; i < count; i++)
            {
                if (i > 0)
                {
                    g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(gap) });
                }
                g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            }
            return g;
        }

        public static void Place(Grid g, UIElement el, int logicalCol)
        {
            Grid.SetColumn(el, logicalCol * 2);
            g.Children.Add(el);
        }
    }

    internal sealed class UniformGrid4
    {
        public readonly Grid Panel = new Grid();
        public Thickness Margin { set { Panel.Margin = value; } }
        private int _col;

        public UniformGrid4(double gap)
        {
            for (int i = 0; i < 4; i++)
            {
                if (i > 0)
                {
                    Panel.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(gap) });
                }
                Panel.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            }
        }

        public void Add(UIElement el)
        {
            Grid.SetColumn(el, _col * 2);
            Panel.Children.Add(el);
            _col++;
        }
    }

    public sealed class SeriesStudioView
    {
        public readonly ScrollViewer Root;
        public readonly ComboBox SiteCombo;
        public readonly TextBox TargetInput;
        public readonly Button SearchBtn;
        public readonly Button AnalyzeBtn;
        public readonly Border SearchResultsCard;
        public readonly TextBlock SearchResultsHeading;
        public readonly StackPanel SearchResultsPanel;
        public readonly Button ClearSearchBtn;

        public readonly Border AnalysisCard;
        public readonly TextBlock AnalysisTitle;
        public readonly WrapPanel AnalysisChips;
        public readonly Border OngoingBanner;
        public readonly TextBlock OngoingBannerText;
        public readonly StackPanel ArcsContainer;
        public readonly WrapPanel ArcsPanel;
        public readonly ComboBox ScopeCombo;
        public readonly Grid RangePair;
        public readonly TextBox RangeStartInput;
        public readonly TextBox RangeEndInput;
        public readonly ComboBox AudioCombo;
        public readonly ComboBox FormatCombo;
        public readonly ComboBox ResCombo;
        public readonly TextBox WorkersInput;
        public readonly TextBox OutputDirInput;
        public readonly Button BrowseBtn;
        public readonly CheckBox EmbedSubsCheck;
        public readonly CheckBox ForceRedownloadCheck;
        public readonly Button DownloadSeriesBtn;

        public readonly Border EpisodesCard;
        public readonly TextBlock EpisodeCountText;
        public readonly StackPanel EpisodeListPanel;

        public SeriesStudioView(ResourceDictionary rd)
        {
            StackPanel page = new StackPanel { Margin = new Thickness(28, 22, 28, 28) };

            StackPanel hdr = new StackPanel { Margin = new Thickness(0, 0, 0, 18) };
            hdr.Children.Add(new TextBlock { Text = "Series Studio", FontFamily = Theme.FontDisplay, FontSize = 24, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink });
            hdr.Children.Add(new TextBlock { Text = "Search registered site adapters, inspect episodes & related arcs, and auto-watch ongoing series.", FontFamily = Theme.FontBody, FontSize = 13, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0) });
            page.Children.Add(hdr);

            // Search / Analyze bar card
            Grid searchGrid = new Grid();
            searchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(190) });
            searchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
            searchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            searchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
            searchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            searchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
            searchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            SiteCombo = Theme.MakeCombo(new[] { "Auto-detect site" }, new[] { "" }, 0);
            TargetInput = Theme.MakeInput("", rd);
            TargetInput.Height = 36;
            TargetInput.FontSize = 13;
            TargetInput.Tag = "Search keyword (e.g. bleach) or paste series / episode URL...";
            SearchBtn = Theme.MakeIconTextButton(Theme.IconSearch, "Search", "BtnOutline", rd, Theme.Ink2);
            AnalyzeBtn = Theme.MakeIconTextButton(Theme.IconSpark, "Analyze", "BtnPrimary", rd, Theme.AccentInk);

            Grid.SetColumn(SiteCombo, 0);
            Grid.SetColumn(TargetInput, 2);
            Grid.SetColumn(SearchBtn, 4);
            Grid.SetColumn(AnalyzeBtn, 6);
            searchGrid.Children.Add(SiteCombo);
            searchGrid.Children.Add(TargetInput);
            searchGrid.Children.Add(SearchBtn);
            searchGrid.Children.Add(AnalyzeBtn);

            Border searchCard = Theme.MakeCard(searchGrid, new Thickness(16));
            searchCard.Margin = new Thickness(0, 0, 0, 16);
            page.Children.Add(searchCard);

            // Search results
            StackPanel srBody = new StackPanel();
            Grid srHdr = new Grid { Margin = new Thickness(0, 0, 0, 10) };
            srHdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            srHdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            SearchResultsHeading = new TextBlock { Text = "Search results", FontFamily = Theme.FontDisplay, FontSize = 14, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink };
            ClearSearchBtn = Theme.MakeStyledButton("Close", "BtnGhost", rd);
            srHdr.Children.Add(SearchResultsHeading);
            Grid.SetColumn(ClearSearchBtn, 1);
            srHdr.Children.Add(ClearSearchBtn);
            srBody.Children.Add(srHdr);
            SearchResultsPanel = new StackPanel();
            srBody.Children.Add(SearchResultsPanel);
            SearchResultsCard = Theme.MakeCard(srBody, new Thickness(16));
            SearchResultsCard.Margin = new Thickness(0, 0, 0, 16);
            SearchResultsCard.Visibility = Visibility.Collapsed;
            page.Children.Add(SearchResultsCard);

            // Main Split: Analysis (Left) + Episodes (Right)
            Grid split = new Grid();
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1.25, GridUnitType.Star) });
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16) });
            split.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            // Left: Analysis card
            StackPanel aBody = new StackPanel();
            AnalysisTitle = new TextBlock { Text = "No series analyzed yet", FontFamily = Theme.FontDisplay, FontSize = 20, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink, TextWrapping = TextWrapping.Wrap };
            aBody.Children.Add(AnalysisTitle);
            AnalysisChips = new WrapPanel { Margin = new Thickness(0, 8, 0, 14) };
            AnalysisChips.Children.Add(Theme.MakeChip("Enter a title or URL above", Theme.BgElevated, Theme.Muted, Theme.Rule));
            aBody.Children.Add(AnalysisChips);

            // Ongoing banner
            StackPanel ob = new StackPanel();
            ob.Children.Add(new TextBlock { Text = "ONGOING SERIES DETECTED", FontSize = 10.5, FontWeight = FontWeights.Bold, Foreground = Theme.Accent });
            OngoingBannerText = new TextBlock { Text = "", FontSize = 12.5, Foreground = Theme.Ink2, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 0) };
            ob.Children.Add(OngoingBannerText);
            OngoingBanner = new Border { Background = Theme.AccentSoft, BorderBrush = Theme.Accent, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(6), Padding = new Thickness(12, 10, 12, 10), Margin = new Thickness(0, 0, 0, 14), Child = ob, Visibility = Visibility.Collapsed };
            aBody.Children.Add(OngoingBanner);

            // Related arcs
            ArcsContainer = new StackPanel { Margin = new Thickness(0, 0, 0, 14), Visibility = Visibility.Collapsed };
            ArcsContainer.Children.Add(Theme.MakeSectionLabel("RELATED SEASONS & ARCS"));
            ArcsPanel = new WrapPanel();
            ArcsContainer.Children.Add(ArcsPanel);
            aBody.Children.Add(ArcsContainer);

            // Config grid
            Grid cg1 = QuickDownloadView.MakeColumns(2, 12);
            cg1.Margin = new Thickness(0, 0, 0, 12);
            ScopeCombo = Theme.MakeCombo(new[] { "All detected episodes", "Current season only", "Custom episode range", "Subscribe only (watch future)" }, new[] { "all", "season", "range", "none" }, 0);
            AudioCombo = Theme.MakeCombo(new[] { "SUB (Japanese)", "DUB (English)" }, new[] { "sub", "dub" }, 0);
            QuickDownloadView.Place(cg1, Theme.MakeLabeledField("EPISODE SCOPE", ScopeCombo), 0);
            QuickDownloadView.Place(cg1, Theme.MakeLabeledField("AUDIO TRACK", AudioCombo), 1);
            aBody.Children.Add(cg1);

            RangePair = QuickDownloadView.MakeColumns(2, 12);
            RangePair.Margin = new Thickness(0, 0, 0, 12);
            RangePair.Visibility = Visibility.Collapsed;
            RangeStartInput = Theme.MakeInput("1", rd);
            RangeEndInput = Theme.MakeInput("12", rd);
            QuickDownloadView.Place(RangePair, Theme.MakeLabeledField("FROM EPISODE", RangeStartInput), 0);
            QuickDownloadView.Place(RangePair, Theme.MakeLabeledField("TO EPISODE", RangeEndInput), 1);
            aBody.Children.Add(RangePair);

            Grid cg2 = QuickDownloadView.MakeColumns(3, 12);
            cg2.Margin = new Thickness(0, 0, 0, 12);
            FormatCombo = Theme.MakeCombo(new[] { "MP4", "MP3" }, new[] { "mp4", "mp3" }, 0);
            ResCombo = Theme.MakeCombo(new[] { "Best", "1080p", "720p", "480p" }, new[] { "", "1080", "720", "480" }, 1);
            WorkersInput = Theme.MakeInput("4", rd);
            QuickDownloadView.Place(cg2, Theme.MakeLabeledField("FORMAT", FormatCombo), 0);
            QuickDownloadView.Place(cg2, Theme.MakeLabeledField("MAX QUALITY", ResCombo), 1);
            QuickDownloadView.Place(cg2, Theme.MakeLabeledField("WORKERS", WorkersInput), 2);
            aBody.Children.Add(cg2);

            Grid outRow = new Grid { Margin = new Thickness(0, 0, 0, 12) };
            outRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            outRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            OutputDirInput = Theme.MakeInput("", rd);
            OutputDirInput.Tag = "Use Quick Download default folder";
            BrowseBtn = Theme.MakeStyledButton("Browse", "BtnOutline", rd);
            BrowseBtn.Margin = new Thickness(8, 0, 0, 0);
            outRow.Children.Add(OutputDirInput);
            Grid.SetColumn(BrowseBtn, 1);
            outRow.Children.Add(BrowseBtn);
            UIElement outField = Theme.MakeLabeledField("OUTPUT DIRECTORY (OPTIONAL)", outRow);
            ((FrameworkElement)outField).Margin = new Thickness(0, 0, 0, 12);
            aBody.Children.Add(outField);

            StackPanel chkRow = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 16) };
            EmbedSubsCheck = new CheckBox { Content = "Embed subtitles", IsChecked = true, Margin = new Thickness(0, 0, 18, 0) };
            ForceRedownloadCheck = new CheckBox { Content = "Force re-download", IsChecked = false };
            chkRow.Children.Add(EmbedSubsCheck);
            chkRow.Children.Add(ForceRedownloadCheck);
            aBody.Children.Add(chkRow);

            DownloadSeriesBtn = Theme.MakeIconTextButton(Theme.IconQueue, "Download Series", "BtnPrimary", rd, Theme.AccentInk);
            DownloadSeriesBtn.Height = 40;
            DownloadSeriesBtn.IsEnabled = false;
            aBody.Children.Add(DownloadSeriesBtn);

            AnalysisCard = Theme.MakeCard(aBody, new Thickness(20));
            Grid.SetColumn(AnalysisCard, 0);
            split.Children.Add(AnalysisCard);

            // Right: Episodes inspector
            StackPanel epBody = new StackPanel();
            Grid epHdr = new Grid { Margin = new Thickness(0, 0, 0, 10) };
            epHdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            epHdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            epHdr.Children.Add(new TextBlock { Text = "Episodes", FontFamily = Theme.FontDisplay, FontSize = 15, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink });
            EpisodeCountText = new TextBlock { Text = "0", FontFamily = Theme.FontMono, FontSize = 12, Foreground = Theme.Muted, VerticalAlignment = VerticalAlignment.Center };
            Grid.SetColumn(EpisodeCountText, 1);
            epHdr.Children.Add(EpisodeCountText);
            epBody.Children.Add(epHdr);

            EpisodeListPanel = new StackPanel();
            EpisodeListPanel.Children.Add(new TextBlock { Text = "Analyze a series to inspect episodes.", FontSize = 12.5, Foreground = Theme.Faint, Margin = new Thickness(0, 8, 0, 8) });
            ScrollViewer epScroll = new ScrollViewer { Content = EpisodeListPanel, MaxHeight = 440, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
            epBody.Children.Add(epScroll);

            EpisodesCard = Theme.MakeCard(epBody, new Thickness(18));
            Grid.SetColumn(EpisodesCard, 2);
            split.Children.Add(EpisodesCard);

            page.Children.Add(split);
            Root = new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        }
    }

    public sealed class QueueView
    {
        public readonly ScrollViewer Root;
        public readonly TextBlock LiveSpeedText;
        public readonly TextBlock ActiveWorkersText;
        public readonly TextBlock ActiveCountText;
        public readonly Polyline SpeedLine;
        public readonly Polygon SpeedFill;
        public readonly StackPanel TasksPanel;
        public readonly Button RefreshBtn;

        private readonly List<double> _samples = new List<double>();
        private const int MaxSamples = 48;

        public QueueView(ResourceDictionary rd)
        {
            StackPanel page = new StackPanel { Margin = new Thickness(28, 22, 28, 28) };

            Grid hdr = new Grid { Margin = new Thickness(0, 0, 0, 18) };
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            StackPanel tc = new StackPanel();
            tc.Children.Add(new TextBlock { Text = "Queue & Tasks", FontFamily = Theme.FontDisplay, FontSize = 24, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink });
            tc.Children.Add(new TextBlock { Text = "Live download progress, HLS fragment verification, aggregate throughput, and cooperative cancellation.", FontFamily = Theme.FontBody, FontSize = 13, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0) });
            hdr.Children.Add(tc);
            RefreshBtn = Theme.MakeIconTextButton(Theme.IconRefresh, "Refresh", "BtnOutline", rd, Theme.Ink2);
            RefreshBtn.VerticalAlignment = VerticalAlignment.Center;
            Grid.SetColumn(RefreshBtn, 1);
            hdr.Children.Add(RefreshBtn);
            page.Children.Add(hdr);

            // Live Aggregate Speed Graph Card
            StackPanel graphBody = new StackPanel();
            Grid gTop = new Grid { Margin = new Thickness(0, 0, 0, 12) };
            gTop.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            gTop.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            gTop.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(24) });
            gTop.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            gTop.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(24) });
            gTop.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            StackPanel spdBox = new StackPanel();
            spdBox.Children.Add(Theme.MakeSectionLabel("AGGREGATE THROUGHPUT"));
            LiveSpeedText = new TextBlock { Text = "0 B/s", FontFamily = Theme.FontDisplay, FontSize = 24, FontWeight = FontWeights.SemiBold, Foreground = Theme.Accent };
            spdBox.Children.Add(LiveSpeedText);
            gTop.Children.Add(spdBox);

            StackPanel wBox = new StackPanel();
            wBox.Children.Add(Theme.MakeSectionLabel("WORKERS"));
            ActiveWorkersText = new TextBlock { Text = "0", FontFamily = Theme.FontDisplay, FontSize = 22, FontWeight = FontWeights.SemiBold, Foreground = Theme.Cool };
            wBox.Children.Add(ActiveWorkersText);
            Grid.SetColumn(wBox, 1);
            gTop.Children.Add(wBox);

            StackPanel cBox = new StackPanel();
            cBox.Children.Add(Theme.MakeSectionLabel("RUNNING"));
            ActiveCountText = new TextBlock { Text = "0", FontFamily = Theme.FontDisplay, FontSize = 22, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink };
            cBox.Children.Add(ActiveCountText);
            Grid.SetColumn(cBox, 3);
            gTop.Children.Add(cBox);

            graphBody.Children.Add(gTop);

            Grid chartGrid = new Grid { Height = 92, ClipToBounds = true };
            // Subtle horizontal guide lines
            for (int i = 1; i <= 3; i++)
            {
                Border line = new Border { Height = 1, Background = Theme.Rule, Opacity = 0.55, VerticalAlignment = VerticalAlignment.Top, Margin = new Thickness(0, i * 23, 0, 0) };
                chartGrid.Children.Add(line);
            }
            LinearGradientBrush fillGrad = new LinearGradientBrush();
            fillGrad.StartPoint = new Point(0, 0);
            fillGrad.EndPoint = new Point(0, 1);
            fillGrad.GradientStops.Add(new GradientStop(Color.FromArgb(80, 240, 180, 74), 0.0));
            fillGrad.GradientStops.Add(new GradientStop(Color.FromArgb(0, 240, 180, 74), 1.0));
            SpeedFill = new Polygon { Fill = fillGrad };
            SpeedLine = new Polyline { Stroke = Theme.Accent, StrokeThickness = 2, StrokeLineJoin = PenLineJoin.Round };
            chartGrid.Children.Add(SpeedFill);
            chartGrid.Children.Add(SpeedLine);
            graphBody.Children.Add(chartGrid);

            Border graphCard = Theme.MakeCard(graphBody, new Thickness(20));
            graphCard.Margin = new Thickness(0, 0, 0, 16);
            page.Children.Add(graphCard);

            // Task list
            TasksPanel = new StackPanel();
            TasksPanel.Children.Add(Theme.MakeCard(new TextBlock { Text = "No download tasks yet. Start a download from Quick Download or Series Studio.", Foreground = Theme.Muted, FontSize = 13 }, new Thickness(20)));
            page.Children.Add(TasksPanel);

            Root = new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        }

        public void PushSpeedSample(double bps)
        {
            _samples.Add(Math.Max(0, bps));
            if (_samples.Count > MaxSamples)
            {
                _samples.RemoveAt(0);
            }
            RenderSparkline();
        }

        private void RenderSparkline()
        {
            double width = 920.0;
            if (SpeedLine.Parent is FrameworkElement)
            {
                double aw = ((FrameworkElement)SpeedLine.Parent).ActualWidth;
                if (aw > 100)
                {
                    width = aw;
                }
            }
            double height = 88.0;
            double max = 1024.0;
            for (int i = 0; i < _samples.Count; i++)
            {
                if (_samples[i] > max)
                {
                    max = _samples[i];
                }
            }
            max *= 1.15;

            PointCollection linePts = new PointCollection();
            PointCollection fillPts = new PointCollection();
            int count = _samples.Count;
            if (count == 0)
            {
                return;
            }
            double step = count > 1 ? width / (MaxSamples - 1) : width;
            double startX = width - step * (count - 1);
            fillPts.Add(new Point(startX, height));
            for (int i = 0; i < count; i++)
            {
                double x = startX + i * step;
                double y = height - Math.Min(1.0, _samples[i] / max) * (height - 6);
                linePts.Add(new Point(x, y));
                fillPts.Add(new Point(x, y));
            }
            fillPts.Add(new Point(width, height));
            SpeedLine.Points = linePts;
            SpeedFill.Points = fillPts;
        }
    }

    public sealed class LibraryView
    {
        public readonly ScrollViewer Root;
        public readonly TextBox SearchInput;
        public readonly ComboBox FilterCombo;
        public readonly Button RefreshBtn;
        public readonly Button OpenFolderBtn;
        public readonly Button CleanupBtn;
        public readonly TextBlock SummaryText;
        public readonly StackPanel FilesPanel;

        public LibraryView(ResourceDictionary rd)
        {
            StackPanel page = new StackPanel { Margin = new Thickness(28, 22, 28, 28) };

            Grid hdr = new Grid { Margin = new Thickness(0, 0, 0, 18) };
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            StackPanel tc = new StackPanel { Margin = new Thickness(0, 0, 16, 0) };
            tc.Children.Add(new TextBlock { Text = "Library", FontFamily = Theme.FontDisplay, FontSize = 24, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink });
            SummaryText = new TextBlock { Text = "Loading downloaded media...", FontFamily = Theme.FontBody, FontSize = 13, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0), TextTrimming = TextTrimming.CharacterEllipsis };
            tc.Children.Add(SummaryText);
            hdr.Children.Add(tc);

            StackPanel actions = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            OpenFolderBtn = Theme.MakeIconTextButton(Theme.IconFolder, "Open Folder", "BtnOutline", rd, Theme.Ink2);
            OpenFolderBtn.Margin = new Thickness(0, 0, 8, 0);
            CleanupBtn = Theme.MakeIconTextButton(Theme.IconCleanup, "Cleanup Fragments", "BtnOutline", rd, Theme.Accent);
            CleanupBtn.Margin = new Thickness(0, 0, 8, 0);
            RefreshBtn = Theme.MakeIconTextButton(Theme.IconRefresh, "Refresh", "BtnOutline", rd, Theme.Ink2);
            actions.Children.Add(OpenFolderBtn);
            actions.Children.Add(CleanupBtn);
            actions.Children.Add(RefreshBtn);
            Grid.SetColumn(actions, 1);
            hdr.Children.Add(actions);
            page.Children.Add(hdr);

            Grid bar = new Grid { Margin = new Thickness(0, 0, 0, 14) };
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(12) });
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(160) });
            SearchInput = Theme.MakeInput("", rd);
            SearchInput.Tag = "Search downloaded filenames and press Enter...";
            FilterCombo = Theme.MakeCombo(new[] { "All Media", "Videos Only", "Audio Only" }, new[] { "all", "video", "audio" }, 0);
            bar.Children.Add(SearchInput);
            Grid.SetColumn(FilterCombo, 2);
            bar.Children.Add(FilterCombo);
            page.Children.Add(bar);

            FilesPanel = new StackPanel();
            page.Children.Add(Theme.MakeCard(FilesPanel, new Thickness(12, 8, 12, 8)));

            Root = new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        }
    }

    public sealed class SubscriptionsView
    {
        public readonly ScrollViewer Root;
        public readonly Button CheckNowBtn;
        public readonly Button RefreshBtn;
        public readonly TextBlock SummaryText;
        public readonly StackPanel SubsPanel;

        public SubscriptionsView(ResourceDictionary rd)
        {
            StackPanel page = new StackPanel { Margin = new Thickness(28, 22, 28, 28) };

            Grid hdr = new Grid { Margin = new Thickness(0, 0, 0, 18) };
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            StackPanel tc = new StackPanel();
            tc.Children.Add(new TextBlock { Text = "Auto-Watch Subscriptions", FontFamily = Theme.FontDisplay, FontSize = 24, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink });
            SummaryText = new TextBlock { Text = "Ongoing series monitored automatically for newly released episodes.", FontFamily = Theme.FontBody, FontSize = 13, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0) };
            tc.Children.Add(SummaryText);
            hdr.Children.Add(tc);

            StackPanel acts = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            CheckNowBtn = Theme.MakeIconTextButton(Theme.IconRefresh, "Check for New Episodes", "BtnPrimary", rd, Theme.AccentInk);
            CheckNowBtn.Margin = new Thickness(0, 0, 8, 0);
            RefreshBtn = Theme.MakeStyledButton("Reload", "BtnOutline", rd);
            acts.Children.Add(CheckNowBtn);
            acts.Children.Add(RefreshBtn);
            Grid.SetColumn(acts, 1);
            hdr.Children.Add(acts);
            page.Children.Add(hdr);

            SubsPanel = new StackPanel();
            page.Children.Add(Theme.MakeCard(SubsPanel, new Thickness(14, 10, 14, 10)));

            Root = new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        }
    }

    public sealed class DiagnosticsView
    {
        public readonly ScrollViewer Root;
        public readonly TextBox DateInput;
        public readonly Button LoadScheduleBtn;
        public readonly Button TodayBtn;
        public readonly Button RefreshHealthBtn;
        public readonly Button RecheckVenvBtn;
        public readonly Button RestartEngineBtn;
        public readonly StackPanel RuntimePanel;
        public readonly WrapPanel HealthCardsPanel;
        public readonly StackPanel SchedulePanel;

        public DiagnosticsView(ResourceDictionary rd)
        {
            StackPanel page = new StackPanel { Margin = new Thickness(28, 22, 28, 28) };

            Grid hdr = new Grid { Margin = new Thickness(0, 0, 0, 18) };
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            StackPanel tc = new StackPanel();
            tc.Children.Add(new TextBlock { Text = "Schedule, Health & Runtime", FontFamily = Theme.FontDisplay, FontSize = 24, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink });
            tc.Children.Add(new TextBlock { Text = "Rust native core diagnostics, auto-enabled Python virtual environment status, site health, and airing schedule.", FontFamily = Theme.FontBody, FontSize = 13, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0) });
            hdr.Children.Add(tc);

            StackPanel acts = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            RecheckVenvBtn = Theme.MakeIconTextButton(Theme.IconShield, "Re-check Venv", "BtnOutline", rd, Theme.Ink2);
            RecheckVenvBtn.Margin = new Thickness(0, 0, 8, 0);
            RestartEngineBtn = Theme.MakeIconTextButton(Theme.IconRefresh, "Restart Engine", "BtnOutline", rd, Theme.Accent);
            RefreshHealthBtn = Theme.MakeIconTextButton(Theme.IconActivity, "Probe Sites", "BtnPrimary", rd, Theme.AccentInk);
            RefreshHealthBtn.Margin = new Thickness(8, 0, 0, 0);
            acts.Children.Add(RecheckVenvBtn);
            acts.Children.Add(RestartEngineBtn);
            acts.Children.Add(RefreshHealthBtn);
            Grid.SetColumn(acts, 1);
            hdr.Children.Add(acts);
            page.Children.Add(hdr);

            // Runtime & Venv Diagnostics card
            RuntimePanel = new StackPanel();
            Border rtCard = Theme.MakeCard(RuntimePanel, new Thickness(20));
            rtCard.Margin = new Thickness(0, 0, 0, 16);
            page.Children.Add(rtCard);

            // Site health cards
            StackPanel hp = new StackPanel();
            hp.Children.Add(Theme.MakeSectionLabel("REGISTERED SITE ADAPTER HEALTH"));
            HealthCardsPanel = new WrapPanel();
            hp.Children.Add(HealthCardsPanel);
            Border hCard = Theme.MakeCard(hp, new Thickness(20));
            hCard.Margin = new Thickness(0, 0, 0, 16);
            page.Children.Add(hCard);

            // Airing Schedule
            StackPanel sp = new StackPanel();
            Grid shdr = new Grid { Margin = new Thickness(0, 0, 0, 12) };
            shdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            shdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            TextBlock schedLbl = Theme.MakeSectionLabel("AIRING SCHEDULE (YYYY-MM-DD)");
            schedLbl.VerticalAlignment = VerticalAlignment.Center;
            schedLbl.Margin = new Thickness(0);
            shdr.Children.Add(schedLbl);
            StackPanel sctl = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            DateInput = Theme.MakeInput(DateTime.Now.ToString("yyyy-MM-dd"), rd);
            DateInput.Width = 130;
            TodayBtn = Theme.MakeStyledButton("Today", "BtnGhost", rd);
            TodayBtn.Margin = new Thickness(6, 0, 6, 0);
            LoadScheduleBtn = Theme.MakeStyledButton("Load Schedule", "BtnOutline", rd);
            sctl.Children.Add(DateInput);
            sctl.Children.Add(TodayBtn);
            sctl.Children.Add(LoadScheduleBtn);
            Grid.SetColumn(sctl, 1);
            shdr.Children.Add(sctl);
            sp.Children.Add(shdr);
            SchedulePanel = new StackPanel();
            sp.Children.Add(SchedulePanel);
            page.Children.Add(Theme.MakeCard(sp, new Thickness(20)));

            Root = new ScrollViewer { Content = page, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        }
    }

    public sealed class ConsoleView
    {
        public readonly Grid Root;
        public readonly TextBox FilterInput;
        public readonly CheckBox AutoScrollCheck;
        public readonly Button CopyBtn;
        public readonly Button RefreshBtn;
        public readonly Button ClearBtn;
        public readonly TextBox LogBox;

        public ConsoleView(ResourceDictionary rd)
        {
            Root = new Grid { Margin = new Thickness(28, 22, 28, 24) };
            Root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            Root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(12) });
            Root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });

            Grid hdr = new Grid();
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            hdr.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            StackPanel tc = new StackPanel { Margin = new Thickness(0, 0, 16, 0) };
            tc.Children.Add(new TextBlock { Text = "Execution Console", FontFamily = Theme.FontDisplay, FontSize = 24, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink });
            tc.Children.Add(new TextBlock { Text = "Unified live stream from Rust core & Python engine.", FontFamily = Theme.FontBody, FontSize = 13, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0), TextTrimming = TextTrimming.CharacterEllipsis });
            hdr.Children.Add(tc);

            StackPanel acts = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            FilterInput = Theme.MakeInput("", rd);
            FilterInput.Width = 190;
            FilterInput.Tag = "Filter logs...";
            FilterInput.Margin = new Thickness(0, 0, 12, 0);
            AutoScrollCheck = new CheckBox { Content = "Auto-scroll", IsChecked = true, Margin = new Thickness(0, 0, 12, 0) };
            CopyBtn = Theme.MakeIconTextButton(Theme.IconCopy, "Copy", "BtnOutline", rd, Theme.Ink2);
            CopyBtn.Margin = new Thickness(0, 0, 6, 0);
            RefreshBtn = Theme.MakeIconTextButton(Theme.IconRefresh, "Refresh", "BtnOutline", rd, Theme.Ink2);
            RefreshBtn.Margin = new Thickness(0, 0, 6, 0);
            ClearBtn = Theme.MakeStyledButton("Clear", "BtnGhost", rd);
            acts.Children.Add(FilterInput);
            acts.Children.Add(AutoScrollCheck);
            acts.Children.Add(CopyBtn);
            acts.Children.Add(RefreshBtn);
            acts.Children.Add(ClearBtn);
            Grid.SetColumn(acts, 1);
            hdr.Children.Add(acts);
            Root.Children.Add(hdr);

            LogBox = new TextBox();
            LogBox.IsReadOnly = true;
            LogBox.TextWrapping = TextWrapping.NoWrap;
            LogBox.AcceptsReturn = true;
            LogBox.Background = Theme.BgRail;
            LogBox.Foreground = Theme.Ink2;
            LogBox.BorderBrush = Theme.Rule;
            LogBox.BorderThickness = new Thickness(1);
            LogBox.FontFamily = Theme.FontMono;
            LogBox.FontSize = 12;
            LogBox.Padding = new Thickness(14, 12, 14, 12);
            LogBox.VerticalScrollBarVisibility = ScrollBarVisibility.Auto;
            LogBox.HorizontalScrollBarVisibility = ScrollBarVisibility.Auto;
            Grid.SetRow(LogBox, 2);
            Root.Children.Add(LogBox);
        }
    }
}
