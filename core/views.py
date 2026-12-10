from django.shortcuts import render


def home(request):
    """Landing page (foundation only; module dashboards come later)."""
    return render(request, 'core/home.html')
