/* API client, formatters, animated KPI counters, SVG ring gauges, and UI helpers */

window.GridAPI = (() => {
  async function request(url, options = {}) {
    const resp = await fetch(url, {
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      ...options,
    });
    const text = await resp.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { message: text };
    }
    if (!resp.ok) {
      const err = new Error(data.message || `Request failed (${resp.status})`);
      err.status = resp.status;
      err.code = data.error || 'request_error';
      err.details = data;
      throw err;
    }
    return data;
  }

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmtNum(val, decimals = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return '—';
    return Number(val).toLocaleString(undefined, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }

  function fmtInt(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return '—';
    return Math.round(Number(val)).toLocaleString();
  }

  function toast(message, tone = 'info') {
    const host = document.getElementById('toast-container');
    if (!host) return;
    const el = document.createElement('div');
    const cls = tone === true || tone === 'err' ? ' err' : (tone === 'ok' ? ' ok' : '');
    el.className = `toast${cls}`;
    el.textContent = message;
    host.appendChild(el);
    setTimeout(() => el.remove(), 3600);
  }

  function animateCounter(el, targetValue, decimals = 0, suffix = '') {
    if (!el || targetValue === null || targetValue === undefined || Number.isNaN(Number(targetValue))) {
      if (el) el.textContent = '—';
      return;
    }
    const end = Number(targetValue);
    const startTime = performance.now();
    const duration = 640;
    function tick(now) {
      const p = Math.min(1, (now - startTime) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      const cur = end * eased;
      el.textContent = `${fmtNum(cur, decimals)}${suffix}`;
      if (p < 1) requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  }

  function renderRingGauge({ valueText, unitText, pct = 75, size = 136, stroke = 11, critical = false, id = '' }) {
    const clamped = Math.max(4, Math.min(100, Number(pct) || 0));
    const r = (size - stroke) / 2;
    const circ = 2 * Math.PI * r;
    const offset = circ * (1 - clamped / 100);
    const grad = critical ? 'url(#criticalGaugeGrad)' : 'url(#orangeGaugeGrad)';
    return `
      <div class="gauge-wrap" style="width:${size}px;height:${size}px;">
        <svg class="gauge-svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
          <circle class="gauge-track" cx="${size / 2}" cy="${size / 2}" r="${r}" stroke-width="${stroke}" />
          <circle class="gauge-fill" cx="${size / 2}" cy="${size / 2}" r="${r}" stroke-width="${stroke}"
                  stroke="${grad}" stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" />
        </svg>
        <div class="gauge-center">
          <div class="gauge-val mono" ${id ? `id="${id}"` : ''} style="font-size:${size < 120 ? '17px' : '23px'};">${esc(valueText)}</div>
          <div class="gauge-unit">${esc(unitText)}</div>
        </div>
      </div>
    `;
  }

  function renderLoading(root) {
    root.innerHTML = `
      <div class="kpi-grid">
        ${Array.from({ length: 4 }).map(() => `<div class="card"><div class="skeleton" style="height:12px;width:45%;margin-bottom:14px;"></div><div class="skeleton" style="height:28px;width:68%;"></div></div>`).join('')}
      </div>
      <div class="card"><div class="skeleton" style="height:310px;width:100%;"></div></div>
    `;
  }

  function renderError(root, err) {
    const missing = (err.details && err.details.missing_files) || [];
    const hint = (err.details && err.details.hint) || '';
    const isMissingData = err.code === 'data_unavailable' || err.status === 503;
    root.innerHTML = `
      <div class="empty-state view-enter">
        <span class="badge ${isMissingData ? 'badge-warning' : 'badge-critical'}">
          ${isMissingData ? 'Forecast Files Not Connected' : 'Request Error'}
        </span>
        <h2 class="serif-heading">${isMissingData ? 'Real Forecast Parquet Files Required' : 'Unable to Load View'}</h2>
        <p>${esc(err.message)}</p>
        ${missing.length ? `<p class="mono text-amber" style="font-size:12px;">Missing files: ${missing.map(esc).join(', ')}</p>` : ''}
        ${hint ? `<p style="font-size:12.5px;color:var(--text-muted);">${esc(hint)}</p>` : ''}
        <div style="margin-top:20px;display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
          <button class="btn btn-primary" onclick="window.GridApp.navigate('settings-sources')">Inspect Data Sources</button>
          <button class="btn btn-secondary" onclick="window.GridApp.reloadCurrent()">Retry</button>
        </div>
      </div>
    `;
  }

  function severityBadge(sev) {
    const map = {
      normal: 'badge-normal',
      warning: 'badge-warning',
      elevated: 'badge-elevated',
      critical: 'badge-critical',
    };
    return `<span class="badge ${map[sev] || 'badge-neutral'}">${esc(sev || 'info')}</span>`;
  }

  function intervalBadge(method) {
    if (method === 'trained_quantile_p10_p90') {
      return `<span class="badge badge-normal">Trained Quantile P10–P90</span>`;
    }
    if (method === 'calibrated_empirical_residual_interval') {
      return `<span class="badge badge-warning">Calibrated Empirical Prediction Interval</span>`;
    }
    return `<span class="badge badge-elevated">Approximate Heuristic Estimate (±15%)</span>`;
  }

  function triggerDownload(url) {
    const a = document.createElement('a');
    a.href = url;
    a.target = '_blank';
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast('Report exported and download started.', 'ok');
  }

  return {
    request,
    esc,
    fmtNum,
    fmtInt,
    toast,
    animateCounter,
    renderRingGauge,
    renderLoading,
    renderError,
    severityBadge,
    intervalBadge,
    triggerDownload,
  };
})();
