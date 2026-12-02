"""Day 17 - turning the text "Python, Django, SQL" into separate skill names.

`Job.skills_required` stays a readable text field (what the employer typed).
For searching, every skill is also stored as its own row in `JobSkill`
(lower case), so "find jobs that need django" can use an index instead of
scanning text. This file holds the one function that does the splitting, so
the model, the filter and the repair command all agree.
"""

MAX_SKILL_LENGTH = 50
MAX_SKILLS_PER_JOB = 20


def split_skills(text, limit=MAX_SKILLS_PER_JOB):
    """'python,  Django ,PYTHON, sql' -> ['python', 'django', 'sql']

    Lower case, extra spaces removed, empty items dropped, no repeats, order kept.
    """
    names = []
    for raw in (text or "").split(","):
        name = " ".join(raw.split()).lower()[:MAX_SKILL_LENGTH]
        if name and name not in names:
            names.append(name)
    return names[:limit]
