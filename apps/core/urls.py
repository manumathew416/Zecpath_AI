from django.urls import path

from . import views
from . import admin_views

urlpatterns = [
    path("", views.home, name="home"),
    path("api/admin/users/", admin_views.AdminUserListView.as_view(), name="admin-users"),
    path("api/admin/users/<int:pk>/active/", admin_views.AdminUserActiveView.as_view(), name="admin-user-active"),
    path("api/admin/jobs/<int:pk>/featured/", admin_views.AdminJobFeaturedView.as_view(), name="admin-job-featured"),
] 