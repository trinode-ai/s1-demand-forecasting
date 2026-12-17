/* Interactive module views — Midnight Navy & Glowing Orange Control Center */

window.GridViews = (() => {
  const {
    request, esc, fmtNum, fmtInt, toast, animateCounter,
    renderRingGauge, severityBadge, intervalBadge, triggerDownload,
  } = window.GridAPI;
  const Charts = window.GridCharts;

  let cachedFeederList = null;
  async function getQuickFeeders() {
    if (cachedFeederList) return cachedFeederList;
    try {
      const res = await request('/api/feeders?page=1&page_size=100');
      cachedFeederList = res.items || [];
    } catch {
      cachedFeederList = [];
    }
    return cachedFeederList;
  }

  function feederOptionsHtml(feeders, selected = 'ALL', includeAll = true) {
    const opts = includeAll ? [`<option value="ALL" ${selected === 'ALL' ? 'selected' : ''}>All Monitored Feeders</option>`] : [];
    for (const f of feeders) {
      const sel = f.meter_code === selected ? 'selected' : '';
      opts.push(`<option value="${esc(f.meter_code)}" ${sel}>${esc(f.meter_code)} (${esc(f.substation)} · Peak ${fmtNum(f.peak_pred_kwh, 2)} kWh)</option>`);
    }
    return opts.join('');
  }

  // =========================================================================
  // 1. HOMEPAGE DASHBOARD (3-Row Bento Layout Inspired by Visual Reference)
  // =========================================================================
  async function renderOverview(root) {
    const [ov, feeders, peakData] = await Promise.all([
      request('/api/dashboard/overview'),
      getQuickFeeders(),
      request('/api/analytics/peak').catch(() => null),
    ]);

    const accPct = ov.wape !== null ? Math.max(0, Math.min(100, (1 - ov.wape) * 100)) : 80;
    const peakUtilPct = ov.average_daily_mwh > 0
      ? Math.min(100, Math.max(18, (ov.max_predicted_power_mw / Math.max(0.01, (ov.average_daily_mwh / 24) * 1.8)) * 100))
      : 72;

    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Electricity Demand Intelligence</h1>
            <p class="page-subtitle">Predicting 11 kV feeder-level demand across Odisha for smarter power procurement and grid balancing.</p>
          </div>
          <div class="header-actions">
            <span class="badge ${ov.forecast_generation_status === 'ready' ? 'badge-normal' : 'badge-warning'}">
              Pipeline: ${esc(ov.forecast_generation_status)}
            </span>
            <span class="badge badge-elevated mono">${ov.forecast_type === 'monthly_recursive' ? 'Monthly Recursive · Oct 2026' : 'Day-Ahead · Aug–Sep 2026'}</span>
            <button class="btn btn-primary btn-sm" onclick="window.GridApp.navigate('forecast-15m')">15-Min Schedule</button>
          </div>
        </div>

        <!-- ROW 1: Gauge | Main 15-Min Forecast Chart | Stacked Summary | Dual Peak/Accuracy Rings -->
        <div class="bento-row-1">
          <div class="card" style="display:flex;flex-direction:column;justify-content:space-between;align-items:center;text-align:center;">
            <div style="width:100%;display:flex;justify-content:space-between;align-items:center;">
              <h2 class="card-title">Monitored Feeders</h2>
              <span class="status-dot"></span>
            </div>
            ${renderRingGauge({
              valueText: fmtInt(ov.n_feeders),
              unitText: '11 kV Feeders',
              pct: 84,
              size: 146,
              stroke: 12,
              id: 'kpi-feeders-ring',
            })}
            <span class="badge badge-neutral mono">96 Intervals / Day</span>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">15-Minute Demand Forecast</h2>
                <div class="card-sub" id="ov-interval-note">Loading forecast resolution & prediction bounds…</div>
              </div>
              <div class="toolbar" style="margin:0;gap:6px;">
                <select id="ov-feeder" class="select" style="max-width:170px;">${feederOptionsHtml(feeders, 'ALL', true)}</select>
                <select id="ov-type" class="select">
                  <option value="auto">Active</option>
                  <option value="day_ahead">Day-Ahead</option>
                  <option value="monthly_recursive">Oct Recursive</option>
                </select>
                <div class="segmented" id="ov-horizon-seg">
                  <button data-h="15min" class="active">15m</button>
                  <button data-h="hourly">1h</button>
                  <button data-h="daily">1d</button>
                </div>
                <div class="segmented" id="ov-unit-seg">
                  <button data-u="kwh" class="active">kWh</button>
                  <button data-u="kw">kW</button>
                </div>
              </div>
            </div>
            <div class="chart-box compact"><canvas id="ov-main-chart"></canvas></div>
          </div>

          <div class="stack-col">
            <div class="card" style="flex:1;display:flex;flex-direction:column;justify-content:center;text-align:center;">
              <div class="kpi-label">Total Predicted Demand</div>
              <div class="kpi-value glow mono" id="kpi-total-mwh" style="font-size:28px;margin-top:8px;">—</div>
              <div class="kpi-meta">${ov.total_actual_mwh !== null ? `Observed: ${fmtNum(ov.total_actual_mwh, 1)} MWh` : 'Full forecast period'}</div>
            </div>
            <div class="card" style="flex:1;display:flex;flex-direction:column;justify-content:center;text-align:center;">
              <div class="kpi-label">Average Daily Energy</div>
              <div class="kpi-value mono" id="kpi-avg-daily" style="font-size:25px;margin-top:8px;">—</div>
              <div class="kpi-meta mono">${fmtNum(ov.average_daily_kwh, 0)} kWh / day</div>
            </div>
          </div>

          <div class="card" style="display:flex;flex-direction:column;justify-content:space-between;">
            <div class="card-header" style="margin-bottom:4px;">
              <div>
                <h2 class="card-title">Peak & Accuracy</h2>
                <div class="card-sub mono">${esc(ov.peak_demand_time || 'Coincident Peak')}</div>
              </div>
              <span class="badge badge-elevated">Live KPI</span>
            </div>
            <div class="dual-gauges">
              ${renderRingGauge({
                valueText: fmtNum(ov.max_predicted_power_mw, 2),
                unitText: 'Peak MW',
                pct: peakUtilPct,
                size: 112,
                stroke: 10,
                id: 'kpi-peak-ring',
              })}
              ${renderRingGauge({
                valueText: ov.wape !== null ? `${fmtNum(accPct, 1)}%` : fmtInt(ov.n_abnormal_feeders),
                unitText: ov.wape !== null ? '1−WAPE' : 'Flagged',
                pct: ov.wape !== null ? accPct : Math.min(100, ov.n_abnormal_feeders * 3),
                size: 112,
                stroke: 10,
                critical: ov.wape === null && ov.n_abnormal_feeders > 0,
              })}
            </div>
            <div style="display:flex;justify-content:space-between;font-size:11.5px;color:var(--text-muted);margin-top:6px;">
              <span>Slot Max: <strong class="mono text-amber">${fmtNum(ov.max_predicted_15min_kwh, 1)} kWh</strong></span>
              <span>Abnormal: <strong class="mono" style="color:var(--status-critical);">${fmtInt(ov.n_abnormal_feeders)}</strong></span>
            </div>
          </div>
        </div>

        <!-- ROW 2: Daily Summary | Hourly Peak Profile | Highest Feeder | Abnormal Watchlist -->
        <div class="bento-row-2">
          <div class="card" style="display:flex;flex-direction:column;justify-content:space-between;">
            <div>
              <h2 class="card-title">Daily Demand Summary</h2>
              <div class="card-sub">Coincident day-over-day peak</div>
            </div>
            <div style="margin:14px 0;">
              <div class="kpi-label">Latest Day Peak</div>
              <div class="kpi-value mono" style="font-size:28px;">${fmtNum(ov.latest_day_peak_kwh, 1)} <span style="font-size:13px;color:var(--text-muted);">kWh</span></div>
              <div class="kpi-meta" style="margin-top:8px;">
                Prior Day: <span class="mono">${ov.previous_day_peak_kwh !== null ? `${fmtNum(ov.previous_day_peak_kwh, 1)} kWh` : '—'}</span>
              </div>
              ${ov.peak_change_pct !== null ? `<div style="margin-top:6px;"><span class="badge ${ov.peak_change_pct >= 0 ? 'badge-warning' : 'badge-normal'} mono">${ov.peak_change_pct >= 0 ? '+' : ''}${ov.peak_change_pct}% vs prior day</span></div>` : ''}
            </div>
            <div style="display:flex;gap:12px;font-size:11.5px;color:var(--text-muted);">
              <span><span style="color:var(--orange-primary);">●</span> Peak</span>
              <span><span style="color:var(--status-normal);">●</span> Normal</span>
              <span><span style="color:var(--status-critical);">●</span> Alert</span>
            </div>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Peak Hour Distribution</h2>
                <div class="card-sub">Coincident system demand across 24 hours (18:00–22:00 peak window)</div>
              </div>
              <button class="btn btn-secondary btn-sm" onclick="window.GridApp.navigate('peak-analysis')">Peak Analysis</button>
            </div>
            <div class="chart-box compact"><canvas id="ov-peak-chart"></canvas></div>
          </div>

          <div class="card" style="display:flex;flex-direction:column;justify-content:space-between;">
            <div>
              <h2 class="card-title">Highest-Demand Feeder</h2>
              <div class="card-sub">Single-interval peak leader</div>
            </div>
            <div style="margin:12px 0;">
              <div class="mono text-amber" style="font-size:16px;font-weight:700;cursor:pointer;" onclick="window.GridApp.openFeeder('${esc(ov.highest_demand_feeder.meter_code)}')">
                ${esc(ov.highest_demand_feeder.meter_code)}
              </div>
              <div style="font-size:12px;color:var(--text-muted);margin-top:2px;">${esc(ov.highest_demand_feeder.substation)}</div>
              <div class="kpi-value glow mono" style="font-size:28px;margin-top:10px;">${fmtNum(ov.highest_demand_feeder.peak_pred_kwh, 2)} <span style="font-size:13px;color:var(--text-muted);">kWh</span></div>
              <div class="kpi-meta mono">${fmtNum(ov.highest_demand_feeder.peak_power_kw, 1)} kW avg power</div>
            </div>
            <button class="btn btn-secondary btn-sm" style="width:100%;justify-content:center;" onclick="window.GridApp.openFeeder('${esc(ov.highest_demand_feeder.meter_code)}')">Inspect Feeder</button>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Abnormal Feeder Watchlist</h2>
                <div class="card-sub">Historical zero-rate & variability flags</div>
              </div>
              <button class="btn btn-secondary btn-sm" onclick="window.GridApp.navigate('anomalies-all')">View All</button>
            </div>
            <div style="display:grid;gap:8px;">
              ${((ov.watchlist && ov.watchlist.abnormal_warnings) || []).slice(0, 4).map((a) => `
                <div class="clickable-row" onclick="window.GridApp.openFeeder('${esc(a.meter_code)}')"
                     style="padding:9px 11px;border-radius:10px;background:var(--bg-secondary);border:1px solid var(--border-subtle);display:flex;justify-content:space-between;align-items:center;">
                  <div>
                    <div class="mono text-amber" style="font-weight:600;font-size:12.5px;">${esc(a.meter_code)}</div>
                    <div style="font-size:11px;color:var(--text-muted);">${esc(a.substation)}</div>
                  </div>
                  <div style="text-align:right;">
                    <span class="badge ${a.zero_rate_pct > 25 ? 'badge-critical' : 'badge-warning'} mono">${fmtNum(a.zero_rate_pct, 1)}% zero</span>
                  </div>
                </div>
              `).join('') || `<div style="color:var(--text-muted);font-size:12.5px;padding:18px 0;text-align:center;">No high-zero abnormal feeders detected.</div>`}
            </div>
          </div>
        </div>

        <!-- ROW 3: Top 5 High-Demand Feeders | Forecast Accuracy & Data Quality Strip -->
        <div class="bento-row-3">
          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Top 5 High-Demand Feeders</h2>
                <div class="card-sub">Click any feeder to open its 5-chart intelligence profile</div>
              </div>
              <div style="display:flex;gap:8px;align-items:center;">
                <div class="segmented" id="ov-watch-seg">
                  <button data-w="highest_demand" class="active">Demand</button>
                  <button data-w="highest_variability">Variability</button>
                </div>
                <button class="btn btn-secondary btn-sm" onclick="window.GridApp.navigate('feeders-all')">View All</button>
              </div>
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Feeder ID</th><th>Substation</th><th>Peak 15m kWh</th><th>CV</th><th>Zero %</th><th>WAPE</th></tr></thead>
                <tbody id="ov-watch-body"></tbody>
              </table>
            </div>
          </div>

          <div class="card" style="display:flex;flex-direction:column;justify-content:space-between;">
            <div class="card-header">
              <div>
                <h2 class="card-title">Model Performance & Data Quality</h2>
                <div class="card-sub">50/50 LightGBM + CatBoost GPU Ensemble (L1/MAE Objective)</div>
              </div>
              <button class="btn btn-secondary btn-sm" onclick="window.GridApp.navigate('model-performance')">Full Evaluation</button>
            </div>
            <div class="kpi-grid" style="margin-bottom:0;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));">
              <div style="padding:14px;border-radius:12px;background:var(--bg-secondary);border:1px solid var(--border-subtle);">
                <div class="kpi-label">Val WAPE</div>
                <div class="mono text-orange" style="font-size:22px;font-weight:700;margin-top:6px;">${ov.wape !== null ? fmtNum(ov.wape, 4) : '—'}</div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:4px;">Genuine validation</div>
              </div>
              <div style="padding:14px;border-radius:12px;background:var(--bg-secondary);border:1px solid var(--border-subtle);">
                <div class="kpi-label">Val MAE</div>
                <div class="mono text-amber" style="font-size:22px;font-weight:700;margin-top:6px;">${ov.mae !== null ? fmtNum(ov.mae, 4) : '—'}</div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:4px;">kWh / 15-min</div>
              </div>
              <div style="padding:14px;border-radius:12px;background:var(--bg-secondary);border:1px solid var(--border-subtle);">
                <div class="kpi-label">Abnormal Flags</div>
                <div class="mono" style="font-size:22px;font-weight:700;margin-top:6px;color:var(--status-critical);">${fmtInt(ov.n_abnormal_feeders)}</div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:4px;">&gt;25% zero rate</div>
              </div>
              <div style="padding:14px;border-radius:12px;background:var(--bg-secondary);border:1px solid var(--border-subtle);">
                <div class="kpi-label">Data Feeds</div>
                <div style="display:flex;flex-direction:column;gap:5px;margin-top:7px;">
                  <span class="badge ${ov.feeder_master_enabled ? 'badge-normal' : 'badge-warning'}">Master: ${ov.feeder_master_enabled ? 'OK' : 'Off'}</span>
                  <span class="badge ${ov.weather_enabled ? 'badge-normal' : 'badge-neutral'}">Weather: ${ov.weather_enabled ? 'On' : 'Opt'}</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    animateCounter(document.getElementById('kpi-feeders-ring'), ov.n_feeders, 0);
    animateCounter(document.getElementById('kpi-total-mwh'), ov.total_forecast_mwh, 1, ' MWh');
    animateCounter(document.getElementById('kpi-avg-daily'), ov.average_daily_mwh, 2, ' MWh');
    animateCounter(document.getElementById('kpi-peak-ring'), ov.max_predicted_power_mw, 2);

    // Render Row 2 hourly peak distribution area chart
    if (peakData && peakData.hourly_distribution && peakData.hourly_distribution.length) {
      const c = Charts.palette();
      Charts.renderLineChart(
        'ov-peak-chart',
        peakData.hourly_distribution.map((h) => h.label),
        [
          {
            label: 'Max Coincident (kWh/15m)',
            data: peakData.hourly_distribution.map((h) => h.max_kwh),
            borderColor: c.orange,
            borderWidth: 2.3,
            pointRadius: 0,
            useOrangeArea: true,
            tension: 0.3,
          },
          {
            label: 'Avg Coincident (kWh/15m)',
            data: peakData.hourly_distribution.map((h) => h.avg_kwh),
            borderColor: c.lightAmber,
            borderWidth: 1.6,
            borderDash: [4, 4],
            pointRadius: 0,
            fill: false,
            tension: 0.3,
          },
        ],
        'kWh'
      );
    }

    let activeHorizon = '15min';
    let activeUnit = 'kwh';

    async function loadMainChart() {
      const meter = document.getElementById('ov-feeder').value;
      const ftype = document.getElementById('ov-type').value;
      try {
        const data = await request(
          `/api/forecast?meter_code=${encodeURIComponent(meter)}&forecast_type=${encodeURIComponent(ftype)}&forecast_horizon=${activeHorizon}&days=7&page=1&page_size=1`
        );
        document.getElementById('ov-interval-note').innerHTML = `${esc(data.horizon_label)} · ${intervalBadge(data.interval_method)}`;
        Charts.renderForecastChart('ov-main-chart', data.series, {
          usePower: activeUnit === 'kw',
          horizon: activeHorizon,
        });
      } catch (err) {
        toast(err.message, 'err');
      }
    }

    function renderWatchlist(key) {
      const rows = (ov.watchlist && ov.watchlist[key]) || [];
      const tbody = document.getElementById('ov-watch-body');
      if (!rows.length) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;color:var(--text-muted);">No feeders in this watchlist category.</td></tr>`;
        return;
      }
      tbody.innerHTML = rows.map((r) => `
        <tr class="clickable-row" onclick="window.GridApp.openFeeder('${esc(r.meter_code)}')">
          <td class="mono text-amber" style="font-weight:600;">${esc(r.meter_code)}</td>
          <td>${esc(r.substation)}</td>
          <td class="mono text-orange" style="font-weight:600;">${fmtNum(r.peak_pred_kwh, 3)}</td>
          <td class="mono">${fmtNum(r.variability_cv, 3)}</td>
          <td class="mono">${fmtNum(r.zero_rate_pct, 1)}%</td>
          <td class="mono">${r.feeder_wape !== null ? fmtNum(r.feeder_wape, 4) : '—'}</td>
        </tr>
      `).join('');
    }

    document.getElementById('ov-feeder').addEventListener('change', loadMainChart);
    document.getElementById('ov-type').addEventListener('change', loadMainChart);
    document.querySelectorAll('#ov-horizon-seg button').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#ov-horizon-seg button').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        activeHorizon = btn.dataset.h;
        loadMainChart();
      });
    });
    document.querySelectorAll('#ov-unit-seg button').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#ov-unit-seg button').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        activeUnit = btn.dataset.u;
        loadMainChart();
      });
    });
    document.querySelectorAll('#ov-watch-seg button').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#ov-watch-seg button').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        renderWatchlist(btn.dataset.w);
      });
    });

    renderWatchlist('highest_demand');
    await loadMainChart();
  }

  // =========================================================================
  // 2. MODULE 1 & 2: 15-MINUTE & DAY-AHEAD FORECASTING
  // =========================================================================
  async function renderForecast15m(root, defaultType = 'auto', heading = '15-Minute Demand Forecasting') {
    const feeders = await getQuickFeeders();
    const firstFeeder = feeders[0] ? feeders[0].meter_code : 'ALL';

    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">${esc(heading)}</h1>
            <p class="page-subtitle">96-block/day feeder demand schedule. Active energy import (kWh/15-min) is explicitly separated from average power (kW = kWh × 4).</p>
          </div>
          <div class="header-actions">
            <button id="f15-csv-btn" class="btn btn-secondary btn-sm">Export CSV</button>
            <button id="f15-xlsx-btn" class="btn btn-primary btn-sm">Export Excel</button>
          </div>
        </div>

        <div class="card" style="margin-bottom:16px;">
          <div class="toolbar">
            <select id="f15-feeder" class="select">${feederOptionsHtml(feeders, firstFeeder, true)}</select>
            <select id="f15-type" class="select">
              <option value="day_ahead" ${defaultType === 'day_ahead' ? 'selected' : ''}>Day-Ahead (Val: Aug–Sep 2026)</option>
              <option value="monthly_recursive" ${defaultType === 'monthly_recursive' ? 'selected' : ''}>Monthly Recursive (Test: Oct 2026)</option>
              <option value="auto" ${defaultType === 'auto' ? 'selected' : ''}>Auto (Active)</option>
            </select>
            <input id="f15-start" class="input mono" type="date" title="Start date" />
            <input id="f15-end" class="input mono" type="date" title="End date" />
            <select id="f15-horizon" class="select">
              <option value="15min" selected>15-Minute Resolution</option>
              <option value="hourly">Hourly Summary</option>
              <option value="daily">Daily Summary</option>
            </select>
            <input id="f15-search" class="input" type="search" placeholder="Filter meter code…" style="width:160px;" />
            <button id="f15-apply" class="btn btn-primary btn-sm">Apply Filter</button>
          </div>
          <div id="f15-meta-bar" style="margin-bottom:12px;font-size:12.5px;color:var(--text-secondary);display:flex;gap:10px;flex-wrap:wrap;align-items:center;"></div>
          <div class="chart-box"><canvas id="f15-chart"></canvas></div>
        </div>

        <div class="card">
          <div class="card-header">
            <h2 class="card-title">Interval Forecast Schedule</h2>
            <select id="f15-sort" class="select">
              <option value="timestamp:asc">Timestamp ↑</option>
              <option value="timestamp:desc">Timestamp ↓</option>
              <option value="predicted_kwh:desc">Predicted kWh ↓</option>
              <option value="predicted_kwh:asc">Predicted kWh ↑</option>
            </select>
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Feeder Code</th><th>Interval End Time</th><th>Predicted kWh</th><th>Avg Power (kW)</th>
                  <th>Observed kWh</th><th>Lower Bound</th><th>Upper Bound</th><th>Status</th>
                </tr>
              </thead>
              <tbody id="f15-tbody"></tbody>
            </table>
          </div>
          <div class="pagination" id="f15-pager"></div>
        </div>
      </div>
    `;

    let page = 1;
    async function load(notify = false) {
      const meter = document.getElementById('f15-feeder').value;
      const ftype = document.getElementById('f15-type').value;
      const horizon = document.getElementById('f15-horizon').value;
      const start = document.getElementById('f15-start').value;
      const end = document.getElementById('f15-end').value;
      const search = document.getElementById('f15-search').value.trim();
      const [sortBy, sortDir] = document.getElementById('f15-sort').value.split(':');

      const params = new URLSearchParams({
        meter_code: meter,
        forecast_type: ftype,
        forecast_horizon: horizon,
        page: String(page),
        page_size: '96',
        sort_by: sortBy,
        sort_dir: sortDir,
      });
      if (start) params.set('start_time', `${start} 00:00:00`);
      if (end) params.set('end_time', `${end} 23:59:59`);
      if (!start && !end) params.set('days', defaultType === 'day_ahead' ? '1' : '3');
      if (search) params.set('search', search);

      let data;
      try {
        data = await request(`/api/forecast?${params.toString()}`);
      } catch (err) {
        if (err.status === 503 && ftype === 'day_ahead') {
          params.set('forecast_type', 'auto');
          document.getElementById('f15-type').value = 'auto';
          data = await request(`/api/forecast?${params.toString()}`);
          toast('Validation parquet not found — switched automatically to available test forecast.', 'info');
        } else {
          throw err;
        }
      }
      document.getElementById('f15-meta-bar').innerHTML = `
        <span><strong>${esc(data.horizon_label)}</strong></span>
        ${intervalBadge(data.interval_method)}
        <span class="mono text-amber">Peak: ${fmtNum(data.summary.peak_predicted_kwh, 3)} kWh (${fmtNum(data.summary.peak_avg_power_kw, 2)} kW) at ${esc(data.summary.peak_timestamp || '—')}</span>
        <span class="mono">Total: ${fmtNum(data.summary.total_predicted_mwh, 3)} MWh</span>
      `;
      Charts.renderForecastChart('f15-chart', data.series, { horizon });

      const tbody = document.getElementById('f15-tbody');
      if (!data.rows.length) {
        tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:var(--text-muted);">No forecast rows in this window.</td></tr>`;
      } else {
        tbody.innerHTML = data.rows.map((r) => `
          <tr>
            <td class="mono text-amber">${esc(r.meter_code)}</td>
            <td class="mono">${esc(r.timestamp)}</td>
            <td class="mono text-orange" style="font-weight:600;">${fmtNum(r.predicted_kwh, 4)}</td>
            <td class="mono">${fmtNum(r.avg_power_kw, 2)}</td>
            <td class="mono">${r.actual_kwh !== null ? fmtNum(r.actual_kwh, 4) : '—'}</td>
            <td class="mono">${fmtNum(r.lower_bound, 4)}</td>
            <td class="mono">${fmtNum(r.upper_bound, 4)}</td>
            <td><span class="badge ${r.forecast_type === 'monthly_recursive' ? 'badge-warning' : 'badge-normal'}">${esc(r.forecast_status)}</span></td>
          </tr>
        `).join('');
      }

      const pg = data.pagination;
      document.getElementById('f15-pager').innerHTML = `
        <span>Showing page <strong>${pg.page}</strong> of <strong>${pg.total_pages}</strong> (${fmtInt(pg.total_rows)} rows)</span>
        <div style="display:flex;gap:8px;">
          <button class="btn btn-secondary btn-sm" id="f15-prev" ${pg.page <= 1 ? 'disabled' : ''}>Previous</button>
          <button class="btn btn-secondary btn-sm" id="f15-next" ${pg.page >= pg.total_pages ? 'disabled' : ''}>Next</button>
        </div>
      `;
      document.getElementById('f15-prev')?.addEventListener('click', () => { page = Math.max(1, page - 1); load(); });
      document.getElementById('f15-next')?.addEventListener('click', () => { page = Math.min(pg.total_pages, page + 1); load(); });
      if (notify) toast('Forecast filter applied.', 'ok');
    }

    document.getElementById('f15-apply').addEventListener('click', () => { page = 1; load(true); });
    document.getElementById('f15-sort').addEventListener('change', () => { page = 1; load(); });
    document.getElementById('f15-csv-btn').addEventListener('click', () => {
      const m = document.getElementById('f15-feeder').value;
      const ft = document.getElementById('f15-type').value;
      triggerDownload(`/api/reports/csv?report_type=daily&meter_code=${encodeURIComponent(m)}&forecast_type=${encodeURIComponent(ft)}`);
    });
    document.getElementById('f15-xlsx-btn').addEventListener('click', () => {
      const m = document.getElementById('f15-feeder').value;
      const ft = document.getElementById('f15-type').value;
      triggerDownload(`/api/reports/excel?report_type=daily&meter_code=${encodeURIComponent(m)}&forecast_type=${encodeURIComponent(ft)}`);
    });

    await load(false);
  }

  // =========================================================================
  // 3. MODULE 3: MONTHLY RECURSIVE FORECASTING
  // =========================================================================
  async function renderMonthlyForecast(root) {
    const feeders = await getQuickFeeders();
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Monthly Recursive Forecasting</h1>
            <p class="page-subtitle">October 2026 day-by-day recursive schedule generated by <span class="mono text-amber">recursive_month_predict</span>.</p>
          </div>
          <div class="header-actions">
            <select id="m-feeder" class="select">${feederOptionsHtml(feeders, 'ALL', true)}</select>
            <button id="m-export-pdf" class="btn btn-secondary btn-sm">PDF Report</button>
            <button id="m-export-csv" class="btn btn-primary btn-sm">CSV</button>
          </div>
        </div>
        <div class="notice-banner warn">
          <strong>Recursive Forecast Distinction:</strong> All October 2026 values are multi-step recursive predictions (not observed actuals). Uncertainty widens modestly across the 31-day horizon.
        </div>
        <div class="kpi-grid" id="m-kpis"></div>
        <div class="card" style="margin-bottom:16px;">
          <div class="card-header">
            <div>
              <h2 class="card-title">Daily Energy & Uncertainty Trend (Oct 2026)</h2>
              <div class="card-sub" id="m-interval-note"></div>
            </div>
          </div>
          <div class="chart-box tall"><canvas id="m-chart"></canvas></div>
        </div>
        <div class="card">
          <div class="card-header"><h2 class="card-title">Daily Schedule Breakdown</h2></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Date</th><th>Total Energy (kWh)</th><th>Avg 15m kWh</th><th>Max 15m kWh</th><th>Max Power (kW)</th><th>Lower Total kWh</th><th>Upper Total kWh</th><th>Source</th></tr></thead>
              <tbody id="m-tbody"></tbody>
            </table>
          </div>
        </div>
      </div>
    `;

    async function load() {
      const meter = document.getElementById('m-feeder').value;
      const data = await request(`/api/forecast/monthly?meter_code=${encodeURIComponent(meter)}`);
      const s = data.summary;
      document.getElementById('m-kpis').innerHTML = `
        <div class="kpi-card"><div class="kpi-label">Total Monthly Energy</div><div class="kpi-value glow mono">${fmtNum(s.total_energy_mwh, 2)} MWh</div><div class="kpi-meta">${fmtNum(s.total_energy_kwh, 0)} kWh across ${s.days_forecasted} days</div></div>
        <div class="kpi-card"><div class="kpi-label">Average Daily Demand</div><div class="kpi-value mono">${fmtNum(s.avg_daily_kwh, 1)} kWh</div><div class="kpi-meta">Daily CV: ${fmtNum(s.daily_variability_cv_pct, 1)}%</div></div>
        <div class="kpi-card"><div class="kpi-label">Highest-Demand Date</div><div class="kpi-value mono" style="font-size:21px;">${esc(s.highest_demand_date)}</div><div class="kpi-meta">${fmtNum(s.highest_daily_kwh, 1)} kWh total</div></div>
        <div class="kpi-card"><div class="kpi-label">Max 15-Min Peak</div><div class="kpi-value mono">${fmtNum(s.max_avg_power_kw, 1)} kW</div><div class="kpi-meta">${fmtNum(s.max_15min_kwh, 3)} kWh / slot</div></div>
      `;
      document.getElementById('m-interval-note').innerHTML = `${intervalBadge(data.interval_method)} · ${esc(data.interval_note)}`;

      const c = Charts.palette();
      Charts.renderLineChart('m-chart', data.daily_series.map((d) => d.date), [
        { label: 'Upper Daily Total (kWh)', data: data.daily_series.map((d) => d.upper_total_kwh), borderColor: c.bandLine, backgroundColor: c.bandFill, fill: '+1', pointRadius: 0, borderWidth: 1 },
        { label: 'Lower Daily Total (kWh)', data: data.daily_series.map((d) => d.lower_total_kwh), borderColor: c.bandLine, fill: false, pointRadius: 0, borderWidth: 1 },
        { label: 'Predicted Daily Energy (kWh)', data: data.daily_series.map((d) => d.total_kwh), borderColor: c.orange, borderWidth: 2.4, pointRadius: 3, pointBackgroundColor: c.lightAmber, useOrangeArea: true, tension: 0.28 },
      ], 'Daily Energy (kWh)');

      document.getElementById('m-tbody').innerHTML = data.daily_series.map((r) => `
        <tr>
          <td class="mono">${esc(r.date)}</td>
          <td class="mono text-orange" style="font-weight:600;">${fmtNum(r.total_kwh, 2)}</td>
          <td class="mono">${fmtNum(r.avg_interval_kwh, 3)}</td>
          <td class="mono">${fmtNum(r.max_interval_kwh, 3)}</td>
          <td class="mono text-amber">${fmtNum(r.max_power_kw, 2)}</td>
          <td class="mono">${fmtNum(r.lower_total_kwh, 2)}</td>
          <td class="mono">${fmtNum(r.upper_total_kwh, 2)}</td>
          <td><span class="badge badge-warning">Recursive Forecast</span></td>
        </tr>
      `).join('');
    }

    document.getElementById('m-feeder').addEventListener('change', load);
    document.getElementById('m-export-pdf').addEventListener('click', () => triggerDownload(`/api/reports/pdf?report_type=monthly&meter_code=${encodeURIComponent(document.getElementById('m-feeder').value)}`));
    document.getElementById('m-export-csv').addEventListener('click', () => triggerDownload(`/api/reports/csv?report_type=monthly&meter_code=${encodeURIComponent(document.getElementById('m-feeder').value)}`));
    await load();
  }

  // =========================================================================
  // 4. MODULE 9: FORECAST UNCERTAINTY
  // =========================================================================
  async function renderUncertainty(root) {
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Forecast Uncertainty & Prediction Intervals</h1>
            <p class="page-subtitle">P10 lower bound, P50 point forecast, P90 upper bound, and empirical interval coverage diagnostics.</p>
          </div>
          <div class="header-actions">
            <select id="unc-type" class="select">
              <option value="auto" selected>Auto (Active Dataset)</option>
              <option value="day_ahead">Day-Ahead (Trained Quantile P10–P90)</option>
              <option value="monthly_recursive">Monthly Recursive (Calibrated / Estimate)</option>
            </select>
          </div>
        </div>
        <div id="unc-banner" class="notice-banner"></div>
        <div class="kpi-grid" id="unc-kpis"></div>
        <div class="card" style="margin-bottom:16px;">
          <div class="card-header"><h2 class="card-title">Diurnal Prediction Interval Profile (00:00 – 23:00)</h2></div>
          <div class="chart-box"><canvas id="unc-chart"></canvas></div>
        </div>
        <div class="card">
          <div class="card-header"><h2 class="card-title">Feeders with Widest Prediction Intervals</h2></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Feeder Code</th><th>Avg P10 kWh</th><th>Avg P50 kWh</th><th>Avg P90 kWh</th><th>Avg Width kWh</th><th>Median Rel. Width %</th><th>Empirical Coverage %</th></tr></thead>
              <tbody id="unc-tbody"></tbody>
            </table>
          </div>
        </div>
      </div>
    `;

    async function load() {
      const ft = document.getElementById('unc-type').value;
      const data = await request(`/api/forecast/uncertainty?forecast_type=${encodeURIComponent(ft)}`);
      const s = data.summary;
      const banner = document.getElementById('unc-banner');
      banner.className = `notice-banner ${data.is_statistically_calibrated ? '' : 'warn'}`;
      banner.innerHTML = `${intervalBadge(data.interval_method)} &nbsp; ${esc(data.interval_note)}`;

      document.getElementById('unc-kpis').innerHTML = `
        <div class="kpi-card"><div class="kpi-label">Avg Interval Width</div><div class="kpi-value mono">${fmtNum(s.avg_interval_width_kwh, 4)} kWh</div><div class="kpi-meta">P90 − P10 per 15-min slot</div></div>
        <div class="kpi-card"><div class="kpi-label">Median Relative Width</div><div class="kpi-value mono">${s.median_relative_width_pct !== null ? `${fmtNum(s.median_relative_width_pct, 1)}%` : '—'}</div><div class="kpi-meta">Relative to P50 forecast</div></div>
        <div class="kpi-card normal"><div class="kpi-label">Empirical Coverage</div><div class="kpi-value mono">${s.empirical_coverage_pct !== null ? `${fmtNum(s.empirical_coverage_pct, 1)}%` : 'N/A (Future)'}</div><div class="kpi-meta">Target nominal P10–P90: 80.0%</div></div>
        <div class="kpi-card"><div class="kpi-label">Feeders Evaluated</div><div class="kpi-value mono">${fmtInt(s.feeders_analyzed)}</div><div class="kpi-meta">Active monitored feeders</div></div>
      `;

      const c = Charts.palette();
      Charts.renderLineChart('unc-chart', data.hourly_profile.map((h) => `${String(h.hour).padStart(2, '0')}:00`), [
        { label: 'P90 Upper (kWh)', data: data.hourly_profile.map((h) => h.avg_p90), borderColor: c.bandLine, backgroundColor: c.bandFill, fill: '+1', pointRadius: 0 },
        { label: 'P10 Lower (kWh)', data: data.hourly_profile.map((h) => h.avg_p10), borderColor: c.bandLine, fill: false, pointRadius: 0 },
        { label: 'P50 Forecast (kWh)', data: data.hourly_profile.map((h) => h.avg_p50), borderColor: c.orange, borderWidth: 2.4, pointRadius: 2.5, pointBackgroundColor: c.lightAmber, fill: false, tension: 0.28 },
      ], 'Avg 15-min kWh');

      document.getElementById('unc-tbody').innerHTML = data.top_uncertain_feeders.map((f) => `
        <tr class="clickable-row" onclick="window.GridApp.openFeeder('${esc(f.meter_code)}')">
          <td class="mono text-amber" style="font-weight:600;">${esc(f.meter_code)}</td>
          <td class="mono">${fmtNum(f.avg_p10_kwh, 3)}</td>
          <td class="mono text-orange">${fmtNum(f.avg_pred_kwh, 3)}</td>
          <td class="mono">${fmtNum(f.avg_p90_kwh, 3)}</td>
          <td class="mono" style="font-weight:600;">${fmtNum(f.avg_width_kwh, 3)}</td>
          <td class="mono">${f.median_rel_width_pct !== null ? `${fmtNum(f.median_rel_width_pct, 1)}%` : '—'}</td>
          <td class="mono">${f.empirical_coverage_pct !== null ? `${fmtNum(f.empirical_coverage_pct, 1)}%` : '—'}</td>
        </tr>
      `).join('');
    }
    document.getElementById('unc-type').addEventListener('change', load);
    await load();
  }

  // =========================================================================
  // 5. MODULE 4: FEEDER INTELLIGENCE (Directory, Detail, Comparison)
  // =========================================================================
  async function renderAllFeeders(root) {
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Feeder Intelligence Directory</h1>
            <p class="page-subtitle">Search, filter by Circle/Division/Substation, and click any 11 kV feeder for its full analytical profile.</p>
          </div>
          <div class="header-actions">
            <button class="btn btn-secondary btn-sm" onclick="window.GridApp.navigate('feeders-compare')">Compare Feeders</button>
            <button class="btn btn-primary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/csv?report_type=feeder')">Export CSV</button>
          </div>
        </div>

        <div class="card">
          <div class="toolbar">
            <input id="fd-search" class="input" type="search" placeholder="Search feeder code or substation…" style="min-width:220px;" />
            <select id="fd-circle" class="select"><option value="">All Circles</option></select>
            <select id="fd-division" class="select"><option value="">All Divisions</option></select>
            <select id="fd-substation" class="select"><option value="">All Substations</option></select>
            <select id="fd-sort" class="select">
              <option value="peak_pred_kwh:desc">Peak Demand ↓</option>
              <option value="daily_avg_kwh:desc">Daily Avg ↓</option>
              <option value="zero_rate:desc">Zero Rate ↓</option>
              <option value="feeder_wape:asc">Best WAPE ↑</option>
              <option value="meter_code:asc">Meter Code A–Z</option>
            </select>
            <button id="fd-apply" class="btn btn-primary btn-sm">Filter</button>
          </div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>Feeder Code</th><th>Circle</th><th>Division</th><th>Substation</th><th>Daily Avg kWh</th><th>Peak 15m kWh</th><th>Zero %</th><th>WAPE</th><th>Status</th></tr>
              </thead>
              <tbody id="fd-tbody"></tbody>
            </table>
          </div>
          <div class="pagination" id="fd-pager"></div>
        </div>
      </div>
    `;

    let page = 1;
    let filtersPopulated = false;

    async function load() {
      const [sortBy, sortDir] = document.getElementById('fd-sort').value.split(':');
      const params = new URLSearchParams({
        page: String(page), page_size: '25', sort_by: sortBy, sort_dir: sortDir,
      });
      const s = document.getElementById('fd-search').value.trim();
      const c = document.getElementById('fd-circle').value;
      const d = document.getElementById('fd-division').value;
      const sub = document.getElementById('fd-substation').value;
      if (s) params.set('search', s);
      if (c) params.set('circle', c);
      if (d) params.set('division', d);
      if (sub) params.set('substation', sub);

      const data = await request(`/api/feeders?${params.toString()}`);
      if (!filtersPopulated && data.filters) {
        filtersPopulated = true;
        const fill = (id, vals, label) => {
          document.getElementById(id).innerHTML = `<option value="">All ${label}</option>` + vals.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
        };
        fill('fd-circle', data.filters.circles, 'Circles');
        fill('fd-division', data.filters.divisions, 'Divisions');
        fill('fd-substation', data.filters.substations, 'Substations');
      }

      document.getElementById('fd-tbody').innerHTML = data.items.map((f) => `
        <tr class="clickable-row" onclick="window.GridApp.openFeeder('${esc(f.meter_code)}')">
          <td class="mono text-amber" style="font-weight:600;">${esc(f.meter_code)}</td>
          <td>${esc(f.circle)}</td>
          <td>${esc(f.division)}</td>
          <td>${esc(f.substation)}</td>
          <td class="mono">${fmtNum(f.daily_avg_kwh, 1)}</td>
          <td class="mono text-orange" style="font-weight:600;">${fmtNum(f.peak_pred_kwh, 3)}</td>
          <td class="mono">${fmtNum(f.zero_rate_pct, 1)}%</td>
          <td class="mono">${f.feeder_wape !== null ? fmtNum(f.feeder_wape, 4) : '—'}</td>
          <td>${severityBadge(f.status)}</td>
        </tr>
      `).join('') || `<tr><td colspan="9" style="text-align:center;color:var(--text-muted);">No matching feeders found.</td></tr>`;

      const pg = data.pagination;
      document.getElementById('fd-pager').innerHTML = `
        <span>Page <strong>${pg.page}</strong> of <strong>${pg.total_pages}</strong> (${fmtInt(pg.total_rows)} feeders)</span>
        <div style="display:flex;gap:8px;">
          <button class="btn btn-secondary btn-sm" id="fd-prev" ${pg.page <= 1 ? 'disabled' : ''}>Previous</button>
          <button class="btn btn-secondary btn-sm" id="fd-next" ${pg.page >= pg.total_pages ? 'disabled' : ''}>Next</button>
        </div>
      `;
      document.getElementById('fd-prev')?.addEventListener('click', () => { page = Math.max(1, page - 1); load(); });
      document.getElementById('fd-next')?.addEventListener('click', () => { page = Math.min(pg.total_pages, page + 1); load(); });
    }

    document.getElementById('fd-apply').addEventListener('click', () => { page = 1; load(); });
    document.getElementById('fd-sort').addEventListener('change', () => { page = 1; load(); });
    await load();
  }

  async function renderFeederDetail(root, meterCode) {
    const feeders = await getQuickFeeders();
    const target = meterCode || (feeders[0] && feeders[0].meter_code);
    if (!target) throw new Error('No feeders are available to inspect.');

    const d = await request(`/api/feeders/${encodeURIComponent(target)}`);
    const m = d.metrics;
    const info = d.info;

    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Feeder Analysis · <span class="mono text-amber" style="font-style:normal;font-size:25px;">${esc(info.meter_code)}</span></h1>
            <p class="page-subtitle">Circle: <strong>${esc(info.circle)}</strong> · Division: <strong>${esc(info.division)}</strong> · Substation: <strong>${esc(info.substation)}</strong> ${info.multiplying_factor !== null ? `· MF: <span class="mono">${info.multiplying_factor}</span>` : ''}</p>
          </div>
          <div class="header-actions">
            <select id="fdet-switch" class="select">${feederOptionsHtml(feeders, target, false)}</select>
            <button class="btn btn-primary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/pdf?report_type=daily&meter_code=${encodeURIComponent(target)}')">PDF Report</button>
          </div>
        </div>

        ${d.abnormality_indicators.map((ind) => `<div class="notice-banner ${ind.severity === 'critical' ? 'err' : 'warn'}"><strong>${esc(ind.category)}</strong> (${esc(ind.method)}): ${esc(ind.message)}</div>`).join('')}

        <div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-label">Daily Average Demand</div><div class="kpi-value mono">${fmtNum(m.daily_avg_kwh, 1)} kWh</div><div class="kpi-meta">Avg slot: ${fmtNum(m.predicted_avg_kwh, 3)} kWh</div></div>
          <div class="kpi-card"><div class="kpi-label">Daily Peak Demand</div><div class="kpi-value glow mono">${fmtNum(m.daily_peak_kwh, 3)} kWh</div><div class="kpi-meta">${fmtNum(m.daily_peak_power_kw, 2)} kW avg power</div></div>
          <div class="kpi-card"><div class="kpi-label">Monthly Forecast Energy</div><div class="kpi-value mono">${m.monthly_energy_forecast_kwh !== null ? `${fmtNum(m.monthly_energy_forecast_kwh, 0)} kWh` : '—'}</div><div class="kpi-meta">Oct 2026 recursive schedule</div></div>
          <div class="kpi-card normal"><div class="kpi-label">Forecast WAPE</div><div class="kpi-value mono">${m.forecast_wape !== null ? fmtNum(m.forecast_wape, 4) : '—'}</div><div class="kpi-meta">Avg P10–P90 width: ${fmtNum(m.avg_uncertainty_width_kwh, 3)} kWh</div></div>
          <div class="kpi-card"><div class="kpi-label">Demand Variability (CV)</div><div class="kpi-value mono">${fmtNum(m.variability_cv, 3)}</div><div class="kpi-meta">Zero rate: ${fmtNum(m.zero_rate_pct, 1)}%</div></div>
        </div>

        <div class="grid-2-eq">
          <div class="card">
            <div class="card-header"><h2 class="card-title">1. 24-Hour Demand Profile</h2></div>
            <div class="chart-box short"><canvas id="fdet-24h"></canvas></div>
          </div>
          <div class="card">
            <div class="card-header"><h2 class="card-title">2. Weekly Demand Pattern</h2></div>
            <div class="chart-box short"><canvas id="fdet-weekly"></canvas></div>
          </div>
        </div>

        <div class="card" style="margin-bottom:16px;">
          <div class="card-header"><h2 class="card-title">3. Historical vs Predicted Demand (Recent 7-Day Window)</h2></div>
          <div class="chart-box"><canvas id="fdet-hist"></canvas></div>
        </div>

        <div class="grid-2-eq">
          <div class="card">
            <div class="card-header"><h2 class="card-title">4. Daily Peak Trend</h2></div>
            <div class="chart-box short"><canvas id="fdet-daily"></canvas></div>
          </div>
          <div class="card">
            <div class="card-header"><h2 class="card-title">5. Monthly Recursive Trend (Oct 2026)</h2></div>
            <div class="chart-box short"><canvas id="fdet-monthly"></canvas></div>
          </div>
        </div>

        <div class="card">
          <div class="card-header"><h2 class="card-title">Forecast Pattern Drivers (Explainability)</h2></div>
          <ul style="margin:0;padding-left:18px;color:var(--text-secondary);display:grid;gap:6px;">
            ${d.explainability_drivers.map((txt) => `<li>${esc(txt)}</li>`).join('')}
          </ul>
        </div>
      </div>
    `;

    document.getElementById('fdet-switch').addEventListener('change', (e) => window.GridApp.openFeeder(e.target.value));

    const c = Charts.palette();
    const p24 = d.charts.profile_24h;
    Charts.renderLineChart('fdet-24h', p24.map((x) => x.label), [
      { label: 'P90', data: p24.map((x) => x.p90_kwh), borderColor: c.bandLine, backgroundColor: c.bandFill, fill: '+1', pointRadius: 0 },
      { label: 'P10', data: p24.map((x) => x.p10_kwh), borderColor: c.bandLine, fill: false, pointRadius: 0 },
      { label: 'Predicted (kWh)', data: p24.map((x) => x.pred_kwh), borderColor: c.orange, borderWidth: 2.3, pointRadius: 2, fill: false },
      ...(p24.some((x) => x.actual_kwh !== null) ? [{ label: 'Actual (kWh)', data: p24.map((x) => x.actual_kwh), borderColor: c.lightAmber, borderDash: [4, 3], borderWidth: 1.8, pointRadius: 0, fill: false }] : []),
    ], 'kWh / 15-min');

    const wk = d.charts.weekly_pattern;
    Charts.renderBarChart('fdet-weekly', wk.map((x) => x.day), [
      { label: 'Avg 15-min kWh', data: wk.map((x) => x.avg_kwh), backgroundColor: 'rgba(255, 157, 50, 0.55)' },
      { label: 'Peak 15-min kWh', data: wk.map((x) => x.peak_kwh), backgroundColor: c.orange },
    ], 'kWh');

    const hv = d.charts.hist_vs_pred;
    Charts.renderForecastChart('fdet-hist', {
      labels: hv.map((x) => x.timestamp),
      actual: hv.map((x) => x.actual_kwh),
      predicted: hv.map((x) => x.pred_kwh),
      lower_bound: hv.map((x) => x.p10_kwh),
      upper_bound: hv.map((x) => x.p90_kwh),
      power_kw: hv.map((x) => x.pred_kwh * 4),
    });

    const dt = d.charts.daily_trend;
    Charts.renderLineChart('fdet-daily', dt.map((x) => x.date), [
      { label: 'Daily Peak (kWh/15m)', data: dt.map((x) => x.peak_pred_kwh), borderColor: c.orange, borderWidth: 2.2, pointRadius: 2.5, useOrangeArea: true, tension: 0.25 },
    ], 'Peak kWh');

    const mt = d.charts.monthly_trend;
    if (mt.length) {
      Charts.renderLineChart('fdet-monthly', mt.map((x) => x.date), [
        { label: 'Recursive Daily Total (kWh)', data: mt.map((x) => x.total_kwh), borderColor: c.amber, borderWidth: 2.2, pointRadius: 2.5, useOrangeArea: true, tension: 0.25 },
      ], 'Daily kWh');
    }
  }

  async function renderFeederCompare(root) {
    const feeders = await getQuickFeeders();
    const defaults = feeders.slice(0, 3).map((f) => f.meter_code);
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Feeder Comparison</h1>
            <p class="page-subtitle">Compare 24-hour load shapes, peak magnitudes, variability, and accuracy across up to 6 feeders.</p>
          </div>
        </div>
        <div class="card" style="margin-bottom:16px;">
          <div class="toolbar">
            <input id="cmp-meters" class="input mono" style="flex:1;min-width:260px;" value="${esc(defaults.join(', '))}" placeholder="Comma-separated feeder codes" />
            <select id="cmp-type" class="select">
              <option value="day_ahead">Day-Ahead (Val)</option>
              <option value="monthly_recursive">Monthly Recursive (Oct 2026)</option>
            </select>
            <button id="cmp-run" class="btn btn-primary btn-sm">Compare</button>
          </div>
          <div class="chart-box"><canvas id="cmp-chart"></canvas></div>
        </div>
        <div class="card">
          <div class="table-wrap">
            <table>
              <thead><tr><th>Feeder</th><th>Circle</th><th>Division</th><th>Substation</th><th>Daily Avg kWh</th><th>Peak 15m kWh</th><th>CV</th><th>Zero %</th><th>WAPE</th></tr></thead>
              <tbody id="cmp-tbody"></tbody>
            </table>
          </div>
        </div>
      </div>
    `;

    async function load() {
      const meters = document.getElementById('cmp-meters').value.trim();
      const ft = document.getElementById('cmp-type').value;
      const data = await request(`/api/feeders/compare?meters=${encodeURIComponent(meters)}&forecast_type=${encodeURIComponent(ft)}`);
      const c = Charts.palette();
      Charts.renderLineChart(
        'cmp-chart',
        data.hours,
        data.series.map((s, idx) => ({
          label: s.meter_code,
          data: s.hourly_avg_kwh,
          borderColor: c.series[idx % c.series.length],
          borderWidth: 2.3,
          pointRadius: 2,
          fill: false,
          tension: 0.28,
        })),
        'Avg kWh / 15-min'
      );
      document.getElementById('cmp-tbody').innerHTML = data.metrics.map((m) => `
        <tr class="clickable-row" onclick="window.GridApp.openFeeder('${esc(m.meter_code)}')">
          <td class="mono text-amber" style="font-weight:600;">${esc(m.meter_code)}</td>
          <td>${esc(m.circle)}</td>
          <td>${esc(m.division)}</td>
          <td>${esc(m.substation)}</td>
          <td class="mono">${fmtNum(m.daily_avg_kwh, 1)}</td>
          <td class="mono text-orange">${fmtNum(m.peak_pred_kwh, 3)}</td>
          <td class="mono">${fmtNum(m.variability_cv, 3)}</td>
          <td class="mono">${fmtNum(m.zero_rate_pct, 1)}%</td>
          <td class="mono">${m.feeder_wape !== null ? fmtNum(m.feeder_wape, 4) : '—'}</td>
        </tr>
      `).join('');
    }
    document.getElementById('cmp-run').addEventListener('click', load);
    if (defaults.length >= 2) await load();
  }

  // =========================================================================
  // 6. MODULE 5: PEAK DEMAND ANALYSIS
  // =========================================================================
  async function renderPeakAnalysis(root) {
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Peak Demand Analysis</h1>
            <p class="page-subtitle">Coincident system peaks, critical evening peak-hour (18:00–22:00) distribution, weekday vs weekend peaks, and top 10 feeders.</p>
          </div>
          <div class="header-actions">
            <select id="pk-type" class="select">
              <option value="auto">Active Horizon</option>
              <option value="day_ahead">Day-Ahead (Val)</option>
              <option value="monthly_recursive">Monthly Recursive (Oct 2026)</option>
            </select>
            <button class="btn btn-primary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/pdf?report_type=peak')">PDF Report</button>
          </div>
        </div>
        <div class="notice-banner" id="pk-note"></div>
        <div class="kpi-grid" id="pk-kpis"></div>
        <div class="grid-2-eq">
          <div class="card">
            <div class="card-header"><h2 class="card-title">Hourly Peak Distribution (18:00–22:00 Highlighted)</h2></div>
            <div class="chart-box short"><canvas id="pk-hourly"></canvas></div>
          </div>
          <div class="card">
            <div class="card-header"><h2 class="card-title">Daily Coincident Peak Trend</h2></div>
            <div class="chart-box short"><canvas id="pk-trend"></canvas></div>
          </div>
        </div>
        <div class="card">
          <div class="card-header"><h2 class="card-title">Top 10 Highest-Demand Feeders</h2></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Rank</th><th>Feeder Code</th><th>Substation</th><th>Peak 15m kWh</th><th>Peak Avg Power (kW)</th><th>Avg 15m kWh</th><th>Peak Timestamp</th></tr></thead>
              <tbody id="pk-top10"></tbody>
            </table>
          </div>
        </div>
      </div>
    `;

    async function load() {
      const ft = document.getElementById('pk-type').value;
      const d = await request(`/api/analytics/peak?forecast_type=${encodeURIComponent(ft)}`);
      const s = d.summary;
      document.getElementById('pk-note').innerHTML = `<strong>Coincident vs Non-Coincident Peak:</strong> ${esc(d.coincident_note)}`;
      document.getElementById('pk-kpis').innerHTML = `
        <div class="kpi-card"><div class="kpi-label">Coincident System Peak</div><div class="kpi-value glow mono">${fmtNum(s.coincident_peak_power_mw, 2)} MW</div><div class="kpi-meta">${fmtNum(s.coincident_peak_15min_kwh, 1)} kWh at ${esc(s.coincident_peak_time)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Non-Coincident Sum</div><div class="kpi-value mono">${fmtNum(s.non_coincident_peak_sum_kwh, 1)} kWh</div><div class="kpi-meta">Diversity factor: ${s.diversity_factor ?? '—'}×</div></div>
        <div class="kpi-card normal"><div class="kpi-label">Peak-Hour WAPE (18–22h)</div><div class="kpi-value mono">${s.peak_hour_wape !== null ? fmtNum(s.peak_hour_wape, 4) : '—'}</div><div class="kpi-meta">Observed validation peak hours</div></div>
        <div class="kpi-card"><div class="kpi-label">Weekday vs Weekend Peak</div><div class="kpi-value mono" style="font-size:19px;">${fmtNum(s.weekday_avg_daily_peak_kwh, 0)} / ${fmtNum(s.weekend_avg_daily_peak_kwh, 0)}</div><div class="kpi-meta">Avg daily peak kWh (Wkday / Wkend)</div></div>
      `;

      const c = Charts.palette();
      Charts.renderBarChart('pk-hourly', d.hourly_distribution.map((h) => h.label), [{
        label: 'Max Coincident kWh / 15m',
        data: d.hourly_distribution.map((h) => h.max_kwh),
        backgroundColor: d.hourly_distribution.map((h) => (h.is_critical_peak_hour ? c.amber : 'rgba(255, 157, 50, 0.42)')),
      }], 'kWh');

      Charts.renderLineChart('pk-trend', d.daily_peak_trend.map((x) => x.date), [{
        label: 'Daily Coincident Peak (MW)',
        data: d.daily_peak_trend.map((x) => x.coincident_peak_mw),
        borderColor: c.orange,
        borderWidth: 2.3,
        pointRadius: 3,
        pointBackgroundColor: c.lightAmber,
        useOrangeArea: true,
        tension: 0.26,
      }], 'MW');

      document.getElementById('pk-top10').innerHTML = d.top_10_feeders.map((f, i) => `
        <tr class="clickable-row" onclick="window.GridApp.openFeeder('${esc(f.meter_code)}')">
          <td class="mono text-muted">#${i + 1}</td>
          <td class="mono text-amber" style="font-weight:600;">${esc(f.meter_code)}</td>
          <td>${esc(f.substation)}</td>
          <td class="mono text-orange" style="font-weight:600;">${fmtNum(f.peak_15min_kwh, 3)}</td>
          <td class="mono">${fmtNum(f.peak_avg_power_kw, 2)}</td>
          <td class="mono">${fmtNum(f.avg_15min_kwh, 3)}</td>
          <td class="mono">${esc(f.peak_timestamp || '—')}</td>
        </tr>
      `).join('');
    }
    document.getElementById('pk-type').addEventListener('change', load);
    await load();
  }

  // =========================================================================
  // 7. MODULE 6: GRID & POWER PURCHASE PLANNING
  // =========================================================================
  async function renderGridPlanning(root, defaultLevel = 'substation') {
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Grid & Power Purchase Planning</h1>
            <p class="page-subtitle">Verified feeder-master hierarchy aggregation and 15-minute supply-vs-demand procurement simulator.</p>
          </div>
          <div class="header-actions">
            <select id="gp-level" class="select">
              <option value="substation" ${defaultLevel === 'substation' ? 'selected' : ''}>Substation-Wise</option>
              <option value="division" ${defaultLevel === 'division' ? 'selected' : ''}>Division-Wise</option>
              <option value="circle" ${defaultLevel === 'circle' ? 'selected' : ''}>Circle-Wise</option>
            </select>
            <select id="gp-type" class="select">
              <option value="auto">Active Horizon</option>
              <option value="day_ahead">Day-Ahead (Val)</option>
              <option value="monthly_recursive">Monthly Recursive (Oct 2026)</option>
            </select>
          </div>
        </div>

        <div class="card" style="margin-bottom:16px;">
          <div class="card-header">
            <div>
              <h2 class="card-title">Power Purchase Planning Simulator</h2>
              <div class="card-sub">Compare assumed contracted/available supply (MW) against aggregated 15-minute demand forecasts.</div>
            </div>
            <span class="badge badge-warning">Planning Estimate Only</span>
          </div>
          <div class="toolbar">
            <label style="font-size:12.5px;font-weight:600;color:var(--text-secondary);">Available Supply (MW):
              <input id="sim-supply" class="input mono" type="number" step="0.5" min="0" value="15" style="width:120px;margin-left:6px;" />
            </label>
            <label style="font-size:12.5px;font-weight:600;color:var(--text-secondary);">Date:
              <select id="sim-date" class="select mono" style="margin-left:6px;"><option value="">Auto (First Date)</option></select>
            </label>
            <button id="sim-run" class="btn btn-primary btn-sm">Run Balance Simulation</button>
          </div>
          <div class="kpi-grid" id="sim-kpis"></div>
          <div class="chart-box short"><canvas id="sim-chart"></canvas></div>
          <div id="sim-disclaimer" style="margin-top:10px;font-size:12px;color:var(--text-muted);"></div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <h2 class="card-title">Verified Hierarchy Demand Aggregation</h2>
              <div class="card-sub" id="gp-reconcile"></div>
            </div>
            <button id="gp-export" class="btn btn-secondary btn-sm">Export CSV</button>
          </div>
          <div id="gp-body"></div>
        </div>
      </div>
    `;

    let datesLoaded = false;

    async function loadAggregation() {
      const level = document.getElementById('gp-level').value;
      const ft = document.getElementById('gp-type').value;
      const data = await request(`/api/analytics/aggregation?level=${encodeURIComponent(level)}&forecast_type=${encodeURIComponent(ft)}`);
      const rec = data.reconciliation || {};
      const recEl = document.getElementById('gp-reconcile');
      const bodyEl = document.getElementById('gp-body');

      if (!data.mapping_available) {
        recEl.textContent = 'Feeder-master hierarchy mapping unavailable';
        bodyEl.innerHTML = `<div class="notice-banner warn">${esc(data.message)}</div>`;
        return;
      }

      recEl.innerHTML = `Mapped <strong>${fmtInt(rec.mapped_feeders)}</strong> of ${fmtInt(rec.total_feeders_in_forecast)} feeders (Unmapped: ${fmtInt(rec.unmapped_feeders)}) · Sum reconciled: <span class="badge ${rec.reconciled ? 'badge-normal' : 'badge-critical'}">${rec.reconciled ? 'Verified Exact' : 'Check Diff'}</span>`;
      bodyEl.innerHTML = `
        <div class="table-wrap">
          <table>
            <thead><tr><th>${esc(level.toUpperCase())}</th><th>Feeders</th><th>Total Energy (MWh)</th><th>Share %</th><th>Coincident Peak (kWh/15m)</th><th>Coincident Peak (MW)</th></tr></thead>
            <tbody>
              ${data.groups.map((g) => `
                <tr>
                  <td style="font-weight:600;">${esc(g.name)}</td>
                  <td class="mono">${fmtInt(g.feeder_count)}</td>
                  <td class="mono text-amber">${fmtNum(g.total_mwh, 2)}</td>
                  <td class="mono">${fmtNum(g.share_pct, 1)}%</td>
                  <td class="mono">${fmtNum(g.coincident_peak_15min_kwh, 2)}</td>
                  <td class="mono text-orange" style="font-weight:600;">${fmtNum(g.coincident_peak_mw, 3)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      `;
    }

    async function runSim() {
      const supply = parseFloat(document.getElementById('sim-supply').value || '0');
      const ft = document.getElementById('gp-type').value;
      const dateVal = document.getElementById('sim-date').value;
      const data = await request('/api/analytics/planning', {
        method: 'POST',
        body: JSON.stringify({ available_supply_mw: supply, forecast_type: ft, date: dateVal || null }),
      });

      if (!datesLoaded && data.available_dates) {
        datesLoaded = true;
        document.getElementById('sim-date').innerHTML = data.available_dates.map((dt) => `<option value="${esc(dt)}" ${dt === data.selected_date ? 'selected' : ''}>${esc(dt)}</option>`).join('');
      }

      const s = data.summary;
      document.getElementById('sim-kpis').innerHTML = `
        <div class="kpi-card normal"><div class="kpi-label">Expected Surplus</div><div class="kpi-value mono" style="color:var(--status-normal);">${fmtNum(s.net_surplus_mwh, 2)} MWh</div><div class="kpi-meta">Net diff: ${s.percentage_difference_pct >= 0 ? '+' : ''}${s.percentage_difference_pct}%</div></div>
        <div class="kpi-card ${s.net_deficit_mwh > 0 ? 'critical' : ''}"><div class="kpi-label">Expected Deficit</div><div class="kpi-value mono" style="color:${s.net_deficit_mwh > 0 ? 'var(--status-critical)' : 'var(--orange-primary)'};">${fmtNum(s.net_deficit_mwh, 2)} MWh</div><div class="kpi-meta">Deficit slots: ${s.deficit_intervals_count} / 96</div></div>
        <div class="kpi-card"><div class="kpi-label">Peak-Period Deficit</div><div class="kpi-value mono">${fmtNum(s.peak_period_deficit_mw, 2)} MW</div><div class="kpi-meta">Peak demand: ${fmtNum(s.peak_demand_mw, 2)} MW</div></div>
        <div class="kpi-card"><div class="kpi-label">Additional Power Needed</div><div class="kpi-value mono">${fmtNum(s.estimated_additional_power_mwh, 2)} MWh</div><div class="kpi-meta">Est. ₹${fmtNum(s.estimated_procurement_cost_lakhs_inr, 2)}L @ ₹${s.bsp_tariff_inr_per_kwh}/kWh</div></div>
      `;
      document.getElementById('sim-disclaimer').textContent = data.disclaimer;

      const c = Charts.palette();
      Charts.renderLineChart('sim-chart', data.intervals.map((i) => i.timestamp), [
        { label: 'Predicted Demand (MW)', data: data.intervals.map((i) => i.demand_mw), borderColor: c.orange, borderWidth: 2.3, pointRadius: 0, useOrangeArea: true, tension: 0.26 },
        { label: 'Assumed Supply (MW)', data: data.intervals.map((i) => i.supply_mw), borderColor: c.normal, borderDash: [6, 4], borderWidth: 2, pointRadius: 0, fill: false },
        { label: 'Deficit (MW)', data: data.intervals.map((i) => i.deficit_mw), borderColor: c.critical, backgroundColor: 'rgba(255, 103, 77, 0.22)', borderWidth: 1.2, pointRadius: 0, fill: true },
      ], 'MW');
    }

    document.getElementById('gp-level').addEventListener('change', loadAggregation);
    document.getElementById('gp-type').addEventListener('change', () => { datesLoaded = false; loadAggregation(); runSim(); });
    document.getElementById('sim-run').addEventListener('click', runSim);
    document.getElementById('gp-export').addEventListener('click', () => {
      const lv = document.getElementById('gp-level').value;
      triggerDownload(`/api/reports/csv?report_type=${lv === 'division' ? 'division' : 'substation'}`);
    });

    await Promise.all([loadAggregation(), runSim()]);
  }

  // =========================================================================
  // 8. MODULE 7: ANOMALY MONITORING
  // =========================================================================
  async function renderAnomalies(root, defaultCat = 'all') {
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Abnormal Feeder & Data Quality Monitoring</h1>
            <p class="page-subtitle">Transparent separation of historical zero-reading rates, suspected outages, missing intervals, and statistical demand deviations.</p>
          </div>
          <div class="header-actions">
            <button class="btn btn-primary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/csv?report_type=anomalies')">Export CSV</button>
            <button class="btn btn-secondary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/pdf?report_type=anomalies')">PDF Report</button>
          </div>
        </div>
        <div id="an-note" class="notice-banner warn"></div>
        <div class="kpi-grid" id="an-kpis"></div>
        <div class="card">
          <div class="toolbar">
            <select id="an-cat" class="select">
              <option value="all" ${defaultCat === 'all' ? 'selected' : ''}>All Categories</option>
              <option value="historical_zero_rate" ${defaultCat === 'historical_zero_rate' ? 'selected' : ''}>Historical Zero Rate</option>
              <option value="suspected_outage" ${defaultCat === 'suspected_outage' ? 'selected' : ''}>Suspected Outage (Zero Streak)</option>
              <option value="missing_meter_readings" ${defaultCat === 'missing_meter_readings' ? 'selected' : ''}>Missing Meter Readings</option>
              <option value="unusual_demand_drop" ${defaultCat === 'unusual_demand_drop' ? 'selected' : ''}>Unusual Demand Drop</option>
              <option value="sudden_demand_spike" ${defaultCat === 'sudden_demand_spike' ? 'selected' : ''}>Sudden Demand Spike</option>
            </select>
            <select id="an-sev" class="select">
              <option value="all">All Severities</option>
              <option value="critical">Critical</option>
              <option value="elevated">Elevated</option>
              <option value="warning">Warning</option>
            </select>
            <input id="an-search" class="input" type="search" placeholder="Search feeder or evidence…" />
            <button id="an-apply" class="btn btn-primary btn-sm">Apply</button>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Feeder</th><th>Category</th><th>Severity</th><th>Detected</th><th>Zero %</th><th>Method</th><th>Supporting Evidence</th></tr></thead>
              <tbody id="an-tbody"></tbody>
            </table>
          </div>
          <div class="pagination" id="an-pager"></div>
        </div>
      </div>
    `;

    let page = 1;
    async function load() {
      const cat = document.getElementById('an-cat').value;
      const sev = document.getElementById('an-sev').value;
      const search = document.getElementById('an-search').value.trim();
      const params = new URLSearchParams({ category: cat, severity: sev, page: String(page), page_size: '30' });
      if (search) params.set('search', search);

      const d = await request(`/api/anomalies?${params.toString()}`);
      document.getElementById('an-note').textContent = d.methodology_note;
      const s = d.summary;
      document.getElementById('an-kpis').innerHTML = `
        <div class="kpi-card critical"><div class="kpi-label">Critical Flags</div><div class="kpi-value mono" style="color:var(--status-critical);">${fmtInt(s.critical_count)}</div><div class="kpi-meta">${fmtInt(s.affected_feeders)} unique feeders affected</div></div>
        <div class="kpi-card"><div class="kpi-label">Historical Zero-Rate</div><div class="kpi-value mono">${fmtInt(s.by_category.historical_zero_rate)}</div><div class="kpi-meta">Static threshold (&gt;20%)</div></div>
        <div class="kpi-card"><div class="kpi-label">Suspected Outages</div><div class="kpi-value mono">${fmtInt(s.by_category.suspected_outage)}</div><div class="kpi-meta">Continuous zero streaks ≥2h</div></div>
        <div class="kpi-card"><div class="kpi-label">Missing Data / Deviations</div><div class="kpi-value mono">${fmtInt(s.by_category.missing_meter_readings + s.by_category.unusual_demand_drop + s.by_category.sudden_demand_spike)}</div><div class="kpi-meta">Gaps + IQR/residual spikes & drops</div></div>
      `;

      document.getElementById('an-tbody').innerHTML = d.items.map((e) => `
        <tr class="clickable-row" onclick="window.GridApp.openFeeder('${esc(e.meter_code)}')">
          <td class="mono text-amber" style="font-weight:600;">${esc(e.meter_code)}</td>
          <td><span class="badge badge-neutral">${esc(e.category)}</span></td>
          <td>${severityBadge(e.severity)}</td>
          <td class="mono">${esc(e.detection_date)}</td>
          <td class="mono">${fmtNum(e.zero_reading_rate, 1)}%</td>
          <td style="font-size:12px;">${esc(e.detection_method)}</td>
          <td style="font-size:12px;color:var(--text-secondary);max-width:340px;">${esc(e.supporting_evidence)}</td>
        </tr>
      `).join('') || `<tr><td colspan="7" style="text-align:center;color:var(--text-muted);">No abnormality flags match your filter.</td></tr>`;

      const pg = d.pagination;
      document.getElementById('an-pager').innerHTML = `
        <span>Page <strong>${pg.page}</strong> of <strong>${pg.total_pages}</strong> (${fmtInt(pg.total_rows)} flags)</span>
        <div style="display:flex;gap:8px;">
          <button class="btn btn-secondary btn-sm" id="an-prev" ${pg.page <= 1 ? 'disabled' : ''}>Previous</button>
          <button class="btn btn-secondary btn-sm" id="an-next" ${pg.page >= pg.total_pages ? 'disabled' : ''}>Next</button>
        </div>
      `;
      document.getElementById('an-prev')?.addEventListener('click', () => { page = Math.max(1, page - 1); load(); });
      document.getElementById('an-next')?.addEventListener('click', () => { page = Math.min(pg.total_pages, page + 1); load(); });
    }
    document.getElementById('an-apply').addEventListener('click', () => { page = 1; load(); });
    await load();
  }

  // =========================================================================
  // 9. MODULE 8: MODEL PERFORMANCE & EXPLAINABILITY
  // =========================================================================
  async function renderModelIntelligence(root) {
    const d = await request('/api/model/performance');
    const m = d.metrics;
    const hasVal = d.validation_available !== false;
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Model Performance & Explainability</h1>
            <p class="page-subtitle">${hasVal
              ? `Genuine validation metrics computed directly from ${fmtInt(d.validation_rows)} observed intervals (${esc(d.period.start)} → ${esc(d.period.end)}).`
              : 'Validation actuals not yet generated; showing model architecture and active test-split status.'}</p>
          </div>
          <div class="header-actions">
            ${hasVal ? `<button class="btn btn-primary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/pdf?report_type=model_performance')">Export PDF</button>` : ''}
          </div>
        </div>
        ${!hasVal ? `<div class="notice-banner warn"><strong>Validation File Missing:</strong> ${esc(d.message)}</div>` : ''}

        <div class="kpi-grid">
          <div class="kpi-card"><div class="kpi-label">Overall WAPE</div><div class="kpi-value glow mono">${fmtNum(m.wape, 4)}</div><div class="kpi-meta">${m.improvement_over_baseline_pct !== null ? `${m.improvement_over_baseline_pct}% better than 7d baseline` : 'Computed on validation split'}</div></div>
          <div class="kpi-card"><div class="kpi-label">Overall MAE</div><div class="kpi-value mono">${fmtNum(m.mae, 4)} kWh</div><div class="kpi-meta">Per 15-min feeder interval</div></div>
          <div class="kpi-card"><div class="kpi-label">Peak-Hour WAPE (18–22h)</div><div class="kpi-value mono">${fmtNum(m.peak_hour_wape, 4)}</div><div class="kpi-meta">Peak MAE: ${fmtNum(m.peak_hour_mae, 4)} kWh</div></div>
          <div class="kpi-card"><div class="kpi-label">Daily System Peak MAE</div><div class="kpi-value mono">${fmtNum(m.daily_peak_mae, 2)} kWh</div><div class="kpi-meta">Coincident daily maximum</div></div>
          <div class="kpi-card normal"><div class="kpi-label">P10–P90 Coverage</div><div class="kpi-value mono" style="color:var(--status-normal);">${m.p10_p90_empirical_coverage_pct !== null ? `${fmtNum(m.p10_p90_empirical_coverage_pct, 1)}%` : '—'}</div><div class="kpi-meta">Nominal target: 80.0%</div></div>
        </div>

        <div class="grid-2-eq">
          <div class="card">
            <div class="card-header"><h2 class="card-title">Model & Baseline Comparison</h2></div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Model</th><th>WAPE</th><th>MAE</th><th>Peak WAPE</th><th>Source</th></tr></thead>
                <tbody>
                  ${d.model_comparison.map((mc) => `
                    <tr>
                      <td style="font-weight:600;">${esc(mc.model)}</td>
                      <td class="mono text-orange">${mc.wape !== null && mc.wape !== undefined ? fmtNum(mc.wape, 4) : '—'}</td>
                      <td class="mono">${mc.mae !== null && mc.mae !== undefined ? fmtNum(mc.mae, 4) : '—'}</td>
                      <td class="mono">${mc.peak_hour_wape !== null && mc.peak_hour_wape !== undefined ? fmtNum(mc.peak_hour_wape, 4) : '—'}</td>
                      <td><span class="badge badge-neutral">${esc(mc.source)}</span></td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <div class="card-header"><h2 class="card-title">Forecast Error Distribution (Actual − Predicted)</h2></div>
            <div class="chart-box short"><canvas id="mi-err-hist"></canvas></div>
          </div>
        </div>

        <div class="card" style="margin-bottom:16px;">
          <div class="card-header"><h2 class="card-title">Performance Across Operational Regimes</h2></div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Operational Regime</th><th>Rows Evaluated</th><th>WAPE</th><th>MAE (kWh)</th></tr></thead>
              <tbody>
                ${d.regime_breakdown.map((r) => `
                  <tr>
                    <td style="font-weight:600;">${esc(r.regime)}</td>
                    <td class="mono">${fmtInt(r.rows)}</td>
                    <td class="mono text-amber">${r.wape !== null ? fmtNum(r.wape, 4) : '—'}</td>
                    <td class="mono">${r.mae !== null ? fmtNum(r.mae, 4) : '—'}</td>
                  </tr>
                `).join('')}
              </tbody>
            </table>
          </div>
        </div>

        <div class="grid-2-eq">
          <div class="card">
            <div class="card-header"><h2 class="card-title">Best-Performing Feeders (Lowest WAPE)</h2></div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Feeder</th><th>WAPE</th><th>MAE</th><th>Avg Actual kWh</th></tr></thead>
                <tbody>
                  ${d.best_feeders.map((f) => `<tr class="clickable-row" onclick="window.GridApp.openFeeder('${esc(f.meter_code)}')"><td class="mono" style="color:var(--status-normal);font-weight:600;">${esc(f.meter_code)}</td><td class="mono">${fmtNum(f.wape, 4)}</td><td class="mono">${fmtNum(f.mae, 4)}</td><td class="mono">${fmtNum(f.avg_actual_kwh, 3)}</td></tr>`).join('')}
                </tbody>
              </table>
            </div>
          </div>
          <div class="card">
            <div class="card-header"><h2 class="card-title">Worst-Performing Feeders (Highest WAPE)</h2></div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Feeder</th><th>WAPE</th><th>MAE</th><th>Avg Actual kWh</th></tr></thead>
                <tbody>
                  ${d.worst_feeders.map((f) => `<tr class="clickable-row" onclick="window.GridApp.openFeeder('${esc(f.meter_code)}')"><td class="mono" style="color:var(--status-critical);font-weight:600;">${esc(f.meter_code)}</td><td class="mono">${fmtNum(f.wape, 4)}</td><td class="mono">${fmtNum(f.mae, 4)}</td><td class="mono">${fmtNum(f.avg_actual_kwh, 3)}</td></tr>`).join('')}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header"><h2 class="card-title">Transparent Feature & Pattern Explainability</h2></div>
          <ul style="margin:0;padding-left:18px;color:var(--text-secondary);display:grid;gap:6px;">
            ${d.explainability_notes.map((n) => `<li>${esc(n)}</li>`).join('')}
          </ul>
        </div>
      </div>
    `;

    Charts.renderBarChart('mi-err-hist', d.error_distribution.map((b) => b.bin_label), [{
      label: 'Interval Count',
      data: d.error_distribution.map((b) => b.count),
    }], 'Intervals');
  }

  // =========================================================================
  // 10. MODULE 10: REPORTS & EXPORT CENTER
  // =========================================================================
  async function renderReports(root) {
    const types = (await request('/api/reports/types')).report_types || [];
    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Reports & Export Center</h1>
            <p class="page-subtitle">Generate audit-ready CSV, Excel (.xlsx), and PDF reports with timestamps, methodology, uncertainty notes, and model limitations.</p>
          </div>
        </div>
        <div class="grid-3">
          ${types.map((t) => `
            <div class="card" style="display:flex;flex-direction:column;justify-content:space-between;gap:14px;">
              <div>
                <span class="badge badge-elevated mono">${esc(t.id)}</span>
                <h3 class="serif-heading" style="margin:10px 0 6px;font-size:18px;">${esc(t.label)}</h3>
                <p style="margin:0;font-size:12.5px;color:var(--text-secondary);">Includes generation timestamp, forecast methodology, peak metrics, data quality caveats, and limitations.</p>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button class="btn btn-primary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/pdf?report_type=${esc(t.id)}')">PDF</button>
                <button class="btn btn-secondary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/excel?report_type=${esc(t.id)}')">Excel</button>
                <button class="btn btn-secondary btn-sm" onclick="window.GridAPI.triggerDownload('/api/reports/csv?report_type=${esc(t.id)}')">CSV</button>
              </div>
            </div>
          `).join('')}
        </div>
      </div>
    `;
  }

  // =========================================================================
  // 11. SETTINGS & DATA SOURCES
  // =========================================================================
  async function renderSettings(root) {
    const d = await request('/api/settings');
    const st = d.status;
    const cfg = d.config;
    const arch = d.models.architecture;

    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Platform Configuration & Data Sources</h1>
            <p class="page-subtitle">Inspect configured Parquet directories, startup model registry, freshness status, and query cache.</p>
          </div>
          <div class="header-actions">
            <button id="set-clear-cache" class="btn btn-primary btn-sm">Clear Query Cache</button>
          </div>
        </div>

        <div class="grid-2-eq">
          <div class="card">
            <div class="card-header"><h2 class="card-title">Data Sources & File Freshness</h2><span class="badge ${st.pipeline_status === 'ready' ? 'badge-normal' : 'badge-warning'}">${esc(st.pipeline_status)}</span></div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Dataset</th><th>File</th><th>Status</th><th>Size (MB)</th><th>Updated</th></tr></thead>
                <tbody>
                  ${Object.entries(st.files).map(([k, info]) => `
                    <tr>
                      <td style="font-weight:600;">${esc(k)}</td>
                      <td class="mono text-amber">${esc(info.filename || '—')}</td>
                      <td><span class="badge ${info.exists ? 'badge-normal' : 'badge-critical'}">${info.exists ? 'Connected' : 'Missing'}</span></td>
                      <td class="mono">${info.size_mb ?? '—'}</td>
                      <td class="mono" style="font-size:11.5px;">${info.modified_at ? esc(info.modified_at.slice(0, 19).replace('T', ' ')) : '—'}</td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <div class="card-header"><h2 class="card-title">ML Architecture & Runtime Config</h2></div>
            <div style="display:grid;gap:10px;font-size:13px;color:var(--text-secondary);">
              <div><strong style="color:var(--text-primary);">Point Ensemble:</strong> ${esc(arch.point_forecast_ensemble)}</div>
              <div><strong style="color:var(--text-primary);">Uncertainty Models:</strong> ${esc(arch.uncertainty_models)}</div>
              <div><strong style="color:var(--text-primary);">Day-Ahead Pipeline:</strong> <span class="mono text-amber">${esc(arch.day_ahead_pipeline)}</span></div>
              <div><strong style="color:var(--text-primary);">Monthly Recursive:</strong> <span class="mono text-amber">${esc(arch.monthly_recursive_pipeline)}</span></div>
              <div><strong style="color:var(--text-primary);">Query Engine:</strong> <span class="badge badge-neutral mono">${esc(st.query_engine)}</span></div>
              <div><strong style="color:var(--text-primary);">Weather Data:</strong> <span class="badge ${st.weather_enabled ? 'badge-normal' : 'badge-neutral'}">${st.weather_enabled ? 'Enabled (Optional)' : 'Not Present (Optional)'}</span></div>
              <div><strong style="color:var(--text-primary);">Feeder Master:</strong> <span class="badge ${st.feeder_master_enabled ? 'badge-normal' : 'badge-warning'}">${st.feeder_master_enabled ? 'Verified Mapping Loaded' : 'Missing (Hierarchy Disabled)'}</span></div>
              <div><strong style="color:var(--text-primary);">Cache TTL:</strong> <span class="mono">${cfg.cache_ttl_seconds}s</span> · Entries: <span class="mono">${st.cache.entries}</span></div>
              <div><strong style="color:var(--text-primary);">OERC BSP Tariff Ref:</strong> <span class="mono text-orange">₹${cfg.bsp_tariff_inr_per_kwh}/kWh</span></div>
            </div>
          </div>
        </div>
      </div>
    `;

    document.getElementById('set-clear-cache').addEventListener('click', async () => {
      await request('/api/cache/clear', { method: 'POST' });
      cachedFeederList = null;
      toast('Query cache cleared.', 'ok');
      window.GridApp.reloadCurrent();
    });
  }

  // =========================================================================
  // 12. INTERACTIVE TEST DATASET LOOKUP (Single Input + Batch / CSV Check)
  // =========================================================================
  async function renderTestLookup(root) {
    const feeders = await getQuickFeeders();
    const defaultMeter = feeders[0] ? feeders[0].meter_code : '';

    // Generate 96 15-minute slot options (00:00 .. 23:45)
    const timeOptions = ['<option value="">All 96 Slots (Full Day)</option>'];
    for (let h = 0; h < 24; h++) {
      for (const m of [0, 15, 30, 45]) {
        const lbl = `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
        timeOptions.push(`<option value="${lbl}">${lbl}</option>`);
      }
    }

    root.innerHTML = `
      <div class="view-enter">
        <div class="page-header">
          <div>
            <h1 class="serif-heading">Test Dataset Lookup</h1>
            <p class="page-subtitle">Check exact October 2026 recursive test predictions by entering a feeder code, date, and optional 15-minute interval — or run a batch CSV check.</p>
          </div>
          <div class="header-actions">
            <div class="segmented" id="tl-mode-seg">
              <button data-mode="single" class="active">Single Input Check</button>
              <button data-mode="batch">Batch / CSV Check</button>
              <button data-mode="live">Live Local Model</button>
            </div>
          </div>
        </div>

        <!-- SINGLE INPUT PANEL -->
        <div id="tl-single-panel">
          <div class="card" style="margin-bottom:16px;">
            <div class="card-header">
              <div>
                <h2 class="card-title">Query Test Prediction by Input</h2>
                <div class="card-sub">Queries real predictions from <span class="mono text-amber">Trinode-AI_S1_predictions.parquet</span></div>
              </div>
              <span class="badge badge-warning">Oct 2026 Recursive Test Split</span>
            </div>
            <div class="toolbar" style="margin-bottom:0;">
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                Feeder / Meter Code
                <input id="tl-meter" class="input mono" list="tl-meter-list" value="${esc(defaultMeter)}" placeholder="Enter METER_CODE…" style="min-width:220px;" />
                <datalist id="tl-meter-list">
                  ${feeders.map((f) => `<option value="${esc(f.meter_code)}"></option>`).join('')}
                </datalist>
              </label>
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                Test Date
                <input id="tl-date" class="input mono" type="date" value="2026-10-01" />
              </label>
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                15-Min Time Slot (Optional)
                <select id="tl-time" class="select mono">${timeOptions.join('')}</select>
              </label>
              <button id="tl-run-single" class="btn btn-primary" style="margin-top:18px;">Check Test Prediction</button>
            </div>
          </div>

          <div id="tl-single-result"></div>
        </div>

        <!-- BATCH / CSV PANEL -->
        <div id="tl-batch-panel" style="display:none;">
          <div class="card" style="margin-bottom:16px;">
            <div class="card-header">
              <div>
                <h2 class="card-title">Batch / CSV Test Dataset Check</h2>
                <div class="card-sub">Paste <span class="mono">METER_CODE, YYYY-MM-DD HH:MM:SS</span> rows or upload a CSV file (max 500 rows per batch).</div>
              </div>
            </div>
            <div style="display:grid;gap:12px;">
              <textarea id="tl-csv-text" class="input mono" rows="5" placeholder="METER_CODE, INTERVAL_END_TIME&#10;${esc(defaultMeter || 'OD_11KV_001')}, 2026-10-01 19:30:00&#10;${esc(defaultMeter || 'OD_11KV_001')}, 2026-10-02 20:00:00">${defaultMeter ? `${defaultMeter}, 2026-10-01 19:30:00\n${defaultMeter}, 2026-10-01 20:00:00` : ''}</textarea>
              <div class="toolbar" style="margin:0;">
                <input id="tl-csv-file" type="file" accept=".csv,.txt" class="input" style="padding:6px;" />
                <button id="tl-run-batch" class="btn btn-primary">Run Batch Lookup</button>
                <button id="tl-batch-dl" class="btn btn-secondary" style="display:none;">Download Results CSV</button>
              </div>
            </div>
          </div>

          <div id="tl-batch-result"></div>
        </div>

        <!-- LIVE LOCAL MODEL INFERENCE PANEL -->
        <div id="tl-live-panel" style="display:none;">
          <div class="card" style="margin-bottom:16px;">
            <div class="card-header">
              <div>
                <h2 class="card-title">Live Local Model Inference (LightGBM + CatBoost)</h2>
                <div class="card-sub">Runs directly on locally saved models in <span class="mono text-amber">models/</span> (strictly gitignored, never pushed to Git).</div>
              </div>
              <span class="badge badge-elevated">In-Memory Local Ensemble</span>
            </div>
            <div class="grid-3" style="margin-bottom:12px;">
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                Feeder / Meter Code
                <input id="lm-meter" class="input mono" list="tl-meter-list" value="${esc(defaultMeter || 'OD_11KV_001')}" />
              </label>
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                Target Timestamp (YYYY-MM-DD HH:MM:SS)
                <input id="lm-ts" class="input mono" value="2026-10-01 19:30:00" />
              </label>
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                Yesterday Same Slot · lag_1d (kWh)
                <input id="lm-lag1d" class="input mono" type="number" step="0.1" min="0" value="3.2" />
              </label>
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                7 Days Ago · lag_7d (kWh)
                <input id="lm-lag7d" class="input mono" type="number" step="0.1" min="0" value="3.0" />
              </label>
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                28 Days Ago · lag_28d (kWh)
                <input id="lm-lag28d" class="input mono" type="number" step="0.1" min="0" value="2.9" />
              </label>
              <label style="font-size:12px;color:var(--text-secondary);display:flex;flex-direction:column;gap:4px;">
                Temperature °C (Optional)
                <input id="lm-temp" class="input mono" type="number" step="0.5" placeholder="e.g. 31.5" />
              </label>
            </div>
            <button id="lm-run" class="btn btn-primary">Run Live Ensemble Prediction</button>
          </div>
          <div id="tl-live-result"></div>
        </div>
      </div>
    `;

    // Mode switch
    document.querySelectorAll('#tl-mode-seg button').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('#tl-mode-seg button').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        const mode = btn.dataset.mode;
        document.getElementById('tl-single-panel').style.display = mode === 'single' ? 'block' : 'none';
        document.getElementById('tl-batch-panel').style.display = mode === 'batch' ? 'block' : 'none';
        document.getElementById('tl-live-panel').style.display = mode === 'live' ? 'block' : 'none';
      });
    });

    async function runSingle(showToast = true) {
      const meter = document.getElementById('tl-meter').value.trim();
      const dateVal = document.getElementById('tl-date').value.trim();
      const timeVal = document.getElementById('tl-time').value.trim();
      const host = document.getElementById('tl-single-result');

      if (!meter) {
        toast('Please enter a feeder / meter code.', 'err');
        return;
      }
      host.innerHTML = `<div class="card"><div class="skeleton" style="height:220px;"></div></div>`;
      try {
        const params = new URLSearchParams({ meter_code: meter });
        if (dateVal) params.set('date', dateVal);
        if (timeVal) params.set('time', timeVal);
        const d = await request(`/api/test/lookup?${params.toString()}`);

        const ds = d.day_summary;
        const ms = d.matched_slot;
        host.innerHTML = `
          ${ms ? `
            <div class="card card-elevated" style="margin-bottom:16px;border-color:var(--orange-border-glow);">
              <div class="card-header" style="margin-bottom:10px;">
                <div>
                  <h2 class="card-title">Exact Interval Match · <span class="mono text-amber" style="font-style:normal;">${esc(ms.timestamp)}</span></h2>
                  <div class="card-sub">${intervalBadge(d.interval_method)} &nbsp; ${esc(d.interval_note)}</div>
                </div>
                <span class="badge ${ms.found ? 'badge-normal' : 'badge-critical'}">${ms.found ? 'Matched in Test Dataset' : 'Not Found'}</span>
              </div>
              ${ms.found ? `
                <div class="kpi-grid" style="margin-bottom:0;">
                  <div class="kpi-card"><div class="kpi-label">Predicted Import (15-min)</div><div class="kpi-value glow mono">${fmtNum(ms.predicted_kwh, 4)} kWh</div><div class="kpi-meta">pred_kwh_import</div></div>
                  <div class="kpi-card"><div class="kpi-label">Average Power</div><div class="kpi-value mono">${fmtNum(ms.avg_power_kw, 2)} kW</div><div class="kpi-meta">kWh × 4 (15-min block)</div></div>
                  <div class="kpi-card"><div class="kpi-label">Lower Bound (P10)</div><div class="kpi-value mono">${fmtNum(ms.lower_bound, 4)} kWh</div><div class="kpi-meta">Calibrated lower bound</div></div>
                  <div class="kpi-card"><div class="kpi-label">Upper Bound (P90)</div><div class="kpi-value mono">${fmtNum(ms.upper_bound, 4)} kWh</div><div class="kpi-meta">Calibrated upper bound</div></div>
                </div>
              ` : `<div class="notice-banner err" style="margin:0;">${esc(ms.message)}</div>`}
            </div>
          ` : ''}

          <div class="kpi-grid">
            <div class="kpi-card"><div class="kpi-label">Selected Date Total</div><div class="kpi-value mono">${fmtNum(ds.total_kwh, 2)} kWh</div><div class="kpi-meta">${ds.intervals} intervals on ${esc(d.selected_date)}</div></div>
            <div class="kpi-card"><div class="kpi-label">Day Peak (15-Min)</div><div class="kpi-value glow mono">${fmtNum(ds.peak_15min_kwh, 3)} kWh</div><div class="kpi-meta">${fmtNum(ds.peak_power_kw, 2)} kW at ${esc(ds.peak_time)}</div></div>
            <div class="kpi-card"><div class="kpi-label">Day Average Slot</div><div class="kpi-value mono">${fmtNum(ds.avg_15min_kwh, 4)} kWh</div><div class="kpi-meta">Feeder: ${esc(d.meter_code)}</div></div>
          </div>

          <div class="card" style="margin-bottom:16px;">
            <div class="card-header">
              <div>
                <h2 class="card-title">24-Hour Test Forecast Profile (${esc(d.selected_date)})</h2>
                <div class="card-sub">${intervalBadge(d.interval_method)}</div>
              </div>
            </div>
            <div class="chart-box short"><canvas id="tl-day-chart"></canvas></div>
          </div>

          <div class="card">
            <div class="card-header"><h2 class="card-title">15-Minute Test Predictions (${esc(d.meter_code)} · ${esc(d.selected_date)})</h2></div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>Timestamp</th><th>Predicted kWh</th><th>Avg Power (kW)</th><th>Lower Bound</th><th>Upper Bound</th><th>Match</th></tr></thead>
                <tbody>
                  ${d.rows.map((r) => `
                    <tr style="${r.is_requested ? 'background:rgba(255,157,50,0.16);' : ''}">
                      <td class="mono ${r.is_requested ? 'text-amber' : ''}" style="${r.is_requested ? 'font-weight:700;' : ''}">${esc(r.timestamp)}</td>
                      <td class="mono text-orange" style="font-weight:600;">${fmtNum(r.predicted_kwh, 4)}</td>
                      <td class="mono">${fmtNum(r.avg_power_kw, 2)}</td>
                      <td class="mono">${fmtNum(r.lower_bound, 4)}</td>
                      <td class="mono">${fmtNum(r.upper_bound, 4)}</td>
                      <td>${r.is_requested ? '<span class="badge badge-elevated">Requested Slot</span>' : '<span class="badge badge-neutral">Test Slot</span>'}</td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>
            </div>
          </div>
        `;
        Charts.renderForecastChart('tl-day-chart', d.series, { horizon: '15min', predLabel: `Test Forecast (${d.meter_code})` });
        if (showToast) toast(`Loaded test predictions for ${d.meter_code} on ${d.selected_date}.`, 'ok');
      } catch (err) {
        host.innerHTML = `<div class="notice-banner err"><strong>Lookup Error:</strong> ${esc(err.message)}</div>`;
        toast(err.message, 'err');
      }
    }

    let lastBatchResults = null;
    async function runBatch() {
      const fileInput = document.getElementById('tl-csv-file');
      const textVal = document.getElementById('tl-csv-text').value.trim();
      const host = document.getElementById('tl-batch-result');
      const dlBtn = document.getElementById('tl-batch-dl');
      host.innerHTML = `<div class="card"><div class="skeleton" style="height:180px;"></div></div>`;

      try {
        let data;
        if (fileInput.files && fileInput.files[0]) {
          const fd = new FormData();
          fd.append('file', fileInput.files[0]);
          const resp = await fetch('/api/test/lookup', { method: 'POST', body: fd });
          data = await resp.json();
          if (!resp.ok) throw new Error(data.message || 'Batch lookup failed.');
        } else {
          data = await request('/api/test/lookup', {
            method: 'POST',
            body: JSON.stringify({ csv_text: textVal }),
          });
        }
        lastBatchResults = data.results || [];
        dlBtn.style.display = lastBatchResults.length ? 'inline-flex' : 'none';

        host.innerHTML = `
          <div class="kpi-grid">
            <div class="kpi-card"><div class="kpi-label">Total Queries</div><div class="kpi-value mono">${fmtInt(data.total_queries)}</div></div>
            <div class="kpi-card normal"><div class="kpi-label">Matched in Test Set</div><div class="kpi-value mono" style="color:var(--status-normal);">${fmtInt(data.matched_count)}</div></div>
            <div class="kpi-card ${data.unmatched_count > 0 ? 'critical' : ''}"><div class="kpi-label">Unmatched</div><div class="kpi-value mono" style="color:${data.unmatched_count > 0 ? 'var(--status-critical)' : 'var(--text-secondary)'};">${fmtInt(data.unmatched_count)}</div></div>
          </div>
          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">Batch Lookup Results</h2>
                <div class="card-sub">${intervalBadge(data.interval_method)}</div>
              </div>
            </div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>#</th><th>Meter Code</th><th>Timestamp</th><th>Status</th><th>Predicted kWh</th><th>Avg Power (kW)</th><th>Lower Bound</th><th>Upper Bound</th></tr></thead>
                <tbody>
                  ${lastBatchResults.map((r) => `
                    <tr>
                      <td class="mono text-muted">${r.row_index}</td>
                      <td class="mono text-amber">${esc(r.meter_code)}</td>
                      <td class="mono">${esc(r.timestamp)}</td>
                      <td><span class="badge ${r.matched ? 'badge-normal' : 'badge-critical'}">${r.matched ? 'Matched' : 'Not Found'}</span></td>
                      <td class="mono text-orange" style="font-weight:600;">${r.predicted_kwh !== null ? fmtNum(r.predicted_kwh, 4) : '—'}</td>
                      <td class="mono">${r.avg_power_kw !== null ? fmtNum(r.avg_power_kw, 2) : '—'}</td>
                      <td class="mono">${r.lower_bound !== null ? fmtNum(r.lower_bound, 4) : '—'}</td>
                      <td class="mono">${r.upper_bound !== null ? fmtNum(r.upper_bound, 4) : '—'}</td>
                    </tr>
                  `).join('')}
                </tbody>
              </table>
            </div>
          </div>
        `;
        toast(`Batch check complete: ${data.matched_count}/${data.total_queries} matched.`, 'ok');
      } catch (err) {
        host.innerHTML = `<div class="notice-banner err"><strong>Batch Lookup Error:</strong> ${esc(err.message)}</div>`;
        toast(err.message, 'err');
      }
    }

    document.getElementById('tl-run-single').addEventListener('click', () => runSingle(true));
    document.getElementById('tl-run-batch').addEventListener('click', runBatch);
    document.getElementById('lm-run').addEventListener('click', async () => {
      const host = document.getElementById('tl-live-result');
      host.innerHTML = `<div class="card"><div class="skeleton" style="height:120px;"></div></div>`;
      try {
        const res = await request('/api/model/predict', {
          method: 'POST',
          body: JSON.stringify({
            meter_code: document.getElementById('lm-meter').value.trim(),
            timestamp: document.getElementById('lm-ts').value.trim(),
            lag_1d: document.getElementById('lm-lag1d').value,
            lag_7d: document.getElementById('lm-lag7d').value,
            lag_28d: document.getElementById('lm-lag28d').value,
            temp_c: document.getElementById('lm-temp').value,
          }),
        });
        host.innerHTML = `
          <div class="card card-elevated" style="border-color:var(--orange-border-glow);">
            <div class="card-header">
              <div>
                <h2 class="card-title">Live Ensemble Result · <span class="mono text-amber" style="font-style:normal;">${esc(res.meter_code)}</span></h2>
                <div class="card-sub mono">${esc(res.timestamp)} · Models: ${esc((res.models_used || []).join(' + '))}</div>
              </div>
              <span class="badge badge-normal">Live In-Memory Inference</span>
            </div>
            <div class="kpi-grid" style="margin-bottom:0;">
              <div class="kpi-card"><div class="kpi-label">Ensemble Prediction</div><div class="kpi-value glow mono">${fmtNum(res.ensemble_pred_kwh, 4)} kWh</div><div class="kpi-meta">${fmtNum(res.avg_power_kw, 2)} kW avg power</div></div>
              <div class="kpi-card"><div class="kpi-label">LightGBM Output</div><div class="kpi-value mono">${res.lightgbm_pred_kwh !== null ? `${fmtNum(res.lightgbm_pred_kwh, 4)} kWh` : 'Not loaded'}</div></div>
              <div class="kpi-card"><div class="kpi-label">CatBoost Output</div><div class="kpi-value mono">${res.catboost_pred_kwh !== null ? `${fmtNum(res.catboost_pred_kwh, 4)} kWh` : 'Not loaded'}</div></div>
            </div>
          </div>
        `;
        toast('Live local model prediction complete.', 'ok');
      } catch (err) {
        host.innerHTML = `<div class="notice-banner warn"><strong>Live Model Not Loaded:</strong> ${esc(err.message)}</div>`;
        toast(err.message, 'err');
      }
    });
    document.getElementById('tl-batch-dl').addEventListener('click', () => {
      if (!lastBatchResults || !lastBatchResults.length) return;
      const header = 'row_index,meter_code,timestamp,matched,predicted_kwh,avg_power_kw,lower_bound,upper_bound\n';
      const body = lastBatchResults.map((r) => `${r.row_index},${r.meter_code},${r.timestamp},${r.matched},${r.predicted_kwh ?? ''},${r.avg_power_kw ?? ''},${r.lower_bound ?? ''},${r.upper_bound ?? ''}`).join('\n');
      const blob = new Blob([header + body], { type: 'text/csv;charset=utf-8;' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'trinode_test_lookup_results.csv';
      a.click();
      URL.revokeObjectURL(url);
      toast('Batch lookup CSV downloaded.', 'ok');
    });

    if (defaultMeter) await runSingle(false);
  }

  return {
    renderOverview,
    renderForecast15m,
    renderMonthlyForecast,
    renderTestLookup,
    renderUncertainty,
    renderAllFeeders,
    renderFeederDetail,
    renderFeederCompare,
    renderPeakAnalysis,
    renderGridPlanning,
    renderAnomalies,
    renderModelIntelligence,
    renderReports,
    renderSettings,
  };
})();
