// Admin dashboard attendance-status chart (Chart.js).
'use strict';

(function () {
    var el = document.getElementById('adminChartData');
    var ctx = document.getElementById('attendanceStatusChart');
    if (!el || !ctx || typeof Chart === 'undefined') { return; }
    var data;
    try { data = JSON.parse(el.textContent || '{}'); } catch (e) { return; }
    new Chart(ctx, {
        type: 'doughnut',
        data: {
            labels: data.labels || [],
            datasets: [{
                data: data.data || [],
                backgroundColor: ['#198754', '#ffc107', '#dc3545', '#0dcaf0'],
                borderWidth: 1
            }]
        },
        options: {
            cutout: '60%',
            plugins: { legend: { position: 'bottom' } },
            maintainAspectRatio: false
        }
    });
})();
