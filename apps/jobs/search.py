"""Day 17 - keyword search with ranking for the job list.

DRF's SearchFilter finds the rows (every word must appear in the title,
description, skills, location or company). This version also SCORES them, so
the best matches come first:

    word in title 5 | in skills 4 | in company 3 | in location 2

The description still decides WHETHER a job matches, but it does not add to the score:
it is the longest text, so scoring it costs the most, and a word somewhere in a long
description says little about how good the match is. A job that matches only through its
description scores 0 and comes after the others.

The scores are added up over all words and the score is calculated by the
database in the same query (one annotate), so there is no extra query and no
sorting in Python. With no `?search=` nothing changes: newest first.
"""
from django.db.models import Case, IntegerField, Value, When
from rest_framework.filters import OrderingFilter, SearchFilter

RELEVANCE_WEIGHTS = (
    ("title", 5),
    ("skills_required", 4),
    ("employer__company_name", 3),
    ("location", 2),
)
MAX_SEARCH_TERMS = 6          # more words than this only make the query slower


class JobSearchFilter(SearchFilter):
    def get_search_terms(self, request):
        return super().get_search_terms(request)[:MAX_SEARCH_TERMS]

    def filter_queryset(self, request, queryset, view):
        queryset = super().filter_queryset(request, queryset, view)
        terms = self.get_search_terms(request)
        if not terms:
            return queryset
        score = None
        for term in terms:
            for field, weight in RELEVANCE_WEIGHTS:
                part = Case(When(**{f"{field}__icontains": term}, then=Value(weight)),
                            default=Value(0), output_field=IntegerField())
                score = part if score is None else score + part
        return queryset.annotate(relevance=score)


class JobOrderingFilter(OrderingFilter):
    """Ordering that understands `relevance`.

    - ?ordering=title            as the client asked
    - no ordering + ?search=     best match first, then newest
    - no ordering, no search     the view's default (newest first)
    Every result ends with "-id", so two rows with the same title (or the same
    score) always come back in the same order and pages never repeat a job.
    """

    def get_ordering(self, request, queryset, view):
        has_score = "relevance" in queryset.query.annotations
        ordering = None
        asked = request.query_params.get(self.ordering_param)
        if asked:
            fields = [f.strip() for f in asked.split(",") if f.strip()]
            if not has_score:                         # "relevance" means nothing without a search
                fields = [f for f in fields if f.lstrip("-") != "relevance"]
            ordering = self.remove_invalid_fields(queryset, fields, view, request) or None
        if ordering is None:
            ordering = ["-relevance", "-posted_at"] if has_score else self.get_default_ordering(view)
        ordering = list(ordering or [])
        if ordering and not any(f.lstrip("-") == "id" for f in ordering):
            ordering.append("-id")
        return ordering or None
