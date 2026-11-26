"""Resume storage and download (Day 12, moved here on Day 15).

Views call these functions, so the file rules are written once:
store (new or replace), remove, and the only way to send a file out.
"""
import os

from django.http import FileResponse
from django.utils import timezone
from rest_framework.exceptions import NotFound

from apps.core.exceptions import ConflictError

from .resume_utils import ALLOWED_TYPES

# every column that describes the stored resume (one list, used by store and remove)
RESUME_FIELDS = ["resume", "resume_original_name", "resume_size",
                 "resume_hash", "resume_uploaded_at"]


def store_resume(profile, upload, info):
    """Save a validated upload. Returns True when it replaced an older resume."""
    if profile.resume and profile.resume_hash == info["hash"]:
        raise ConflictError("This file is already your current resume.")   # duplicate

    old_name = profile.resume.name if profile.resume else None
    profile.resume.save(f"resume{info['ext']}", upload, save=False)       # server-made name
    new_name = profile.resume.name
    profile.resume_original_name = info["original_name"]
    profile.resume_size = info["size"]
    profile.resume_hash = info["hash"]
    profile.resume_uploaded_at = timezone.now()
    try:
        profile.save(update_fields=RESUME_FIELDS)
    except Exception:
        profile.resume.storage.delete(new_name)        # do not leave an orphan file
        raise
    if old_name:
        profile.resume.storage.delete(old_name)        # replacement: remove the old file
    return bool(old_name)


def remove_resume(profile):
    """Delete the stored file and clear its details."""
    if not profile.resume:
        raise NotFound("No resume uploaded.")
    profile.resume.storage.delete(profile.resume.name)
    profile.resume = ""
    profile.resume_original_name = ""
    profile.resume_size = None
    profile.resume_hash = ""
    profile.resume_uploaded_at = None
    profile.save(update_fields=RESUME_FIELDS)


def serve_resume(profile):
    """Send the file only through this function. There is no public /media/ URL."""
    if not profile.resume:
        raise NotFound("No resume uploaded.")
    ext = os.path.splitext(profile.resume.name)[1].lower()
    try:
        handle = profile.resume.open("rb")
    except FileNotFoundError:
        raise NotFound("The resume file is missing.")
    response = FileResponse(
        handle, as_attachment=True,
        filename=profile.resume_original_name or f"resume{ext}",
        content_type=ALLOWED_TYPES.get(ext, "application/octet-stream"))
    response["X-Content-Type-Options"] = "nosniff"      # browser must not guess the type
    response["Cache-Control"] = "private, no-store"
    return response
