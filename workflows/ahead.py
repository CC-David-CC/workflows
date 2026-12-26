"""A fixed three-turn exploration, independent of the assistant's tool selection."""

from .plan import Fork, Plan
from .runtime import WorkflowError, check_name, check_text


def ahead(
    run, name, prompt, source="base", evidence=(), max_tokens=None, *, tools=False, max_requests=None
):
    if max_tokens is None:
        max_tokens = 1024 if tools else 3072
    check_name(name)
    check_text(prompt)
    check_name(source)
    proposal, critique = f"{name}-proposal", f"{name}-critique"
    check_name(proposal)
    check_name(critique)
    context = None
    if run.status()["base"]["status"] == "unprepared":
        if source != "base":
            raise WorkflowError("Choose a completed starting point.")
        context = "Explore the supplied question. Distinguish assumptions from verified facts."
    plan = Plan(
        context=context,
        forks=[
            Fork(
                name=proposal,
                source=source,
                prompt="Propose a concrete answer and a way to check it.\n" + prompt,
                evidence=list(evidence),
                max_tokens=max_tokens,
            ),
            Fork(
                name=critique,
                source=proposal,
                prompt="Check the proposal independently. Briefly give one specific correction or confirm it if sound.\n"
                + prompt,
                max_tokens=max_tokens,
            ),
            Fork(
                name=name,
                source=source,
                prompt="Give the revised answer. Resolve the critique and identify any checks still needed.\n"
                + prompt,
                evidence=[proposal, critique, *evidence],
                max_tokens=max_tokens,
            ),
        ],
    )
    return plan.execute(run, tools=tools, max_requests=max_requests)
