from django.urls import path
from .views import AdminUserListView, AdminUserRoleUpdateView

urlpatterns = [
    path('admin/users/', AdminUserListView.as_view(), name='admin-user-list'),
    path('admin/users/<int:user_id>/role/', AdminUserRoleUpdateView.as_view(), name='admin-user-role-update'),
]