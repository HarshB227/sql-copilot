from app.schemas import Intent

DEFAULT_QUESTION = (
    "Which measure do you want (for example revenue, orders or customers), "
    "and for which time period?"
)


def clarifying_question(intent: Intent) -> str | None:
    if intent.ambiguous:
        return intent.clarifying_question or DEFAULT_QUESTION
    if intent.measure is None and not intent.needs_free_form:
        return intent.clarifying_question or DEFAULT_QUESTION
    return None
