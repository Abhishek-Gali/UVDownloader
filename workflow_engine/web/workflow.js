// Workflow Studio Client Application
// Drives /api/workflow/* endpoints and classic /api/* task/log endpoints

document.addEventListener('DOMContentLoaded', () => {
  const siteSelect = document.getElementById('siteSelect');
  const analyzeForm = document.getElementById('analyzeForm');
  const targetInput = document.getElementById('targetInput');
  const searchBtn = document.getElementById('searchBtn');
  const analyzeBtn = document.getElementById('analyzeBtn');
  const analyzeSpinner = document.getElementById('analyzeSpinner');
  const analyzeBtnText = document.getElementById('analyzeBtnText');

  const searchResultsPanel = document.getElementById('searchResultsPanel');
  const searchResultsHeading = document.getElementById('searchResultsHeading');
  const searchResultsList = document.getElementById('searchResultsList');
  const clearSearchBtn = document.getElementById('clearSearchBtn');

  const analysisCard = document.getElementById('analysisCard');
  const analysisPoster = document.getElementById('analysisPoster');
  const analysisTitle = document.getElementById('analysisTitle');
  const analysisStatusChip = document.getElementById('analysisStatusChip');
  const analysisMetaChips = document.getElementById('analysisMetaChips');
  const analysisGenres = document.getElementById('analysisGenres');
  const ongoingBanner = document.getElementById('ongoingBanner');
  const ongoingPromptText = document.getElementById('ongoingPromptText');
  const relatedArcsBox = document.getElementById('relatedArcsBox');
  const relatedArcsList = document.getElementById('relatedArcsList');

  const dlScopeSelect = document.getElementById('dlScopeSelect');
  const dlRangePair = document.getElementById('dlRangePair');
  const dlRangeStart = document.getElementById('dlRangeStart');
  const dlRangeEnd = document.getElementById('dlRangeEnd');
  const dlAudioSelect = document.getElementById('dlAudioSelect');
  const dlFormatSelect = document.getElementById('dlFormatSelect');
  const dlResSelect = document.getElementById('dlResSelect');
  const dlWorkersInput = document.getElementById('dlWorkersInput');
  const dlOutputInput = document.getElementById('dlOutputInput');
  const dlBrowseBtn = document.getElementById('dlBrowseBtn');
  const startWorkflowDownloadBtn = document.getElementById('startWorkflowDownloadBtn');
  const startWorkflowBtnText = document.getElementById('startWorkflowBtnText');

  const episodeCountBadge = document.getElementById('episodeCountBadge');
  const episodeTableBody = document.getElementById('episodeTableBody');
  const queuePanel = document.getElementById('queuePanel');
  const queueRunningBadge = document.getElementById('queueRunningBadge');
  const queueList = document.getElementById('queueList');
  const consoleLogs = document.getElementById('consoleLogs');
  const refreshLogsBtn = document.getElementById('refreshLogsBtn');

  const subsTableBody = document.getElementById('subsTableBody');
  const checkSubsNowBtn = document.getElementById('checkSubsNowBtn');
  const checkSubsSpinner = document.getElementById('checkSubsSpinner');

  const scheduleDateInput = document.getElementById('scheduleDateInput');
  const loadScheduleBtn = document.getElementById('loadScheduleBtn');
  const scheduleList = document.getElementById('scheduleList');

  const healthGrid = document.getElementById('healthGrid');
  const recheckHealthBtn = document.getElementById('recheckHealthBtn');
  const refreshHealthBtn = document.getElementById('refreshHealthBtn');
  const openFolderBtn = document.getElementById('openFolderBtn');

  const redirectIndicator = document.getElementById('redirectIndicator');
  const redirectStatusText = document.getElementById('redirectStatusText');
  const metricSitesCount = document.getElementById('metricSitesCount');
  const metricSitesDomains = document.getElementById('metricSitesDomains');
  const metricSubsCount = document.getElementById('metricSubsCount');
  const metricSubsActive = document.getElementById('metricSubsActive');
  const metricQueueCount = document.getElementById('metricQueueCount');
  const metricWatcherState = document.getElementById('metricWatcherState');
  const metricHealthCode = document.getElementById('metricHealthCode');
  const metricHealthLabel = document.getElementById('metricHealthLabel');

  const autoWatchModal = document.getElementById('autoWatchModal');
  const autoWatchMessage = document.getElementById('autoWatchMessage');
  const closeAutoWatchModalBtn = document.getElementById('closeAutoWatchModalBtn');
  const cancelAutoWatchBtn = document.getElementById('cancelAutoWatchBtn');
  const confirmOnceBtn = document.getElementById('confirmOnceBtn');
  const confirmAutoWatchBtn = document.getElementById('confirmAutoWatchBtn');
  const toastShelf = document.getElementById('toastShelf');

  let currentAnalysis = null;
  let pendingDownloadPayload = null;

  function showToast(msg, kind = 'info') {
    const el = document.createElement('div');
    el.className = `toast ${kind === 'ok' ? 'toast-ok' : kind === 'bad' ? 'toast-bad' : ''}`;
    el.textContent = msg;
    toastShelf.appendChild(el);
    setTimeout(() => el.remove(), 4000);
  }

  function escHtml(str) {
    const div = document.createElement('div');
    div.textContent = str == null ? '' : String(str);
    return div.innerHTML;
  }

  function fmtTimestamp(iso) {
    if (!iso) return 'never';
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return String(iso);
      return d.toLocaleString();
    } catch (_) {
      return String(iso);
    }
  }

  function todayStr() {
    const d = new Date();
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, '0');
    const day = String(d.getDate()).padStart(2, '0');
    return `${y}-${m}-${day}`;
  }

  if (scheduleDateInput) {
    scheduleDateInput.value = todayStr();
  }

  dlScopeSelect.addEventListener('change', () => {
    dlRangePair.hidden = dlScopeSelect.value !== 'range';
  });

  clearSearchBtn.addEventListener('click', () => {
    searchResultsPanel.hidden = true;
  });

  async function loadSites() {
    try {
      const res = await fetch('/api/workflow/sites');
      const data = await res.json();
      const sites = data.sites || [];
      metricSitesCount.textContent = String(sites.length);
      const domains = sites.flatMap(s => s.domains || []);
      metricSitesDomains.textContent = domains.length ? domains.slice(0, 3).join(', ') : 'no adapters';

      const prev = siteSelect.value;
      siteSelect.innerHTML = '<option value="">Auto-detect site</option>';
      sites.forEach(s => {
        const opt = document.createElement('option');
        opt.value = s.site_id;
        opt.textContent = `${s.display_name || s.site_id}`;
        siteSelect.appendChild(opt);
      });
      if (prev) siteSelect.value = prev;
    } catch (err) {
      metricSitesDomains.textContent = 'error loading sites';
    }
  }

  async function loadHealth() {
    try {
      const res = await fetch('/api/workflow/health');
      const data = await res.json();
      const redir = Boolean(data.redirection_active);
      redirectIndicator.className = `status-indicator ${redir ? 'online' : 'offline'}`;
      redirectStatusText.textContent = redir ? 'redirection active' : 'redirection inactive';
      metricWatcherState.textContent = data.watcher_running ? 'watcher running' : 'watcher idle';

      const sites = data.sites || [];
      if (sites.length > 0) {
        const first = sites[0];
        metricHealthCode.textContent = first.status_code ? String(first.status_code) : (first.reachable ? 'OK' : 'DOWN');
        metricHealthLabel.textContent = `${first.site_id} · ${first.reachable ? 'reachable' : 'unreachable'}`;
      } else {
        metricHealthCode.textContent = '--';
        metricHealthLabel.textContent = 'no adapters';
      }

      if (!sites.length) {
        healthGrid.innerHTML = '<div class="empty-inline">No site adapters registered.</div>';
        return;
      }

      healthGrid.innerHTML = sites.map(s => `
        <div class="health-card">
          <div class="health-top">
            <strong>${escHtml(s.site_id)}</strong>
            <span class="chip ${s.reachable ? 'chip-ok' : 'chip-bad'}">${s.reachable ? 'Reachable' : 'Unreachable'} (${escHtml(s.status_code || '--')})</span>
          </div>
          <div class="search-sub">${escHtml(s.base_url || '')}</div>
          <div class="analysis-meta-chips">
            <span class="chip chip-neutral">captcha: ${escHtml(s.captcha_provider || 'none')}</span>
            ${s.cache_header ? `<span class="chip chip-neutral">cache: ${escHtml(s.cache_header)}</span>` : ''}
          </div>
          ${s.details ? `<div class="search-sub">${escHtml(s.details)}</div>` : ''}
        </div>
      `).join('');
    } catch (err) {
      healthGrid.innerHTML = '<div class="empty-inline">Failed to query health endpoint.</div>';
    }
  }

  async function runSearch() {
    const q = targetInput.value.trim();
    if (!q) {
      showToast('Enter a search keyword first.', 'bad');
      return;
    }
    searchBtn.disabled = true;
    try {
      const res = await fetch('/api/workflow/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: q, site_id: siteSelect.value || null })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Search failed');
      const items = data.results || [];
      searchResultsHeading.textContent = `Search results (${items.length})`;
      searchResultsPanel.hidden = false;
      if (!items.length) {
        searchResultsList.innerHTML = '<div class="empty-inline">No matching anime found.</div>';
        return;
      }
      searchResultsList.innerHTML = items.map(item => `
        <div class="search-result-item">
          <div class="search-result-info">
            ${item.poster_url ? `<img src="${escHtml(item.poster_url)}" class="search-thumb" alt="" referrerpolicy="no-referrer">` : ''}
            <div>
              <div class="search-title">${escHtml(item.title || item.name || item.url)}</div>
              <div class="search-sub">${escHtml(item.jname || item.media_type || item.type || '')} ${item.sub_count ? `· SUB ${item.sub_count}` : ''} ${item.dub_count ? `· DUB ${item.dub_count}` : ''}</div>
            </div>
          </div>
          <button type="button" class="btn btn-outline btn-xs analyze-pick-btn" data-url="${escHtml(item.url || '')}">Analyze</button>
        </div>
      `).join('');

      searchResultsList.querySelectorAll('.analyze-pick-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const picked = btn.getAttribute('data-url');
          if (picked) {
            targetInput.value = picked;
            runAnalyze(picked);
          }
        });
      });
    } catch (err) {
      showToast(err.message, 'bad');
    } finally {
      searchBtn.disabled = false;
    }
  }

  async function runAnalyze(explicitTarget) {
    const target = (explicitTarget || targetInput.value).trim();
    if (!target) return;
    analyzeBtn.disabled = true;
    analyzeSpinner.hidden = false;
    analyzeBtnText.textContent = 'Analyzing…';
    try {
      const res = await fetch('/api/workflow/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target, site_id: siteSelect.value || null })
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Analysis failed');

      currentAnalysis = data;
      renderAnalysis(data);
      showToast(`Analyzed "${data.title}" (${data.status})`, 'ok');
    } catch (err) {
      showToast(err.message, 'bad');
    } finally {
      analyzeBtn.disabled = false;
      analyzeSpinner.hidden = true;
      analyzeBtnText.textContent = 'Analyze';
    }
  }

  function renderAnalysis(data) {
    analysisCard.hidden = false;
    analysisTitle.textContent = data.title || 'Unknown Series';

    if (data.poster_url) {
      analysisPoster.src = data.poster_url;
      analysisPoster.hidden = false;
    } else {
      analysisPoster.hidden = true;
    }

    const st = (data.status || 'unknown').toLowerCase();
    analysisStatusChip.textContent = st;
    analysisStatusChip.className = `chip ${
      data.is_completed ? 'chip-ok' : data.is_ongoing ? 'chip-warn' : 'chip-cool'
    }`;

    const chips = [
      `<span class="chip chip-neutral">${escHtml(data.site_id || 'site')}</span>`,
      `<span class="chip chip-neutral">${data.total_episodes || 0} episode(s)</span>`,
    ];
    if (data.sub_count != null) chips.push(`<span class="chip chip-cool">SUB: ${data.sub_count}</span>`);
    if (data.dub_count != null) chips.push(`<span class="chip chip-cool">DUB: ${data.dub_count}</span>`);
    if (data.anime_id) chips.push(`<span class="chip chip-neutral">ID: ${escHtml(data.anime_id)}</span>`);
    analysisMetaChips.innerHTML = chips.join('');

    const genres = data.genres || [];
    analysisGenres.innerHTML = genres.map(g => `<span class="chip chip-neutral">${escHtml(g)}</span>`).join('');

    if (data.is_ongoing) {
      ongoingBanner.hidden = false;
      ongoingPromptText.textContent = data.prompt_message || 'This series is ongoing. You can enable auto-watch to download new episodes as they drop.';
      startWorkflowBtnText.textContent = 'Download & Auto-Watch Options…';
    } else {
      ongoingBanner.hidden = true;
      startWorkflowBtnText.textContent = `Download ${data.total_episodes || 0} episode(s) now`;
    }

    const arcs = data.related_arcs || [];
    if (arcs.length) {
      relatedArcsBox.hidden = false;
      relatedArcsList.innerHTML = arcs.map(arc => `
        <button type="button" class="btn btn-outline btn-xs arc-jump-btn" data-url="${escHtml(arc.url || '')}">
          ${escHtml(arc.title || arc.url)}
        </button>
      `).join('');
      relatedArcsList.querySelectorAll('.arc-jump-btn').forEach(b => {
        b.addEventListener('click', () => {
          const u = b.getAttribute('data-url');
          if (u) {
            targetInput.value = u;
            runAnalyze(u);
          }
        });
      });
    } else {
      relatedArcsBox.hidden = true;
    }

    const eps = data.episodes || [];
    const maxPreviewRows = 250;
    episodeCountBadge.textContent = eps.length > maxPreviewRows
      ? `${eps.length} episode(s) (showing ${maxPreviewRows})`
      : `${eps.length} episode(s)`;
    if (eps.length) {
      dlRangeStart.value = String(eps[0].number || 1);
      dlRangeEnd.value = String(eps[eps.length - 1].number || eps.length);
      const visibleEps = eps.slice(0, maxPreviewRows);
      const rowsHtml = visibleEps.map(ep => `
        <tr>
          <td class="num">${ep.number}</td>
          <td>${escHtml(ep.title || `Episode ${ep.number}`)}</td>
          <td class="num">${escHtml(ep.episode_id || '--')}</td>
          <td class="cell-align-right">
            <button type="button" class="btn btn-outline btn-xs ep-dl-btn" data-url="${escHtml(ep.url)}" data-ep="${ep.number}">Queue</button>
          </td>
        </tr>
      `).join('');
      const truncNotice = eps.length > maxPreviewRows
        ? `<tr class="state-row"><td colspan="4" class="state-cell">Showing first ${maxPreviewRows} of ${eps.length} episodes (all ${eps.length} will be queued when downloading).</td></tr>`
        : '';
      episodeTableBody.innerHTML = rowsHtml + truncNotice;
      episodeTableBody.querySelectorAll('.ep-dl-btn').forEach(btn => {
        btn.addEventListener('click', async () => {
          const epNum = Number(btn.getAttribute('data-ep'));
          await executeDownloadSeries({
            ...buildBaseDownloadPayload(),
            scope: 'range',
            range_start: epNum,
            range_end: epNum,
            auto_watch_new_episodes: false,
          });
        });
      });
    } else {
      episodeTableBody.innerHTML = '<tr class="state-row"><td colspan="4" class="state-cell">No episodes available yet.</td></tr>';
    }
  }

  function buildBaseDownloadPayload() {
    return {
      target: (currentAnalysis && currentAnalysis.url) || targetInput.value.trim(),
      site_id: (currentAnalysis && currentAnalysis.site_id) || siteSelect.value || null,
      scope: dlScopeSelect.value,
      range_start: dlScopeSelect.value === 'range' ? Number(dlRangeStart.value || 1) : null,
      range_end: dlScopeSelect.value === 'range' ? Number(dlRangeEnd.value || 1) : null,
      audio_pref: dlAudioSelect.value,
      format: dlFormatSelect.value,
      max_resolution: dlResSelect.value ? Number(dlResSelect.value) : null,
      workers: Number(dlWorkersInput.value || 4),
      output_dir: dlOutputInput.value.trim() || null,
    };
  }

  async function executeDownloadSeries(payload) {
    startWorkflowDownloadBtn.disabled = true;
    try {
      const res = await fetch('/api/workflow/download-series', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Download dispatch failed');

      if (data.needs_confirmation) {
        pendingDownloadPayload = payload;
        autoWatchMessage.textContent = data.prompt_message || 'This series is ongoing. Automatically watch for new episodes?';
        autoWatchModal.hidden = false;
        return;
      }

      autoWatchModal.hidden = true;
      pendingDownloadPayload = null;
      const skipNote = data.skipped_existing_count > 0 ? ` (${data.skipped_existing_count} already on disk skipped)` : '';
      const msg = data.subscription
        ? (data.queued_episodes > 0
            ? `Queued ${data.queued_episodes} ep(s)${skipNote} & registered auto-watch for "${data.title}".`
            : `Subscribed to auto-watch new episodes for "${data.title}"${skipNote}.`)
        : `Queued ${data.queued_episodes} ep(s)${skipNote} for "${data.title}".`;
      showToast(msg, 'ok');
      await Promise.all([loadSubscriptions(), loadTasks(), loadLogs()]);
    } catch (err) {
      showToast(err.message, 'bad');
    } finally {
      startWorkflowDownloadBtn.disabled = false;
    }
  }

  searchBtn.addEventListener('click', runSearch);
  analyzeForm.addEventListener('submit', (e) => {
    e.preventDefault();
    runAnalyze();
  });

  startWorkflowDownloadBtn.addEventListener('click', () => {
    if (!currentAnalysis) {
      showToast('Analyze a series first.', 'bad');
      return;
    }
    const payload = buildBaseDownloadPayload();
    if (!currentAnalysis.is_ongoing) {
      payload.auto_watch_new_episodes = false;
    }
    executeDownloadSeries(payload);
  });

  function closeModal() {
    autoWatchModal.hidden = true;
    pendingDownloadPayload = null;
  }

  closeAutoWatchModalBtn.addEventListener('click', closeModal);
  cancelAutoWatchBtn.addEventListener('click', closeModal);
  confirmOnceBtn.addEventListener('click', () => {
    if (!pendingDownloadPayload) return;
    executeDownloadSeries({ ...pendingDownloadPayload, auto_watch_new_episodes: false });
  });
  confirmAutoWatchBtn.addEventListener('click', () => {
    if (!pendingDownloadPayload) return;
    executeDownloadSeries({ ...pendingDownloadPayload, auto_watch_new_episodes: true });
  });

  dlBrowseBtn.addEventListener('click', async () => {
    try {
      const res = await fetch('/api/select-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ initial_dir: dlOutputInput.value || null })
      });
      const data = await res.json();
      if (data.success && data.path) dlOutputInput.value = data.path;
    } catch (_) {}
  });

  openFolderBtn.addEventListener('click', async () => {
    try {
      await fetch('/api/open-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: dlOutputInput.value || null })
      });
    } catch (_) {}
  });

  async function loadSubscriptions() {
    try {
      const res = await fetch('/api/workflow/subscriptions');
      const data = await res.json();
      const subs = data.subscriptions || [];
      const activeCount = subs.filter(s => s.enabled !== false && s.auto_download !== false).length;
      metricSubsCount.textContent = String(subs.length);
      metricSubsActive.textContent = `${activeCount} active`;

      if (!subs.length) {
        subsTableBody.innerHTML = '<tr class="state-row"><td colspan="7" class="state-cell">No auto-watch subscriptions yet. Analyze an ongoing series to subscribe.</td></tr>';
        return;
      }

      subsTableBody.innerHTML = subs.map(s => {
        const subId = s.id || s.sub_id;
        const enabled = s.enabled !== false && s.auto_download !== false;
        const known = Array.isArray(s.known_episodes) ? s.known_episodes.length : (s.known_count || 0);
        return `
          <tr>
            <td><strong>${escHtml(s.title || s.anime_id)}</strong></td>
            <td>${escHtml(s.site_id || 'aniwatchtv_ro')}</td>
            <td>${escHtml((s.audio_pref || 'sub').toUpperCase())}</td>
            <td class="num">${known}</td>
            <td><span class="chip ${enabled ? 'chip-ok' : 'chip-neutral'}">${enabled ? 'Watching' : 'Paused'}</span></td>
            <td class="num">${escHtml(fmtTimestamp(s.last_checked_at))}</td>
            <td class="cell-align-right">
              <div class="btn-group-sm" style="justify-content:flex-end;">
                <button type="button" class="btn btn-outline btn-xs toggle-sub-btn" data-id="${escHtml(subId)}">${enabled ? 'Pause' : 'Resume'}</button>
                <button type="button" class="btn btn-danger btn-xs del-sub-btn" data-id="${escHtml(subId)}">Remove</button>
              </div>
            </td>
          </tr>
        `;
      }).join('');

      subsTableBody.querySelectorAll('.toggle-sub-btn').forEach(btn => {
        btn.addEventListener('click', async () => {
          const id = btn.getAttribute('data-id');
          const resp = await fetch(`/api/workflow/subscriptions/${encodeURIComponent(id)}/toggle`, { method: 'POST' });
          if (!resp.ok) {
            showToast('Failed to update subscription.', 'bad');
            return;
          }
          await loadSubscriptions();
        });
      });

      subsTableBody.querySelectorAll('.del-sub-btn').forEach(btn => {
        btn.addEventListener('click', async () => {
          const id = btn.getAttribute('data-id');
          const resp = await fetch(`/api/workflow/subscriptions/${encodeURIComponent(id)}`, { method: 'DELETE' });
          if (!resp.ok) {
            showToast('Failed to remove subscription.', 'bad');
            return;
          }
          showToast('Subscription removed.', 'ok');
          await loadSubscriptions();
        });
      });
    } catch (err) {
      subsTableBody.innerHTML = '<tr class="state-row"><td colspan="7" class="state-cell">Failed to load subscriptions.</td></tr>';
    }
  }

  checkSubsNowBtn.addEventListener('click', async () => {
    checkSubsNowBtn.disabled = true;
    checkSubsSpinner.hidden = false;
    try {
      const res = await fetch('/api/workflow/subscriptions/check-now', { method: 'POST' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Check failed');
      showToast(`Checked ${data.checked || 0} subscription(s); found ${data.new_episodes_found || 0} new episode(s).`, 'ok');
      await Promise.all([loadSubscriptions(), loadTasks(), loadLogs()]);
    } catch (err) {
      showToast('Failed to check subscriptions.', 'bad');
    } finally {
      checkSubsNowBtn.disabled = false;
      checkSubsSpinner.hidden = true;
    }
  });

  async function loadSchedule() {
    try {
      const d = scheduleDateInput.value || '';
      const tz = new Date().getTimezoneOffset();
      const qs = new URLSearchParams({ tz_offset: String(tz) });
      if (d) qs.set('date', d);
      if (siteSelect.value) qs.set('site_id', siteSelect.value);
      const res = await fetch(`/api/workflow/schedule?${qs.toString()}`);
      const data = await res.json();
      const items = data.items || [];
      if (!items.length) {
        scheduleList.innerHTML = '<div class="empty-inline">No airing schedule items returned for this date.</div>';
        return;
      }
      scheduleList.innerHTML = items.map(it => `
        <div class="schedule-item">
          <div>
            <strong>${escHtml(it.title || it.name || 'Anime')}</strong>
            <div class="search-sub">${escHtml(it.time || '')} ${it.episode ? `· Ep ${escHtml(it.episode)}` : ''}</div>
          </div>
          ${it.url ? `<button type="button" class="btn btn-outline btn-xs sched-analyze-btn" data-url="${escHtml(it.url)}">Analyze</button>` : ''}
        </div>
      `).join('');
      scheduleList.querySelectorAll('.sched-analyze-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const u = btn.getAttribute('data-url');
          if (u) {
            targetInput.value = u;
            runAnalyze(u);
          }
        });
      });
    } catch (err) {
      scheduleList.innerHTML = '<div class="empty-inline">Failed to load airing schedule.</div>';
    }
  }

  async function loadTasks() {
    try {
      const res = await fetch('/api/tasks');
      const data = await res.json();
      const tasks = data.tasks || [];
      const active = tasks.filter(t => t.status === 'queued' || t.status === 'running');
      metricQueueCount.textContent = String(active.length);
      queueRunningBadge.textContent = `${active.length} running`;
      if (!tasks.length) {
        queuePanel.hidden = true;
        return;
      }
      queuePanel.hidden = false;
      queueList.innerHTML = tasks.slice(0, 6).map(t => `
        <div class="queue-item">
          <div class="queue-item-header">
            <span>${escHtml(t.id)} · ${t.completed_count || 0}/${(t.urls || []).length}</span>
            <span class="chip ${t.status === 'completed' ? 'chip-ok' : t.status === 'failed' ? 'chip-bad' : 'chip-cool'}">${escHtml(t.status)}</span>
          </div>
        </div>
      `).join('');
    } catch (_) {}
  }

  async function loadLogs() {
    try {
      const res = await fetch('/api/logs?limit=40');
      const data = await res.json();
      const logs = data.logs || [];
      if (logs.length) {
        consoleLogs.innerHTML = logs.map(l => `<div class="console-line">${escHtml(l)}</div>`).join('');
        consoleLogs.scrollTop = consoleLogs.scrollHeight;
      }
    } catch (_) {}
  }

  loadScheduleBtn.addEventListener('click', loadSchedule);
  recheckHealthBtn.addEventListener('click', loadHealth);
  refreshHealthBtn.addEventListener('click', loadHealth);
  refreshLogsBtn.addEventListener('click', loadLogs);

  // Initial load & lightweight polling
  loadSites();
  loadHealth();
  loadSubscriptions();
  loadSchedule();
  loadTasks();
  loadLogs();

  setInterval(() => {
    loadTasks();
    loadLogs();
  }, 4000);
});
