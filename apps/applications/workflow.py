"""Day 19 - the ATS workflow rules, in one place.

Nothing here touches the database. services.py asks this module "is this move
allowed?" and "what must the request contain?", so the rules can be read (and
tested) without any views or models.
"""

APPLIED = "applied"
SHORTLISTED = "shortlisted"
INTERVIEW_SCHEDULED = "interview_scheduled"
REJECTED = "rejected"
SELECTED = "selected"
WITHDRAWN = "withdrawn"

# order of the hiring pipeline (rejected / withdrawn can happen from any open stage)
PIPELINE = (APPLIED, SHORTLISTED, INTERVIEW_SCHEDULED, SELECTED)

# Business rule 1 - status transitions: from -> allowed next stages
TRANSITIONS = {
    APPLIED: (SHORTLISTED, REJECTED, WITHDRAWN),
    SHORTLISTED: (INTERVIEW_SCHEDULED, REJECTED, WITHDRAWN),
    INTERVIEW_SCHEDULED: (SELECTED, REJECTED, WITHDRAWN),
    SELECTED: (),
    REJECTED: (),
    WITHDRAWN: (),
}

# Business rule 2 - locked stages: nothing can change after these
LOCKED_STAGES = frozenset(s for s, nxt in TRANSITIONS.items() if not nxt)

# the stages a candidate may set (only by withdrawing) and the ones an employer may set
CANDIDATE_STAGES = (WITHDRAWN,)
EMPLOYER_STAGES = (SHORTLISTED, INTERVIEW_SCHEDULED, REJECTED, SELECTED)

# what the request must contain to enter a stage
REQUIRED_FOR_STAGE = {
    INTERVIEW_SCHEDULED: ("interview_at",),
    REJECTED: ("reason",),
}

# action names written to the audit log
ACTION_APPLY = "apply"
ACTION_SHORTLIST = "shortlist"
ACTION_SCHEDULE = "schedule_interview"
ACTION_RESCHEDULE = "reschedule_interview"
ACTION_REJECT = "reject"
ACTION_SELECT = "select"
ACTION_WITHDRAW = "withdraw"
ACTION_FOR_STAGE = {
    APPLIED: ACTION_APPLY,
    SHORTLISTED: ACTION_SHORTLIST,
    INTERVIEW_SCHEDULED: ACTION_SCHEDULE,
    REJECTED: ACTION_REJECT,
    SELECTED: ACTION_SELECT,
    WITHDRAWN: ACTION_WITHDRAW,
}
ACTIONS = tuple(ACTION_FOR_STAGE.values()) + (ACTION_RESCHEDULE,)

# an interview can be booked from 5 minutes from now up to this many days ahead
INTERVIEW_MIN_LEAD_MINUTES = 5
INTERVIEW_MAX_DAYS_AHEAD = 180


def is_locked(status):
    return status in LOCKED_STAGES


def allowed_next(status, actor_role="employer"):
    """Stages this kind of user can move an application to, from `status`."""
    allowed = CANDIDATE_STAGES if actor_role == "candidate" else EMPLOYER_STAGES
    return [s for s in TRANSITIONS[status] if s in allowed]
