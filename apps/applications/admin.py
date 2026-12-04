from django.contrib import admin

from .models import Application, ApplicationEvent


class EventInline(admin.TabularInline):
    model = ApplicationEvent
    extra = 0
    readonly_fields = ["from_status", "to_status", "changed_by", "note", "created_at"]
    can_delete = False


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ["id", "job", "candidate", "status", "applied_at"]
    list_filter = ["status"]
    readonly_fields = ["resume_snapshot", "resume_hash", "profile_snapshot", "applied_at"]
    inlines = [EventInline]
