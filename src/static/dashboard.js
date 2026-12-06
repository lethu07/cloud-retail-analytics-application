'use strict';
(() => {
    const source = document.getElementById('dashboard-chart-data');
    const status = document.getElementById('chart-status');
    if (!source) return;
    if (!window.Plotly) {
        status.textContent = 'Interactive charts could not load. Use the data tables, or refresh this page.';
        return;
    }
    const charts = JSON.parse(source.textContent);
    Promise.all(charts.map(chart => Plotly.newPlot(
        'chart-' + chart.id, chart.figure.data, chart.figure.layout,
        {responsive: true, displaylogo: false, scrollZoom: false,
         modeBarButtonsToRemove: ['select2d', 'lasso2d']}
    ))).then(() => {
        status.textContent = 'Charts are interactive: hover for details, click legends to toggle traces, and use the chart toolbar to zoom or download.';
    }).catch(() => {
        status.textContent = 'A chart could not render. The data tables remain available.';
    });
})();
