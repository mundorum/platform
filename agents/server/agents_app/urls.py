"""LLM Agents' URL tree, mounted by the shared server at /agents/ (server/config/urls.py)."""
from django.urls import path

from .views import proxy

urlpatterns = [
    path('', proxy, name='agents'),
    path('<path:path>', proxy, name='agents-proxy'),
]
