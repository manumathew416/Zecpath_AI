from rest_framework import serializers

from apps.accounts.models import Role

from .models import Job

MAX_YEARS = 50
MAX_SALARY = 1_000_000_000      # a sanity limit: catches an extra zero typed by mistake
MAX_SKILLS = 20


class JobSerializer(serializers.ModelSerializer):
    # Day 14: the company name is shown in every list row. The views use
    # select_related("employer"), so this adds NO extra query per row.
    company_name = serializers.CharField(source="employer.company_name", read_only=True)
    # Day 17: True while featured_until is in the future (calculated, no extra query)
    is_featured = serializers.BooleanField(read_only=True)

    class Meta:
        model = Job
        fields = ["id", "employer", "company_name", "title", "description", "location",
                  "job_type", "skills_required", "min_experience", "max_experience",
                  "salary_min", "salary_max", "salary_currency",
                  "status", "posted_at", "updated_at", "closed_at",
                  "is_featured", "featured_until"]
        # employer comes from the logged-in user and the timestamps from the server,
        # never from the request body. Featuring is an admin action (see FeatureJobSerializer).
        read_only_fields = ["id", "employer", "posted_at", "updated_at", "closed_at",
                            "featured_until"]
        extra_kwargs = {
            "skills_required": {"required": True, "allow_blank": False},
            "location": {"required": True},
        }

    def get_fields(self):
        fields = super().get_fields()
        # Day 16: an employer changes status only through the activate / deactivate
        # endpoints (one place with the rules). Only an admin may write it directly.
        request = self.context.get("request")
        is_admin = bool(request and request.user.is_authenticated
                        and request.user.role == Role.ADMIN)
        if not is_admin:
            fields["status"].read_only = True
        return fields

    # ---- single fields ------------------------------------------------
    def validate_title(self, value):
        value = " ".join(value.split())
        if len(value) < 3:
            raise serializers.ValidationError("Title must be at least 3 characters.")
        if not any(ch.isalpha() for ch in value):
            raise serializers.ValidationError("Title must contain letters.")
        return value

    def validate_description(self, value):
        value = value.strip()
        if len(value) < 20:
            raise serializers.ValidationError("Description must be at least 20 characters.")
        return value

    def validate_location(self, value):
        value = " ".join(value.split())
        if len(value) < 2:
            raise serializers.ValidationError("Location must be at least 2 characters.")
        return value

    def validate_skills_required(self, value):
        """'python,  Django ,python' -> 'python, Django'  (trimmed, no repeats, max 20)."""
        seen, skills = set(), []
        for raw in value.split(","):
            skill = " ".join(raw.split())
            if skill and skill.lower() not in seen:
                seen.add(skill.lower())
                skills.append(skill)
        if not skills:
            raise serializers.ValidationError("Add at least one skill.")
        if len(skills) > MAX_SKILLS:
            raise serializers.ValidationError(f"Add at most {MAX_SKILLS} skills.")
        if any(len(s) > 50 for s in skills):
            raise serializers.ValidationError("Each skill must be 50 characters or fewer.")
        return ", ".join(skills)

    def validate_min_experience(self, value):
        if value > MAX_YEARS:
            raise serializers.ValidationError(f"Must be {MAX_YEARS} years or less.")
        return value

    def validate_max_experience(self, value):
        if value is not None and value > MAX_YEARS:
            raise serializers.ValidationError(f"Must be {MAX_YEARS} years or less.")
        return value

    def _check_salary(self, value):
        if value is not None and value > MAX_SALARY:
            raise serializers.ValidationError(f"Must be {MAX_SALARY:,} or less.")
        return value

    def validate_salary_min(self, value):
        return self._check_salary(value)

    def validate_salary_max(self, value):
        return self._check_salary(value)

    # ---- fields that depend on each other ---------------------------------
    def validate(self, attrs):
        # On a partial edit, a missing field keeps the value already stored.
        def value(name):
            if name in attrs:
                return attrs[name]
            return getattr(self.instance, name, None) if self.instance else None

        errors = {}
        min_exp, max_exp = value("min_experience") or 0, value("max_experience")
        if max_exp is not None and max_exp < min_exp:
            errors["max_experience"] = ["Must not be less than min_experience."]
        sal_min, sal_max = value("salary_min"), value("salary_max")
        if sal_min is not None and sal_max is not None and sal_max < sal_min:
            errors["salary_max"] = ["Must not be less than salary_min."]
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class EmployerJobSerializer(JobSerializer):
    """Employer's own jobs: also shows how many people applied.

    `applications_count` is computed by the database in the SAME query
    (annotate), instead of one COUNT query per job. A job that was just
    created has no applications, so it shows 0.
    """
    applications_count = serializers.IntegerField(read_only=True, default=0)

    class Meta(JobSerializer.Meta):
        fields = JobSerializer.Meta.fields + ["applications_count"]


class FeatureJobSerializer(serializers.Serializer):
    """Body for the admin "feature this job" call.

    {"is_featured": true, "days": 30}   promote for 30 days (days is optional, 1 to 365)
    {"is_featured": false}              stop promoting now
    """
    is_featured = serializers.BooleanField()          # required: a missing value is a 400, never a guess
    days = serializers.IntegerField(required=False, min_value=1, max_value=365, default=30)
