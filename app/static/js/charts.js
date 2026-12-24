const palette = { bar: '#2350c4', grid: '#e1e5ef', text: '#56617c' };
Chart.defaults.font.family = 'Outfit, sans-serif';
Chart.defaults.font.size = 13;
Chart.defaults.color = palette.text;
for (const canvas of document.querySelectorAll('[data-chart]')) {
  const rows = JSON.parse(canvas.dataset.rows);
  const overTime = canvas.dataset.chart === 'months';
  if (!overTime) canvas.parentElement.style.height = `${Math.max(130, rows.length * 38 + 50)}px`;
  const month = (m) => new Date(`${m}-15`).toLocaleDateString('en-IN', { month: 'short', year: 'numeric' });
  const short = (s) => (s.length > 26 ? `${s.slice(0, 25)}…` : s);
  const value = { beginAtZero: true, ticks: { precision: 0 }, grid: { color: palette.grid } };
  const label = { grid: { display: false }, ticks: { autoSkip: overTime } };
  if (canvas.dataset.chart === 'seats') value.max = Math.max(100, ...rows.map((r) => r[1]));
  new Chart(canvas, {
    type: 'bar',
    data: {
      labels: rows.map((r) => (overTime ? month(r[0]) : short(r[0]))),
      datasets: [{ label: canvas.dataset.unit, data: rows.map((r) => r[1]), backgroundColor: palette.bar, borderRadius: 5, maxBarThickness: 26 }],
    },
    options: {
      indexAxis: overTime ? 'x' : 'y', maintainAspectRatio: false, animation: false,
      scales: overTime ? { x: label, y: value } : { x: value, y: label },
      plugins: { legend: { display: false }, tooltip: { callbacks: { title: (t) => (overTime ? t[0].label : rows[t[0].dataIndex][0]) } } },
    },
  });
}
