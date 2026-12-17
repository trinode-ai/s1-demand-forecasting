/* Chart.js visualizers — Midnight Navy & Glowing Orange / Amber Area & Bar Charts */

window.GridCharts = (() => {
  const instances = new Map();

  function palette() {
    return {
      orange: '#FF9D32',
      amber: '#FFB547',
      deepOrange: '#F47721',
      lightAmber: '#FFD078',
      bandFill: 'rgba(255, 157, 50, 0.14)',
      bandLine: 'rgba(255, 181, 71, 0.34)',
      normal: '#38C995',
      critical: '#FF674D',
      info: '#70A8D8',
      grid: 'rgba(166, 179, 194, 0.09)',
      tick: '#71849A',
      legendText: '#A6B3C2',
      series: ['#FF9D32', '#FFD078', '#F47721', '#70A8D8', '#38C995', '#FF674D'],
    };
  }

  function makeAreaGradient(ctx, topAlpha = 0.44, bottomAlpha = 0.02) {
    const grad = ctx.createLinearGradient(0, 0, 0, 320);
    grad.addColorStop(0, `rgba(255, 157, 50, ${topAlpha})`);
    grad.addColorStop(0.55, `rgba(244, 119, 33, ${(topAlpha * 0.45).toFixed(2)})`);
    grad.addColorStop(1, `rgba(244, 119, 33, ${bottomAlpha})`);
    return grad;
  }

  function makeBarGradient(ctx, isPeak = false) {
    const grad = ctx.createLinearGradient(0, 0, 0, 260);
    if (isPeak) {
      grad.addColorStop(0, '#FFD078');
      grad.addColorStop(0.5, '#FF9D32');
      grad.addColorStop(1, '#F47721');
    } else {
      grad.addColorStop(0, 'rgba(255, 157, 50, 0.78)');
      grad.addColorStop(1, 'rgba(244, 119, 33, 0.28)');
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
      animation: {
        duration: 720,
        easing: 'easeOutQuart',
      },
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
          backgroundColor: 'rgba(11, 26, 43, 0.96)',
          titleColor: '#FFD078',
          bodyColor: '#F4F5F7',
          borderColor: 'rgba(255, 157, 50, 0.4)',
          borderWidth: 1,
          padding: 11,
          cornerRadius: 10,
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

    const areaGrad = makeAreaGradient(ctx, 0.42, 0.02);

    // Highlight max peak point with a subtle glowing marker
    let maxIdx = -1;
    let maxVal = -Infinity;
    (predData || []).forEach((v, idx) => {
      if (v !== null && v !== undefined && v > maxVal) {
        maxVal = v;
        maxIdx = idx;
      }
    });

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
          tension: 0.3,
        },
        {
          label: 'Lower Bound (P10)',
          data: lowerData,
          borderColor: c.bandLine,
          borderWidth: 1,
          pointRadius: 0,
          fill: false,
          tension: 0.3,
        }
      );
    }

    if (hasActual) {
      // Actual: solid amber/orange area line; Predicted: bright orange dashed line
      datasets.push(
        {
          label: 'Observed Actual',
          data: actualData,
          borderColor: c.amber,
          backgroundColor: areaGrad,
          borderWidth: 2.2,
          pointRadius: 0,
          fill: true,
          tension: 0.28,
        },
        {
          label: opts.predLabel || 'Predicted Demand',
          data: predData,
          borderColor: c.lightAmber,
          borderWidth: 2.1,
          borderDash: [6, 4],
          pointRadius: (ctxArg) => (ctxArg.dataIndex === maxIdx ? 5 : 0),
          pointBackgroundColor: c.orange,
          pointBorderColor: '#FFFFFF',
          pointBorderWidth: 1.5,
          fill: false,
          tension: 0.3,
        }
      );
    } else {
      datasets.push({
        label: opts.predLabel || 'Predicted Demand',
        data: predData,
        borderColor: c.orange,
        backgroundColor: areaGrad,
        borderWidth: 2.4,
        pointRadius: (ctxArg) => (ctxArg.dataIndex === maxIdx ? 5 : 0),
        pointBackgroundColor: c.lightAmber,
        pointBorderColor: c.deepOrange,
        pointBorderWidth: 2,
        fill: true,
        tension: 0.3,
      });
    }

    return mount(canvasId, {
      type: 'line',
      data: { labels: series.labels || [], datasets },
      options: baseOptions(unit),
    });
  }

  function renderBarChart(canvasId, labels, datasets, yLabel = 'kWh') {
    const el = document.getElementById(canvasId);
    if (!el || typeof Chart === 'undefined') return null;
    const ctx = el.getContext('2d');
    const enhanced = datasets.map((ds) => ({
      borderRadius: 6,
      borderSkipped: false,
      backgroundColor: ds.backgroundColor || makeBarGradient(ctx, false),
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
    const areaGrad = makeAreaGradient(ctx, 0.36, 0.02);
    const enhanced = datasets.map((ds) => {
      if (ds.useOrangeArea) {
        const copy = { ...ds, backgroundColor: areaGrad, fill: true };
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
    makeAreaGradient,
    makeBarGradient,
    destroy,
    destroyAll,
    mount,
    renderForecastChart,
    renderBarChart,
    renderLineChart,
  };
})();
