/* Theme-aware Chart.js visualizers using exact Trinode-AI Light & Dark brand tokens */

window.GridCharts = (() => {
  const instances = new Map();

  function palette() {
    const dark = document.documentElement.getAttribute('data-theme') === 'dark';
    return {
      forest: dark ? '#52B788' : '#174C3C',
      emerald: dark ? '#40916C' : '#239B75',
      amber: dark ? '#E9A84C' : '#C67A15',
      gold: dark ? '#E9A84C' : '#D6AD60',
      terracotta: dark ? '#E07A5F' : '#C96F50',
      burgundy: dark ? '#E56B7A' : '#783D4B',
      bandFill: dark ? 'rgba(82, 183, 136, 0.16)' : 'rgba(35, 155, 117, 0.13)',
      bandLine: dark ? 'rgba(82, 183, 136, 0.36)' : 'rgba(23, 76, 60, 0.28)',
      normal: dark ? '#52B788' : '#239B75',
      critical: dark ? '#E56B7A' : '#7F1D1D',
      grid: dark ? 'rgba(243, 239, 230, 0.08)' : 'rgba(28, 33, 30, 0.08)',
      tick: dark ? '#8B9A90' : '#4D5750',
      legendText: dark ? '#C5CFC8' : '#4D5750',
      tooltipBg: dark ? '#0D1210' : '#162B22',
      series: dark
        ? ['#52B788', '#E9A84C', '#E07A5F', '#E56B7A', '#74C69D', '#D6AD60']
        : ['#174C3C', '#C96F50', '#C67A15', '#783D4B', '#239B75', '#4D5750'],
    };
  }

  function makeBrandAreaGradient(ctx) {
    const dark = document.documentElement.getAttribute('data-theme') === 'dark';
    const grad = ctx.createLinearGradient(0, 0, 0, 300);
    if (dark) {
      grad.addColorStop(0, 'rgba(82, 183, 136, 0.32)');
      grad.addColorStop(1, 'rgba(82, 183, 136, 0.02)');
    } else {
      grad.addColorStop(0, 'rgba(35, 155, 117, 0.24)');
      grad.addColorStop(1, 'rgba(23, 76, 60, 0.02)');
    }
    return grad;
  }

  function destroy(canvasId) {
    const existing = instances.get(canvasId);
    if (existing) {
      existing.destroy();
      instances.delete(canvasId);
    }
  }

  function destroyAll() {
    for (const chart of instances.values()) chart.destroy();
    instances.clear();
  }

  function mount(canvasId, config) {
    destroy(canvasId);
    const el = document.getElementById(canvasId);
    if (!el || typeof Chart === 'undefined') return null;
    const chart = new Chart(el.getContext('2d'), config);
    instances.set(canvasId, chart);
    return chart;
  }

  function baseOptions(yLabel = 'kWh') {
    const c = palette();
    return {
      responsive: true,
      maintainAspectRatio: false,
      animation: { duration: 600, easing: 'easeOutQuart' },
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: {
          position: 'top',
          align: 'end',
          labels: {
            color: c.legendText,
            boxWidth: 10,
            usePointStyle: true,
            pointStyle: 'circle',
            font: { family: 'Inter', size: 11.5 },
          },
        },
        tooltip: {
          backgroundColor: c.tooltipBg,
          titleColor: '#D6AD60',
          bodyColor: '#FBF8F3',
          borderColor: 'rgba(214, 173, 96, 0.35)',
          borderWidth: 1,
          padding: 10,
          cornerRadius: 8,
        },
      },
      scales: {
        x: {
          grid: { color: c.grid, drawBorder: false },
          ticks: { color: c.tick, maxTicksLimit: 10, font: { family: 'JetBrains Mono', size: 10.5 } },
        },
        y: {
          grid: { color: c.grid, drawBorder: false },
          ticks: { color: c.tick, font: { family: 'JetBrains Mono', size: 10.5 } },
          title: { display: Boolean(yLabel), text: yLabel, color: c.tick, font: { family: 'Inter', size: 11, weight: '600' } },
        },
      },
    };
  }

  function renderForecastChart(canvasId, series, opts = {}) {
    const el = document.getElementById(canvasId);
    if (!el || typeof Chart === 'undefined') return null;
    const ctx = el.getContext('2d');
    const c = palette();

    const usePower = Boolean(opts.usePower);
    const predData = usePower ? series.power_kw : series.predicted;
    const factor = usePower ? (opts.horizon === '15min' ? 4 : (opts.horizon === 'hourly' ? 1 : 1 / 24)) : 1;
    const lowerData = (series.lower_bound || []).map((v) => (v == null ? null : Number((v * factor).toFixed(4))));
    const upperData = (series.upper_bound || []).map((v) => (v == null ? null : Number((v * factor).toFixed(4))));
    const actualData = (series.actual || []).map((v) => (v == null ? null : Number((v * factor).toFixed(4))));
    const hasActual = actualData.some((v) => v !== null);
    const unit = usePower ? 'Average Power (kW)' : (opts.unitLabel || 'Energy (kWh)');

    const areaGrad = makeBrandAreaGradient(ctx);
    const datasets = [];

    if (upperData.length && lowerData.length) {
      datasets.push(
        {
          label: 'Upper Bound (P90)',
          data: upperData,
          borderColor: c.bandLine,
          backgroundColor: c.bandFill,
          borderWidth: 1,
          pointRadius: 0,
          fill: '+1',
          tension: 0.28,
        },
        {
          label: 'Lower Bound (P10)',
          data: lowerData,
          borderColor: c.bandLine,
          borderWidth: 1,
          pointRadius: 0,
          fill: false,
          tension: 0.28,
        }
      );
    }

    datasets.push({
      label: opts.predLabel || 'Predicted Demand (P50)',
      data: predData,
      borderColor: c.forest,
      backgroundColor: hasActual ? 'transparent' : areaGrad,
      borderWidth: 2.3,
      pointRadius: 0,
      fill: !hasActual,
      tension: 0.28,
    });

    if (hasActual) {
      datasets.push({
        label: 'Observed Actual',
        data: actualData,
        borderColor: c.terracotta,
        borderWidth: 1.9,
        borderDash: [5, 4],
        pointRadius: 0,
        fill: false,
        tension: 0.22,
      });
    }

    return mount(canvasId, {
      type: 'line',
      data: { labels: series.labels || [], datasets },
      options: baseOptions(unit),
    });
  }

  function renderBarChart(canvasId, labels, datasets, yLabel = 'kWh') {
    const c = palette();
    const enhanced = datasets.map((ds) => ({
      borderRadius: 6,
      borderSkipped: false,
      backgroundColor: ds.backgroundColor || c.forest,
      ...ds,
    }));
    return mount(canvasId, {
      type: 'bar',
      data: { labels, datasets: enhanced },
      options: baseOptions(yLabel),
    });
  }

  function renderLineChart(canvasId, labels, datasets, yLabel = 'kWh') {
    const el = document.getElementById(canvasId);
    if (!el || typeof Chart === 'undefined') return null;
    const ctx = el.getContext('2d');
    const areaGrad = makeBrandAreaGradient(ctx);
    const enhanced = datasets.map((ds) => {
      if (ds.useBrandArea || ds.useOrangeArea) {
        const copy = { ...ds, backgroundColor: areaGrad, fill: true };
        delete copy.useBrandArea;
        delete copy.useOrangeArea;
        return copy;
      }
      return ds;
    });
    return mount(canvasId, {
      type: 'line',
      data: { labels, datasets: enhanced },
      options: baseOptions(yLabel),
    });
  }

  return {
    palette,
    destroy,
    destroyAll,
    mount,
    renderForecastChart,
    renderBarChart,
    renderLineChart,
  };
})();
