using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Shell;
using System.Windows.Threading;

namespace UniversalVideoDownloader.NativeStudio
{
    public sealed class MainWindow : Window
    {
        private readonly ResourceDictionary _rd;
        private readonly BackendSupervisor _supervisor;
        private ApiClient _api;
        private readonly CancellationTokenSource _lifetimeCts = new CancellationTokenSource();
        private readonly DispatcherTimer _pollTimer;
        private readonly DispatcherTimer _toastTimer;
        private readonly List<string> _consoleBuffer = new List<string>();
        private readonly object _consoleLock = new object();
        private bool _consoleClearedManually;
        private int _pollTick;
        private bool _isPolling;
        private int _activeTab;
        private SeriesAnalysisResult _currentAnalysis;
        private Dictionary<string, object> _pendingOngoingPayload;
        private string _pendingDeleteRelPath;
        private string _lastConsoleRendered = string.Empty;

        // Shell elements
        private readonly List<Button> _navButtons = new List<Button>();
        private readonly List<Border> _navBars = new List<Border>();
        private readonly List<UIElement> _pages = new List<UIElement>();
        private readonly Grid _pageHost;
        private readonly TextBlock _queueBadgeText;
        private readonly Border _queueBadge;
        private readonly TextBlock _subsBadgeText;
        private readonly Border _subsBadge;

        // Titlebar status
        private readonly Ellipse _venvDot;
        private readonly TextBlock _venvPillText;
        private readonly Border _venvPill;
        private readonly TextBlock _portBadgeText;

        // Footer status bar
        private readonly Ellipse _footerDot;
        private readonly TextBlock _footerStatus;
        private readonly TextBlock _footerSpeed;
        private readonly TextBlock _footerDisk;
        private readonly TextBlock _footerTasks;

        // Views
        private readonly QuickDownloadView _quickView;
        private readonly SeriesStudioView _seriesView;
        private readonly QueueView _queueView;
        private readonly LibraryView _libraryView;
        private readonly SubscriptionsView _subsView;
        private readonly DiagnosticsView _diagView;
        private readonly ConsoleView _consoleView;

        // Overlays
        private readonly Border _startupOverlay;
        private readonly TextBlock _startupTitle;
        private readonly TextBlock _startupMessage;
        private readonly Border _startupActions;
        private readonly Button _bootstrapBtn;
        private readonly Button _retryBootBtn;

        private readonly Border _modalOverlay;
        private readonly TextBlock _modalTitle;
        private readonly TextBlock _modalBody;
        private readonly StackPanel _modalButtons;

        private readonly Border _toastBorder;
        private readonly TextBlock _toastText;

        public MainWindow()
        {
            _rd = Theme.BuildResourceDictionary();
            Resources.MergedDictionaries.Add(_rd);

            Title = "Universal Video Downloader · Native Studio";
            Width = 1320;
            Height = 840;
            MinWidth = 1040;
            MinHeight = 680;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            WindowStyle = WindowStyle.None;
            ResizeMode = ResizeMode.CanResize;
            Background = Theme.BgCanvas;
            Foreground = Theme.Ink;
            FontFamily = Theme.FontBody;
            UseLayoutRounding = true;
            SnapsToDevicePixels = true;

            WindowChrome chrome = new WindowChrome();
            chrome.CaptionHeight = 36;
            chrome.ResizeBorderThickness = new Thickness(6);
            chrome.GlassFrameThickness = new Thickness(1);
            chrome.CornerRadius = new CornerRadius(0);
            WindowChrome.SetWindowChrome(this, chrome);

            _supervisor = new BackendSupervisor();
            _supervisor.OnLogLine += HandleSupervisorLog;
            _supervisor.OnStatusChanged += HandleSupervisorStatus;

            // Root container with crisp outer border
            Grid outer = new Grid();
            Border shellBorder = new Border { BorderBrush = Theme.Rule, BorderThickness = new Thickness(1), Background = Theme.BgCanvas };
            Grid shell = new Grid();
            shell.RowDefinitions.Add(new RowDefinition { Height = new GridLength(36) });   // Titlebar
            shell.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) }); // Body
            shell.RowDefinitions.Add(new RowDefinition { Height = new GridLength(28) });   // Status bar

            // ---------------- TITLEBAR ----------------
            Grid titleBar = new Grid { Background = Theme.BgRail };
            titleBar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            titleBar.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            titleBar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            titleBar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            StackPanel brand = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(14, 0, 0, 0) };
            brand.Children.Add(Theme.MakeIcon(Theme.IconLogo, 16, Theme.Accent, 1.9));
            brand.Children.Add(new TextBlock { Text = "Universal Video Downloader", FontFamily = Theme.FontDisplay, FontSize = 12.5, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink, Margin = new Thickness(9, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center });
            brand.Children.Add(Theme.MakeChip("NATIVE STUDIO", Theme.AccentSoft, Theme.Accent, Theme.Accent));
            titleBar.Children.Add(brand);

            // Center spacer (draggable region via WindowChrome)
            Border dragGap = new Border { Background = Brushes.Transparent };
            Grid.SetColumn(dragGap, 1);
            titleBar.Children.Add(dragGap);

            // Right status pills
            StackPanel statusPills = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 0) };
            _venvDot = new Ellipse { Width = 7, Height = 7, Fill = Theme.Accent, Margin = new Thickness(0, 0, 6, 0), VerticalAlignment = VerticalAlignment.Center };
            _venvPillText = new TextBlock { Text = "Initializing...", FontFamily = Theme.FontMono, FontSize = 10.5, Foreground = Theme.Ink2, VerticalAlignment = VerticalAlignment.Center };
            StackPanel venvRow = new StackPanel { Orientation = Orientation.Horizontal };
            venvRow.Children.Add(_venvDot);
            venvRow.Children.Add(_venvPillText);
            _venvPill = new Border { Background = Theme.BgCard, BorderBrush = Theme.Rule, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(4), Padding = new Thickness(8, 3, 8, 3), Margin = new Thickness(0, 0, 6, 0), Child = venvRow };
            WindowChrome.SetIsHitTestVisibleInChrome(_venvPill, true);
            _venvPill.Cursor = Cursors.Hand;
            _venvPill.MouseLeftButtonUp += delegate { SwitchTab(5); };

            _portBadgeText = new TextBlock { Text = ":--", FontFamily = Theme.FontMono, FontSize = 10.5, Foreground = Theme.Muted };
            Border portPill = new Border { Background = Theme.BgCard, BorderBrush = Theme.Rule, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(4), Padding = new Thickness(7, 3, 7, 3), Child = _portBadgeText };
            statusPills.Children.Add(_venvPill);
            statusPills.Children.Add(portPill);
            Grid.SetColumn(statusPills, 2);
            titleBar.Children.Add(statusPills);

            // Window control buttons
            StackPanel winBtns = new StackPanel { Orientation = Orientation.Horizontal };
            Button minBtn = new Button { Style = (Style)_rd["BtnTitle"], Content = Theme.MakeIcon(Theme.IconMinimize, 11, Theme.Ink2, 1.6) };
            Button maxBtn = new Button { Style = (Style)_rd["BtnTitle"], Content = Theme.MakeIcon(Theme.IconMaximize, 10, Theme.Ink2, 1.6) };
            Button closeBtn = new Button { Style = (Style)_rd["BtnTitleClose"], Content = Theme.MakeIcon(Theme.IconClose, 11, Theme.Ink2, 1.6) };
            WindowChrome.SetIsHitTestVisibleInChrome(minBtn, true);
            WindowChrome.SetIsHitTestVisibleInChrome(maxBtn, true);
            WindowChrome.SetIsHitTestVisibleInChrome(closeBtn, true);
            minBtn.Click += delegate { WindowState = WindowState.Minimized; };
            maxBtn.Click += delegate { WindowState = (WindowState == WindowState.Maximized) ? WindowState.Normal : WindowState.Maximized; };
            closeBtn.Click += delegate { Close(); };
            winBtns.Children.Add(minBtn);
            winBtns.Children.Add(maxBtn);
            winBtns.Children.Add(closeBtn);
            Grid.SetColumn(winBtns, 3);
            titleBar.Children.Add(winBtns);

            Border titleRule = new Border { BorderBrush = Theme.Rule, BorderThickness = new Thickness(0, 0, 0, 1), Child = titleBar };
            shell.Children.Add(titleRule);

            // ---------------- BODY (RAIL + PAGES) ----------------
            Grid body = new Grid();
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(216) });
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            // Sidebar rail
            Grid rail = new Grid { Background = Theme.BgRail };
            rail.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            rail.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            Border unusedBadge;
            TextBlock unusedBadgeText;
            StackPanel navStack = new StackPanel { Margin = new Thickness(10, 14, 10, 14) };
            navStack.Children.Add(MakeRailGroupLabel("WORKSPACE"));
            navStack.Children.Add(CreateNavButton(0, Theme.IconBolt, "Quick Download", null, out unusedBadge, out unusedBadgeText, false));
            navStack.Children.Add(CreateNavButton(1, Theme.IconSeries, "Series Studio", null, out unusedBadge, out unusedBadgeText, false));
            navStack.Children.Add(CreateNavButton(2, Theme.IconQueue, "Queue & Tasks", "0", out _queueBadge, out _queueBadgeText, true));
            navStack.Children.Add(CreateNavButton(3, Theme.IconLibrary, "Library", null, out unusedBadge, out unusedBadgeText, false));

            TextBlock autoLbl = MakeRailGroupLabel("AUTOMATION");
            autoLbl.Margin = new Thickness(10, 16, 0, 6);
            navStack.Children.Add(autoLbl);
            navStack.Children.Add(CreateNavButton(4, Theme.IconBell, "Subscriptions", "0", out _subsBadge, out _subsBadgeText, true));
            navStack.Children.Add(CreateNavButton(5, Theme.IconActivity, "Schedule & Health", null, out unusedBadge, out unusedBadgeText, false));
            navStack.Children.Add(CreateNavButton(6, Theme.IconTerminal, "Console", null, out unusedBadge, out unusedBadgeText, false));

            rail.Children.Add(navStack);

            // Rail footer badge
            StackPanel railFoot = new StackPanel { Margin = new Thickness(14, 8, 14, 14) };
            railFoot.Children.Add(new Border { Height = 1, Background = Theme.Rule, Margin = new Thickness(0, 0, 0, 10) });
            railFoot.Children.Add(new TextBlock { Text = "Rust v" + _supervisor.RustVersion + "  ·  C# WPF", FontFamily = Theme.FontMono, FontSize = 10.5, Foreground = Theme.Muted });
            railFoot.Children.Add(new TextBlock { Text = "Native DirectX · Zero Browser", FontFamily = Theme.FontBody, FontSize = 10.5, Foreground = Theme.Faint, Margin = new Thickness(0, 2, 0, 0) });
            Grid.SetRow(railFoot, 1);
            rail.Children.Add(railFoot);

            Border railWrap = new Border { BorderBrush = Theme.Rule, BorderThickness = new Thickness(0, 0, 1, 0), Child = rail };
            body.Children.Add(railWrap);

            // Pages
            _quickView = new QuickDownloadView(_rd);
            _seriesView = new SeriesStudioView(_rd);
            _queueView = new QueueView(_rd);
            _libraryView = new LibraryView(_rd);
            _subsView = new SubscriptionsView(_rd);
            _diagView = new DiagnosticsView(_rd);
            _consoleView = new ConsoleView(_rd);

            _pages.Add(_quickView.Root);
            _pages.Add(_seriesView.Root);
            _pages.Add(_queueView.Root);
            _pages.Add(_libraryView.Root);
            _pages.Add(_subsView.Root);
            _pages.Add(_diagView.Root);
            _pages.Add(_consoleView.Root);

            _pageHost = new Grid { Background = Theme.BgCanvas };
            foreach (UIElement p in _pages)
            {
                p.Visibility = Visibility.Collapsed;
                _pageHost.Children.Add(p);
            }
            Grid.SetColumn(_pageHost, 1);
            body.Children.Add(_pageHost);
            Grid.SetRow(body, 1);
            shell.Children.Add(body);

            // ---------------- STATUS BAR ----------------
            Grid footer = new Grid { Background = Theme.BgRail };
            footer.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            footer.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            StackPanel fLeft = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(14, 0, 12, 0) };
            _footerDot = new Ellipse { Width = 6, Height = 6, Fill = Theme.Accent, Margin = new Thickness(0, 0, 7, 0), VerticalAlignment = VerticalAlignment.Center };
            _footerStatus = new TextBlock { Text = "Starting native studio...", FontFamily = Theme.FontMono, FontSize = 10.5, Foreground = Theme.Muted, TextTrimming = TextTrimming.CharacterEllipsis };
            fLeft.Children.Add(_footerDot);
            fLeft.Children.Add(_footerStatus);
            footer.Children.Add(fLeft);

            StackPanel fRight = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 14, 0) };
            _footerSpeed = MakeFooterMetric("0 B/s", Theme.Accent);
            _footerDisk = MakeFooterMetric("Disk --", Theme.Muted);
            _footerTasks = MakeFooterMetric("Tasks 0", Theme.Muted);
            fRight.Children.Add(_footerSpeed);
            fRight.Children.Add(MakeFooterSep());
            fRight.Children.Add(_footerDisk);
            fRight.Children.Add(MakeFooterSep());
            fRight.Children.Add(_footerTasks);
            fRight.Children.Add(MakeFooterSep());
            fRight.Children.Add(new TextBlock { Text = "Ctrl+1..7 Tabs  ·  Ctrl+Enter Run", FontFamily = Theme.FontMono, FontSize = 10, Foreground = Theme.Faint, VerticalAlignment = VerticalAlignment.Center });
            Grid.SetColumn(fRight, 1);
            footer.Children.Add(fRight);

            Border footerWrap = new Border { BorderBrush = Theme.Rule, BorderThickness = new Thickness(0, 1, 0, 0), Child = footer };
            Grid.SetRow(footerWrap, 2);
            shell.Children.Add(footerWrap);

            shellBorder.Child = shell;
            outer.Children.Add(shellBorder);

            // ---------------- STARTUP OVERLAY ----------------
            StackPanel stStack = new StackPanel { Width = 440 };
            StackPanel stBrand = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 0, 0, 14) };
            stBrand.Children.Add(Theme.MakeIcon(Theme.IconLogo, 22, Theme.Accent, 2.0));
            stBrand.Children.Add(new TextBlock { Text = "Universal Video Downloader", FontFamily = Theme.FontDisplay, FontSize = 18, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink, Margin = new Thickness(10, 0, 0, 0), VerticalAlignment = VerticalAlignment.Center });
            stStack.Children.Add(stBrand);

            _startupTitle = new TextBlock { Text = "Booting Native Studio", FontFamily = Theme.FontDisplay, FontSize = 14, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink2, Margin = new Thickness(0, 0, 0, 6) };
            _startupMessage = new TextBlock { Text = "Initializing Rust core and detecting Python virtual environment...", FontFamily = Theme.FontMono, FontSize = 11.5, Foreground = Theme.Muted, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 16) };
            stStack.Children.Add(_startupTitle);
            stStack.Children.Add(_startupMessage);

            ProgressBar stBar = new ProgressBar { IsIndeterminate = true, Style = (Style)_rd["DarkProgress"], Height = 4 };
            stStack.Children.Add(stBar);

            StackPanel stBtnRow = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 18, 0, 0) };
            _bootstrapBtn = Theme.MakeStyledButton("Create & Bootstrap .venv", "BtnPrimary", _rd);
            _bootstrapBtn.Margin = new Thickness(0, 0, 8, 0);
            _retryBootBtn = Theme.MakeStyledButton("Retry", "BtnOutline", _rd);
            stBtnRow.Children.Add(_bootstrapBtn);
            stBtnRow.Children.Add(_retryBootBtn);
            _startupActions = new Border { Child = stBtnRow, Visibility = Visibility.Collapsed };
            stStack.Children.Add(_startupActions);

            Border stCard = Theme.MakeCard(stStack, new Thickness(28));
            stCard.HorizontalAlignment = HorizontalAlignment.Center;
            stCard.VerticalAlignment = VerticalAlignment.Center;
            stCard.BorderBrush = Theme.RuleStrong;
            _startupOverlay = new Border { Background = Theme.BgScrim, Child = stCard };
            outer.Children.Add(_startupOverlay);

            // ---------------- MODAL OVERLAY ----------------
            StackPanel mStack = new StackPanel { Width = 470 };
            _modalTitle = new TextBlock { Text = "", FontFamily = Theme.FontDisplay, FontSize = 17, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink, Margin = new Thickness(0, 0, 0, 8) };
            _modalBody = new TextBlock { Text = "", FontFamily = Theme.FontBody, FontSize = 13, Foreground = Theme.Ink2, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 20) };
            _modalButtons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            mStack.Children.Add(_modalTitle);
            mStack.Children.Add(_modalBody);
            mStack.Children.Add(_modalButtons);
            Border mCard = Theme.MakeCard(mStack, new Thickness(24));
            mCard.BorderBrush = Theme.RuleStrong;
            mCard.HorizontalAlignment = HorizontalAlignment.Center;
            mCard.VerticalAlignment = VerticalAlignment.Center;
            _modalOverlay = new Border { Background = Theme.BgScrim, Child = mCard, Visibility = Visibility.Collapsed };
            outer.Children.Add(_modalOverlay);

            // ---------------- TOAST ----------------
            _toastText = new TextBlock { Text = "", FontFamily = Theme.FontBody, FontSize = 12.5, FontWeight = FontWeights.Medium, Foreground = Theme.Ink, TextWrapping = TextWrapping.Wrap, MaxWidth = 420 };
            _toastBorder = new Border { Background = Theme.BgElevated, BorderBrush = Theme.Accent, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(6), Padding = new Thickness(14, 9, 14, 9), HorizontalAlignment = HorizontalAlignment.Right, VerticalAlignment = VerticalAlignment.Bottom, Margin = new Thickness(0, 0, 24, 42), Child = _toastText, Visibility = Visibility.Collapsed };
            outer.Children.Add(_toastBorder);

            Content = outer;

            _toastTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(4.2) };
            _toastTimer.Tick += delegate { _toastTimer.Stop(); _toastBorder.Visibility = Visibility.Collapsed; };

            _pollTimer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(2.0) };
            _pollTimer.Tick += async delegate { await PollTickAsync(); };

            WireEvents();
            SwitchTab(0);
            Loaded += async delegate { await BootBackendAsync(); };
            PreviewKeyDown += HandleKeyDown;
        }

        private TextBlock MakeRailGroupLabel(string text)
        {
            return new TextBlock { Text = text, FontFamily = Theme.FontBody, FontSize = 10, FontWeight = FontWeights.SemiBold, Foreground = Theme.Faint, Margin = new Thickness(10, 4, 0, 6) };
        }

        private TextBlock MakeFooterMetric(string text, Brush fg)
        {
            return new TextBlock { Text = text, FontFamily = Theme.FontMono, FontSize = 10.5, Foreground = fg, VerticalAlignment = VerticalAlignment.Center };
        }

        private TextBlock MakeFooterSep()
        {
            return new TextBlock { Text = "  ·  ", FontFamily = Theme.FontMono, FontSize = 10.5, Foreground = Theme.Faint, VerticalAlignment = VerticalAlignment.Center };
        }

        private Button CreateNavButton(int index, string iconPath, string label, string badgeText, out Border badgeRef, out TextBlock badgeTextRef, bool assignBadge)
        {
            Grid g = new Grid { Height = 34 };
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(3) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(28) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            Border bar = new Border { Background = Theme.Accent, CornerRadius = new CornerRadius(2), Margin = new Thickness(0, 6, 0, 6), Visibility = Visibility.Collapsed };
            g.Children.Add(bar);

            System.Windows.Shapes.Path icon = Theme.MakeIcon(iconPath, 15, Theme.Muted, 1.75);
            icon.HorizontalAlignment = HorizontalAlignment.Center;
            icon.VerticalAlignment = VerticalAlignment.Center;
            icon.Margin = new Thickness(6, 0, 0, 0);
            Grid.SetColumn(icon, 1);
            g.Children.Add(icon);

            TextBlock tb = new TextBlock { Text = label, FontFamily = Theme.FontBody, FontSize = 13, FontWeight = FontWeights.Medium, Foreground = Theme.Ink2, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(6, 0, 0, 0) };
            Grid.SetColumn(tb, 2);
            g.Children.Add(tb);

            badgeRef = null;
            badgeTextRef = null;
            if (assignBadge && badgeText != null)
            {
                TextBlock bt = new TextBlock { Text = badgeText, FontFamily = Theme.FontMono, FontSize = 10, Foreground = Theme.Muted };
                Border b = new Border { Background = Theme.BgElevated, CornerRadius = new CornerRadius(10), Padding = new Thickness(6, 1, 6, 1), Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center, Child = bt };
                Grid.SetColumn(b, 3);
                g.Children.Add(b);
                badgeRef = b;
                badgeTextRef = bt;
            }

            Button btn = new Button();
            btn.Content = g;
            btn.Background = Brushes.Transparent;
            btn.BorderThickness = new Thickness(0);
            btn.HorizontalContentAlignment = HorizontalAlignment.Stretch;
            btn.Cursor = Cursors.Hand;
            btn.Margin = new Thickness(0, 1, 0, 1);
            btn.Padding = new Thickness(0);

            ControlTemplate tpl = new ControlTemplate(typeof(Button));
            FrameworkElementFactory bd = new FrameworkElementFactory(typeof(Border));
            bd.Name = "navBd";
            bd.SetValue(Border.CornerRadiusProperty, new CornerRadius(6));
            bd.SetValue(Border.BackgroundProperty, new TemplateBindingExtension(Button.BackgroundProperty));
            FrameworkElementFactory cp = new FrameworkElementFactory(typeof(ContentPresenter));
            bd.AppendChild(cp);
            tpl.VisualTree = bd;
            Trigger hover = new Trigger { Property = UIElement.IsMouseOverProperty, Value = true };
            hover.Setters.Add(new Setter(Border.BackgroundProperty, Theme.BgCard, "navBd"));
            tpl.Triggers.Add(hover);
            btn.Template = tpl;

            int captured = index;
            btn.Click += delegate { SwitchTab(captured); };

            _navButtons.Add(btn);
            _navBars.Add(bar);
            return btn;
        }

        private void SwitchTab(int idx)
        {
            if (idx < 0 || idx >= _pages.Count)
            {
                return;
            }
            _activeTab = idx;
            for (int i = 0; i < _pages.Count; i++)
            {
                bool active = (i == idx);
                _pages[i].Visibility = active ? Visibility.Visible : Visibility.Collapsed;
                _navButtons[i].Background = active ? Theme.BgElevated : Brushes.Transparent;
                _navBars[i].Visibility = active ? Visibility.Visible : Visibility.Collapsed;
                Grid g = _navButtons[i].Content as Grid;
                if (g != null && g.Children.Count >= 3)
                {
                    System.Windows.Shapes.Path ic = g.Children[1] as System.Windows.Shapes.Path;
                    TextBlock lbl = g.Children[2] as TextBlock;
                    if (ic != null) ic.Stroke = active ? Theme.Accent : Theme.Muted;
                    if (lbl != null) lbl.Foreground = active ? Theme.Ink : Theme.Ink2;
                }
            }

            if (_api != null)
            {
                if (idx == 2) FireForget(RefreshTasksAsync());
                else if (idx == 3) FireForget(RefreshLibraryAsync());
                else if (idx == 4) FireForget(RefreshSubscriptionsAsync());
                else if (idx == 5) { RenderRuntimeCard(); FireForget(RefreshHealthAsync()); FireForget(RefreshScheduleAsync()); }
                else if (idx == 6) FireForget(RefreshLogsAsync());
            }
        }

        private void HandleKeyDown(object sender, KeyEventArgs e)
        {
            if ((Keyboard.Modifiers & ModifierKeys.Control) == ModifierKeys.Control)
            {
                if (e.Key >= Key.D1 && e.Key <= Key.D7)
                {
                    SwitchTab(e.Key - Key.D1);
                    e.Handled = true;
                }
                else if (e.Key == Key.K)
                {
                    if (_activeTab == 1) _seriesView.TargetInput.Focus();
                    else { SwitchTab(0); _quickView.UrlBox.Focus(); }
                    e.Handled = true;
                }
                else if (e.Key == Key.Return)
                {
                    if (_activeTab == 0) { FireForget(StartQuickDownloadAsync()); e.Handled = true; }
                    else if (_activeTab == 1) { FireForget(AnalyzeSeriesAsync(null)); e.Handled = true; }
                }
            }
            else if (e.Key == Key.F5 && _api != null)
            {
                FireForget(RefreshAllAsync());
                e.Handled = true;
            }
            else if (e.Key == Key.Escape && _modalOverlay.Visibility == Visibility.Visible)
            {
                CloseModal();
                e.Handled = true;
            }
        }

        private void WireEvents()
        {
            // Startup overlay buttons
            _bootstrapBtn.Click += async delegate { await BootstrapVenvAndRestartAsync(); };
            _retryBootBtn.Click += async delegate { await BootBackendAsync(); };

            // Quick Download view
            _quickView.UrlBox.TextChanged += delegate { UpdateUrlBadges(); };
            _quickView.SeriesScopeCombo.SelectionChanged += delegate
            {
                string sc = Theme.GetComboValue(_quickView.SeriesScopeCombo);
                _quickView.RangeRow.Visibility = (sc == "range") ? Visibility.Visible : Visibility.Collapsed;
            };
            _quickView.PasteBtn.Click += delegate
            {
                if (Clipboard.ContainsText())
                {
                    _quickView.UrlBox.Text = Clipboard.GetText();
                    ShowToast("Pasted from clipboard.", Theme.Ok);
                }
            };
            _quickView.ClearBtn.Click += delegate
            {
                _quickView.UrlBox.Text = string.Empty;
                _quickView.InspectorCard.Visibility = Visibility.Collapsed;
            };
            _quickView.BrowseDirBtn.Click += delegate
            {
                string picked = PickFolder(_quickView.OutputDirInput.Text);
                if (!string.IsNullOrEmpty(picked)) _quickView.OutputDirInput.Text = picked;
            };
            _quickView.BrowseCookieBtn.Click += delegate
            {
                string picked = PickFile("Netscape cookies (*.txt)|*.txt|All files (*.*)|*.*");
                if (!string.IsNullOrEmpty(picked)) _quickView.CookieFileInput.Text = picked;
            };
            _quickView.MetadataBtn.Click += delegate { FireForget(FetchMetadataAsync()); };
            _quickView.FormatsBtn.Click += delegate { FireForget(InspectFormatsAsync()); };
            _quickView.ProbeBtn.Click += delegate { FireForget(ProbeSeriesAsync()); };
            _quickView.QueueBtn.Click += delegate { FireForget(StartQuickDownloadAsync()); };

            // Series Studio
            _seriesView.SearchBtn.Click += delegate { FireForget(SearchSeriesAsync()); };
            _seriesView.AnalyzeBtn.Click += delegate { FireForget(AnalyzeSeriesAsync(null)); };
            _seriesView.TargetInput.KeyDown += delegate(object s, KeyEventArgs e)
            {
                if (e.Key == Key.Return)
                {
                    string txt = _seriesView.TargetInput.Text.Trim();
                    if (txt.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || txt.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
                        FireForget(AnalyzeSeriesAsync(txt));
                    else
                        FireForget(SearchSeriesAsync());
                }
            };
            _seriesView.ClearSearchBtn.Click += delegate { _seriesView.SearchResultsCard.Visibility = Visibility.Collapsed; };
            _seriesView.ScopeCombo.SelectionChanged += delegate
            {
                string sc = Theme.GetComboValue(_seriesView.ScopeCombo);
                _seriesView.RangePair.Visibility = (sc == "range") ? Visibility.Visible : Visibility.Collapsed;
            };
            _seriesView.BrowseBtn.Click += delegate
            {
                string picked = PickFolder(_seriesView.OutputDirInput.Text);
                if (!string.IsNullOrEmpty(picked)) _seriesView.OutputDirInput.Text = picked;
            };
            _seriesView.DownloadSeriesBtn.Click += delegate { FireForget(ExecuteSeriesDownloadAsync(null)); };

            // Queue
            _queueView.RefreshBtn.Click += delegate { FireForget(RefreshTasksAsync()); };

            // Library
            _libraryView.RefreshBtn.Click += delegate { FireForget(RefreshLibraryAsync()); };
            _libraryView.FilterCombo.SelectionChanged += delegate { if (_api != null) FireForget(RefreshLibraryAsync()); };
            _libraryView.SearchInput.KeyDown += delegate(object s, KeyEventArgs e) { if (e.Key == Key.Return) FireForget(RefreshLibraryAsync()); };
            _libraryView.OpenFolderBtn.Click += delegate { OpenFolderInExplorer(ActiveOutputDir()); };
            _libraryView.CleanupBtn.Click += delegate { FireForget(RunCleanupAsync()); };

            // Subscriptions
            _subsView.RefreshBtn.Click += delegate { FireForget(RefreshSubscriptionsAsync()); };
            _subsView.CheckNowBtn.Click += delegate { FireForget(CheckSubscriptionsNowAsync()); };

            // Diagnostics / Schedule
            _diagView.TodayBtn.Click += delegate { _diagView.DateInput.Text = DateTime.Now.ToString("yyyy-MM-dd"); FireForget(RefreshScheduleAsync()); };
            _diagView.LoadScheduleBtn.Click += delegate { FireForget(RefreshScheduleAsync()); };
            _diagView.RefreshHealthBtn.Click += delegate { FireForget(RefreshHealthAsync()); };
            _diagView.RecheckVenvBtn.Click += delegate { _supervisor.DetectEnvironment(); UpdateVenvChrome(); RenderRuntimeCard(); ShowToast("Re-scanned virtual environment via Rust core.", Theme.Ok); };
            _diagView.RestartEngineBtn.Click += delegate { FireForget(BootBackendAsync()); };

            // Console
            _consoleView.RefreshBtn.Click += delegate { _consoleClearedManually = false; FireForget(RefreshLogsAsync()); };
            _consoleView.ClearBtn.Click += delegate
            {
                lock (_consoleLock) { _consoleBuffer.Clear(); }
                _consoleClearedManually = true;
                _lastConsoleRendered = string.Empty;
                _consoleView.LogBox.Text = string.Empty;
            };
            _consoleView.CopyBtn.Click += delegate
            {
                if (!string.IsNullOrEmpty(_consoleView.LogBox.Text))
                {
                    Clipboard.SetText(_consoleView.LogBox.Text);
                    ShowToast("Console logs copied.", Theme.Ok);
                }
            };
            _consoleView.FilterInput.TextChanged += delegate { RenderConsole(); };
        }

        private async Task BootBackendAsync()
        {
            _pollTimer.Stop();
            _startupOverlay.Visibility = Visibility.Visible;
            _startupActions.Visibility = Visibility.Collapsed;
            _startupTitle.Text = "Booting Native Studio";
            _startupMessage.Text = "Rust core is locating repository & Python virtual environment...";
            _venvDot.Fill = Theme.Accent;
            _venvPillText.Text = "Starting...";

            Tuple<bool, string> result = await _supervisor.StartAsync(_lifetimeCts.Token);
            UpdateVenvChrome();
            RenderRuntimeCard();

            if (!result.Item1)
            {
                _startupTitle.Text = "Engine Startup Needed Attention";
                _startupMessage.Text = result.Item2;
                _startupActions.Visibility = Visibility.Visible;
                _venvDot.Fill = Theme.Bad;
                _venvPillText.Text = "Engine offline";
                _footerDot.Fill = Theme.Bad;
                _footerStatus.Text = result.Item2;
                return;
            }

            _api = new ApiClient(result.Item2);
            _portBadgeText.Text = ":" + _supervisor.Port;
            _quickView.OutputDirInput.Text = string.IsNullOrWhiteSpace(_quickView.OutputDirInput.Text)
                ? _supervisor.DefaultDownloadsDir
                : _quickView.OutputDirInput.Text;
            _quickView.OutputDirInput.ToolTip = _quickView.OutputDirInput.Text;

            _startupOverlay.Visibility = Visibility.Collapsed;
            _footerDot.Fill = Theme.Ok;
            string venvLabel = (_supervisor.CurrentVenv != null && _supervisor.CurrentVenv.IsVenv)
                ? _supervisor.CurrentVenv.VenvDir
                : "System Python";
            _footerStatus.Text = string.Format("Connected to 127.0.0.1:{0}  ·  venv: {1}", _supervisor.Port, venvLabel);
            _footerStatus.ToolTip = venvLabel;

            await RefreshAllAsync();
            _pollTimer.Start();
            ShowToast("Native Studio ready (Python venv auto-enabled, no browser opened).", Theme.Ok);
        }

        private async Task BootstrapVenvAndRestartAsync()
        {
            _startupActions.Visibility = Visibility.Collapsed;
            _startupTitle.Text = "Bootstrapping Virtual Environment";
            _startupMessage.Text = "Creating .venv and installing requirements.txt...";
            Tuple<bool, string> res = await _supervisor.BootstrapVenvAsync(_lifetimeCts.Token);
            if (!res.Item1)
            {
                _startupTitle.Text = "Bootstrap Failed";
                _startupMessage.Text = res.Item2;
                _startupActions.Visibility = Visibility.Visible;
                return;
            }
            await BootBackendAsync();
        }

        private void UpdateVenvChrome()
        {
            VenvInfo v = _supervisor.CurrentVenv;
            if (v == null || !v.Found)
            {
                _venvDot.Fill = Theme.Bad;
                _venvPillText.Text = "No Python";
                _venvPill.ToolTip = "No Python interpreter or virtual environment found.";
                return;
            }
            string ver = string.IsNullOrEmpty(v.PythonVersion) ? "" : " " + v.PythonVersion;
            if (v.IsVenv && v.MissingPackages.Count == 0)
            {
                _venvDot.Fill = Theme.Ok;
                _venvPillText.Text = "VENV ACTIVE" + ver;
                _venvPill.ToolTip = string.Format("Auto-enabled venv ({0}):\n{1}", v.Source, v.VenvDir);
            }
            else if (v.IsVenv)
            {
                _venvDot.Fill = Theme.Accent;
                _venvPillText.Text = "VENV (" + v.MissingPackages.Count + " missing)";
                _venvPill.ToolTip = "Missing: " + string.Join(", ", v.MissingPackages.ToArray());
            }
            else
            {
                _venvDot.Fill = Theme.Accent;
                _venvPillText.Text = "SYSTEM PY";
                _venvPill.ToolTip = v.PythonExe;
            }
        }

        private void HandleSupervisorLog(string line)
        {
            lock (_consoleLock)
            {
                _consoleBuffer.Add(line);
                if (_consoleBuffer.Count > 600)
                {
                    _consoleBuffer.RemoveAt(0);
                }
            }
            Dispatcher.BeginInvoke(new Action(delegate
            {
                if (_activeTab == 6)
                {
                    RenderConsole();
                }
            }));
        }

        private void HandleSupervisorStatus(string status)
        {
            if (status == "Connected") return;
            Dispatcher.BeginInvoke(new Action(delegate
            {
                if (_startupOverlay.Visibility == Visibility.Visible)
                {
                    _startupMessage.Text = status;
                }
                _footerStatus.Text = status;
            }));
        }

        private void UpdateUrlBadges()
        {
            string raw = _quickView.UrlBox.Text;
            UrlParseSummary s = UrlParseSummary.FromJson(NativeBridge.ParseUrlsJson(raw));
            _quickView.UrlBadgesPanel.Children.Clear();
            if (s.Count == 0)
            {
                _quickView.UrlBadgesPanel.Children.Add(Theme.MakeChip("Ready for URL or cURL", Theme.BgElevated, Theme.Muted, Theme.Rule));
                return;
            }
            if (s.IsCurl)
            {
                _quickView.UrlBadgesPanel.Children.Add(AddChipMargin(Theme.MakeChip("cURL detected", Theme.AccentSoft, Theme.Accent, Theme.Accent)));
            }
            _quickView.UrlBadgesPanel.Children.Add(AddChipMargin(Theme.MakeChip(string.Format("{0} URL(s)", s.Count), Theme.CoolSoft, Theme.Cool, Theme.Cool)));
            for (int i = 0; i < Math.Min(4, s.Domains.Count); i++)
            {
                _quickView.UrlBadgesPanel.Children.Add(AddChipMargin(Theme.MakeChip(s.Domains[i], Theme.BgElevated, Theme.Ink2, Theme.RuleStrong)));
            }
            if (s.Domains.Count > 4)
            {
                _quickView.UrlBadgesPanel.Children.Add(AddChipMargin(Theme.MakeChip("+" + (s.Domains.Count - 4) + " more", Theme.BgElevated, Theme.Muted, Theme.Rule)));
            }
        }

        private static FrameworkElement AddChipMargin(Border b)
        {
            b.Margin = new Thickness(0, 0, 6, 4);
            return b;
        }

        private async Task RefreshAllAsync()
        {
            if (_api == null) return;
            await Task.WhenAll(
                RefreshStatsAsync(),
                RefreshSitesAndBrowsersAsync(),
                RefreshTasksAsync(),
                RefreshSubscriptionsAsync(),
                RefreshLibraryAsync(),
                RefreshHealthAsync(),
                RefreshScheduleAsync(),
                RefreshLogsAsync()
            );
        }

        private async Task PollTickAsync()
        {
            if (_api == null || _isPolling) return;
            _isPolling = true;
            _pollTick++;
            try
            {
                await RefreshTasksAsync();
                if (_activeTab == 6 || _pollTick % 2 == 0)
                {
                    await RefreshLogsAsync();
                }
                if (_pollTick % 5 == 0)
                {
                    await RefreshStatsAsync();
                    if (_activeTab == 4) await RefreshSubscriptionsAsync();
                    if (_activeTab == 3) await RefreshLibraryAsync();
                }
            }
            finally
            {
                _isPolling = false;
            }
        }

        private async Task RefreshSitesAndBrowsersAsync()
        {
            List<SiteAdapterInfo> sites = await _api.GetSitesAsync();
            _seriesView.SiteCombo.Items.Clear();
            ComboBoxItem autoItem = new ComboBoxItem { Content = "Auto-detect site", Tag = "" };
            _seriesView.SiteCombo.Items.Add(autoItem);
            foreach (SiteAdapterInfo s in sites)
            {
                _seriesView.SiteCombo.Items.Add(new ComboBoxItem { Content = s.DisplayName, Tag = s.SiteId });
            }
            _seriesView.SiteCombo.SelectedIndex = 0;

            List<BrowserItem> browsers = await _api.GetBrowsersAsync();
            if (browsers.Count > 0)
            {
                _quickView.CookiesBrowserCombo.Items.Clear();
                _quickView.CookiesBrowserCombo.Items.Add(new ComboBoxItem { Content = "None", Tag = "" });
                foreach (BrowserItem b in browsers)
                {
                    _quickView.CookiesBrowserCombo.Items.Add(new ComboBoxItem { Content = b.Name, Tag = b.Id });
                }
                _quickView.CookiesBrowserCombo.SelectedIndex = 0;
            }
        }

        private async Task RefreshStatsAsync()
        {
            StatsInfo s = await _api.GetStatsAsync(ActiveOutputDir());
            if (s == null) return;
            _quickView.StatFiles.Text = s.TotalFiles.ToString();
            _quickView.StatSize.Text = s.TotalSizeFormatted;
            _quickView.StatDiskFree.Text = s.DiskFreeFormatted;
            _quickView.StatTasks.Text = s.ActiveTasks.ToString();
            _footerDisk.Text = "Disk " + s.DiskFreeFormatted + " free";
            _footerTasks.Text = "Tasks " + s.ActiveTasks;
        }

        private async Task RefreshTasksAsync()
        {
            List<TaskItem> tasks = await _api.GetTasksAsync();
            int running = 0;
            int activeWorkers = 0;
            double aggSpeed = 0;
            foreach (TaskItem t in tasks)
            {
                if (t.Status == "queued" || t.Status == "running" || t.Status == "cancelling")
                {
                    running++;
                    activeWorkers += Math.Max(0, t.ActiveWorkers);
                    aggSpeed += Math.Max(t.AggregateSpeedBps, t.SpeedBps);
                }
            }
            _queueBadgeText.Text = running.ToString();
            _queueBadge.Background = running > 0 ? Theme.CoolSoft : Theme.BgElevated;
            _queueBadgeText.Foreground = running > 0 ? Theme.Cool : Theme.Muted;
            _quickView.StatTasks.Text = running.ToString();
            _footerTasks.Text = "Tasks " + running;

            string spdStr = NativeBridge.FormatSpeed(aggSpeed);
            _footerSpeed.Text = spdStr;
            _queueView.LiveSpeedText.Text = spdStr;
            _queueView.ActiveWorkersText.Text = activeWorkers.ToString();
            _queueView.ActiveCountText.Text = running.ToString();
            _queueView.PushSpeedSample(aggSpeed);

            _queueView.TasksPanel.Children.Clear();
            if (tasks.Count == 0)
            {
                _queueView.TasksPanel.Children.Add(Theme.MakeCard(new TextBlock { Text = "No download tasks yet. Queue a download from Quick Download or Series Studio.", Foreground = Theme.Muted, FontSize = 13 }, new Thickness(20)));
                return;
            }
            foreach (TaskItem t in tasks)
            {
                _queueView.TasksPanel.Children.Add(BuildTaskCard(t));
            }
        }

        private Border BuildTaskCard(TaskItem t)
        {
            StackPanel sp = new StackPanel();
            Grid top = new Grid { Margin = new Thickness(0, 0, 0, 8) };
            top.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            top.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            string heading = !string.IsNullOrEmpty(t.ProgressTitle)
                ? t.ProgressTitle
                : (t.Urls.Count > 0 ? t.Urls[0] : "Task " + t.Id);
            StackPanel left = new StackPanel();
            left.Children.Add(new TextBlock { Text = heading, FontFamily = Theme.FontDisplay, FontSize = 13.5, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink, TextTrimming = TextTrimming.CharacterEllipsis });
            string meta = string.Format("ID {0}  ·  {1}/{2} item(s)  ·  {3}  ·  {4}", t.Id, t.CompletedCount, t.TotalUrls, t.Format.ToUpperInvariant(), t.AudioPref.ToUpperInvariant());
            if (t.FragmentCount > 0) meta += string.Format("  ·  frag {0}/{1}", t.FragmentIndex, t.FragmentCount);
            if (t.AggregateSpeedBps > 0 || t.SpeedBps > 0) meta += "  ·  " + NativeBridge.FormatSpeed(Math.Max(t.AggregateSpeedBps, t.SpeedBps));
            if (t.EtaSeconds >= 0 && t.Status == "running") meta += "  ·  ETA " + NativeBridge.FormatEta(t.EtaSeconds);
            left.Children.Add(new TextBlock { Text = meta, FontFamily = Theme.FontMono, FontSize = 11, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0), TextTrimming = TextTrimming.CharacterEllipsis });
            top.Children.Add(left);

            StackPanel right = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            Brush chipBg = Theme.BgElevated;
            Brush chipFg = Theme.Muted;
            if (t.Status == "completed") { chipBg = Theme.OkSoft; chipFg = Theme.Ok; }
            else if (t.Status == "running" || t.Status == "queued") { chipBg = Theme.CoolSoft; chipFg = Theme.Cool; }
            else if (t.Status == "partial") { chipBg = Theme.AccentSoft; chipFg = Theme.Accent; }
            else if (t.Status == "failed" || t.Status == "cancelled") { chipBg = Theme.BadSoft; chipFg = Theme.Bad; }
            right.Children.Add(Theme.MakeChip(t.Status.ToUpperInvariant(), chipBg, chipFg, chipFg));

            if (t.Status == "queued" || t.Status == "running")
            {
                Button cancelBtn = Theme.MakeStyledButton("Cancel", "BtnDanger", _rd);
                cancelBtn.Margin = new Thickness(8, 0, 0, 0);
                cancelBtn.Padding = new Thickness(9, 3, 9, 3);
                string tid = t.Id;
                cancelBtn.Click += delegate { FireForget(CancelTaskAsync(tid)); };
                right.Children.Add(cancelBtn);
            }
            Grid.SetColumn(right, 1);
            top.Children.Add(right);
            sp.Children.Add(top);

            double pct = t.HasPercent ? t.Percent : (t.TotalUrls > 0 ? (t.CompletedCount * 100.0 / t.TotalUrls) : 0);
            if (t.Status == "completed") pct = 100;
            ProgressBar pb = new ProgressBar { Style = (Style)_rd["DarkProgress"], Minimum = 0, Maximum = 100, Value = Math.Max(0, Math.Min(100, pct)) };
            if (t.Status == "completed") pb.Foreground = Theme.Ok;
            else if (t.Status == "failed") pb.Foreground = Theme.Bad;
            else if (t.Status == "running") pb.Foreground = Theme.Accent;
            sp.Children.Add(pb);

            if (!string.IsNullOrEmpty(t.Error))
            {
                sp.Children.Add(new TextBlock { Text = t.Error, FontFamily = Theme.FontMono, FontSize = 11, Foreground = Theme.Bad, Margin = new Thickness(0, 6, 0, 0), TextWrapping = TextWrapping.Wrap });
            }

            Border card = Theme.MakeCard(sp, new Thickness(16, 13, 16, 13));
            card.Margin = new Thickness(0, 0, 0, 10);
            return card;
        }

        private async Task CancelTaskAsync(string taskId)
        {
            RustHttpResponse r = await _api.CancelTaskAsync(taskId);
            if (r.IsSuccessStatus) ShowToast("Cancellation requested for task " + taskId + ".", Theme.Accent);
            else ShowToast("Cancel failed: " + r.ExtractErrorMessage(), Theme.Bad);
            await RefreshTasksAsync();
        }

        private async Task FetchMetadataAsync()
        {
            string url = _quickView.UrlBox.Text.Trim();
            if (string.IsNullOrEmpty(url)) { ShowToast("Paste a URL or cURL command first.", Theme.Bad); return; }
            _quickView.MetadataBtn.IsEnabled = false;
            try
            {
                Dictionary<string, object> p = new Dictionary<string, object>();
                p["url"] = url;
                p["cookies_browser"] = NullIfEmpty(Theme.GetComboValue(_quickView.CookiesBrowserCombo));
                p["cookie_file"] = NullIfEmpty(_quickView.CookieFileInput.Text);
                p["referer"] = NullIfEmpty(_quickView.RefererInput.Text);
                RustHttpResponse r = await _api.FetchMetadataAsync(p);
                Dictionary<string, object> d = r.ParseBodyDict();
                if (!r.IsSuccessStatus || !JsonHelper.Bool(d, "success", false))
                {
                    ShowToast(JsonHelper.Str(d, "message", JsonHelper.Str(d, "error", r.ExtractErrorMessage())), Theme.Bad);
                    return;
                }
                _quickView.InspectorCard.Visibility = Visibility.Visible;
                _quickView.InspectorTitle.Text = JsonHelper.Str(d, "title", "Unknown Media");
                _quickView.InspectorMeta.Text = "Uploader: " + JsonHelper.Str(d, "uploader", "Unknown") + "  ·  Type: " + JsonHelper.Str(d, "content_type", "video");
                _quickView.InspectorChips.Children.Clear();
                string dur = JsonHelper.Str(d, "duration");
                if (!string.IsNullOrEmpty(dur))
                {
                    _quickView.InspectorChips.Children.Add(AddChipMargin(Theme.MakeChip("Duration: " + dur, Theme.CoolSoft, Theme.Cool, Theme.Cool)));
                }
                ShowToast("Metadata loaded.", Theme.Ok);
            }
            finally
            {
                _quickView.MetadataBtn.IsEnabled = true;
            }
        }

        private async Task InspectFormatsAsync()
        {
            string url = _quickView.UrlBox.Text.Trim();
            if (string.IsNullOrEmpty(url)) { ShowToast("Paste a URL first.", Theme.Bad); return; }
            _quickView.FormatsBtn.IsEnabled = false;
            try
            {
                Dictionary<string, object> p = new Dictionary<string, object>();
                p["url"] = url;
                p["cookies_browser"] = NullIfEmpty(Theme.GetComboValue(_quickView.CookiesBrowserCombo));
                p["cookie_file"] = NullIfEmpty(_quickView.CookieFileInput.Text);
                p["referer"] = NullIfEmpty(_quickView.RefererInput.Text);
                RustHttpResponse r = await _api.InspectFormatsAsync(p);
                Dictionary<string, object> d = r.ParseBodyDict();
                List<Dictionary<string, object>> formats = JsonHelper.DictList(d, "formats");
                if (!JsonHelper.Bool(d, "success", false) || formats.Count == 0)
                {
                    ShowToast(JsonHelper.Str(d, "error", "No selectable format list returned."), Theme.Accent);
                    return;
                }
                _quickView.InspectorCard.Visibility = Visibility.Visible;
                _quickView.InspectorTitle.Text = string.Format("Detected {0} Format(s)", formats.Count);
                _quickView.InspectorMeta.Text = "Available stream qualities reported by yt-dlp / HLS manifest:";
                _quickView.InspectorChips.Children.Clear();
                for (int i = 0; i < Math.Min(10, formats.Count); i++)
                {
                    Dictionary<string, object> f = formats[i];
                    string lbl = JsonHelper.Str(f, "label", JsonHelper.Str(f, "resolution", JsonHelper.Str(f, "height", "format")));
                    _quickView.InspectorChips.Children.Add(AddChipMargin(Theme.MakeChip(lbl, Theme.BgElevated, Theme.Ink2, Theme.RuleStrong)));
                }
                ShowToast("Format inspection complete.", Theme.Ok);
            }
            finally
            {
                _quickView.FormatsBtn.IsEnabled = true;
            }
        }

        private async Task ProbeSeriesAsync()
        {
            string url = _quickView.UrlBox.Text.Trim();
            if (string.IsNullOrEmpty(url)) { ShowToast("Paste a series or episode URL first.", Theme.Bad); return; }
            _quickView.ProbeBtn.IsEnabled = false;
            try
            {
                RustHttpResponse r = await _api.ProbeSeriesAsync(url);
                Dictionary<string, object> d = r.ParseBodyDict();
                if (!JsonHelper.Bool(d, "detected", false))
                {
                    ShowToast(JsonHelper.Str(d, "message", "No multi-episode pattern detected."), Theme.Accent);
                    return;
                }
                _quickView.InspectorCard.Visibility = Visibility.Visible;
                _quickView.InspectorTitle.Text = JsonHelper.Str(d, "series_title", "Detected Series");
                _quickView.InspectorMeta.Text = string.Format("Episodes {0}-{1}  ·  {2} total detected  ·  Multi-season: {3}",
                    JsonHelper.Int(d, "start_ep", 1),
                    JsonHelper.Int(d, "end_ep", 1),
                    JsonHelper.Int(d, "total_detected", 1),
                    JsonHelper.Bool(d, "has_multi_seasons", false) ? "Yes" : "No");
                _quickView.InspectorChips.Children.Clear();
                _quickView.InspectorChips.Children.Add(AddChipMargin(Theme.MakeChip("Series Pattern Ready", Theme.OkSoft, Theme.Ok, Theme.Ok)));
                ShowToast("Series detected!", Theme.Ok);
            }
            finally
            {
                _quickView.ProbeBtn.IsEnabled = true;
            }
        }

        private async Task StartQuickDownloadAsync()
        {
            string rawUrls = _quickView.UrlBox.Text.Trim();
            if (string.IsNullOrEmpty(rawUrls)) { ShowToast("Enter at least one URL or cURL command.", Theme.Bad); return; }
            _quickView.QueueBtn.IsEnabled = false;
            try
            {
                int workers = ParseIntClamped(_quickView.WorkersInput.Text, 4, 1, 10);
                string resStr = Theme.GetComboValue(_quickView.QualityCombo);
                int? maxRes = null;
                int parsedRes;
                if (!string.IsNullOrEmpty(resStr) && int.TryParse(resStr, out parsedRes)) maxRes = parsedRes;

                string scope = Theme.GetComboValue(_quickView.SeriesScopeCombo);
                Dictionary<string, object> p = new Dictionary<string, object>();
                p["urls"] = rawUrls;
                p["format"] = Theme.GetComboValue(_quickView.FormatCombo);
                p["max_resolution"] = maxRes.HasValue ? (object)maxRes.Value : null;
                p["workers"] = workers;
                p["force_redownload"] = _quickView.ForceRedownloadCheck.IsChecked == true;
                p["output_dir"] = NullIfEmpty(_quickView.OutputDirInput.Text);
                p["subfolder"] = NullIfEmpty(_quickView.SubfolderInput.Text);
                p["embed_subtitles"] = _quickView.EmbedSubsCheck.IsChecked == true;
                p["cookies_browser"] = NullIfEmpty(Theme.GetComboValue(_quickView.CookiesBrowserCombo));
                p["cookie_file"] = NullIfEmpty(_quickView.CookieFileInput.Text);
                p["referer"] = NullIfEmpty(_quickView.RefererInput.Text);
                p["browser_mode"] = Theme.GetComboValue(_quickView.BrowserModeCombo);
                p["audio_pref"] = Theme.GetComboValue(_quickView.AudioPrefCombo);
                p["series_scope"] = scope;
                if (scope == "range")
                {
                    p["range_start"] = ParseIntClamped(_quickView.RangeStartInput.Text, 1, 1, 9999);
                    p["range_end"] = ParseIntClamped(_quickView.RangeEndInput.Text, 12, 1, 9999);
                }

                RustHttpResponse r = await _api.StartDownloadAsync(p);
                if (!r.IsSuccessStatus)
                {
                    ShowToast("Download failed: " + r.ExtractErrorMessage(), Theme.Bad);
                    return;
                }
                Dictionary<string, object> d = r.ParseBodyDict();
                ShowToast(string.Format("Queued task {0} ({1} item(s)).", JsonHelper.Str(d, "task_id"), JsonHelper.Int(d, "urls_count", 1)), Theme.Ok);
                SwitchTab(2);
                await RefreshTasksAsync();
            }
            finally
            {
                _quickView.QueueBtn.IsEnabled = true;
            }
        }

        private async Task SearchSeriesAsync()
        {
            string q = _seriesView.TargetInput.Text.Trim();
            if (string.IsNullOrEmpty(q)) { ShowToast("Enter a search keyword first.", Theme.Bad); return; }
            _seriesView.SearchBtn.IsEnabled = false;
            try
            {
                Tuple<List<SeriesSearchItem>, string> res = await _api.SearchWorkflowAsync(q, Theme.GetComboValue(_seriesView.SiteCombo));
                if (!string.IsNullOrEmpty(res.Item2))
                {
                    ShowToast("Search failed: " + res.Item2, Theme.Bad);
                    return;
                }
                _seriesView.SearchResultsCard.Visibility = Visibility.Visible;
                _seriesView.SearchResultsHeading.Text = string.Format("Search results ({0})", res.Item1.Count);
                _seriesView.SearchResultsPanel.Children.Clear();
                if (res.Item1.Count == 0)
                {
                    _seriesView.SearchResultsPanel.Children.Add(new TextBlock { Text = "No matching series found.", Foreground = Theme.Muted, FontSize = 12.5 });
                    return;
                }
                foreach (SeriesSearchItem item in res.Item1)
                {
                    Grid row = new Grid { Margin = new Thickness(0, 4, 0, 4) };
                    row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                    row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                    StackPanel info = new StackPanel();
                    info.Children.Add(new TextBlock { Text = item.Title, FontSize = 13, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink, TextTrimming = TextTrimming.CharacterEllipsis });
                    string sub = item.MediaType;
                    if (item.SubCount > 0) sub += "  ·  SUB " + item.SubCount;
                    if (item.DubCount > 0) sub += "  ·  DUB " + item.DubCount;
                    info.Children.Add(new TextBlock { Text = sub.Trim(), FontSize = 11.5, Foreground = Theme.Muted });
                    row.Children.Add(info);

                    Button pick = Theme.MakeStyledButton("Analyze", "BtnOutline", _rd);
                    pick.Padding = new Thickness(12, 4, 12, 4);
                    string targetUrl = item.Url;
                    pick.Click += delegate
                    {
                        _seriesView.TargetInput.Text = targetUrl;
                        FireForget(AnalyzeSeriesAsync(targetUrl));
                    };
                    Grid.SetColumn(pick, 1);
                    row.Children.Add(pick);

                    Border b = new Border { Background = Theme.BgElevated, BorderBrush = Theme.Rule, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(6), Padding = new Thickness(12, 8, 12, 8), Margin = new Thickness(0, 0, 0, 6), Child = row };
                    _seriesView.SearchResultsPanel.Children.Add(b);
                }
            }
            finally
            {
                _seriesView.SearchBtn.IsEnabled = true;
            }
        }

        private async Task AnalyzeSeriesAsync(string explicitTarget)
        {
            string target = (explicitTarget ?? _seriesView.TargetInput.Text).Trim();
            if (string.IsNullOrEmpty(target)) { ShowToast("Enter a series URL or keyword.", Theme.Bad); return; }
            _seriesView.AnalyzeBtn.IsEnabled = false;
            try
            {
                Tuple<SeriesAnalysisResult, string> res = await _api.AnalyzeWorkflowAsync(target, Theme.GetComboValue(_seriesView.SiteCombo));
                if (res.Item1 == null)
                {
                    ShowToast("Analysis failed: " + res.Item2, Theme.Bad);
                    return;
                }
                _currentAnalysis = res.Item1;
                RenderAnalysis(_currentAnalysis);
                ShowToast(string.Format("Analyzed \"{0}\" ({1}).", _currentAnalysis.Title, _currentAnalysis.Status), Theme.Ok);
            }
            finally
            {
                _seriesView.AnalyzeBtn.IsEnabled = true;
            }
        }

        private void RenderAnalysis(SeriesAnalysisResult a)
        {
            _seriesView.AnalysisTitle.Text = a.Title;
            _seriesView.AnalysisChips.Children.Clear();
            Brush stBg = a.IsCompleted ? Theme.OkSoft : (a.IsOngoing ? Theme.AccentSoft : Theme.CoolSoft);
            Brush stFg = a.IsCompleted ? Theme.Ok : (a.IsOngoing ? Theme.Accent : Theme.Cool);
            _seriesView.AnalysisChips.Children.Add(AddChipMargin(Theme.MakeChip(a.Status.ToUpperInvariant(), stBg, stFg, stFg)));
            _seriesView.AnalysisChips.Children.Add(AddChipMargin(Theme.MakeChip(a.SiteId, Theme.BgElevated, Theme.Ink2, Theme.RuleStrong)));
            _seriesView.AnalysisChips.Children.Add(AddChipMargin(Theme.MakeChip(a.TotalEpisodes + " episode(s)", Theme.BgElevated, Theme.Ink2, Theme.RuleStrong)));
            if (a.SubCount >= 0) _seriesView.AnalysisChips.Children.Add(AddChipMargin(Theme.MakeChip("SUB " + a.SubCount, Theme.CoolSoft, Theme.Cool, Theme.Cool)));
            if (a.DubCount >= 0) _seriesView.AnalysisChips.Children.Add(AddChipMargin(Theme.MakeChip("DUB " + a.DubCount, Theme.CoolSoft, Theme.Cool, Theme.Cool)));
            foreach (string g in a.Genres.Take(6))
            {
                _seriesView.AnalysisChips.Children.Add(AddChipMargin(Theme.MakeChip(g, Theme.BgElevated, Theme.Muted, Theme.Rule)));
            }

            if (a.IsOngoing)
            {
                _seriesView.OngoingBanner.Visibility = Visibility.Visible;
                _seriesView.OngoingBannerText.Text = string.IsNullOrEmpty(a.PromptMessage)
                    ? "This series is currently ongoing. Choose whether to auto-watch for newly released episodes when downloading."
                    : a.PromptMessage;
            }
            else
            {
                _seriesView.OngoingBanner.Visibility = Visibility.Collapsed;
            }

            _seriesView.ArcsPanel.Children.Clear();
            if (a.RelatedArcs.Count > 0)
            {
                _seriesView.ArcsContainer.Visibility = Visibility.Visible;
                foreach (RelatedArcRecord arc in a.RelatedArcs)
                {
                    Button ab = Theme.MakeStyledButton(arc.Title, "BtnOutline", _rd);
                    ab.Padding = new Thickness(9, 4, 9, 4);
                    ab.Margin = new Thickness(0, 0, 6, 6);
                    string u = arc.Url;
                    ab.Click += delegate { _seriesView.TargetInput.Text = u; FireForget(AnalyzeSeriesAsync(u)); };
                    _seriesView.ArcsPanel.Children.Add(ab);
                }
            }
            else
            {
                _seriesView.ArcsContainer.Visibility = Visibility.Collapsed;
            }

            _seriesView.DownloadSeriesBtn.IsEnabled = true;
            _seriesView.EpisodeListPanel.Children.Clear();
            int maxRows = Math.Min(250, a.Episodes.Count);
            _seriesView.EpisodeCountText.Text = a.Episodes.Count > maxRows
                ? string.Format("{0} (showing {1})", a.Episodes.Count, maxRows)
                : a.Episodes.Count.ToString();

            if (a.Episodes.Count > 0)
            {
                _seriesView.RangeStartInput.Text = a.Episodes[0].Number.ToString();
                _seriesView.RangeEndInput.Text = a.Episodes[a.Episodes.Count - 1].Number.ToString();
            }

            for (int i = 0; i < maxRows; i++)
            {
                EpisodeRecord ep = a.Episodes[i];
                Grid row = new Grid();
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(36) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                row.Children.Add(new TextBlock { Text = ep.Number.ToString(), FontFamily = Theme.FontMono, FontSize = 11.5, Foreground = Theme.Accent, VerticalAlignment = VerticalAlignment.Center });
                TextBlock title = new TextBlock { Text = ep.Title, FontSize = 12.5, Foreground = Theme.Ink2, VerticalAlignment = VerticalAlignment.Center, TextTrimming = TextTrimming.CharacterEllipsis, Margin = new Thickness(4, 0, 8, 0) };
                Grid.SetColumn(title, 1);
                row.Children.Add(title);

                Button qBtn = Theme.MakeStyledButton("Queue", "BtnGhost", _rd);
                qBtn.Padding = new Thickness(8, 2, 8, 2);
                qBtn.FontSize = 11.5;
                string epUrl = ep.Url;
                qBtn.Click += delegate
                {
                    _quickView.UrlBox.Text = epUrl;
                    _quickView.AudioPrefCombo.SelectedIndex = _seriesView.AudioCombo.SelectedIndex;
                    FireForget(StartQuickDownloadAsync());
                };
                Grid.SetColumn(qBtn, 2);
                row.Children.Add(qBtn);

                Border b = new Border { BorderBrush = Theme.Rule, BorderThickness = new Thickness(0, 0, 0, 1), Padding = new Thickness(4, 6, 4, 6), Child = row };
                _seriesView.EpisodeListPanel.Children.Add(b);
            }
        }

        private async Task ExecuteSeriesDownloadAsync(bool? autoWatchOverride)
        {
            if (_currentAnalysis == null) { ShowToast("Analyze a series first.", Theme.Bad); return; }
            _seriesView.DownloadSeriesBtn.IsEnabled = false;
            try
            {
                string scope = Theme.GetComboValue(_seriesView.ScopeCombo);
                string resStr = Theme.GetComboValue(_seriesView.ResCombo);
                int? maxRes = null;
                int tmp;
                if (!string.IsNullOrEmpty(resStr) && int.TryParse(resStr, out tmp)) maxRes = tmp;

                Dictionary<string, object> p = new Dictionary<string, object>();
                p["target"] = _currentAnalysis.Url;
                p["site_id"] = _currentAnalysis.SiteId;
                p["scope"] = scope;
                p["audio_pref"] = Theme.GetComboValue(_seriesView.AudioCombo);
                p["format"] = Theme.GetComboValue(_seriesView.FormatCombo);
                p["max_resolution"] = maxRes.HasValue ? (object)maxRes.Value : null;
                p["workers"] = ParseIntClamped(_seriesView.WorkersInput.Text, 4, 1, 10);
                p["force_redownload"] = _seriesView.ForceRedownloadCheck.IsChecked == true;
                p["embed_subtitles"] = _seriesView.EmbedSubsCheck.IsChecked == true;
                p["output_dir"] = NullIfEmpty(_seriesView.OutputDirInput.Text) ?? NullIfEmpty(_quickView.OutputDirInput.Text);
                p["auto_watch_new_episodes"] = autoWatchOverride.HasValue
                    ? (object)autoWatchOverride.Value
                    : (_currentAnalysis.IsOngoing ? null : (object)false);

                if (scope == "range")
                {
                    p["range_start"] = ParseIntClamped(_seriesView.RangeStartInput.Text, 1, 1, 9999);
                    p["range_end"] = ParseIntClamped(_seriesView.RangeEndInput.Text, 12, 1, 9999);
                }

                RustHttpResponse r = await _api.DownloadSeriesAsync(p);
                if (!r.IsSuccessStatus)
                {
                    ShowToast("Series download failed: " + r.ExtractErrorMessage(), Theme.Bad);
                    return;
                }
                Dictionary<string, object> d = r.ParseBodyDict();
                if (JsonHelper.Bool(d, "needs_confirmation", false))
                {
                    _pendingOngoingPayload = p;
                    OpenOngoingModal(JsonHelper.Str(d, "title", _currentAnalysis.Title), JsonHelper.Str(d, "prompt_message"));
                    return;
                }

                int queued = JsonHelper.Int(d, "queued_episodes", 0);
                int skipped = JsonHelper.Int(d, "skipped_existing_count", 0);
                string msg = string.Format("Queued {0} episode(s) for \"{1}\"", queued, JsonHelper.Str(d, "title", _currentAnalysis.Title));
                if (skipped > 0) msg += string.Format(" ({0} already downloaded)", skipped);
                if (JsonHelper.Dict(d, "subscription") != null) msg += " · Auto-watch enabled!";
                ShowToast(msg, Theme.Ok);
                await RefreshSubscriptionsAsync();
                if (queued > 0)
                {
                    SwitchTab(2);
                    await RefreshTasksAsync();
                }
            }
            finally
            {
                _seriesView.DownloadSeriesBtn.IsEnabled = true;
            }
        }

        private void OpenOngoingModal(string title, string promptMsg)
        {
            _modalTitle.Text = "Ongoing Series: " + title;
            _modalBody.Text = string.IsNullOrEmpty(promptMsg)
                ? "This series is still airing. Would you like to download current episodes AND automatically monitor & download new episodes as they release?"
                : promptMsg;
            _modalButtons.Children.Clear();

            Button cancel = Theme.MakeStyledButton("Cancel", "BtnGhost", _rd);
            cancel.Margin = new Thickness(0, 0, 8, 0);
            cancel.Click += delegate { CloseModal(); };

            Button once = Theme.MakeStyledButton("Download Current Only", "BtnOutline", _rd);
            once.Margin = new Thickness(0, 0, 8, 0);
            once.Click += delegate
            {
                CloseModal();
                FireForget(ExecuteSeriesDownloadAsync(false));
            };

            Button watch = Theme.MakeStyledButton("Download & Auto-Watch", "BtnPrimary", _rd);
            watch.Click += delegate
            {
                CloseModal();
                FireForget(ExecuteSeriesDownloadAsync(true));
            };

            _modalButtons.Children.Add(cancel);
            _modalButtons.Children.Add(once);
            _modalButtons.Children.Add(watch);
            _modalOverlay.Visibility = Visibility.Visible;
        }

        private void OpenDeleteConfirmModal(string relPath, string name)
        {
            _pendingDeleteRelPath = relPath;
            _modalTitle.Text = "Delete Media File";
            _modalBody.Text = string.Format("Permanently remove \"{0}\" from your downloads directory?", name);
            _modalButtons.Children.Clear();

            Button cancel = Theme.MakeStyledButton("Cancel", "BtnOutline", _rd);
            cancel.Margin = new Thickness(0, 0, 8, 0);
            cancel.Click += delegate { CloseModal(); };

            Button del = Theme.MakeStyledButton("Delete File", "BtnDanger", _rd);
            del.Click += delegate
            {
                string target = _pendingDeleteRelPath;
                CloseModal();
                if (!string.IsNullOrEmpty(target)) FireForget(DeleteLibraryFileAsync(target));
            };

            _modalButtons.Children.Add(cancel);
            _modalButtons.Children.Add(del);
            _modalOverlay.Visibility = Visibility.Visible;
        }

        private void CloseModal()
        {
            _modalOverlay.Visibility = Visibility.Collapsed;
            _pendingOngoingPayload = null;
            _pendingDeleteRelPath = null;
        }

        private async Task RefreshLibraryAsync()
        {
            string dir = ActiveOutputDir();
            List<DownloadFileItem> files = await _api.GetDownloadsAsync(
                _libraryView.SearchInput.Text,
                Theme.GetComboValue(_libraryView.FilterCombo),
                dir);

            long totalBytes = 0;
            foreach (DownloadFileItem f in files) totalBytes += f.SizeBytes;
            _libraryView.SummaryText.Text = string.Format("{0} completed file(s)  ·  {1}  ·  {2}", files.Count, NativeBridge.FormatBytes(totalBytes), dir);

            _libraryView.FilesPanel.Children.Clear();
            if (files.Count == 0)
            {
                _libraryView.FilesPanel.Children.Add(new TextBlock { Text = "No downloaded media files match your current filter.", Foreground = Theme.Muted, FontSize = 13, Margin = new Thickness(12, 16, 12, 16) });
                return;
            }
            foreach (DownloadFileItem f in files)
            {
                Grid row = new Grid();
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(60) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(95) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                Border extChip = Theme.MakeChip(f.Type == "audio" ? "MP3" : f.Extension.TrimStart('.').ToUpperInvariant(),
                    f.Type == "audio" ? Theme.AccentSoft : Theme.CoolSoft,
                    f.Type == "audio" ? Theme.Accent : Theme.Cool,
                    Theme.RuleStrong);
                extChip.HorizontalAlignment = HorizontalAlignment.Left;
                row.Children.Add(extChip);

                StackPanel nameCol = new StackPanel { Margin = new Thickness(8, 0, 12, 0), VerticalAlignment = VerticalAlignment.Center };
                nameCol.Children.Add(new TextBlock { Text = f.Name, FontSize = 13, FontWeight = FontWeights.Medium, Foreground = Theme.Ink, TextTrimming = TextTrimming.CharacterEllipsis });
                nameCol.Children.Add(new TextBlock { Text = f.RelativePath, FontFamily = Theme.FontMono, FontSize = 10.5, Foreground = Theme.Faint, TextTrimming = TextTrimming.CharacterEllipsis });
                Grid.SetColumn(nameCol, 1);
                row.Children.Add(nameCol);

                TextBlock sizeTb = new TextBlock { Text = f.SizeFormatted, FontFamily = Theme.FontMono, FontSize = 12, Foreground = Theme.Ink2, VerticalAlignment = VerticalAlignment.Center };
                Grid.SetColumn(sizeTb, 2);
                row.Children.Add(sizeTb);

                StackPanel acts = new StackPanel { Orientation = Orientation.Horizontal };
                string fullPath = System.IO.Path.Combine(dir, f.RelativePath.Replace('/', System.IO.Path.DirectorySeparatorChar));
                Button playBtn = Theme.MakeStyledButton("Play", "BtnOutline", _rd);
                playBtn.Padding = new Thickness(10, 4, 10, 4);
                playBtn.Margin = new Thickness(0, 0, 6, 0);
                playBtn.Click += delegate { PlayMediaNative(fullPath); };

                Button revBtn = Theme.MakeStyledButton("Reveal", "BtnGhost", _rd);
                revBtn.Padding = new Thickness(8, 4, 8, 4);
                revBtn.Margin = new Thickness(0, 0, 6, 0);
                revBtn.Click += delegate { RevealFileInExplorer(fullPath); };

                Button delBtn = Theme.MakeStyledButton("Delete", "BtnDanger", _rd);
                delBtn.Padding = new Thickness(9, 4, 9, 4);
                string rel = f.RelativePath;
                string nm = f.Name;
                delBtn.Click += delegate { OpenDeleteConfirmModal(rel, nm); };

                acts.Children.Add(playBtn);
                acts.Children.Add(revBtn);
                acts.Children.Add(delBtn);
                Grid.SetColumn(acts, 3);
                row.Children.Add(acts);

                Border b = new Border { BorderBrush = Theme.Rule, BorderThickness = new Thickness(0, 0, 0, 1), Padding = new Thickness(8, 9, 8, 9), Child = row };
                _libraryView.FilesPanel.Children.Add(b);
            }
        }

        private async Task DeleteLibraryFileAsync(string relPath)
        {
            RustHttpResponse r = await _api.DeleteDownloadAsync(relPath, ActiveOutputDir());
            if (r.IsSuccessStatus) ShowToast("Deleted file.", Theme.Ok);
            else ShowToast("Delete failed: " + r.ExtractErrorMessage(), Theme.Bad);
            await RefreshLibraryAsync();
            await RefreshStatsAsync();
        }

        private async Task RunCleanupAsync()
        {
            RustHttpResponse r = await _api.CleanupAsync(ActiveOutputDir());
            if (r.IsSuccessStatus) ShowToast(JsonHelper.Str(r.ParseBodyDict(), "message", "Cleanup completed."), Theme.Ok);
            else ShowToast("Cleanup failed: " + r.ExtractErrorMessage(), Theme.Bad);
            await RefreshLibraryAsync();
            await RefreshStatsAsync();
        }

        private async Task RefreshSubscriptionsAsync()
        {
            List<SubscriptionItem> subs = await _api.GetSubscriptionsAsync();
            int active = 0;
            foreach (SubscriptionItem s in subs) { if (s.Enabled && s.AutoDownload) active++; }
            _subsBadgeText.Text = active.ToString();
            _subsBadge.Background = active > 0 ? Theme.OkSoft : Theme.BgElevated;
            _subsBadgeText.Foreground = active > 0 ? Theme.Ok : Theme.Muted;
            _subsView.SummaryText.Text = string.Format("{0} subscription(s) total  ·  {1} actively watching for new episodes.", subs.Count, active);

            _subsView.SubsPanel.Children.Clear();
            if (subs.Count == 0)
            {
                _subsView.SubsPanel.Children.Add(new TextBlock { Text = "No auto-watch subscriptions yet. Analyze an ongoing series in Series Studio to subscribe.", Foreground = Theme.Muted, FontSize = 13, Margin = new Thickness(8, 14, 8, 14) });
                return;
            }
            foreach (SubscriptionItem s in subs)
            {
                Grid row = new Grid();
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

                StackPanel info = new StackPanel();
                StackPanel top = new StackPanel { Orientation = Orientation.Horizontal };
                top.Children.Add(new TextBlock { Text = s.Title, FontSize = 13.5, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink, Margin = new Thickness(0, 0, 8, 0) });
                bool watching = s.Enabled && s.AutoDownload;
                top.Children.Add(Theme.MakeChip(watching ? "WATCHING" : "PAUSED", watching ? Theme.OkSoft : Theme.BgElevated, watching ? Theme.Ok : Theme.Muted, watching ? Theme.Ok : Theme.RuleStrong));
                info.Children.Add(top);
                info.Children.Add(new TextBlock { Text = string.Format("{0}  ·  {1}  ·  {2} known ep(s)  ·  every {3}m", s.SiteId, s.AudioPref.ToUpperInvariant(), s.KnownCount, s.CheckIntervalMinutes), FontFamily = Theme.FontMono, FontSize = 11, Foreground = Theme.Muted, Margin = new Thickness(0, 3, 0, 0) });
                row.Children.Add(info);

                StackPanel acts = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                Button tog = Theme.MakeStyledButton(watching ? "Pause" : "Resume", "BtnOutline", _rd);
                tog.Padding = new Thickness(11, 4, 11, 4);
                tog.Margin = new Thickness(0, 0, 6, 0);
                string sid = s.SubId;
                tog.Click += delegate { FireForget(ToggleSubAsync(sid)); };

                Button del = Theme.MakeStyledButton("Remove", "BtnDanger", _rd);
                del.Padding = new Thickness(10, 4, 10, 4);
                del.Click += delegate { FireForget(DeleteSubAsync(sid)); };
                acts.Children.Add(tog);
                acts.Children.Add(del);
                Grid.SetColumn(acts, 1);
                row.Children.Add(acts);

                Border b = new Border { BorderBrush = Theme.Rule, BorderThickness = new Thickness(0, 0, 0, 1), Padding = new Thickness(6, 10, 6, 10), Child = row };
                _subsView.SubsPanel.Children.Add(b);
            }
        }

        private async Task ToggleSubAsync(string subId)
        {
            RustHttpResponse r = await _api.ToggleSubscriptionAsync(subId);
            if (!r.IsSuccessStatus) ShowToast("Update failed: " + r.ExtractErrorMessage(), Theme.Bad);
            await RefreshSubscriptionsAsync();
        }

        private async Task DeleteSubAsync(string subId)
        {
            RustHttpResponse r = await _api.DeleteSubscriptionAsync(subId);
            if (r.IsSuccessStatus) ShowToast("Subscription removed.", Theme.Ok);
            else ShowToast("Remove failed: " + r.ExtractErrorMessage(), Theme.Bad);
            await RefreshSubscriptionsAsync();
        }

        private async Task CheckSubscriptionsNowAsync()
        {
            _subsView.CheckNowBtn.IsEnabled = false;
            try
            {
                RustHttpResponse r = await _api.CheckSubscriptionsNowAsync();
                if (!r.IsSuccessStatus) { ShowToast("Check failed: " + r.ExtractErrorMessage(), Theme.Bad); return; }
                Dictionary<string, object> d = r.ParseBodyDict();
                ShowToast(string.Format("Checked {0} sub(s); found {1} new episode(s).", JsonHelper.Int(d, "checked", 0), JsonHelper.Int(d, "new_episodes_found", 0)), Theme.Ok);
                await RefreshSubscriptionsAsync();
                await RefreshTasksAsync();
            }
            finally
            {
                _subsView.CheckNowBtn.IsEnabled = true;
            }
        }

        private void RenderRuntimeCard()
        {
            _diagView.RuntimePanel.Children.Clear();
            _diagView.RuntimePanel.Children.Add(Theme.MakeSectionLabel("RUST CORE & PYTHON VIRTUAL ENVIRONMENT"));
            VenvInfo v = _supervisor.CurrentVenv;
            if (v == null)
            {
                _diagView.RuntimePanel.Children.Add(new TextBlock { Text = "No diagnostics yet.", Foreground = Theme.Muted });
                return;
            }
            AddKeyVal(_diagView.RuntimePanel, "Rust Native Core", "uvd_native_core.dll v" + _supervisor.RustVersion);
            AddKeyVal(_diagView.RuntimePanel, "UI Runtime", "C# WPF (DirectX Hardware Accelerated · Zero Browser / Zero Electron)");
            AddKeyVal(_diagView.RuntimePanel, "Repository Root", string.IsNullOrEmpty(v.RepoRoot) ? "--" : v.RepoRoot);
            if (!string.IsNullOrEmpty(v.MainRepoRoot)) AddKeyVal(_diagView.RuntimePanel, "Git Worktree Main Repo", v.MainRepoRoot);
            AddKeyVal(_diagView.RuntimePanel, "Venv Auto-Enabled", v.IsVenv ? (v.VenvDir + "  (" + v.Source + ")") : "System Python fallback (" + v.Source + ")");
            AddKeyVal(_diagView.RuntimePanel, "Python Interpreter", string.IsNullOrEmpty(v.PythonExe) ? "--" : v.PythonExe);
            AddKeyVal(_diagView.RuntimePanel, "Python Version", string.IsNullOrEmpty(v.PythonVersion) ? "detected" : v.PythonVersion);
            AddKeyVal(_diagView.RuntimePanel, "Backend Endpoint", _supervisor.IsRunning ? _supervisor.BaseUrl + " (headless --no-browser)" : "stopped");

            WrapPanel pkgRow = new WrapPanel { Margin = new Thickness(0, 10, 0, 0) };
            foreach (string pkg in v.PresentPackages)
            {
                pkgRow.Children.Add(AddChipMargin(Theme.MakeChip(pkg, Theme.OkSoft, Theme.Ok, Theme.Ok)));
            }
            foreach (string pkg in v.MissingPackages)
            {
                pkgRow.Children.Add(AddChipMargin(Theme.MakeChip("missing: " + pkg, Theme.BadSoft, Theme.Bad, Theme.Bad)));
            }
            _diagView.RuntimePanel.Children.Add(pkgRow);
        }

        private static void AddKeyVal(StackPanel parent, string key, string val)
        {
            Grid g = new Grid { Margin = new Thickness(0, 3, 0, 3) };
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(190) });
            g.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            g.Children.Add(new TextBlock { Text = key, FontSize = 12, Foreground = Theme.Muted });
            TextBlock vt = new TextBlock { Text = val, FontFamily = Theme.FontMono, FontSize = 11.5, Foreground = Theme.Ink2, TextWrapping = TextWrapping.Wrap };
            Grid.SetColumn(vt, 1);
            g.Children.Add(vt);
            parent.Children.Add(g);
        }

        private async Task RefreshHealthAsync()
        {
            if (_api == null) return;
            WorkflowHealthSnapshot snap = await _api.GetWorkflowHealthAsync();
            _diagView.HealthCardsPanel.Children.Clear();
            if (snap.Sites.Count == 0)
            {
                _diagView.HealthCardsPanel.Children.Add(new TextBlock { Text = "No site adapters reported.", Foreground = Theme.Muted, FontSize = 12.5 });
                return;
            }
            foreach (SiteHealthInfo s in snap.Sites)
            {
                StackPanel sp = new StackPanel { Width = 310 };
                Grid top = new Grid { Margin = new Thickness(0, 0, 0, 6) };
                top.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                top.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                top.Children.Add(new TextBlock { Text = s.SiteId, FontFamily = Theme.FontDisplay, FontSize = 14, FontWeight = FontWeights.SemiBold, Foreground = Theme.Ink });
                Border st = Theme.MakeChip(s.Reachable ? "ONLINE " + s.StatusCode : "OFFLINE", s.Reachable ? Theme.OkSoft : Theme.BadSoft, s.Reachable ? Theme.Ok : Theme.Bad, s.Reachable ? Theme.Ok : Theme.Bad);
                Grid.SetColumn(st, 1);
                top.Children.Add(st);
                sp.Children.Add(top);
                sp.Children.Add(new TextBlock { Text = s.BaseUrl, FontFamily = Theme.FontMono, FontSize = 11, Foreground = Theme.Muted, Margin = new Thickness(0, 0, 0, 8) });
                WrapPanel chips = new WrapPanel();
                chips.Children.Add(AddChipMargin(Theme.MakeChip("captcha: " + s.CaptchaProvider, Theme.BgElevated, Theme.Ink2, Theme.RuleStrong)));
                if (!string.IsNullOrEmpty(s.CacheHeader)) chips.Children.Add(AddChipMargin(Theme.MakeChip(s.CacheHeader, Theme.BgElevated, Theme.Muted, Theme.Rule)));
                chips.Children.Add(AddChipMargin(Theme.MakeChip(snap.WatcherRunning ? "watcher on" : "watcher off", snap.WatcherRunning ? Theme.OkSoft : Theme.BgElevated, snap.WatcherRunning ? Theme.Ok : Theme.Muted, Theme.Rule)));
                sp.Children.Add(chips);

                Border card = new Border { Background = Theme.BgElevated, BorderBrush = Theme.Rule, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(6), Padding = new Thickness(14), Margin = new Thickness(0, 0, 12, 10), Child = sp };
                _diagView.HealthCardsPanel.Children.Add(card);
            }
        }

        private async Task RefreshScheduleAsync()
        {
            if (_api == null) return;
            Tuple<List<ScheduleItem>, string> res = await _api.GetScheduleAsync(Theme.GetComboValue(_seriesView.SiteCombo), _diagView.DateInput.Text.Trim());
            _diagView.SchedulePanel.Children.Clear();
            if (!string.IsNullOrEmpty(res.Item2))
            {
                _diagView.SchedulePanel.Children.Add(new TextBlock { Text = "Schedule unavailable: " + res.Item2, Foreground = Theme.Muted, FontSize = 12.5 });
                return;
            }
            if (res.Item1.Count == 0)
            {
                _diagView.SchedulePanel.Children.Add(new TextBlock { Text = "No airing entries returned for this date.", Foreground = Theme.Muted, FontSize = 12.5 });
                return;
            }
            foreach (ScheduleItem it in res.Item1)
            {
                Grid row = new Grid();
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(76) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                row.Children.Add(new TextBlock { Text = string.IsNullOrEmpty(it.Time) ? "--:--" : it.Time, FontFamily = Theme.FontMono, FontSize = 11.5, Foreground = Theme.Accent, VerticalAlignment = VerticalAlignment.Center });
                TextBlock title = new TextBlock { Text = it.Title + (string.IsNullOrEmpty(it.Episode) ? "" : "  ·  Ep " + it.Episode), FontSize = 13, Foreground = Theme.Ink2, VerticalAlignment = VerticalAlignment.Center, TextTrimming = TextTrimming.CharacterEllipsis };
                Grid.SetColumn(title, 1);
                row.Children.Add(title);
                if (!string.IsNullOrEmpty(it.Url))
                {
                    Button an = Theme.MakeStyledButton("Analyze", "BtnOutline", _rd);
                    an.Padding = new Thickness(10, 3, 10, 3);
                    string u = it.Url;
                    an.Click += delegate { SwitchTab(1); _seriesView.TargetInput.Text = u; FireForget(AnalyzeSeriesAsync(u)); };
                    Grid.SetColumn(an, 2);
                    row.Children.Add(an);
                }
                _diagView.SchedulePanel.Children.Add(new Border { BorderBrush = Theme.Rule, BorderThickness = new Thickness(0, 0, 0, 1), Padding = new Thickness(4, 7, 4, 7), Child = row });
            }
        }

        private async Task RefreshLogsAsync()
        {
            if (_api == null || _consoleClearedManually) return;
            List<string> apiLogs = await _api.GetLogsAsync(200);
            if (apiLogs.Count > 0)
            {
                lock (_consoleLock)
                {
                    // Merge server ring buffer after local Rust/supervisor boot lines cleanly.
                    HashSet<string> existing = new HashSet<string>(_consoleBuffer);
                    foreach (string line in apiLogs)
                    {
                        if (!existing.Contains(line))
                        {
                            _consoleBuffer.Add(line);
                            existing.Add(line);
                        }
                    }
                    if (_consoleBuffer.Count > 800)
                    {
                        _consoleBuffer.RemoveRange(0, _consoleBuffer.Count - 800);
                    }
                }
                if (_activeTab == 6) RenderConsole();
            }
        }

        private void RenderConsole()
        {
            List<string> snapshot;
            lock (_consoleLock)
            {
                snapshot = new List<string>(_consoleBuffer);
            }
            string filter = (_consoleView.FilterInput.Text ?? string.Empty).Trim();
            if (!string.IsNullOrEmpty(filter))
            {
                snapshot = snapshot.Where(delegate(string l) { return l.IndexOf(filter, StringComparison.OrdinalIgnoreCase) >= 0; }).ToList();
            }
            string joined = string.Join(Environment.NewLine, snapshot.ToArray());
            if (joined == _lastConsoleRendered) return;
            _lastConsoleRendered = joined;
            _consoleView.LogBox.Text = joined;
            if (_consoleView.AutoScrollCheck.IsChecked == true)
            {
                _consoleView.LogBox.ScrollToEnd();
            }
        }

        private string ActiveOutputDir()
        {
            string custom = _quickView.OutputDirInput.Text;
            if (!string.IsNullOrWhiteSpace(custom)) return custom.Trim();
            return _supervisor.DefaultDownloadsDir;
        }

        private static string NullIfEmpty(string s)
        {
            return string.IsNullOrWhiteSpace(s) ? null : s.Trim();
        }

        private static int ParseIntClamped(string s, int fallback, int min, int max)
        {
            int v;
            if (!int.TryParse(s, out v)) v = fallback;
            if (v < min) v = min;
            if (v > max) v = max;
            return v;
        }

        private static string PickFolder(string initialDir)
        {
            using (System.Windows.Forms.FolderBrowserDialog dlg = new System.Windows.Forms.FolderBrowserDialog())
            {
                dlg.Description = "Select Download Directory";
                if (!string.IsNullOrWhiteSpace(initialDir) && Directory.Exists(initialDir))
                {
                    dlg.SelectedPath = initialDir;
                }
                if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK)
                {
                    return dlg.SelectedPath;
                }
            }
            return null;
        }

        private static string PickFile(string filter)
        {
            using (System.Windows.Forms.OpenFileDialog dlg = new System.Windows.Forms.OpenFileDialog())
            {
                dlg.Filter = filter;
                if (dlg.ShowDialog() == System.Windows.Forms.DialogResult.OK)
                {
                    return dlg.FileName;
                }
            }
            return null;
        }

        private void OpenFolderInExplorer(string dir)
        {
            try
            {
                if (!Directory.Exists(dir)) Directory.CreateDirectory(dir);
                Process.Start(new ProcessStartInfo("explorer.exe", "\"" + dir + "\"") { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                ShowToast("Could not open folder: " + ex.Message, Theme.Bad);
            }
        }

        private void RevealFileInExplorer(string fullPath)
        {
            try
            {
                if (File.Exists(fullPath))
                {
                    Process.Start(new ProcessStartInfo("explorer.exe", "/select,\"" + fullPath + "\"") { UseShellExecute = true });
                }
                else
                {
                    OpenFolderInExplorer(System.IO.Path.GetDirectoryName(fullPath));
                }
            }
            catch (Exception ex)
            {
                ShowToast("Could not reveal file: " + ex.Message, Theme.Bad);
            }
        }

        private void PlayMediaNative(string fullPath)
        {
            try
            {
                if (!File.Exists(fullPath)) { ShowToast("File not found on disk.", Theme.Bad); return; }
                // Prefer ffplay if installed; otherwise open with the OS default native media player (never a browser).
                string ffplay = FindOnPath("ffplay.exe");
                if (!string.IsNullOrEmpty(ffplay))
                {
                    ProcessStartInfo psi = new ProcessStartInfo(ffplay, "-autoexit -window_title \"" + System.IO.Path.GetFileName(fullPath) + "\" \"" + fullPath + "\"");
                    psi.UseShellExecute = false;
                    psi.CreateNoWindow = true;
                    Process.Start(psi);
                }
                else
                {
                    Process.Start(new ProcessStartInfo(fullPath) { UseShellExecute = true });
                }
            }
            catch (Exception ex)
            {
                ShowToast("Playback failed: " + ex.Message, Theme.Bad);
            }
        }

        private static string FindOnPath(string exe)
        {
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
            string[] dirs = pathEnv.Split(';');
            foreach (string d in dirs)
            {
                if (string.IsNullOrWhiteSpace(d)) continue;
                try
                {
                    string cand = System.IO.Path.Combine(d.Trim(), exe);
                    if (File.Exists(cand)) return cand;
                }
                catch { }
            }
            return null;
        }

        private void ShowToast(string message, Brush accent)
        {
            _toastText.Text = message;
            _toastBorder.BorderBrush = accent;
            _toastBorder.Visibility = Visibility.Visible;
            _toastTimer.Stop();
            _toastTimer.Start();
        }

        private void FireForget(Task task)
        {
            if (task == null) return;
            task.ContinueWith(delegate(Task t)
            {
                if (t.Exception != null)
                {
                    string msg = t.Exception.GetBaseException().Message;
                    Dispatcher.BeginInvoke(new Action(delegate { ShowToast("Error: " + msg, Theme.Bad); }));
                }
            }, TaskContinuationOptions.OnlyOnFaulted);
        }

        protected override void OnClosed(EventArgs e)
        {
            _pollTimer.Stop();
            _toastTimer.Stop();
            _lifetimeCts.Cancel();
            _supervisor.Dispose();
            base.OnClosed(e);
        }
    }
}
