"""LLM Agents' URL tree, mounted by the shared server at /agents/ (server/config/urls.py).

api/configs/ is served here (configuration storage in the platform
database); every other path is passed to the agents container."""
from django.urls import path

from .configs import config_detail, config_list, config_share
from .views import proxy

urlpatterns = [
    path('api/configs/', config_list, name='agents-configs'),
    path('api/configs/<str:config_id>/', config_detail, name='agents-config'),
    path('api/configs/<str:config_id>/share/', config_share, name='agents-config-share'),
    path('', proxy, name='agents'),
    path('<path:path>', proxy, name='agents-proxy'),
]
