// Student dashboard attendance charts (Chart.js, data from the server).
'use strict';

(function () {
    var dataEl = document.getElementById('studentChartData');
    if (!dataEl || typeof Chart === 'undefined') { return; }
    var data;
    try { data = JSON.parse(dataEl.textContent || '{}'); } catch (e) { return; }

    var threshold = data.threshold || 75;

    var overallCtx = document.getElementById('overallChart');
    if (overallCtx) {
        new Chart(overallCtx, {
            type: 'doughnut',
            data: {
                labels: ['Attended', 'Missed'],
                datasets: [{
                    data: data.overall || [0, 0],
                    backgroundColor: ['#198754', '#dc3545'],
                    borderWidth: 1
                }]
            },
            options: {
                cutout: '65%',
                plugins: { legend: { position: 'bottom' } },
                maintainAspectRatio: false
            }
        });
    }

    var subjectCtx = document.getElementById('subjectChart');
    if (subjectCtx && (data.subject_labels || []).length) {
        var colors = (data.subject_percentages || []).map(function (v) {
            return v >= threshold ? '#198754' : (v >= 60 ? '#ffc107' : '#dc3545');
        });
        new Chart(subjectCtx, {
            type: 'bar',
            data: {
                labels: data.subject_labels,
                datasets: [
                    {
                        label: 'Attendance %',
                        data: data.subject_percentages,
                        backgroundColor: colors
                    },
                    {
                        label: 'Attended',
                        data: data.subject_attended,
                        hidden: true
                    },
                    {
                        label: 'Conducted',
                        data: data.subject_conducted,
                        hidden: true
                    }
                ]
            },
            options: {
                maintainAspectRatio: false,
                scales: {
                    y: { min: 0, max: 100, ticks: { callback: function (v) { return v + '%'; } } }
                },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            label: function (ctx) {
                                if (ctx.datasetIndex === 0) {
                                    return ctx.parsed.y + '% (' +
                                        ctx.chart.data.datasets[1].data[ctx.dataIndex] + '/' +
                                        ctx.chart.data.datasets[2].data[ctx.dataIndex] + ' classes)';
                                }
                                return '';
                            }
                        }
                    }
                }
            }
        });
    }
})();
