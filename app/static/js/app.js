/* Main router, collapsible sidebar, Light/Dark theme persistence, and LIVE TEST shortcut */

window.GridApp = (() => {
  const { request, renderLoading, renderError, toast } = window.GridAPI;
  const Views = window.GridViews;
  const Charts = window.GridCharts;

  const NAV_SECTIONS = [
    {
      id: 'overview', label: 'Overview', icon: 'layout-dashboard',
      items: [{ id: 'overview', label: 'Home & Live Dashboard' }],
    },
    {
      id: 'forecasting', label: 'Demand Forecasting', icon: 'activity',
      items: [
        { id: 'forecast-test-lookup', label: 'Live Test Center' },
        { id: 'forecast-15m', label: '15-Minute Forecast' },
        { id: 'forecast-day-ahead', label: 'Day-Ahead Forecast' },
        { id: 'forecast-monthly', label: 'Monthly Forecast' },
        { id: 'forecast-uncertainty', label: 'Forecast Uncertainty' },
      ],
    },
    {
      id: 'feeders', label: 'Feeder Intelligence', icon: 'cpu',
      items: [
        { id: 'feeders-all', label: 'All Feeders' },
        { id: 'feeders-profiles', label: 'Feeder Profiles' },
        { id: 'feeder-detail', label: 'Individual Feeder Analysis' },
        { id: 'feeders-historical', label: 'Historical Demand' },
        { id: 'feeders-compare', label: 'Feeder Comparison' },
      ],
    },
    {
      id: 'peak', label: 'Peak Demand Analysis', icon: 'trending-up',
      items: [
        { id: 'peak-analysis', label: 'Daily Peak Demand' },
        { id: 'peak-hours', label: 'Peak Hour Analysis' },
        { id: 'peak-feeders', label: 'Highest Demand Feeders' },
        { id: 'peak-forecast', label: 'Peak Demand Forecast' },
      ],
    },
    {
      id: 'planning', label: 'Grid Planning', icon: 'git-branch',
      items: [
        { id: 'grid-substation', label: 'Substation-wise Demand' },
        { id: 'grid-division', label: 'Division-wise Demand' },
        { id: 'grid-circle', label: 'Circle-wise Demand' },
        { id: 'grid-aggregation', label: 'Demand Aggregation' },
        { id: 'grid-purchase', label: 'Power Purchase Planning' },
      ],
    },
    {
      id: 'anomalies', label: 'Anomaly Monitoring', icon: 'shield-alert',
      items: [
        { id: 'anomalies-all', label: 'Abnormal Feeder Watchlist' },
        { id: 'anomalies-zero', label: 'Zero Reading Analysis' },
        { id: 'anomalies-missing', label: 'Missing Data' },
        { id: 'anomalies-unusual', label: 'Unusual Demand Patterns' },
      ],
    },
    {
      id: 'model', label: 'Model Intelligence', icon: 'brain-circuit',
      items: [
        { id: 'model-overview', label: 'Model Overview' },
        { id: 'model-performance', label: 'Model Performance' },
        { id: 'model-wape', label: 'WAPE and MAE' },
        { id: 'model-baseline', label: 'Baseline Comparison' },
        { id: 'model-feeders', label: 'Feeder-wise Accuracy' },
        { id: 'model-intervals', label: 'Prediction Intervals' },
      ],
    },
    {
      id: 'reports', label: 'Reports', icon: 'file-spreadsheet',
      items: [
        { id: 'reports-daily', label: 'Daily Reports' },
        { id: 'reports-monthly', label: 'Monthly Reports' },
        { id: 'reports-feeder', label: 'Feeder Reports' },
        { id: 'reports-peak', label: 'Peak Demand Reports' },
        { id: 'reports-center', label: 'Export Center' },
      ],
    },
    {
      id: 'settings', label: 'Settings', icon: 'sliders-horizontal',
      items: [
        { id: 'settings-model', label: 'Model Configuration' },
        { id: 'settings-forecast', label: 'Forecast Configuration' },
        { id: 'settings-sources', label: 'Data Sources' },
        { id: 'settings-app', label: 'Application Settings' },
      ],
    },
  ];

  let currentRoute = 'overview';
  let currentFeeder = null;

  function buildSidebar() {
    const nav = document.getElementById('sidebar-nav');
    nav.innerHTML = NAV_SECTIONS.map((sec, idx) => `
      <div class="nav-group ${idx <= 1 ? 'open' : ''}" data-group="${sec.id}">
        <button class="nav-group-btn" data-group-toggle="${sec.id}" title="${sec.label}">
          <i data-lucide="${sec.icon}"></i>
          <span class="nav-label">${sec.label}</span>
          <i data-lucide="chevron-right" class="nav-chevron" style="width:14px;height:14px;"></i>
        </button>
        <div class="nav-sublist">
          ${sec.items.map((it) => `<button class="nav-subitem" data-route="${it.id}">${it.label}</button>`).join('')}
        </div>
      </div>
    `).join('');

    nav.querySelectorAll('[data-group-toggle]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const sidebar = document.getElementById('sidebar');
        const groupId = btn.dataset.groupToggle;
        const sec = NAV_SECTIONS.find((s) => s.id === groupId);
        if (sidebar.classList.contains('collapsed') && sec && sec.items[0]) {
          navigate(sec.items[0].id);
          return;
        }
        btn.closest('.nav-group').classList.toggle('open');
      });
    });

    nav.querySelectorAll('[data-route]').forEach((btn) => {
      btn.addEventListener('click', () => {
        navigate(btn.dataset.route);
        closeMobileSidebar();
      });
    });

    if (window.lucide) window.lucide.createIcons();
  }

  function highlightActive(routeId) {
    document.querySelectorAll('.nav-subitem').forEach((el) => {
      el.classList.toggle('active', el.dataset.route === routeId);
    });
    document.querySelectorAll('.nav-group').forEach((grp) => {
      const has = grp.querySelector(`.nav-subitem[data-route="${routeId}"]`);
      grp.querySelector('.nav-group-btn').classList.toggle('active', Boolean(has));
      if (has) grp.classList.add('open');
    });

    const quickMap = {
      overview: 'overview',
      'forecast-15m': 'forecast-15m',
      'forecast-day-ahead': 'forecast-15m',
      'forecast-monthly': 'forecast-15m',
      'forecast-uncertainty': 'forecast-15m',
      'peak-analysis': 'peak-analysis',
      'peak-hours': 'peak-analysis',
      'peak-feeders': 'peak-analysis',
      'peak-forecast': 'peak-analysis',
      'grid-substation': 'grid-substation',
      'grid-division': 'grid-substation',
      'grid-circle': 'grid-substation',
      'grid-aggregation': 'grid-substation',
      'grid-purchase': 'grid-substation',
      'model-overview': 'model-performance',
      'model-performance': 'model-performance',
      'model-wape': 'model-performance',
      'model-baseline': 'model-performance',
      'model-feeders': 'model-performance',
    };
    const activeQuick = quickMap[routeId] || '';
    document.querySelectorAll('[data-quick-route]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.quickRoute === activeQuick);
    });

    for (const sec of NAV_SECTIONS) {
      const found = sec.items.find((i) => i.id === routeId);
      if (found) {
        document.getElementById('active-breadcrumb').textContent = `${sec.label} / ${found.label}`;
        break;
      }
    }
  }

  async function navigate(routeId, opts = {}) {
    currentRoute = routeId;
    if (opts.meterCode) currentFeeder = opts.meterCode;
    highlightActive(routeId);
    Charts.destroyAll();

    const root = document.getElementById('view-root');
    renderLoading(root);

    try {
      switch (routeId) {
        case 'overview':
          await Views.renderOverview(root);
          break;
        case 'forecast-15m':
          await Views.renderForecast15m(root, 'auto', '15-Minute Demand Forecasting');
          break;
        case 'forecast-day-ahead':
          await Views.renderForecast15m(root, 'day_ahead', 'Day-Ahead Demand Forecasting (96 Intervals)');
          break;
        case 'forecast-monthly':
          await Views.renderMonthlyForecast(root);
          break;
        case 'forecast-test-lookup':
          await Views.renderTestLookup(root);
          break;
        case 'forecast-uncertainty':
        case 'model-intervals':
          await Views.renderUncertainty(root);
          break;
        case 'feeders-all':
        case 'feeders-profiles':
          await Views.renderAllFeeders(root);
          break;
        case 'feeder-detail':
        case 'feeders-historical':
          await Views.renderFeederDetail(root, currentFeeder);
          break;
        case 'feeders-compare':
          await Views.renderFeederCompare(root);
          break;
        case 'peak-analysis':
        case 'peak-hours':
        case 'peak-feeders':
        case 'peak-forecast':
          await Views.renderPeakAnalysis(root);
          break;
        case 'grid-substation':
        case 'grid-aggregation':
        case 'grid-purchase':
          await Views.renderGridPlanning(root, 'substation');
          break;
        case 'grid-division':
          await Views.renderGridPlanning(root, 'division');
          break;
        case 'grid-circle':
          await Views.renderGridPlanning(root, 'circle');
          break;
        case 'anomalies-all':
          await Views.renderAnomalies(root, 'all');
          break;
        case 'anomalies-zero':
          await Views.renderAnomalies(root, 'historical_zero_rate');
          break;
        case 'anomalies-missing':
          await Views.renderAnomalies(root, 'missing_meter_readings');
          break;
        case 'anomalies-unusual':
          await Views.renderAnomalies(root, 'unusual_demand_drop');
          break;
        case 'model-overview':
        case 'model-performance':
        case 'model-wape':
        case 'model-baseline':
        case 'model-feeders':
          await Views.renderModelIntelligence(root);
          break;
        case 'reports-daily':
        case 'reports-monthly':
        case 'reports-feeder':
        case 'reports-peak':
        case 'reports-center':
          await Views.renderReports(root);
          break;
        case 'settings-model':
        case 'settings-forecast':
        case 'settings-sources':
        case 'settings-app':
          await Views.renderSettings(root);
          break;
        default:
          await Views.renderOverview(root);
      }
    } catch (err) {
      renderError(root, err);
    }

    if (window.lucide) window.lucide.createIcons();
  }

  function openFeeder(meterCode) {
    navigate('feeder-detail', { meterCode });
  }

  function reloadCurrent() {
    navigate(currentRoute);
  }

  function closeMobileSidebar() {
    document.getElementById('sidebar').classList.remove('mobile-open');
    document.getElementById('sidebar-backdrop').classList.remove('open');
  }

  function applyTheme(theme) {
    const t = theme === 'dark' ? 'dark' : 'light';
    document.documentElement.setAttribute('data-theme', t);
    localStorage.setItem('trinode_theme', t);
    const icon = document.getElementById('theme-icon');
    if (icon) {
      icon.setAttribute('data-lucide', t === 'dark' ? 'sun' : 'moon');
      if (window.lucide) window.lucide.createIcons();
    }
  }

  function initTheme() {
    const saved = localStorage.getItem('trinode_theme') || 'light';
    applyTheme(saved);
    document.getElementById('theme-toggle-btn').addEventListener('click', () => {
      const cur = document.documentElement.getAttribute('data-theme') || 'light';
      const next = cur === 'dark' ? 'light' : 'dark';
      applyTheme(next);
      toast(`Switched to ${next} mode.`);
      reloadCurrent();
    });
  }

  async function refreshPipelineBadge() {
    try {
      const st = await request('/api/forecast/status');
      const dot = document.getElementById('pipeline-dot');
      const txt = document.getElementById('pipeline-footer-text');
      const notifDot = document.getElementById('notif-dot');
      dot.className = 'status-dot';
      if (st.pipeline_status === 'ready') {
        txt.textContent = `Pipeline Ready (${st.query_engine})`;
      } else if (st.pipeline_status === 'partial') {
        dot.classList.add('warn');
        txt.textContent = 'Partial Data Connected';
        notifDot.style.display = 'block';
      } else {
        dot.classList.add('err');
        txt.textContent = 'Forecast Files Missing';
        notifDot.style.display = 'block';
      }
    } catch {
      document.getElementById('pipeline-footer-text').textContent = 'Backend unreachable';
    }
  }

  function initControls() {
    const dateEl = document.getElementById('header-date');
    dateEl.textContent = new Date().toLocaleDateString(undefined, {
      weekday: 'short', year: 'numeric', month: 'short', day: 'numeric',
    });

    document.getElementById('sidebar-collapse-btn').addEventListener('click', () => {
      document.getElementById('sidebar').classList.toggle('collapsed');
    });

    document.getElementById('mobile-menu-btn').addEventListener('click', () => {
      document.getElementById('sidebar').classList.add('mobile-open');
      document.getElementById('sidebar-backdrop').classList.add('open');
    });

    document.getElementById('sidebar-backdrop').addEventListener('click', closeMobileSidebar);
    document.getElementById('notif-btn').addEventListener('click', () => navigate('settings-sources'));
    document.getElementById('topbar-live-test-btn').addEventListener('click', () => navigate('forecast-test-lookup'));

    document.querySelectorAll('[data-quick-route]').forEach((btn) => {
      btn.addEventListener('click', () => navigate(btn.dataset.quickRoute));
    });

    document.getElementById('global-feeder-search').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        const q = e.target.value.trim();
        if (q) openFeeder(q);
      }
    });
  }

  function boot() {
    buildSidebar();
    initTheme();
    initControls();
    refreshPipelineBadge();
    navigate('overview');
  }

  document.addEventListener('DOMContentLoaded', boot);
  return { navigate, openFeeder, reloadCurrent };
})();
