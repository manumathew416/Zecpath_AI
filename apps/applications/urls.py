from django.urls import path

from . import dashboard_views as dash
from . import views

urlpatterns = [
    # candidate
    path("jobs/<int:job_id>/apply/", views.ApplyView.as_view(), name="apply"),
    path("candidate/applications/", views.MyApplicationsView.as_view(), name="my-applications"),
    path("candidate/applications/summary/", views.MyApplicationSummaryView.as_view(), name="my-applications-summary"),
    path("candidate/applications/<int:pk>/", views.MyApplicationDetailView.as_view(), name="my-application-detail"),
    path("candidate/applications/<int:pk>/history/", views.MyApplicationHistoryView.as_view(), name="my-application-history"),
    path("candidate/applications/<int:pk>/withdraw/", views.MyApplicationWithdrawView.as_view(), name="my-application-withdraw"),
    path("candidate/applications/<int:pk>/resume/", views.MyApplicationResumeView.as_view(), name="my-application-resume"),
    # employer
    path("employer/jobs/<int:job_id>/applicants/", views.JobApplicantsView.as_view(), name="job-applicants"),
    path("employer/applications/<int:pk>/", views.EmployerApplicationDetailView.as_view(), name="application-detail"),
    path("employer/applications/<int:pk>/status/", views.ApplicationStatusView.as_view(), name="application-status"),
    path("employer/applications/<int:pk>/shortlist/", views.ShortlistView.as_view(), name="application-shortlist"),
    path("employer/applications/<int:pk>/reject/", views.RejectView.as_view(), name="application-reject"),
    path("employer/applications/<int:pk>/schedule-interview/", views.ScheduleInterviewView.as_view(), name="application-schedule-interview"),
    path("employer/applications/<int:pk>/select/", views.SelectView.as_view(), name="application-select"),
    path("employer/applications/<int:pk>/transitions/", views.ApplicationTransitionsView.as_view(), name="application-transitions"),
    path("employer/jobs/<int:job_id>/pipeline/", views.JobPipelineView.as_view(), name="job-pipeline"),
    # admin audit log
    path("admin/application-events/", views.AdminApplicationEventsView.as_view(), name="admin-application-events"),
    path("employer/applications/<int:pk>/resume/", views.ApplicationResumeView.as_view(), name="application-resume"),
    # Day 20 - employer dashboard
    path("employer/dashboard/", dash.DashboardOverviewView.as_view(), name="dashboard"),
    path("employer/dashboard/analytics/", dash.DashboardAnalyticsView.as_view(), name="dashboard-analytics"),
    path("employer/dashboard/jobs/", dash.DashboardJobsView.as_view(), name="dashboard-jobs"),
    path("employer/dashboard/jobs/<int:pk>/", dash.DashboardJobDetailView.as_view(), name="dashboard-job"),
    path("employer/dashboard/jobs/<int:pk>/board/", dash.DashboardBoardView.as_view(), name="dashboard-board"),
    path("employer/dashboard/jobs/<int:pk>/close-hiring/", dash.CloseHiringView.as_view(), name="dashboard-close-hiring"),
    path("employer/dashboard/applicants/", dash.DashboardApplicantsView.as_view(), name="dashboard-applicants"),
    path("employer/dashboard/applicants/bulk-status/", dash.BulkStatusView.as_view(), name="dashboard-bulk-status"),
]
