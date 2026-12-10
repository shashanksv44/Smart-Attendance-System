"""Shared helpers for admin management lists (search/filter/sort/page).

Views own the search/filter ``Q`` logic (it is entity-specific); this
module owns the mechanics that are identical everywhere: whitelist
sorting, direction toggling, and pagination query-string handling.
"""

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import QueryDict
from django import forms


def style_form_fields(form):
    """Give every visible widget a Bootstrap class (idempotent)."""
    for field in form.fields.values():
        widget = field.widget
        if isinstance(widget, forms.CheckboxInput):
            widget.attrs['class'] = 'form-check-input'
        elif isinstance(widget, forms.Select):
            widget.attrs['class'] = 'form-select'
        elif isinstance(widget, forms.HiddenInput):
            continue
        else:
            widget.attrs['class'] = 'form-control'
    return form


def icontains_q(query, fields):
    """OR-combined ``__icontains`` Q object over text fields ('' -> empty Q)."""
    combined = Q()
    if query:
        for field in fields:
            combined |= Q(**{f'{field}__icontains': query})
    return combined


def apply_get_filters(queryset, request, filter_map):
    """Apply exact-match GET filters.

    ``filter_map`` maps a query param name to a lookup (or a
    ``(lookup, 'bool')`` pair for is_active style filters).
    """
    for param, spec in filter_map.items():
        value = request.GET.get(param, '')
        if value == '':
            continue
        if isinstance(spec, tuple):
            lookup, kind = spec
        else:
            lookup, kind = spec, 'exact'
        if kind == 'bool':
            if value in ('true', '1'):
                queryset = queryset.filter(**{lookup: True})
            elif value in ('false', '0'):
                queryset = queryset.filter(**{lookup: False})
        else:
            queryset = queryset.filter(**{lookup: value})
    return queryset


def sort_and_paginate(request, queryset, sortable_fields, default_sort, page_size=10):
    """Whitelist-sort + paginate a queryset for a management list page.

    ``sortable_fields`` maps a short sort key -> ORM ordering field.
    Returns ``(page_obj, context)`` where context carries everything the
    shared sortable-header / pagination partials need.
    """
    sort_key = request.GET.get('sort', '')
    if sort_key not in sortable_fields:
        sort_key = default_sort
    direction = request.GET.get('dir', 'asc')
    if direction not in ('asc', 'desc'):
        direction = 'asc'
    ordering = sortable_fields[sort_key]
    queryset = queryset.order_by(f'-{ordering}' if direction == 'desc' else ordering)

    try:
        size = int(request.GET.get('page_size', page_size))
    except (TypeError, ValueError):
        size = page_size
    size = max(5, min(size, 50))

    page_obj = Paginator(queryset, size).get_page(request.GET.get('page'))

    params = QueryDict(mutable=True)
    for key, value in request.GET.lists():
        for item in value:
            params.appendlist(key, item)
    pagination_params = params.copy()
    pagination_params.pop('page', None)

    sort_links = {}
    for key in sortable_fields:
        link_params = pagination_params.copy()
        link_params['sort'] = key
        link_params['dir'] = (
            'desc' if key == sort_key and direction == 'asc' else 'asc'
        )
        link_params.pop('page', None)
        sort_links[key] = link_params.urlencode()

    context = {
        'page_obj': page_obj,
        'q': request.GET.get('q', ''),
        'current_sort': sort_key,
        'current_direction': direction,
        'sort_links': sort_links,
        'pagination_query': pagination_params.urlencode(),
    }
    return page_obj, context
