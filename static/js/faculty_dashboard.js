// Faculty dashboard: Branch -> Semester -> Section -> Subject cascade
// driven by the faculty member's real class assignments (JSON on the page).
// The server re-validates the combination; this only guides the UI.
'use strict';

(function () {
    var dataEl = document.getElementById('assignmentsData');
    var subjectSel = document.getElementById('id_subject');
    var branchSel = document.getElementById('id_branch');
    var semesterSel = document.getElementById('id_semester');
    var sectionSel = document.getElementById('id_section');
    if (!dataEl || !subjectSel || !branchSel || !semesterSel || !sectionSel) { return; }

    var assignments = [];
    try { assignments = JSON.parse(dataEl.textContent || '[]'); } catch (e) { assignments = []; }

    function fill(select, items, placeholder) {
        var previous = select.value;
        select.innerHTML = '';
        var opt = document.createElement('option');
        opt.value = '';
        opt.textContent = placeholder;
        select.appendChild(opt);
        items.forEach(function (item) {
            var o = document.createElement('option');
            o.value = item.id;
            o.textContent = item.label;
            if (String(item.id) === String(previous)) { o.selected = true; }
            select.appendChild(o);
        });
        select.disabled = items.length === 0;
    }

    function uniqueBy(list, key, labelKey) {
        var seen = {};
        var out = [];
        list.forEach(function (a) {
            var v = a[key];
            if (!seen[v]) { seen[v] = true; out.push({ id: v, label: a[labelKey] }); }
        });
        return out;
    }

    function refreshSemesters() {
        var pool = assignments.filter(function (a) { return String(a.branch_id) === branchSel.value; });
        fill(semesterSel, uniqueBy(pool, 'semester_id', 'semester_label'), 'Select semester');
    }
    function refreshSections() {
        var pool = assignments.filter(function (a) {
            return String(a.branch_id) === branchSel.value && String(a.semester_id) === semesterSel.value;
        });
        fill(sectionSel, uniqueBy(pool, 'section_id', 'section_label'), 'Select section');
    }
    function refreshSubjects() {
        var pool = assignments.filter(function (a) {
            return String(a.branch_id) === branchSel.value &&
                   String(a.semester_id) === semesterSel.value &&
                   String(a.section_id) === sectionSel.value;
        });
        fill(subjectSel, uniqueBy(pool, 'subject_id', 'subject_label'), 'Select subject');
    }

    fill(branchSel, uniqueBy(assignments, 'branch_id', 'branch_label'), 'Select branch');
    refreshSemesters();
    refreshSections();
    refreshSubjects();

    branchSel.addEventListener('change', function () { refreshSemesters(); refreshSections(); refreshSubjects(); });
    semesterSel.addEventListener('change', function () { refreshSections(); refreshSubjects(); });
    sectionSel.addEventListener('change', refreshSubjects);

    // "Start" quick buttons on assignment cards prefill the form.
    document.querySelectorAll('[data-preset-assignment]').forEach(function (btn) {
        btn.addEventListener('click', function () {
            var a = assignments[Number(btn.getAttribute('data-preset-assignment'))];
            if (!a) { return; }
            branchSel.value = String(a.branch_id);
            refreshSemesters();
            semesterSel.value = String(a.semester_id);
            refreshSections();
            sectionSel.value = String(a.section_id);
            refreshSubjects();
            subjectSel.value = String(a.subject_id);
        });
    });
})();
