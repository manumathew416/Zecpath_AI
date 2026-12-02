from django.urls import path

from . import views

urlpatterns = [
    path("jobs/", views.JobListView.as_view(), name="job-list"),
    path("jobs/feed/", views.JobFeedView.as_view(), name="job-feed"),
    # Day 17 - discovery
    path("jobs/featured/", views.JobFeaturedView.as_view(), name="job-featured"),
    path("jobs/latest/", views.JobLatestView.as_view(), name="job-latest"),
    path("jobs/skills/", views.JobSkillSuggestView.as_view(), name="job-skills"),
    path("jobs/create/", views.JobCreateView.as_view(), name="job-create"),
    path("jobs/<int:pk>/", views.JobDetailView.as_view(), name="job-detail"),
    # Day 16 - employer job APIs
    path("employer/jobs/", views.EmployerJobListCreateView.as_view(), name="employer-jobs"),
    path("employer/jobs/<int:pk>/", views.EmployerJobDetailView.as_view(), name="employer-job-detail"),
    path("employer/jobs/<int:pk>/activate/", views.EmployerJobActivateView.as_view(), name="employer-job-activate"),
    path("employer/jobs/<int:pk>/deactivate/", views.EmployerJobDeactivateView.as_view(), name="employer-job-deactivate"),
]
