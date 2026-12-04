from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import FolderItemsView, FolderPlaceView, FolderViewSet, ManageAuthorsView

router = DefaultRouter()
router.register('', FolderViewSet, basename='folder')

# Literal paths precede the router's '<pk>/' pattern.
folder_patterns = [
    path('place/', FolderPlaceView.as_view(), name='folder-place'),
    path('items/', FolderItemsView.as_view(), name='folder-items'),
] + router.urls

manage_patterns = [
    path('authors/', ManageAuthorsView.as_view(), name='manage-authors'),
]
