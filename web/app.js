// Universal Video Downloader Studio - Web Client Engine
// Adheres strictly to the Console theme, live telemetry and 4-state data views

document.addEventListener('DOMContentLoaded', () => {
  // Elements
  const downloadForm = document.getElementById('downloadForm');
  const urlInput = document.getElementById('urlInput');
  const urlCountDisplay = document.getElementById('urlCountDisplay');
  const pasteClipboardBtn = document.getElementById('pasteClipboardBtn');
  const clearInputBtn = document.getElementById('clearInputBtn');
  const probeSeriesBtn = document.getElementById('probeSeriesBtn');
  const inspectFormatsBtn = document.getElementById('inspectFormatsBtn');

  // Format & Controls
  const btnFormatMp4 = document.getElementById('btnFormatMp4');
  const btnFormatMp3 = document.getElementById('btnFormatMp3');
  const resolutionGroup = document.getElementById('resolutionGroup');
  const resolutionSelect = document.getElementById('resolutionSelect');
  const subtitlesGroup = document.getElementById('subtitlesGroup');
  const embedSubtitlesCheck = document.getElementById('embedSubtitlesCheck');
  const workersRange = document.getElementById('workersRange');
  const workersDisplay = document.getElementById('workersDisplay');
  const outputDirInput = document.getElementById('outputDirInput');
  const browseDirBtn = document.getElementById('browseDirBtn');
  const resetDirBtn = document.getElementById('resetDirBtn');
  const subfolderInput = document.getElementById('subfolderInput');
  const cookiesBrowserSelect = document.getElementById('cookiesBrowserSelect');
  const openBrowserBtn = document.getElementById('openBrowserBtn');
  const cookieFileGroup = document.getElementById('cookieFileGroup');
  const cookieFileInput = document.getElementById('cookieFileInput');
  const browseCookieFileBtn = document.getElementById('browseCookieFileBtn');
  const refererInput = document.getElementById('refererInput');
  const snifferModeSelect = document.getElementById('snifferModeSelect');
  const submitDownloadBtn = document.getElementById('submitDownloadBtn');
  const btnSpinner = document.getElementById('btnSpinner');
  const btnSubmitText = document.getElementById('btnSubmitText');
  const btnSubmitIcon = document.getElementById('btnSubmitIcon');

  // Series panel
  const seriesPanel = document.getElementById('seriesPanel');
  const seriesBadge = document.getElementById('seriesBadge');
  const seriesDetailsText = document.getElementById('seriesDetailsText');
  const scopeSingle = document.getElementById('scopeSingle');
  const scopeSeason = document.getElementById('scopeSeason');
  const scopeAllSeasonsChip = document.getElementById('scopeAllSeasonsChip');
  const scopeAllSeasons = document.getElementById('scopeAllSeasons');
  const scopeRange = document.getElementById('scopeRange');
  const seriesRangeRow = document.getElementById('seriesRangeRow');
  const rangeStart = document.getElementById('rangeStart');
  const rangeEnd = document.getElementById('rangeEnd');

  // Header and Telemetry
  const engineStatusChip = document.getElementById('engineStatusChip');
  const engineStatusText = document.getElementById('engineStatusText');
  const openFolderBtn = document.getElementById('openFolderBtn');
  const cleanupBtn = document.getElementById('cleanupBtn');
  const toggleConsoleBtn = document.getElementById('toggleConsoleBtn');

  const metricTotalFiles = document.getElementById('metricTotalFiles');
  const metricTotalSize = document.getElementById('metricTotalSize');
  const metricDiskFree = document.getElementById('metricDiskFree');
  const metricDiskPercent = document.getElementById('metricDiskPercent');
  const metricActiveTasks = document.getElementById('metricActiveTasks');
  const metricIncomplete = document.getElementById('metricIncomplete');
  const metricIncompleteLabel = document.getElementById('metricIncompleteLabel');

  // Preview elements
  const previewEmptyState = document.getElementById('previewEmptyState');
  const previewPosterImg = document.getElementById('previewPosterImg');
  const previewTitleText = document.getElementById('previewTitleText');
  const previewUploaderTag = document.getElementById('previewUploaderTag');
  const previewDurationTag = document.getElementById('previewDurationTag');
  const previewTypeTag = document.getElementById('previewTypeTag');
  const previewStatusBadge = document.getElementById('previewStatusBadge');

  // Console elements
  const consoleDrawer = document.getElementById('consoleDrawer');
  const consoleLogs = document.getElementById('consoleLogs');
  const clearLogsBtn = document.getElementById('clearLogsBtn');
  const copyLogsBtn = document.getElementById('copyLogsBtn');

  // Queue elements
  const queueSection = document.getElementById('queueSection');
  const queueList = document.getElementById('queueList');
  const queueCountBadge = document.getElementById('queueCountBadge');

  // Library elements
  const libraryTableBody = document.getElementById('libraryTableBody');
  const librarySearchInput = document.getElementById('librarySearchInput');
  const filterButtons = document.querySelectorAll('.btn-filter');
  const refreshLibraryBtn = document.getElementById('refreshLibraryBtn');

  // Modals
  const mediaPlayerModal = document.getElementById('mediaPlayerModal');
  const playerModalTitle = document.getElementById('playerModalTitle');
  const playerModalBody = document.getElementById('playerModalBody');
  const playerFileMeta = document.getElementById('playerFileMeta');
  const playerDirectLink = document.getElementById('playerDirectLink');
  const closePlayerModalBtn = document.getElementById('closePlayerModalBtn');

  const formatInspectorModal = document.getElementById('formatInspectorModal');
  const formatTableBody = document.getElementById('formatTableBody');
  const closeFormatModalBtn = document.getElementById('closeFormatModalBtn');

  const toastShelf = document.getElementById('toastShelf');

  // State
  let currentFormat = 'mp4';
  let activeLibraryFilter = 'all';
  let cachedLibrary = [];
  let detectedSeriesPattern = null;
  let metadataTimer = null;
  let defaultDownloadsDir = '';
  const knownActiveTasks = new Set();

  function getActiveOutputDirQuery() {
    const val = outputDirInput && outputDirInput.value ? outputDirInput.value.trim() : '';
    if (val && val !== defaultDownloadsDir) {
      return `output_dir=${encodeURIComponent(val)}`;
    }
    return '';
  }

  function appendOutputDirParam(baseUrl) {
    const q = getActiveOutputDirQuery();
    if (!q) return baseUrl;
    return baseUrl + (baseUrl.includes('?') ? '&' : '?') + q;
  }

  // =========================================================================
  // Format & Location Handlers
  // =========================================================================

  // Browse Directory Picker (Native OS Dialog via Local Server)
  if (browseDirBtn) {
    browseDirBtn.addEventListener('click', async () => {
      browseDirBtn.disabled = true;
      try {
        const res = await fetch('/api/select-folder', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ initial_dir: outputDirInput.value || defaultDownloadsDir || null })
        });
        const data = await res.json();
        if (data.success && data.path) {
          outputDirInput.value = data.path;
          showToast('Destination set to: ' + data.path, 'ok');
          fetchStats();
          fetchLibrary();
        }
      } catch (err) {
        showToast('Could not open folder picker: ' + err.message, 'bad');
      } finally {
        browseDirBtn.disabled = false;
      }
    });
  }

  // Reset to Default Downloads Directory
  if (resetDirBtn) {
    resetDirBtn.addEventListener('click', () => {
      if (defaultDownloadsDir) {
        outputDirInput.value = defaultDownloadsDir;
        showToast('Reset destination to default downloads directory', 'ok');
        fetchStats();
        fetchLibrary();
      }
    });
  }

  function updateBrowserActionVisibility() {
    if (!cookiesBrowserSelect) return;
    const val = cookiesBrowserSelect.value;
    if (cookieFileGroup) {
      cookieFileGroup.hidden = (val !== 'file');
    }
    if (openBrowserBtn) {
      const showLaunch = Boolean(val && val !== 'file');
      openBrowserBtn.hidden = !showLaunch;
      if (showLaunch) {
        const label = val.charAt(0).toUpperCase() + val.slice(1);
        openBrowserBtn.textContent = `Open ${label}`;
      }
    }
  }

  // Cookie Authentication Source Selector
  if (cookiesBrowserSelect) {
    cookiesBrowserSelect.addEventListener('change', updateBrowserActionVisibility);
    updateBrowserActionVisibility();
  }

  if (openBrowserBtn) {
    openBrowserBtn.addEventListener('click', async () => {
      const browser = cookiesBrowserSelect ? cookiesBrowserSelect.value : '';
      if (!browser || browser === 'file') return;
      const urls = parseUrls(urlInput.value);
      const targetUrl = urls.length ? urls[0] : null;
      openBrowserBtn.disabled = true;
      try {
        const res = await fetch('/api/open-browser', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ browser, url: targetUrl })
        });
        const data = await res.json();
        showToast(data.message || `Launched ${browser}`, data.success ? 'ok' : 'bad');
      } catch (err) {
        showToast('Failed to open browser: ' + err.message, 'bad');
      } finally {
        openBrowserBtn.disabled = false;
      }
    });
  }

  // Browse Cookie File (Native OS File Dialog)
  if (browseCookieFileBtn) {
    browseCookieFileBtn.addEventListener('click', async () => {
      browseCookieFileBtn.disabled = true;
      try {
        const res = await fetch('/api/select-file', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ initial_dir: outputDirInput.value || null })
        });
        const data = await res.json();
        if (data.success && data.path) {
          cookieFileInput.value = data.path;
          showToast('Cookie file loaded: ' + data.path, 'ok');
        }
      } catch (err) {
        showToast('Could not open file picker: ' + err.message, 'bad');
      } finally {
        browseCookieFileBtn.disabled = false;
      }
    });
  }

  btnFormatMp4.addEventListener('click', () => {
    currentFormat = 'mp4';
    btnFormatMp4.classList.add('active');
    btnFormatMp4.setAttribute('aria-checked', 'true');
    btnFormatMp3.classList.remove('active');
    btnFormatMp3.setAttribute('aria-checked', 'false');
    resolutionGroup.hidden = false;
    subtitlesGroup.hidden = false;
  });

  btnFormatMp3.addEventListener('click', () => {
    currentFormat = 'mp3';
    btnFormatMp3.classList.add('active');
    btnFormatMp3.setAttribute('aria-checked', 'true');
    btnFormatMp4.classList.remove('active');
    btnFormatMp4.setAttribute('aria-checked', 'false');
    resolutionGroup.hidden = true;
    subtitlesGroup.hidden = true;
  });

  workersRange.addEventListener('input', (e) => {
    workersDisplay.textContent = e.target.value;
  });

  // Series Scope Radio handlers
  function updateSeriesScopeView() {
    seriesRangeRow.hidden = !scopeRange.checked;
  }
  scopeSingle.addEventListener('change', updateSeriesScopeView);
  scopeSeason.addEventListener('change', updateSeriesScopeView);
  if (scopeAllSeasons) {
    scopeAllSeasons.addEventListener('change', updateSeriesScopeView);
  }
  scopeRange.addEventListener('change', updateSeriesScopeView);

  // =========================================================================
  // URL Input Monitoring & Metadata Preview
  // =========================================================================

  function parseUrls(text) {
    if (!text || !text.trim()) return [];
    const trimmed = text.trim();
    const lower = trimmed.toLowerCase();
    // If it's a curl command, treat as 1 command
    if (lower.startsWith('curl ') || lower.startsWith('curl.exe ')) {
      return [trimmed];
    }
    return trimmed
      .split(/[,\s\n\r\t]+/)
      .map(u => u.trim())
      .filter(u => u.length > 0 && (u.startsWith('http://') || u.startsWith('https://') || u.includes('.')));
  }

  urlInput.addEventListener('input', () => {
    // Reset stale series pattern whenever URL input changes
    detectedSeriesPattern = null;
    seriesPanel.hidden = true;
    if (scopeAllSeasonsChip) scopeAllSeasonsChip.hidden = true;

    const rawVal = urlInput.value.trim();
    const rawLower = rawVal.toLowerCase();
    if (rawLower.startsWith('curl ') || rawLower.startsWith('curl.exe ')) {
      clearTimeout(metadataTimer);
      urlCountDisplay.textContent = '🌐 DevTools cURL command detected';
      previewTitleText.textContent = 'Browser DevTools cURL Command';
      previewUploaderTag.textContent = 'source: cURL session';
      previewDurationTag.textContent = 'headers included';
      previewTypeTag.textContent = 'stream/manifest';
      previewStatusBadge.textContent = 'cURL ready';
      previewStatusBadge.className = 'chip chip-cool';
      return;
    }

    const urls = parseUrls(urlInput.value);
    urlCountDisplay.textContent = `${urls.length} item${urls.length === 1 ? '' : 's'} detected`;

    // Debounce metadata & passive series check if single URL
    clearTimeout(metadataTimer);
    if (urls.length === 1) {
      const singleUrl = urls[0];
      metadataTimer = setTimeout(() => {
        fetchMetadata(singleUrl);
        probeSeriesUrl(singleUrl, true);
      }, 700);
    } else if (urls.length > 1) {
      seriesPanel.hidden = true;
      detectedSeriesPattern = null;
      previewTitleText.textContent = `Batch of ${urls.length} media targets queued`;
      previewUploaderTag.textContent = `targets: ${urls.length}`;
      previewDurationTag.textContent = 'batch';
      previewTypeTag.textContent = 'multi-queue · auto-series';
      previewStatusBadge.textContent = 'batch ready';
      previewStatusBadge.className = 'chip chip-cool';
    } else {
      resetPreview();
    }
  });

  pasteClipboardBtn.addEventListener('click', async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (text) {
        urlInput.value = text.trim();
        urlInput.dispatchEvent(new Event('input'));
        showToast('Pasted from clipboard', 'ok');
      }
    } catch {
      showToast('Unable to read clipboard automatically', 'bad');
    }
  });

  clearInputBtn.addEventListener('click', () => {
    urlInput.value = '';
    urlInput.dispatchEvent(new Event('input'));
    resetPreview();
    seriesPanel.hidden = true;
    detectedSeriesPattern = null;
  });

  // =========================================================================
  // Metadata & Series Probing
  // =========================================================================

  async function fetchMetadata(targetUrl) {
    previewStatusBadge.textContent = 'querying…';
    previewStatusBadge.className = 'chip chip-cool';

    try {
      const isCookieFile = cookiesBrowserSelect && cookiesBrowserSelect.value === 'file';
      const metaPayload = {
        url: targetUrl,
        cookies_browser: isCookieFile ? null : ((cookiesBrowserSelect && cookiesBrowserSelect.value) || null),
        cookie_file: isCookieFile ? ((cookieFileInput && cookieFileInput.value.trim()) || null) : null,
        referer: (refererInput && refererInput.value.trim()) ? refererInput.value.trim() : null
      };
      const res = await fetch('/api/metadata', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(metaPayload)
      });
      const data = await res.json();

      if (data.success) {
        previewTitleText.textContent = data.title;
        previewUploaderTag.textContent = data.uploader ? `by: ${data.uploader}` : 'by: unknown';
        previewDurationTag.textContent = data.duration ? `duration: ${formatDuration(data.duration)}` : 'duration: --';
        previewTypeTag.textContent = `type: ${data.content_type || 'video'}`;
        previewStatusBadge.textContent = 'ready';
        previewStatusBadge.className = 'chip chip-cool';

        if (data.thumbnail) {
          previewPosterImg.src = data.thumbnail;
          previewPosterImg.hidden = false;
          previewEmptyState.hidden = true;
        } else {
          resetPoster();
        }
      } else {
        previewStatusBadge.textContent = 'idle';
        previewStatusBadge.className = 'chip chip-idle';
      }
    } catch {
      previewStatusBadge.textContent = 'idle';
      previewStatusBadge.className = 'chip chip-idle';
    }
  }

  function resetPreview() {
    previewTitleText.textContent = 'Waiting for media input';
    previewUploaderTag.textContent = 'source: --';
    previewDurationTag.textContent = 'duration: --';
    previewTypeTag.textContent = 'type: --';
    previewStatusBadge.textContent = 'idle';
    previewStatusBadge.className = 'chip chip-idle';
    resetPoster();
  }

  function resetPoster() {
    previewPosterImg.hidden = true;
    previewEmptyState.hidden = false;
  }

  function formatDuration(sec) {
    const s = Math.floor(sec % 60);
    const m = Math.floor((sec / 60) % 60);
    const h = Math.floor(sec / 3600);
    if (h > 0) {
      return `${h}h ${m}m`;
    }
    return `${m}m ${s}s`;
  }

  async function probeSeriesUrl(targetUrl, silent = false) {
    if (!targetUrl) return;
    if (!silent) {
      probeSeriesBtn.disabled = true;
      showToast('Probing URL structure and episodes…', 'normal');
    }

    try {
      const res = await fetch('/api/probe-series', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: targetUrl })
      });
      const data = await res.json();

      if (data.detected) {
        detectedSeriesPattern = data;
        seriesPanel.hidden = false;
        const seasons = Array.isArray(data.seasons) ? data.seasons : [];
        const seasonSuffix = seasons.length > 1 ? ` · ${seasons.length} seasons` : '';
        seriesBadge.textContent = `S${data.season_num || 1} · ${data.total_detected} eps${seasonSuffix}`;
        let details = `Detected "${data.series_title || 'Series'}" (Season ${data.season_num || 1}, Episodes ${data.start_ep} to ${data.end_ep}).`;
        if (seasons.length > 1) {
          const breakdown = seasons
            .map((s) => `S${s.season_num} (${s.episode_count ?? (s.end_ep - s.start_ep + 1)} eps)`)
            .join(', ');
          details += ` Seasons: ${breakdown}.`;
        }
        seriesDetailsText.textContent = details;
        rangeStart.value = data.start_ep;
        rangeEnd.value = data.end_ep;
        if (scopeAllSeasonsChip) {
          scopeAllSeasonsChip.hidden = !data.has_multi_seasons;
        }
        if (!silent) {
          showToast(`Detected series: ${data.total_detected} episodes found!`, 'ok');
        }
      } else {
        seriesPanel.hidden = true;
        if (!silent) {
          showToast(data.message || 'No series pattern detected for this URL', 'normal');
        }
      }
    } catch (err) {
      if (!silent) {
        showToast('Series probe failed: ' + err.message, 'bad');
      }
    } finally {
      if (!silent) {
        probeSeriesBtn.disabled = false;
      }
    }
  }

  probeSeriesBtn.addEventListener('click', () => {
    const urls = parseUrls(urlInput.value);
    if (!urls.length) {
      showToast('Enter a URL to probe for series episodes', 'bad');
      return;
    }
    probeSeriesUrl(urls[0], false);
  });

  inspectFormatsBtn.addEventListener('click', async () => {
    const urls = parseUrls(urlInput.value);
    if (!urls.length) {
      showToast('Enter a URL to inspect format streams', 'bad');
      return;
    }

    inspectFormatsBtn.disabled = true;
    showToast('Querying available video/audio streams…', 'normal');

    try {
      const isCookieFile = cookiesBrowserSelect.value === 'file';
      const res = await fetch('/api/inspect-formats', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: urls[0],
          cookies_browser: isCookieFile ? null : (cookiesBrowserSelect.value || null),
          cookie_file: isCookieFile ? (cookieFileInput.value.trim() || null) : null,
          referer: (refererInput && refererInput.value.trim()) ? refererInput.value.trim() : null
        })
      });
      const data = await res.json();

      if (data.success && data.formats && data.formats.length) {
        renderFormatTable(data.formats);
        formatInspectorModal.hidden = false;
      } else {
        showToast(data.error || 'No formats returned for this URL', 'bad');
      }
    } catch (err) {
      showToast('Format inspection failed: ' + err.message, 'bad');
    } finally {
      inspectFormatsBtn.disabled = false;
    }
  });

  function renderFormatTable(formats) {
    formatTableBody.innerHTML = '';
    formats.forEach(f => {
      const tr = document.createElement('tr');
      const details = f.note || [f.vcodec !== 'none' ? f.vcodec : null, f.acodec !== 'none' ? f.acodec : null].filter(Boolean).join(' / ') || '--';
      tr.innerHTML = `
        <td class="measured">${escapeHtml(f.format_id || '--')}</td>
        <td><span class="chip chip-neutral">${escapeHtml(f.ext || '--')}</span></td>
        <td class="measured">${escapeHtml(f.resolution || (f.height ? f.height + 'p' : 'audio only'))}</td>
        <td>${escapeHtml(details)}</td>
      `;
      formatTableBody.appendChild(tr);
    });
  }

  closeFormatModalBtn.addEventListener('click', () => {
    formatInspectorModal.hidden = true;
  });

  if (formatInspectorModal) {
    formatInspectorModal.addEventListener('click', (e) => {
      if (e.target === formatInspectorModal) {
        formatInspectorModal.hidden = true;
      }
    });
  }

  // =========================================================================
  // Download Form Submission
  // =========================================================================

  downloadForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const urls = parseUrls(urlInput.value);
    if (!urls.length) {
      showToast('Please enter at least one valid video URL', 'bad');
      return;
    }

    submitDownloadBtn.disabled = true;
    btnSpinner.hidden = false;
    btnSubmitIcon.hidden = true;
    btnSubmitText.textContent = 'Dispatching…';

    let selectedScope = 'single';
    if (scopeSeason.checked) selectedScope = 'season';
    else if (scopeAllSeasons && scopeAllSeasons.checked) selectedScope = 'all_seasons';
    else if (scopeRange.checked) selectedScope = 'range';

    const isCookieFile = cookiesBrowserSelect.value === 'file';

    const rawStart = parseInt(rangeStart.value, 10);
    const rawEnd = parseInt(rangeEnd.value, 10);

    const payload = {
      urls: urlInput.value.trim(),
      format: currentFormat,
      max_resolution: resolutionSelect.value ? parseInt(resolutionSelect.value, 10) : null,
      workers: parseInt(workersRange.value, 10) || 3,
      output_dir: (outputDirInput && outputDirInput.value.trim()) ? outputDirInput.value.trim() : null,
      subfolder: subfolderInput.value.trim() || null,
      embed_subtitles: embedSubtitlesCheck.checked,
      cookies_browser: isCookieFile ? null : (cookiesBrowserSelect.value || null),
      cookie_file: isCookieFile ? (cookieFileInput.value.trim() || null) : null,
      referer: (refererInput && refererInput.value.trim()) ? refererInput.value.trim() : null,
      browser_mode: snifferModeSelect ? snifferModeSelect.value : 'auto',
      series_scope: (!seriesPanel.hidden && detectedSeriesPattern) ? selectedScope : null,
      range_start: (!seriesPanel.hidden && selectedScope === 'range' && !Number.isNaN(rawStart)) ? rawStart : null,
      range_end: (!seriesPanel.hidden && selectedScope === 'range' && !Number.isNaN(rawEnd)) ? rawEnd : null
    };

    try {
      const res = await fetch('/api/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();

      if (res.ok && data.success) {
        showToast(`Task ${data.task_id} queued (${data.urls_count} targets)`, 'ok');
        fetchTasks();
        fetchLogs();
      } else {
        showToast(data.detail || data.message || 'Download request rejected', 'bad');
      }
    } catch (err) {
      showToast('Connection error: ' + err.message, 'bad');
    } finally {
      submitDownloadBtn.disabled = false;
      btnSpinner.hidden = true;
      btnSubmitIcon.hidden = false;
      btnSubmitText.textContent = 'Start download';
    }
  });

  // =========================================================================
  // Real-Time Telemetry & Stats
  // =========================================================================

  async function fetchStats() {
    try {
      const res = await fetch(appendOutputDirParam('/api/stats'));
      if (!res.ok) throw new Error('Telemetry offline');
      const data = await res.json();

      metricTotalFiles.textContent = data.total_files || 0;
      metricTotalSize.textContent = data.total_size_formatted || '0 B';
      metricDiskFree.textContent = (data.disk && data.disk.free_formatted) ? data.disk.free_formatted : '-- GB';
      metricDiskPercent.textContent = (data.disk && data.disk.used_percent !== undefined)
        ? `${data.disk.used_percent}% storage used`
        : 'Free capacity';

      metricActiveTasks.textContent = data.active_tasks || 0;
      metricIncomplete.textContent = data.incomplete_files || 0;
      metricIncompleteLabel.textContent = data.incomplete_files > 0
        ? `${data.incomplete_files} fragments to clean`
        : 'clean cache';

      engineStatusChip.className = 'status-chip';
      const ind = engineStatusChip.querySelector('.status-indicator');
      if (ind) ind.className = 'status-indicator online';
      engineStatusText.textContent = 'engine online';
    } catch {
      engineStatusText.textContent = 'offline';
      const ind = engineStatusChip.querySelector('.status-indicator');
      if (ind) ind.className = 'status-indicator offline';
    }
  }

  // =========================================================================
  // Live Tasks Queue
  // =========================================================================

  async function fetchTasks() {
    try {
      const res = await fetch('/api/tasks');
      if (!res.ok) return;
      const data = await res.json();
      const tasks = data.tasks || [];

      const active = tasks.filter(t => t.status === 'running' || t.status === 'queued' || t.status === 'cancelling');
      const recentFinished = tasks.filter(t => t.status !== 'running' && t.status !== 'queued' && t.status !== 'cancelling').slice(0, 5);

      let anyFinishedJustNow = false;
      tasks.forEach(t => {
        const isActive = (t.status === 'running' || t.status === 'queued' || t.status === 'cancelling');
        if (isActive) {
          knownActiveTasks.add(t.id);
        } else if (knownActiveTasks.has(t.id)) {
          knownActiveTasks.delete(t.id);
          anyFinishedJustNow = true;
          const summary = t.summary || {};
          if (t.status === 'completed') {
            showToast(`Task ${t.id} completed (${summary.successful || 1} downloaded)`, 'ok');
          } else if (t.status === 'partial') {
            const fragNote = summary.partial_fragments ? ` (${summary.partial_fragments} incomplete stream)` : '';
            showToast(`Task ${t.id} finished with issues${fragNote}`, 'bad');
          } else if (t.status === 'cancelled') {
            showToast(`Task ${t.id} cancelled`, 'normal');
          } else {
            const firstErr = (t.results && t.results[0] && t.results[0].message) || t.error || 'Download failed';
            showToast(`Task ${t.id} failed: ${String(firstErr).slice(0, 120)}`, 'bad');
          }
        }
      });

      if (anyFinishedJustNow) {
        fetchLibrary();
        fetchStats();
      }

      const displayTasks = [...active, ...recentFinished];
      if (displayTasks.length > 0) {
        queueSection.hidden = false;
        queueCountBadge.textContent = active.length > 0 ? `${active.length} active` : `${recentFinished.length} recent`;
        renderQueue(displayTasks);
      } else {
        queueSection.hidden = true;
      }
    } catch {
      // quiet fail on telemetry
    }
  }

  function renderQueue(tasksList) {
    queueList.innerHTML = '';
    tasksList.forEach(task => {
      const completed = task.completed_count || 0;
      const total = (task.urls && task.urls.length) ? task.urls.length : 1;
      const isActive = (task.status === 'running' || task.status === 'queued' || task.status === 'cancelling');

      let pct = Math.min(1, completed / total);
      let statusLabel = `${task.status} (${completed}/${total})`;
      if (isActive && task.progress && typeof task.progress.percent === 'number') {
        const itemPct = task.progress.percent / 100.0;
        pct = Math.min(1, (completed + itemPct) / total);
        const fragInfo = (task.progress.fragment_index && task.progress.fragment_count)
          ? ` · frag ${task.progress.fragment_index}/${task.progress.fragment_count}`
          : '';
        statusLabel = `${task.status} (${Math.round(pct * 100)}%${fragInfo})`;
      }

      const chipClass = task.status === 'completed'
        ? 'chip-ok'
        : (task.status === 'failed' || task.status === 'partial')
          ? 'chip-bad'
          : (task.status === 'running' ? 'chip-cool' : 'chip-neutral');

      let detailMsg = '';
      if (!isActive && task.status !== 'completed') {
        const failRes = (task.results || []).find(r => !r.success && r.message);
        detailMsg = (failRes && failRes.message) || task.error || '';
      }

      const item = document.createElement('div');
      item.className = 'queue-item';
      item.innerHTML = `
        <div class="queue-item-header">
          <span class="queue-target">${escapeHtml((task.urls && task.urls[0]) || 'Task ' + task.id)}</span>
          <div class="table-actions">
            <span class="chip ${chipClass}">
              ${escapeHtml(statusLabel)}
            </span>
            ${isActive ? `<button type="button" class="btn btn-ghost btn-xs cancel-task-btn" data-task-id="${escapeHtml(task.id)}">Stop</button>` : ''}
          </div>
        </div>
        <div class="progress-track">
          <div class="progress-fill" style="--progress: ${pct};"></div>
        </div>
        ${detailMsg ? `<div class="telemetry-meta" style="margin-top: 4px;">${escapeHtml(detailMsg.slice(0, 220))}</div>` : ''}
      `;
      queueList.appendChild(item);
    });

    queueList.querySelectorAll('.cancel-task-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const tid = btn.getAttribute('data-task-id');
        btn.disabled = true;
        try {
          await fetch(`/api/tasks/${encodeURIComponent(tid)}/cancel`, { method: 'POST' });
          showToast(`Stopping task ${tid}…`, 'normal');
          fetchTasks();
        } catch (err) {
          showToast('Cancel failed: ' + err.message, 'bad');
        }
      });
    });
  }

  // =========================================================================
  // Live Console Logs
  // =========================================================================

  async function fetchLogs() {
    try {
      const res = await fetch('/api/logs?limit=80');
      if (!res.ok) return;
      const data = await res.json();
      if (data.logs && data.logs.length) {
        const isNearBottom = consoleLogs.scrollHeight - consoleLogs.scrollTop - consoleLogs.clientHeight < 60;
        consoleLogs.innerHTML = data.logs.map(line => `<div class="console-line">${escapeHtml(line)}</div>`).join('');
        if (isNearBottom) {
          consoleLogs.scrollTop = consoleLogs.scrollHeight;
        }
      }
    } catch {
      // quiet
    }
  }

  clearLogsBtn.addEventListener('click', () => {
    consoleLogs.innerHTML = '<div class="console-line">[00:00:00] Logs cleared locally.</div>';
  });

  copyLogsBtn.addEventListener('click', () => {
    const text = consoleLogs.innerText;
    navigator.clipboard.writeText(text).then(() => {
      showToast('Logs copied to clipboard', 'ok');
    });
  });

  toggleConsoleBtn.addEventListener('click', () => {
    consoleDrawer.hidden = !consoleDrawer.hidden;
  });

  // =========================================================================
  // Downloads Library & Player
  // =========================================================================

  async function fetchLibrary() {
    try {
      const query = librarySearchInput.value.trim();
      let url = '/api/downloads';
      const params = new URLSearchParams();
      if (activeLibraryFilter !== 'all') params.append('filter_type', activeLibraryFilter);
      if (query) params.append('search', query);
      if ([...params].length) url += '?' + params.toString();
      url = appendOutputDirParam(url);

      const res = await fetch(url);
      if (!res.ok) throw new Error('Library read error');
      const data = await res.json();
      cachedLibrary = data.downloads || [];
      renderLibrary(cachedLibrary);
    } catch (err) {
      libraryTableBody.innerHTML = `
        <tr class="state-row">
          <td colspan="5" class="state-cell">Failed to read downloads: ${escapeHtml(err.message)}</td>
        </tr>
      `;
    }
  }

  function renderLibrary(items) {
    if (!items.length) {
      libraryTableBody.innerHTML = `
        <tr class="state-row">
          <td colspan="5" class="state-cell">No completed downloads found in storage directory.</td>
        </tr>
      `;
      return;
    }

    libraryTableBody.innerHTML = '';
    items.forEach(file => {
      const tr = document.createElement('tr');
      const isAudio = file.type === 'audio';

      tr.innerHTML = `
        <td>
          <span class="table-file-name" title="${escapeHtml(file.name)}">
            ${escapeHtml(file.name)}
          </span>
        </td>
        <td>
          <span class="chip ${isAudio ? 'chip-neutral' : 'chip-cool'}">
            ${isAudio ? 'MP3' : 'MP4'}
          </span>
        </td>
        <td class="measured">${escapeHtml(file.size_formatted || '--')}</td>
        <td class="measured">${escapeHtml(formatDate(file.modified_at))}</td>
        <td class="cell-align-right">
          <div class="table-actions">
            <button type="button" class="btn btn-outline btn-xs play-file-btn" data-path="${escapeHtml(file.relative_path)}" data-type="${escapeHtml(file.type)}" data-ext="${escapeHtml(file.extension || '')}" data-name="${escapeHtml(file.name)}" data-size="${escapeHtml(file.size_formatted)}">
              ▶ Play
            </button>
            <a href="${escapeHtml(file.stream_url)}" class="btn btn-ghost btn-xs" download title="Direct stream download">
              Download
            </a>
            <button type="button" class="btn btn-ghost btn-xs delete-file-btn" data-path="${escapeHtml(file.relative_path)}" data-name="${escapeHtml(file.name)}" title="Delete file">
              ✕
            </button>
          </div>
        </td>
      `;
      libraryTableBody.appendChild(tr);
    });

    // Attach Play Handlers
    document.querySelectorAll('.play-file-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        openPlayerModal({
          name: btn.getAttribute('data-name'),
          type: btn.getAttribute('data-type'),
          ext: btn.getAttribute('data-ext'),
          relativePath: btn.getAttribute('data-path'),
          size: btn.getAttribute('data-size')
        });
      });
    });

    // Attach Delete Handlers
    document.querySelectorAll('.delete-file-btn').forEach(btn => {
      btn.addEventListener('click', async () => {
        const filePath = btn.getAttribute('data-path');
        const fileName = btn.getAttribute('data-name');
        if (confirm(`Permanently delete "${fileName}"?`)) {
          try {
            const delUrl = appendOutputDirParam(`/api/downloads/${encodeURIComponent(filePath)}`);
            const res = await fetch(delUrl, {
              method: 'DELETE'
            });
            const data = await res.json();
            if (res.ok) {
              showToast(`Deleted ${fileName}`, 'ok');
              fetchLibrary();
              fetchStats();
            } else {
              showToast(data.detail || 'Delete failed', 'bad');
            }
          } catch (err) {
            showToast('Delete error: ' + err.message, 'bad');
          }
        }
      });
    });
  }

  function openPlayerModal(file) {
    playerModalTitle.textContent = file.name;
    playerFileMeta.textContent = `${file.type.toUpperCase()} · ${file.size}`;
    const encodedPath = file.relativePath.split('/').map(encodeURIComponent).join('/');
    const streamUrl = appendOutputDirParam(`/api/stream/${encodedPath}`);
    playerDirectLink.href = streamUrl;
    const ext = (file.ext || '').toLowerCase();
    const mime = file.type === 'audio'
      ? 'audio/mpeg'
      : ext === '.webm'
        ? 'video/webm'
        : ext === '.mkv'
          ? 'video/x-matroska'
          : 'video/mp4';

    if (file.type === 'audio') {
      playerModalBody.innerHTML = `
        <audio controls autoplay style="width: 100%;">
          <source src="${escapeHtml(streamUrl)}" type="${escapeHtml(mime)}">
          Your browser does not support audio playback.
        </audio>
      `;
    } else {
      playerModalBody.innerHTML = `
        <video controls autoplay style="width: 100%; max-height: 55vh; background: #000;">
          <source src="${escapeHtml(streamUrl)}" type="${escapeHtml(mime)}">
          Your browser does not support video playback.
        </video>
      `;
    }
    mediaPlayerModal.hidden = false;
  }

  closePlayerModalBtn.addEventListener('click', () => {
    mediaPlayerModal.hidden = true;
    playerModalBody.innerHTML = '';
  });

  mediaPlayerModal.addEventListener('click', (e) => {
    if (e.target === mediaPlayerModal) {
      mediaPlayerModal.hidden = true;
      playerModalBody.innerHTML = '';
    }
  });

  // Filter pills
  filterButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      filterButtons.forEach(b => {
        b.classList.remove('active');
        b.setAttribute('aria-checked', 'false');
      });
      btn.classList.add('active');
      btn.setAttribute('aria-checked', 'true');
      activeLibraryFilter = btn.getAttribute('data-filter');
      fetchLibrary();
    });
  });

  librarySearchInput.addEventListener('input', () => {
    fetchLibrary();
  });

  refreshLibraryBtn.addEventListener('click', () => {
    fetchLibrary();
    showToast('Library refreshed', 'normal');
  });

  // =========================================================================
  // Quick Operations: Open Folder & Clean Temp
  // =========================================================================

  openFolderBtn.addEventListener('click', async () => {
    try {
      const targetPath = (outputDirInput && outputDirInput.value) ? outputDirInput.value.trim() : null;
      const res = await fetch('/api/open-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: targetPath || null })
      });
      if (res.ok) {
        showToast('Opened destination folder', 'ok');
      } else {
        showToast('Could not open downloads directory', 'bad');
      }
    } catch (err) {
      showToast('Error opening directory: ' + err.message, 'bad');
    }
  });

  cleanupBtn.addEventListener('click', async () => {
    try {
      cleanupBtn.disabled = true;
      const res = await fetch(appendOutputDirParam('/api/cleanup'), { method: 'POST' });
      const data = await res.json();
      if (res.ok) {
        showToast(data.message || 'Cache cleaned', 'ok');
        fetchStats();
      } else {
        showToast(data.detail || 'Cleanup error', 'bad');
      }
    } catch (err) {
      showToast('Cleanup failed: ' + err.message, 'bad');
    } finally {
      cleanupBtn.disabled = false;
    }
  });

  // =========================================================================
  // Utility Helpers
  // =========================================================================

  function showToast(message, type = 'normal') {
    const toast = document.createElement('div');
    toast.className = `toast ${type === 'ok' ? 'toast-ok' : type === 'bad' ? 'toast-bad' : ''}`;
    toast.textContent = message;
    toastShelf.appendChild(toast);

    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(4px)';
      toast.style.transition = 'opacity 200ms ease, transform 200ms ease';
      setTimeout(() => toast.remove(), 250);
    }, 3200);
  }

  function escapeHtml(str) {
    if (!str) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  function formatDate(isoStr) {
    if (!isoStr) return '--';
    try {
      const d = new Date(isoStr);
      return d.toLocaleDateString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
      });
    } catch {
      return isoStr;
    }
  }

  // =========================================================================
  // Engine Initialization & Polling Intervals
  // =========================================================================

  async function initEngine() {
    try {
      const res = await fetch('/api/health');
      if (res.ok) {
        const data = await res.json();
        if (data.downloads_dir) {
          defaultDownloadsDir = data.downloads_dir;
          if (outputDirInput && !outputDirInput.value) {
            outputDirInput.value = data.downloads_dir;
          }
        }
      }
    } catch {
      // offline / starting
    }
  }

  async function loadDetectedBrowsers() {
    if (!cookiesBrowserSelect) return;
    try {
      const res = await fetch('/api/browsers');
      if (!res.ok) return;
      const data = await res.json();
      const browsers = Array.isArray(data.browsers) ? data.browsers : [];
      const currentVal = cookiesBrowserSelect.value;

      cookiesBrowserSelect.innerHTML = '';
      const noneOpt = document.createElement('option');
      noneOpt.value = '';
      noneOpt.textContent = 'None (No Browser Cookies)';
      cookiesBrowserSelect.appendChild(noneOpt);

      for (const b of browsers) {
        const opt = document.createElement('option');
        opt.value = b.id;
        opt.textContent = b.name;
        cookiesBrowserSelect.appendChild(opt);
      }

      const fileOpt = document.createElement('option');
      fileOpt.value = 'file';
      fileOpt.textContent = 'From Cookie File (cookies.txt)…';
      cookiesBrowserSelect.appendChild(fileOpt);

      if ([...cookiesBrowserSelect.options].some((o) => o.value === currentVal)) {
        cookiesBrowserSelect.value = currentVal;
      }
      updateBrowserActionVisibility();
    } catch {
      // ignore if offline
    }
  }

  initEngine();
  loadDetectedBrowsers();
  fetchStats();
  fetchLibrary();
  fetchTasks();
  fetchLogs();

  setInterval(fetchStats, 6000);
  setInterval(fetchTasks, 3000);
  setInterval(fetchLogs, 2500);
});
