// Faculty dashboard/reports charts (Chart.js). Data is server-rendered JSON.
'use strict';

(function () {
    if (typeof Chart === 'undefined') { return; }

    function parseJson(id) {
        var el = document.getElementById(id);
        if (!el) { return null; }
        try { return JSON.parse(el.textContent || '{}'); } catch (e) { return null; }
    }

    function barColors(values, threshold) {
        return (values || []).map(function (v) {
            return v >= threshold ? '#198754' : (v >= 60 ? '#ffc107' : '#dc3545');
        });
    }

    var dash = parseJson('facultyChartData');
    if (dash) {
        var subjectCtx = document.getElementById('subjectChart');
        if (subjectCtx && (dash.subject_labels || []).length) {
            new Chart(subjectCtx, {
                type: 'bar',
                data: {
                    labels: dash.subject_labels,
                    datasets: [{
                        label: 'Attendance %',
                        data: dash.subject_percentages,
                        backgroundColor: barColors(dash.subject_percentages, dash.threshold || 75)
                    }]
                },
                options: {
                    maintainAspectRatio: false,
                    scales: { y: { min: 0, max: 100, ticks: { callback: function (v) { return v + '%'; } } } },
                    plugins: { legend: { display: false } }
                }
            });
        }
        var dashByDateCtx = document.getElementById('byDateChart');
        if (dashByDateCtx && (dash.by_date_labels || []).length) {
            new Chart(dashByDateCtx, {
                type: 'line',
                data: {
                    labels: dash.by_date_labels,
                    datasets: [
                        { label: 'Attended', data: dash.by_date_attended, borderColor: '#198754', backgroundColor: '#198754', tension: 0.2 },
                        { label: 'Absent', data: dash.by_date_absent, borderColor: '#dc3545', backgroundColor: '#dc3545', tension: 0.2 }
                    ]
                },
                options: { maintainAspectRatio: false, plugins: { legend: { position: 'bottom' } } }
            });
        }
    }

    var byDate = parseJson('byDateData');
    var reportCtx = document.getElementById('byDateChart');
    if (byDate && reportCtx && (byDate.labels || []).length) {
        new Chart(reportCtx, {
            type: 'bar',
            data: {
                labels: byDate.labels,
                datasets: [
                    { label: 'Attended', data: byDate.attended, backgroundColor: '#198754' },
                    { label: 'Absent', data: byDate.absent, backgroundColor: '#dc3545' }
                ]
            },
            options: {
                maintainAspectRatio: false,
                scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true } },
                plugins: { legend: { position: 'bottom' } }
            }
        });
    }
})();
