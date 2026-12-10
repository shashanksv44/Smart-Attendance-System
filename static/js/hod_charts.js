// HOD dashboard charts (Chart.js, server-rendered JSON data).
'use strict';

(function () {
    var el = document.getElementById('hodChartData');
    if (!el || typeof Chart === 'undefined') { return; }
    var data;
    try { data = JSON.parse(el.textContent || '{}'); } catch (e) { return; }
    var threshold = data.threshold || 75;

    function makeBar(id, labels, values) {
        var ctx = document.getElementById(id);
        if (!ctx || !labels || !labels.length) { return; }
        var colors = values.map(function (v) {
            return v >= threshold ? '#198754' : (v >= 60 ? '#ffc107' : '#dc3545');
        });
        new Chart(ctx, {
            type: 'bar',
            data: {
                labels: labels,
                datasets: [{ label: 'Attendance %', data: values, backgroundColor: colors }]
            },
            options: {
                maintainAspectRatio: false,
                scales: { y: { min: 0, max: 100, ticks: { callback: function (v) { return v + '%'; } } } },
                plugins: { legend: { display: false } }
            }
        });
    }

    makeBar('branchChart', data.branch_labels, data.branch_percentages);
    makeBar('semesterChart', data.semester_labels, data.semester_percentages);
    makeBar('subjectChart', data.subject_labels, data.subject_percentages);
})();
